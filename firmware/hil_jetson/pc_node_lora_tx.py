"""
Phase 7 Windows Multi-Node Real LoRa RF Transmitter (`pc_node_lora_tx.py`)
==========================================================================
Plugs directly into an EBYTE `E22-400T22U` USB LoRa transceiver on Windows (zero pip installs required:
uses native Win32 `kernel32.dll` serial API via `ctypes`, or `pyserial` if installed).

Encodes BIT-EXACT 36-byte V1.1/V2.0 little-endian frames via our compiled ANSI C99 library
(`xf_v2_bench.dll`) and radiates them over real 486.125 MHz / 17 dBm (<= 50 mW) LoRa RF to
the Jetson Nano (`E22-400T22D` + `xf_gw08_hil_daemon`).

Usage:
  # Verify 36B frame packing without hardware attached:
  e:\\mining\\.venv\\Scripts\\python.exe e:\\mining\\firmware\\hil_jetson\\pc_node_lora_tx.py --scenario dry-run

  # Interactive real RF menu on COM5 (9600 8N1 for E22-400T22U):
  e:\\mining\\.venv\\Scripts\\python.exe e:\\mining\\firmware\\hil_jetson\\pc_node_lora_tx.py --port COM5 --baud 9600 --scenario interactive

  # One-shot scenario over real RF (`blast`, `panjiang`, `wiresnap`, `karst`, `heartbeat`):
  e:\\mining\\.venv\\Scripts\\python.exe e:\\mining\\firmware\\hil_jetson\\pc_node_lora_tx.py --port COM5 --scenario panjiang
"""

from __future__ import annotations

import argparse
import ctypes
import sys
import time
from pathlib import Path
from typing import List, Optional

ROOT_DIR = Path(__file__).resolve().parents[2]
TESTS_DIR = ROOT_DIR / "firmware" / "tests"
for _p in (str(ROOT_DIR), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from run_v2_benchmark_harness import (
    UplinkFrame36,
    XF_EXT_FLAG_FREQ_0P1HZ,
    XF_EXT_FLAG_PRE_SNAP_CREEP,
    XF_EXT_FLAG_REL_TX_DELAY,
    XF_MSG_BLAST_DIGEST,
    XF_MSG_CREEP_DATA,
    XF_MSG_CRITICAL_BURST,
    XF_MSG_HEARTBEAT,
    XF_MSG_WIRE_BREAK_ALERT,
    XF_WARN_BLUE,
    XF_WARN_NORMAL,
    XF_WARN_ORANGE,
    XF_WARN_RED,
    XF_WARN_YELLOW,
    build_benchmark_c99_lib,
    load_benchmark_lib,
)


# ==================== Zero-Dependency Native Win32 Serial Port ====================
class _DCB(ctypes.Structure):
    _fields_ = [
        ("DCBlength", ctypes.c_uint32),
        ("BaudRate", ctypes.c_uint32),
        ("fBitFields", ctypes.c_uint32),
        ("wReserved", ctypes.c_uint16),
        ("XonLim", ctypes.c_uint16),
        ("XoffLim", ctypes.c_uint16),
        ("ByteSize", ctypes.c_uint8),
        ("Parity", ctypes.c_uint8),
        ("StopBits", ctypes.c_uint8),
        ("XonChar", ctypes.c_char),
        ("XoffChar", ctypes.c_char),
        ("ErrorChar", ctypes.c_char),
        ("EofChar", ctypes.c_char),
        ("EvtChar", ctypes.c_char),
        ("wReserved1", ctypes.c_uint16),
    ]


class _COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [
        ("ReadIntervalTimeout", ctypes.c_uint32),
        ("ReadTotalTimeoutMultiplier", ctypes.c_uint32),
        ("ReadTotalTimeoutConstant", ctypes.c_uint32),
        ("WriteTotalTimeoutMultiplier", ctypes.c_uint32),
        ("WriteTotalTimeoutConstant", ctypes.c_uint32),
    ]


class SerialWriter:
    """Uses `pyserial` if installed, else zero-dependency native Win32 kernel32 COM handle."""

    def __init__(self, port: Optional[str], baud: int = 9600) -> None:
        self.port = port
        self.baud = baud
        self._pyser = None
        self._win_handle = None

        if port is None:
            return

        try:
            import serial  # type: ignore

            self._pyser = serial.Serial(port=port, baudrate=baud, bytesize=8, parity="N", stopbits=1, timeout=1.0)
            return
        except ImportError:
            pass

        if sys.platform != "win32":
            raise RuntimeError("Install pyserial on non-Windows hosts: pip install pyserial")

        k32 = ctypes.windll.kernel32
        dev = port if port.startswith("\\\\.\\") else f"\\\\.\\{port}"
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
        h = k32.CreateFileW(dev, 0xC0000000, 0, None, 3, 0, None)
        if h == INVALID_HANDLE_VALUE or h == 0:
            raise OSError(f"Failed to open {port} (WinError={k32.GetLastError()}). Close other serial monitors first.")

        dcb = _DCB()
        dcb.DCBlength = ctypes.sizeof(_DCB)
        if not k32.GetCommState(h, ctypes.byref(dcb)):
            k32.CloseHandle(h)
            raise OSError(f"GetCommState failed on {port}")
        dcb.BaudRate = baud
        dcb.ByteSize = 8
        dcb.Parity = 0    # NOPARITY
        dcb.StopBits = 0  # ONESTOPBIT
        dcb.fBitFields = 0x0001  # fBinary=1, no flow control
        if not k32.SetCommState(h, ctypes.byref(dcb)):
            k32.CloseHandle(h)
            raise OSError(f"SetCommState failed on {port}")

        to = _COMMTIMEOUTS(50, 0, 200, 10, 1000)
        k32.SetCommTimeouts(h, ctypes.byref(to))
        self._win_handle = h

    def write(self, data: bytes) -> int:
        if self.port is None:
            return len(data)
        if self._pyser is not None:
            n = self._pyser.write(data)
            self._pyser.flush()
            return int(n)
        k32 = ctypes.windll.kernel32
        written = ctypes.c_uint32(0)
        ok = k32.WriteFile(self._win_handle, data, len(data), ctypes.byref(written), None)
        if not ok:
            raise OSError(f"WriteFile failed (WinError={k32.GetLastError()})")
        k32.FlushFileBuffers(self._win_handle)
        return int(written.value)

    def close(self) -> None:
        if self._pyser is not None:
            self._pyser.close()
            self._pyser = None
        if self._win_handle is not None:
            ctypes.windll.kernel32.CloseHandle(self._win_handle)
            self._win_handle = None


# ==================== Bit-Exact C99 36-Byte Wire Encoder ====================
class LoraFrameEncoder:
    def __init__(self) -> None:
        lib_path, gcc_bin, _ = build_benchmark_c99_lib()
        self.lib = load_benchmark_lib(lib_path, gcc_bin)
        self.lib.xf_pack_uplink_frame.argtypes = [ctypes.POINTER(UplinkFrame36)]
        self.lib.xf_encode_uplink_le36.argtypes = [ctypes.POINTER(UplinkFrame36), ctypes.c_uint8 * 36]
        self.lib.xf_decode_uplink_le36.argtypes = [ctypes.c_uint8 * 36, ctypes.POINTER(UplinkFrame36)]
        self.lib.xf_decode_uplink_le36.restype = ctypes.c_bool
        self.lib.xf_encode_dom_freq_byte.argtypes = [ctypes.c_float, ctypes.c_bool]
        self.lib.xf_encode_dom_freq_byte.restype = ctypes.c_uint8
        self._seq = 0

    def encode(
        self,
        *,
        node_id: int,
        msg_type: int,
        crack_mm: float,
        vel_mm_d: float,
        pga_mg: int = 8,
        dom_freq_hz: float = 4.0,
        use_0p1hz: bool = False,
        fsm: int = 0,
        warn_lvl: int = XF_WARN_NORMAL,
        wire_break: bool = False,
        decay_pct: int = 0xFF,
        ms_event_cnt: int = 0,
        rel_tx_delay_ms: Optional[int] = None,
        pre_snap_creep: bool = False,
        vbat_v: float = 13.2,
    ) -> bytes:
        self._seq = (self._seq + 1) & 0xFFFF
        f = UplinkFrame36()
        f.msg_type = msg_type
        f.node_id = node_id
        f.seq_num = self._seq
        f.trigger_ms_of_day = int(rel_tx_delay_ms) if rel_tx_delay_ms is not None else int((time.time() % 86400) * 1000)
        f.crack_0p01mm = int(round(crack_mm * 100.0))
        f.vel_0p1mm_d = int(round(vel_mm_d * 10.0))
        f.tilt_x_0p01deg = 0
        f.tilt_y_0p01deg = 0
        f.pga_mg = min(65535, max(0, int(pga_mg)))
        f.dom_freq_0p5hz = self.lib.xf_encode_dom_freq_byte(ctypes.c_float(dom_freq_hz), bool(use_0p1hz))
        f.state_flags = (fsm & 0x07) | ((1 << 3) if wire_break else 0) | ((warn_lvl & 0x07) << 5)
        f.vbat_0p1v = int(round(vbat_v * 10.0))
        f.blast_reject_cnt = 0
        f.decay_ratio_pct = decay_pct
        f.ms_event_cnt = ms_event_cnt
        ef = 0
        if use_0p1hz:
            ef |= XF_EXT_FLAG_FREQ_0P1HZ
        if rel_tx_delay_ms is not None:
            ef |= XF_EXT_FLAG_REL_TX_DELAY
        if pre_snap_creep:
            ef |= XF_EXT_FLAG_PRE_SNAP_CREEP
        f.ext_flags = ef

        self.lib.xf_pack_uplink_frame(ctypes.byref(f))
        wire = (ctypes.c_uint8 * 36)()
        self.lib.xf_encode_uplink_le36(ctypes.byref(f), wire)
        chk = UplinkFrame36()
        if not self.lib.xf_decode_uplink_le36(wire, ctypes.byref(chk)):
            raise RuntimeError("Self-check CRC16 decode failed on encoded 36B frame!")
        return bytes(wire)


def send_frame(ser: SerialWriter, label: str, wire: bytes, pause_s: float = 0.45) -> None:
    n = ser.write(wire)
    print(f"[TX {n:2d}B] {label:<44} | hex={wire[:8].hex()}..{wire[-4:].hex()}")
    if pause_s > 0:
        time.sleep(pause_s)


def run_scenario(enc: LoraFrameEncoder, ser: SerialWriter, name: str, dry_run: bool = False) -> None:
    p = 0.0 if dry_run else 0.55

    if name == "heartbeat":
        for nid, mm in ((101, 12.10), (104, 24.50), (202, 18.20)):
            w = enc.encode(node_id=nid, msg_type=XF_MSG_HEARTBEAT, crack_mm=mm, vel_mm_d=0.6, pga_mg=4, dom_freq_hz=4.2, use_0p1hz=True)
            send_frame(ser, f"Heartbeat node={nid} disp={mm:.2f}mm", w, p)

    elif name == "blast":
        print("--- Scenario 1: 4-Node Sync Open-Pit Mine Blast (tx_delay_ms +-300ms Back-Projection) ---")
        # Simulate real LoRa LBT staggering: actual blast happened at T=0; nodes transmit at +0.2s, +0.8s, +1.5s, +2.2s
        t_blast = time.monotonic()
        schedule = [(101, 0.25, 680), (102, 0.85, 540), (103, 1.50, 490), (104, 2.15, 620)]
        for nid, delay_s, pga in schedule:
            if not dry_run:
                wait = delay_s - (time.monotonic() - t_blast)
                if wait > 0:
                    time.sleep(wait)
            actual_delay_ms = int(round((time.monotonic() - t_blast) * 1000.0)) if not dry_run else int(delay_s * 1000)
            w = enc.encode(
                node_id=nid,
                msg_type=XF_MSG_BLAST_DIGEST,
                crack_mm=101.80 if nid == 104 else 50.00,
                vel_mm_d=0.4,
                pga_mg=pga,
                dom_freq_hz=34.5,
                use_0p1hz=False,
                decay_pct=11,
                rel_tx_delay_ms=actual_delay_ms,
            )
            send_frame(ser, f"Blast node={nid} pga={pga}mg tx_delay={actual_delay_ms}ms", w, 0.05)

    elif name == "panjiang":
        print("--- Scenario 2: Panjiang Hengpu L1LF04 (node=104) 987 mm/d 3-Frame Dual-Modal Confirmed RED Burst ---")
        seq_pts = [
            (320.0, 85.0, 2, XF_WARN_YELLOW, XF_MSG_CREEP_DATA),
            (610.0, 320.0, 3, XF_WARN_ORANGE, XF_MSG_CREEP_DATA),
            (890.0, 760.0, 4, XF_WARN_RED, XF_MSG_CRITICAL_BURST),
            (935.0, 895.0, 4, XF_WARN_RED, XF_MSG_CRITICAL_BURST),
            (966.1, 987.0, 4, XF_WARN_RED, XF_MSG_CRITICAL_BURST),
        ]
        for mm, vel, fsm, wl, mt in seq_pts:
            w = enc.encode(node_id=104, msg_type=mt, crack_mm=mm, vel_mm_d=vel, pga_mg=185, dom_freq_hz=3.5, use_0p1hz=True, fsm=fsm, warn_lvl=wl, decay_pct=86)
            send_frame(ser, f"Panjiang L1LF04 disp={mm:.1f}mm vel={vel:.1f}mm/d", w, p)

    elif name == "wiresnap":
        print("--- Scenario 3: Pre-Creep Collapse Wire-Snap (node=101, Unplug E840-TTL 5V first for Offline Siren Test!) ---")
        w_pre = enc.encode(node_id=101, msg_type=XF_MSG_CREEP_DATA, crack_mm=150.0, vel_mm_d=125.0, pga_mg=45, fsm=3, warn_lvl=XF_WARN_ORANGE)
        send_frame(ser, "Pre-Snap Creep L1LF01 vel=125mm/d", w_pre, p)
        w_snap = enc.encode(
            node_id=101,
            msg_type=XF_MSG_WIRE_BREAK_ALERT,
            crack_mm=0.0,
            vel_mm_d=310.0,
            pga_mg=190,
            fsm=4,
            warn_lvl=XF_WARN_RED,
            wire_break=True,
            pre_snap_creep=True,
        )
        send_frame(ser, "COLLAPSE WIRE-SNAP L1LF01 -> OFFLINE SIREN!", w_snap, p)

    elif name == "karst":
        print("--- Scenario 4: Karst Brittle Rock (node=102) 0.1Hz f0 Drop + Micro-Seismic Swarm ---")
        for step_i, (mm, f0, ms_c, wl) in enumerate(((4.8, 4.5, 4, XF_WARN_BLUE), (6.1, 3.8, 12, XF_WARN_ORANGE), (7.5, 3.2, 22, XF_WARN_RED))):
            w = enc.encode(
                node_id=102,
                msg_type=XF_MSG_CREEP_DATA if wl != XF_WARN_RED else XF_MSG_CRITICAL_BURST,
                crack_mm=mm,
                vel_mm_d=3.8,
                pga_mg=28,
                dom_freq_hz=f0,
                use_0p1hz=True,
                fsm=2 + step_i,
                warn_lvl=wl,
                decay_pct=89,
                ms_event_cnt=ms_c,
            )
            send_frame(ser, f"Karst L1LF02 f0={f0:.1f}Hz ms={ms_c} disp={mm:.1f}mm", w, p)


def main() -> None:
    ap = argparse.ArgumentParser(description="MineShield Phase 7 E22-400T22U Real LoRa RF Multi-Node Transmitter")
    ap.add_argument("--port", default=None, help="Windows COM port of E22-400T22U (e.g. COM5)")
    ap.add_argument("--baud", type=int, default=9600, help="UART baud rate (E22-400T22U default: 9600)")
    ap.add_argument(
        "--scenario",
        default="dry-run",
        choices=["dry-run", "interactive", "heartbeat", "blast", "panjiang", "wiresnap", "karst"],
    )
    args = ap.parse_args()

    enc = LoraFrameEncoder()
    if args.scenario == "dry-run":
        ser = SerialWriter(None, args.baud)
        for sc in ("heartbeat", "blast", "panjiang", "wiresnap", "karst"):
            run_scenario(enc, ser, sc, dry_run=True)
        print("[PASS] Dry-run verified all 5 real RF scenarios (36B C99 wire encoding + CRC16 OK).")
        return

    if not args.port:
        raise SystemExit("ERROR: Specify --port COMx (e.g. --port COM5) for live E22-400T22U RF transmission.")

    ser = SerialWriter(args.port, args.baud)
    print(f"[OPEN] Connected to E22-400T22U on {args.port} @ {args.baud} 8N1 (Ensure 486.125MHz antenna is attached!)")
    try:
        if args.scenario == "interactive":
            menu = "\nSelect RF Scenario: [1] Heartbeat  [2] 4-Node Sync Blast  [3] Panjiang 987mm/d RED  [4] Collapse Wire-Snap  [5] Karst 0.1Hz Swarm  [q] Quit > "
            m_map = {"1": "heartbeat", "2": "blast", "3": "panjiang", "4": "wiresnap", "5": "karst"}
            while True:
                choice = input(menu).strip().lower()
                if choice in ("q", "quit", "exit"):
                    break
                if choice in m_map:
                    run_scenario(enc, ser, m_map[choice], dry_run=False)
                else:
                    print("Invalid option.")
        else:
            run_scenario(enc, ser, args.scenario, dry_run=False)
    finally:
        ser.close()


if __name__ == "__main__":
    main()
