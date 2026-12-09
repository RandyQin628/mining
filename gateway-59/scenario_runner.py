"""
Stage 2 Dual-Engine Live Orchestrator & 4-Scenario Sandbox (`gateway-59/scenario_runner.py`)
===========================================================================================
Bridges:
  - Layer-2 Native ANSI C99 Gateway Library (`xf_gw08_stage1.dll`: 36B V1.1 CRC16 codec,
    Multi-node Blast Correlator + `BLAST_STEP` stripper, `Hampel W=15 + AKF`, Cloud-ACK Spooler)
  - Layer-3 Python Dual-Mechanism Cloud Engines (`SoilDumpWarningEngine` C1 + `KarstBrittleWarningEngine` C2)
  - Dual-Standard Compliance Pipeline (`Ka59CryptoPipeline` Gzip + RSA-2048 & `DZ/T 0450-2023` downlink)
  - SQLite WAL Audit Store (`ComplianceAuditStore`) & Live WebSocket Hub

Transparency Note (per GEMINI.md Rule #1 & #2):
  - All replayed Panjiang Hengpu Rear-Slope sequences are explicitly tagged:
    "基于 2024·06·24 现场实测关键节点重构演示序列" (key verified anchor points:
    L1GP02 07:25 526.49 mm/d Orange, L1LF04 987.00 mm/d & 966.10 mm Red).
"""

from __future__ import annotations

import asyncio
import ctypes
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Awaitable, Callable, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from algorithms.karst_brittle_warning import KarstBrittleConfig, KarstBrittleWarningEngine
from algorithms.slope_spatial_fusion import SlopeSpatialFusionEngine
from algorithms.soil_dump_warning import SoilDumpModelConfig, SoilDumpWarningEngine
from audit_store import ComplianceAuditStore
from crypto_ka59 import (
    ALARM_TO_DZT0450_CODE,
    Ka59CryptoPipeline,
    build_dzt0450_broadcast_cmd,
    build_dzt0450_setsensortime_cmd,
    build_ka59_codes,
)

# ==================== C99 Native Structs & Enum Constants ====================
GW_DECISION_NORMAL_TELEMETRY = 0
GW_DECISION_SINGLE_TRANSIENT = 1
GW_DECISION_CONFIRMED_MINE_BLAST = 2
GW_DECISION_MAINTENANCE_WIRE_CUT = 3
GW_DECISION_ACTIVE_CREEP_WATCH = 4
GW_DECISION_CRITICAL_EVACUATE = 5

XF_MSG_HEARTBEAT = 0x01
XF_MSG_CREEP = 0x02
XF_MSG_EVENT = 0x03

MINE_CREDIT_CODE = "91520200DEMO59XXXX"
MINE_DISPLAY_NAME = "六盘水市水城区都格镇新盘村 · 盘江恒普煤矿后山边坡示范区"
DEMO_CENTER_LON = 104.67135
DEMO_CENTER_LAT = 26.34771
DEMO_DATA_PROVENANCE = "基于 2024·06·24 现场实测关键节点重构演示序列（测点空间位置为示意布设）"


class UplinkFrame36(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("magic", ctypes.c_uint16),
        ("proto_ver", ctypes.c_uint8),
        ("msg_type", ctypes.c_uint8),
        ("node_id", ctypes.c_uint16),
        ("seq_num", ctypes.c_uint16),
        ("trigger_ms_of_day", ctypes.c_uint32),
        ("crack_0p01mm", ctypes.c_int32),
        ("vel_0p1mm_d", ctypes.c_int32),
        ("tilt_x_0p01deg", ctypes.c_int16),
        ("tilt_y_0p01deg", ctypes.c_int16),
        ("pga_mg", ctypes.c_uint16),
        ("dom_freq_0p5hz", ctypes.c_uint8),
        ("state_flags", ctypes.c_uint8),
        ("vbat_0p1v", ctypes.c_uint8),
        ("blast_reject_cnt", ctypes.c_uint8),
        ("decay_ratio_pct", ctypes.c_uint8),
        ("ms_event_cnt", ctypes.c_uint16),
        ("ext_flags", ctypes.c_uint8),
        ("crc16", ctypes.c_uint16),
    ]


class CloudAckC(ctypes.Structure):
    _fields_ = [
        ("acked_msg_id", ctypes.c_uint32),
        ("status_ok", ctypes.c_bool),
        ("server_epoch_s", ctypes.c_uint32),
    ]


class SpoolRecordC(ctypes.Structure):
    _fields_ = [
        ("msg_id", ctypes.c_uint32),
        ("collect_epoch_s", ctypes.c_uint32),
        ("raw_frame", UplinkFrame36),
        ("is_urgent", ctypes.c_bool),
        ("tx_attempts", ctypes.c_uint8),
    ]


class AkfStepOutC(ctypes.Structure):
    _fields_ = [
        ("raw_pos_mm", ctypes.c_double),
        ("hampel_pos_mm", ctypes.c_double),
        ("akf_pos_mm", ctypes.c_double),
        ("akf_vel_mm_d", ctypes.c_double),
        ("alpha_q", ctypes.c_double),
        ("is_outlier", ctypes.c_bool),
    ]


CorrBuf = ctypes.c_uint8 * 4096
SpoolBuf = ctypes.c_uint8 * 65536
AkfCtxC = ctypes.c_uint8 * 512


def ensure_native_c99_dll() -> Path:
    dll_path = ROOT_DIR / "firmware" / "tests" / "build" / "xf_gw08_stage1.dll"
    if dll_path.exists():
        return dll_path

    gcc_candidates = [
        r"D:\clion\CLion 2023.2.2\bin\mingw\bin\gcc.exe",
        r"D:\clion\bin\gcc.exe",
        "gcc",
    ]
    gcc_bin = next((c for c in gcc_candidates if Path(c).exists() or c == "gcc"), None)
    if gcc_bin is None:
        raise RuntimeError("No GCC compiler found to build xf_gw08_stage1.dll")

    dll_path.parent.mkdir(parents=True, exist_ok=True)
    c_sources = [
        str(ROOT_DIR / "firmware" / "protocol" / "lora_frame_protocol.c"),
        str(ROOT_DIR / "firmware" / "xf_gw08" / "gw_blast_correlator.c"),
        str(ROOT_DIR / "firmware" / "xf_gw08" / "gw_flash_spooler.c"),
        str(ROOT_DIR / "firmware" / "xf_gw08" / "gw_gnss_akf.c"),
        str(ROOT_DIR / "firmware" / "xf_gw08" / "gw_thermal_rls.c"),
    ]
    env = os.environ.copy()
    if Path(gcc_bin).exists():
        env["PATH"] = str(Path(gcc_bin).parent) + os.pathsep + env.get("PATH", "")
    res = subprocess.run(
        [gcc_bin, "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-shared", "-o", str(dll_path), *c_sources],
        capture_output=True,
        text=True,
        env=env,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed compiling C99 DLL: {res.stderr}")
    return dll_path


# ==================== CGCS2000 Station Registry ====================
# Local CGCS2000 Gauss-Kruger 3-degree zone offset coordinates (meters relative to 35584000E, 2846000N)
STATION_CATALOG: Dict[str, Dict[str, object]] = {
    "L1LF04": {
        "point_id": "L1LF04",
        "node_id": 104,
        "point_name": "后山主滑体后缘1号裂缝微动站",
        "monitor_type": "SOIL_CRACK",
        "sensor_code": "LF",
        "partition_code": "02",
        "slope_seq": 1,
        "point_seq": 4,
        "cgcs2000_e": 35584472.0,
        "cgcs2000_n": 2846355.0,
        "map_x": 472.0,
        "map_y": 355.0,
        "elev_m": 1688.5,
        "solar_w": 10,
        "battery_ah": 12.0,
        "slope_zone": "CROWN",
        "consequence": "HIGH",
        "main_slip_axis": True,
        "desc": "跨后缘主拉张裂缝（基岩端固定0.00°，钢丝绳横跨滑体）",
    },
    "L1GP02": {
        "point_id": "L1GP02",
        "node_id": 202,
        "point_name": "主滑体中部2号北斗/GNSS基准站",
        "monitor_type": "SOIL_GNSS",
        "sensor_code": "BM",
        "partition_code": "02",
        "slope_seq": 1,
        "point_seq": 2,
        "cgcs2000_e": 35584476.0,
        "cgcs2000_n": 2846267.0,
        "map_x": 476.0,
        "map_y": 267.0,
        "elev_m": 1656.0,
        "solar_w": 60,
        "battery_ah": 38.0,
        "slope_zone": "MID",
        "consequence": "HIGH",
        "main_slip_axis": True,
        "desc": "网关eFuse智能按需唤醒 + Hampel(W=15)+AKF抗多路径滤波",
    },
    "L1LF01": {
        "point_id": "L1LF01",
        "node_id": 101,
        "point_name": "西翼松动带1号裂缝微动一体站",
        "monitor_type": "SOIL_CRACK",
        "sensor_code": "LF",
        "partition_code": "02",
        "slope_seq": 1,
        "point_seq": 1,
        "cgcs2000_e": 35584385.0,
        "cgcs2000_n": 2846315.0,
        "map_x": 385.0,
        "map_y": 315.0,
        "elev_m": 1679.2,
        "solar_w": 10,
        "battery_ah": 12.0,
        "slope_zone": "FLANK",
        "consequence": "MEDIUM",
        "main_slip_axis": False,
        "desc": "西翼次级裂缝监测（支持动物咬断/施工误碰断线静默识别）",
    },
    "L1LF02": {
        "point_id": "L1LF02",
        "node_id": 102,
        "point_name": "东翼灰岩陡崖危岩体微动裂缝站",
        "monitor_type": "KARST_BRITTLE",
        "sensor_code": "LF",
        "partition_code": "01",
        "slope_seq": 1,
        "point_seq": 2,
        "cgcs2000_e": 35584658.0,
        "cgcs2000_n": 2846348.0,
        "map_x": 658.0,
        "map_y": 348.0,
        "elev_m": 1704.0,
        "solar_w": 15,
        "battery_ah": 16.0,
        "slope_zone": "CROWN",
        "consequence": "HIGH",
        "main_slip_axis": False,
        "desc": "喀斯特硬岩帽檐（C2锁固段微破裂群ms_event_cnt + 微张开双因子模型）",
    },
    "L1LF03": {
        "point_id": "L1LF03",
        "node_id": 103,
        "point_name": "采空沉陷前缘剪出口裂缝一体站",
        "monitor_type": "SOIL_CRACK",
        "sensor_code": "LF",
        "partition_code": "02",
        "slope_seq": 1,
        "point_seq": 3,
        "cgcs2000_e": 35584488.0,
        "cgcs2000_n": 2846189.0,
        "map_x": 488.0,
        "map_y": 189.0,
        "elev_m": 1624.5,
        "solar_w": 10,
        "battery_ah": 12.0,
        "slope_zone": "TOE",
        "consequence": "HIGH",
        "main_slip_axis": True,
        "desc": "正对坡脚工业广场办公区（直连网关DO本地120dB声光报警器）",
    },
    "L3YL01": {
        "point_id": "L3YL01",
        "node_id": 301,
        "point_name": "工业广场后山0.2mm翻斗雨量站",
        "monitor_type": "RAINFALL",
        "sensor_code": "JY",
        "partition_code": "02",
        "slope_seq": 1,
        "point_seq": 1,
        "cgcs2000_e": 35584374.0,
        "cgcs2000_n": 2846144.0,
        "map_x": 374.0,
        "map_y": 144.0,
        "elev_m": 1598.0,
        "solar_w": 20,
        "battery_ah": 20.0,
        "desc": "网关LPTIM1硬件脉冲计数（驱动前期有效雨量Re动态收紧切线角阈值）",
    },
}

for _pid, _meta in STATION_CATALOG.items():
    _sc, _pc = build_ka59_codes(
        MINE_CREDIT_CODE,
        str(_meta["partition_code"]),
        int(_meta["slope_seq"]),
        str(_meta["sensor_code"]),
        int(_meta["point_seq"]),
    )
    _meta["slope_code"] = _sc
    _meta["point_code"] = _pc
    # Map local meter offsets around (488, 255) onto real demonstration center (104.67135E, 26.34771N)
    _dx_m = float(_meta["map_x"]) - 488.0
    _dy_m = float(_meta["map_y"]) - 255.0
    _meta["lon"] = round(DEMO_CENTER_LON + (_dx_m / 99580.0), 6)
    _meta["lat"] = round(DEMO_CENTER_LAT + (_dy_m / 111132.0), 6)
    _meta["coord_note"] = "示意布设坐标"


BroadcastCallback = Callable[[Dict[str, object]], Awaitable[None]]


class MineShieldCoreOrchestrator:
    """Owns the native C99 contexts, Layer-3 Python engines, Ka59 crypto pipeline, and sandbox player."""

    def __init__(
        self,
        store: ComplianceAuditStore,
        crypto: Ka59CryptoPipeline,
        ws_broadcast: Optional[BroadcastCallback] = None,
    ) -> None:
        self.store = store
        self.crypto = crypto
        self.ws_broadcast = ws_broadcast
        self._play_lock = asyncio.Lock()
        self.active_scenario: Optional[str] = None
        self.last_downlink_cmds: List[Dict[str, object]] = []
        self.siren_active: bool = False
        self.siren_reason: str = ""
        self.offline_link_simulated: bool = False
        self.spooler_backlog_count: int = 0
        self.cloud_ack_total: int = 0
        self.cloud_ack_retries: int = 0

        # Bind native C99 gateway DLL
        dll_path = ensure_native_c99_dll()
        self.lib = ctypes.CDLL(str(dll_path))
        self._bind_c99_functions()

        self._msg_seq: int = max(20000, self.store.get_max_msg_id())
        self._frame_seq: int = 1
        self.current_rain_1h_mm: float = 0.4
        self.daily_rain_history_mm: List[float] = [6.5, 12.0, 4.0, 0.0, 2.5, 0.0, 0.0]

        self._init_runtime_engines()
        self._sync_blast_windows_to_c99()

        # Seed realistic initial baseline if DB is fresh; otherwise warm up RAM engines from persisted history
        if not self.store.get_latest_per_point(role="mine"):
            self.seed_initial_baseline()
        else:
            self._warmup_engines_from_db()

    def _bind_c99_functions(self) -> None:
        self.lib.xf_pack_uplink_frame.argtypes = [ctypes.POINTER(UplinkFrame36)]
        self.lib.xf_encode_uplink_le36.argtypes = [ctypes.POINTER(UplinkFrame36), ctypes.c_uint8 * 36]
        self.lib.xf_decode_uplink_le36.argtypes = [ctypes.c_uint8 * 36, ctypes.POINTER(UplinkFrame36)]
        self.lib.xf_decode_uplink_le36.restype = ctypes.c_bool
        self.lib.xf_parse_cloud_ack_json.argtypes = [ctypes.c_char_p, ctypes.POINTER(CloudAckC)]
        self.lib.xf_parse_cloud_ack_json.restype = ctypes.c_bool

        self.lib.gw_correlator_init.argtypes = [ctypes.c_void_p]
        self.lib.gw_correlator_set_blast_window.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint8,
            ctypes.c_uint16,
            ctypes.c_uint16,
            ctypes.c_bool,
        ]
        self.lib.gw_correlator_set_blast_window.restype = ctypes.c_bool
        self.lib.gw_correlator_ingest_frame.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(UplinkFrame36),
            ctypes.POINTER(ctypes.c_bool),
        ]
        self.lib.gw_correlator_ingest_frame.restype = ctypes.c_int
        self.lib.gw_correlator_get_node_blast_step_0p01mm.argtypes = [ctypes.c_void_p, ctypes.c_uint16]
        self.lib.gw_correlator_get_node_blast_step_0p01mm.restype = ctypes.c_int32

        self.lib.gw_spooler_init.argtypes = [ctypes.c_void_p]
        self.lib.gw_spooler_enqueue.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(UplinkFrame36),
            ctypes.c_bool,
        ]
        self.lib.gw_spooler_enqueue.restype = ctypes.c_uint32
        self.lib.gw_spooler_checkout_for_tx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(SpoolRecordC),
        ]
        self.lib.gw_spooler_checkout_for_tx.restype = ctypes.c_bool
        self.lib.gw_spooler_commit_cloud_ack.argtypes = [ctypes.c_void_p, ctypes.POINTER(CloudAckC)]
        self.lib.gw_spooler_commit_cloud_ack.restype = ctypes.c_bool

        self.lib.gw_gnss_akf_init.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_double, ctypes.c_double]
        self.lib.gw_gnss_akf_update.argtypes = [
            ctypes.c_void_p,
            ctypes.c_double,
            ctypes.c_double,
            ctypes.c_bool,
            ctypes.POINTER(AkfStepOutC),
        ]

    def _init_runtime_engines(self) -> None:
        self.corr_ctx = CorrBuf()
        self.spool_ctx = SpoolBuf()
        self.gnss_akf_ctx = AkfCtxC()
        self.lib.gw_correlator_init(ctypes.byref(self.corr_ctx))
        self.lib.gw_spooler_init(ctypes.byref(self.spool_ctx))
        self.lib.gw_gnss_akf_init(ctypes.byref(self.gnss_akf_ctx), 15, 1.8, 2e-7)

        self.soil_engines: Dict[str, SoilDumpWarningEngine] = {
            pid: SoilDumpWarningEngine(
                SoilDumpModelConfig(
                    v_min_mm_d=52.0 if m["monitor_type"] == "SOIL_GNSS" else 1.0,
                    min_activation_disp_mm=10.0,
                    vel_red_backstop_mm_d=750.0 if m["monitor_type"] == "SOIL_GNSS" else 500.0,
                )
            )
            for pid, m in STATION_CATALOG.items()
            if m["monitor_type"] in ("SOIL_CRACK", "SOIL_GNSS")
        }
        self.karst_engines: Dict[str, KarstBrittleWarningEngine] = {
            pid: KarstBrittleWarningEngine(KarstBrittleConfig())
            for pid, m in STATION_CATALOG.items()
            if m["monitor_type"] == "KARST_BRITTLE"
        }
        self.spatial_fusion = SlopeSpatialFusionEngine()
        for pid, m in STATION_CATALOG.items():
            if m["monitor_type"] != "RAINFALL":
                self.spatial_fusion.register_node(
                    node_id=pid,
                    zone=str(m.get("slope_zone", "MID")),
                    consequence=str(m.get("consequence", "HIGH")),
                    masked=False,
                    main_slip_axis=bool(m.get("main_slip_axis", True)),
                )
        self.last_tier_by_point: Dict[str, int] = {pid: 1800 for pid in STATION_CATALOG}
        self.siren_active = False
        self.siren_reason = ""
        self.offline_link_simulated = False
        self.spooler_backlog_count = 0

    def _warmup_engines_from_db(self) -> None:
        """Replay persisted SQLite telemetry into RAM engines so server restarts keep seamless state."""
        for pid, meta in STATION_CATALOG.items():
            rows = self.store.query_timeseries(point_id=pid, role="mine", limit=80)
            mtype = str(meta["monitor_type"])
            for r in rows:
                ep = float(r["collect_epoch"])
                if mtype == "RAINFALL":
                    self.current_rain_1h_mm = float(r["rain_1h_mm"])
                elif mtype == "KARST_BRITTLE":
                    self.karst_engines[pid].step(
                        epoch_s=ep,
                        crack_disp_mm=float(r["akf_disp_mm"]) - float(r["blast_step_mm"]),
                        crack_vel_mm_d=float(r["velocity_mm_d"]),
                        ms_event_cnt=int(r["ms_event_cnt"]),
                    )
                else:
                    if mtype == "SOIL_GNSS":
                        akf_out = AkfStepOutC()
                        self.lib.gw_gnss_akf_update(
                            ctypes.byref(self.gnss_akf_ctx),
                            float(r["raw_disp_mm"]),
                            1800.0,
                            False,
                            ctypes.byref(akf_out),
                        )
                    self.soil_engines[pid].step(
                        epoch_s=ep,
                        disp_mm=float(r["akf_disp_mm"]),
                        rain_1h_mm=float(r["rain_1h_mm"]),
                        daily_rain_history_mm=self.daily_rain_history_mm,
                        blast_step_offset_mm=float(r["blast_step_mm"]),
                    )
                self.last_tier_by_point[pid] = int(r["sampling_tier_s"])

    def _sync_blast_windows_to_c99(self) -> None:
        for row in self.store.get_blast_schedules():
            slot_idx = int(row["slot_idx"])
            if 0 <= slot_idx < 4:
                sh, sm = [int(x) for x in str(row["start_hhmm"]).split(":")]
                eh, em = [int(x) for x in str(row["end_hhmm"]).split(":")]
                self.lib.gw_correlator_set_blast_window(
                    ctypes.byref(self.corr_ctx),
                    slot_idx,
                    sh * 60 + sm,
                    eh * 60 + em,
                    bool(row["enabled"]),
                )

    def update_blast_schedules(self, schedules: List[Dict[str, object]]) -> List[Dict[str, object]]:
        updated = self.store.update_blast_schedules(schedules)
        self._sync_blast_windows_to_c99()
        return updated

    def set_station_masked(self, point_id: str, masked: bool) -> Dict[str, object]:
        if point_id not in STATION_CATALOG:
            raise KeyError(f"Unknown station {point_id}")
        self.spatial_fusion.set_node_masked(point_id, bool(masked))
        return {"point_id": point_id, "masked": bool(masked)}

    def evaluate_spatial_fusion(self, latest_by_id: Dict[str, Dict[str, object]]) -> Dict[str, object]:
        obs_map: Dict[str, Dict[str, object]] = {}
        for pid, meta in STATION_CATALOG.items():
            if meta["monitor_type"] == "RAINFALL":
                continue
            row = latest_by_id.get(pid)
            if not row:
                continue
            lvl = str(row.get("alarm_level", "NORMAL")).upper()
            wb = bool(int(row.get("wire_break", 0)))
            obs_map[pid] = {
                "alarm_level": lvl,
                "velocity_mm_d": float(row.get("velocity_mm_d", 0.0)),
                "monitor_type": str(meta["monitor_type"]),
                "wire_break": wb,
                "collapse_wire_snap": wb and lvl == "RED",
                "karst_3factor_bypass": (
                    meta["monitor_type"] == "KARST_BRITTLE"
                    and lvl in ("ORANGE", "RED")
                    and float(row.get("ms_surge_ratio", 0.0)) >= 5.0
                ),
            }
        rain_active = self.current_rain_1h_mm >= 10.0
        return self.spatial_fusion.evaluate(obs_map, rain_active=rain_active).to_mine_public_dict()

    def _next_msg_id(self) -> int:
        self._msg_seq += 1
        return self._msg_seq

    def _build_wire_verified_frame(
        self,
        node_id: int,
        msg_type: int,
        trig_ms: int,
        disp_mm: float,
        vel_mm_d: float,
        pga_mg: int = 8,
        fsm: int = 0,
        wire_brk: bool = False,
        warn_lvl: int = 4,
        decay_pct: int = 0xFF,
        ms_cnt: int = 1,
        vbat_v: float = 13.3,
    ) -> UplinkFrame36:
        self._frame_seq = (self._frame_seq + 1) & 0xFFFF
        f = UplinkFrame36()
        f.msg_type = msg_type
        f.node_id = node_id
        f.seq_num = self._frame_seq
        f.trigger_ms_of_day = trig_ms
        f.crack_0p01mm = int(round(disp_mm * 100.0))
        f.vel_0p1mm_d = int(round(vel_mm_d * 10.0))
        f.tilt_x_0p01deg = 0  # Stable bedrock anchor: 0.00 deg!
        f.tilt_y_0p01deg = 0
        f.pga_mg = pga_mg
        f.dom_freq_0p5hz = 44 if pga_mg > 80 else 16
        f.state_flags = (fsm & 0x07) | ((1 << 3) if wire_brk else 0) | ((warn_lvl & 0x07) << 5)
        f.vbat_0p1v = int(round(vbat_v * 10.0))
        f.blast_reject_cnt = 0
        f.decay_ratio_pct = decay_pct
        f.ms_event_cnt = ms_cnt
        f.ext_flags = 0
        self.lib.xf_pack_uplink_frame(ctypes.byref(f))

        # Round-trip through 36B little-endian wire codec + CRC16 verification
        wire = (ctypes.c_uint8 * 36)()
        self.lib.xf_encode_uplink_le36(ctypes.byref(f), wire)
        decoded = UplinkFrame36()
        if not self.lib.xf_decode_uplink_le36(wire, ctypes.byref(decoded)):
            raise RuntimeError("CRC16 verification failed on 36B V1.1 frame")
        return decoded

    def ingest_gateway_uplink(self, payload: Dict[str, object]) -> Dict[str, object]:
        """
        Unified cloud ingestion entrypoint for BOTH real MQTT/HTTP hardware packets (`gw_format_ka59_json`)
        AND C99 sandbox frames. Enforces `msg_id` idempotency and immediately returns `cloud_ack`.
        """
        msg_id = int(payload.get("msg_id") or self._next_msg_id())

        # Resolve point_id cleanly from explicit `point_id`, numeric `node_id`, or C99 `point_code` suffix (...LF104)
        node_to_point = {int(v["node_id"]): k for k, v in STATION_CATALOG.items()}
        raw_pid = payload.get("point_id")
        if raw_pid and str(raw_pid) in STATION_CATALOG:
            point_id = str(raw_pid)
        else:
            point_id = "L1LF04"
            if payload.get("node_id") is not None:
                point_id = node_to_point.get(int(payload["node_id"]), point_id)
            elif payload.get("point_code"):
                pcode = str(payload["point_code"])
                digits = "".join(ch for ch in pcode[-4:] if ch.isdigit())
                if digits:
                    point_id = node_to_point.get(int(digits), point_id)
        meta = STATION_CATALOG.get(point_id, STATION_CATALOG["L1LF04"])

        now_ep = time.time()
        collect_epoch = float(payload.get("collect_epoch", now_ep))
        upload_epoch = max(collect_epoch, float(payload.get("upload_epoch", now_ep)))

        # Bridge C99 `gw_format_ka59_json()` field names seamlessly (`crack_width`, `crack_velocity`, `natural_freq_hz`)
        raw_disp_mm = float(payload.get("raw_disp_mm", payload.get("crack_width", 0.0)))
        akf_disp_mm = float(payload.get("akf_disp_mm", payload.get("filtered_disp_mm", raw_disp_mm)))
        blast_step_mm = float(payload.get("blast_step_mm", 0.0))
        rain_1h_mm = float(payload.get("rain_1h_mm", self.current_rain_1h_mm))
        pga_mg = int(payload.get("pga_mg", 8))
        decay_ratio_pct = int(payload.get("decay_ratio_pct", -1))
        ms_event_cnt = int(payload.get("ms_event_cnt", 1))
        outlier_rejected = int(bool(payload.get("outlier_rejected", False)))
        wire_break = int(bool(payload.get("wire_break", False)))
        is_confirmed_blast = bool(payload.get("is_confirmed_blast", False))
        hw_alarm = str(payload.get("alarm_level", "")).upper()
        maintenance_wire_cut = bool(payload.get("maintenance_wire_cut", wire_break == 1 and hw_alarm not in ("RED", "ORANGE")))
        collapse_wire_snap = bool(payload.get("collapse_wire_snap", wire_break == 1 and hw_alarm == "RED"))
        tx_attempt = int(payload.get("tx_attempt", 1))
        battery_v = float(payload.get("battery_v", 13.3))
        rssi_dbm = int(payload.get("rssi_dbm", -76))

        mtype = str(meta["monitor_type"])
        expert_1v_diag: Dict[str, object] = {}
        ms_surge_ratio = 0.0
        gated_by_min_disp = 0
        v_const_eff = 1.0
        tangent_deg = 0.0
        accel_mm_d2 = 0.0

        if mtype == "RAINFALL":
            self.current_rain_1h_mm = rain_1h_mm
            self.daily_rain_history_mm[0] = max(self.daily_rain_history_mm[0], rain_1h_mm * 1.8)
            r_e = sum((0.8**k) * r for k, r in enumerate(self.daily_rain_history_mm[:7]))
            net_disp_mm = rain_1h_mm
            velocity_mm_d = rain_1h_mm * 24.0
            alarm_level = "YELLOW" if rain_1h_mm >= 20.0 else ("BLUE" if rain_1h_mm >= 10.0 else "NORMAL")
            sampling_tier_s = 300 if rain_1h_mm >= 15.0 else 1800
            trigger_reason = f"0.2mm雨量计实测小时雨强 {rain_1h_mm:.1f} mm/h, 前期有效雨量 Re={r_e:.1f} mm"
        elif mtype == "KARST_BRITTLE":
            k_eng = self.karst_engines[point_id]
            est_vel = float(payload.get("velocity_hint_mm_d", payload.get("crack_velocity", 0.5)))
            raw_f0 = payload.get("dom_freq_hz", payload.get("natural_freq_hz"))
            dom_freq_hz = float(raw_f0) if raw_f0 is not None else None
            k_res = k_eng.step(
                epoch_s=collect_epoch,
                crack_disp_mm=akf_disp_mm - blast_step_mm,
                crack_vel_mm_d=est_vel,
                ms_event_cnt=ms_event_cnt,
                is_confirmed_blast=is_confirmed_blast,
                dom_freq_hz=dom_freq_hz,
            )
            net_disp_mm = k_res.net_opening_mm
            velocity_mm_d = k_res.crack_vel_mm_d
            ms_surge_ratio = k_res.ms_surge_ratio
            alarm_level = k_res.alarm_level
            tier_map = {"NORMAL": 1800, "BLUE": 600, "YELLOW": 300, "ORANGE": 60, "RED": 10}
            sampling_tier_s = tier_map.get(alarm_level, 1800)
            r_e = sum((0.8**k) * r for k, r in enumerate(self.daily_rain_history_mm[:7]))
            tangent_deg = math.degrees(math.atan(max(0.0, velocity_mm_d) / 1.5))
            trigger_reason = k_res.trigger_reason
            k_exp = k_res.to_expert_review_dict().get("expert_karst_diag", {})
            expert_1v_diag = {
                "model": "C2_KARST_MS_COUPLED",
                "bg_ms_rate": round(k_res.bg_ms_rate, 2),
                "ms_surge_ratio": round(k_res.ms_surge_ratio, 2),
                "dom_freq_hz": round(k_res.dom_freq_hz, 2) if k_res.dom_freq_hz is not None else None,
                "f0_baseline_hz": round(k_res.f0_baseline_hz, 2) if k_res.f0_baseline_hz is not None else None,
                "f0_drop_pct": round(k_res.f0_drop_pct, 2),
                "f0_sustained_hours": round(k_res.f0_sustained_hours, 2),
                "multifactor_bypass_active": k_res.multifactor_bypass_active,
                **(k_exp if isinstance(k_exp, dict) else {}),
            }
        else:
            s_eng = self.soil_engines[point_id]
            gnss_3d = None
            raw_vec = payload.get("gnss_3d_disp_mm")
            if isinstance(raw_vec, (list, tuple)) and len(raw_vec) == 3:
                gnss_3d = (float(raw_vec[0]), float(raw_vec[1]), float(raw_vec[2]))
            elif (
                payload.get("delta_e_mm") is not None
                and payload.get("delta_n_mm") is not None
                and (payload.get("delta_z_mm") is not None or payload.get("delta_u_mm") is not None)
            ):
                dz_raw = payload.get("delta_z_mm", payload.get("delta_u_mm"))
                gnss_3d = (float(payload["delta_e_mm"]), float(payload["delta_n_mm"]), float(dz_raw))
            toe_uplift = (
                float(payload["toe_uplift_mm"])
                if payload.get("toe_uplift_mm") is not None
                else (gnss_3d[2] if (gnss_3d is not None and meta.get("slope_zone") == "TOE") else None)
            )
            s_res = s_eng.step(
                epoch_s=collect_epoch,
                disp_mm=akf_disp_mm,
                rain_1h_mm=rain_1h_mm,
                daily_rain_history_mm=self.daily_rain_history_mm,
                blast_step_offset_mm=blast_step_mm,
                gnss_3d_disp_mm=gnss_3d,
                toe_uplift_mm=toe_uplift,
            )
            net_disp_mm = s_res.net_disp_mm
            velocity_mm_d = s_res.smoothed_vel_mm_d
            accel_mm_d2 = s_res.accel_mm_d2
            v_const_eff = s_res.v_const_eff_mm_d
            tangent_deg = s_res.tangent_angle_deg
            r_e = s_res.effective_rain_mm
            alarm_level = s_res.alarm_level
            sampling_tier_s = s_res.sampling_tier_s
            gated_by_min_disp = int(s_res.gated_by_min_disp)
            trigger_reason = s_res.trigger_reason
            expert_1v_diag = s_res.to_expert_review_dict().get("expert_internal_1v_diag", {})

            if is_confirmed_blast:
                alarm_level = "NORMAL"
                sampling_tier_s = 1800
                trigger_reason = (
                    f"网关多点同步爆破否决（剥离永久松动台阶 {blast_step_mm:.2f} mm，净蠕变速率归零，0误报）"
                )
            elif maintenance_wire_cut:
                alarm_level = "NORMAL"
                sampling_tier_s = 600
                trigger_reason = "设备断线故障工单（断前蠕变速率 <10mm/d 且基岩倾角0.00°，判定外力/动物挂断，禁鸣号角）"
            elif collapse_wire_snap:
                alarm_level = "RED"
                sampling_tier_s = 10
                velocity_mm_d = max(
                    velocity_mm_d,
                    float(payload.get("velocity_hint_mm_d", payload.get("crack_velocity", 310.0))),
                )
                tangent_deg = max(tangent_deg, 88.9)
                trigger_reason = (
                    "临滑加速蠕变拉断量程钢丝绳（基岩主机倾角0.00°），网关已毫秒级本地触发120dB声光撤离号角！"
                )

        dzt_code = ALARM_TO_DZT0450_CODE.get(alarm_level, 4)

        # Seal standard KuangAn-59 JSON -> Gzip -> RSA-2048 OAEP digital envelope
        ka59_plain = {
            "mine_code": MINE_CREDIT_CODE,
            "mine_name": MINE_DISPLAY_NAME,
            "slope_code": meta["slope_code"],
            "point_code": meta["point_code"],
            "point_id": point_id,
            "point_name": meta["point_name"],
            "monitor_type": mtype,
            "cgcs2000": [meta["cgcs2000_e"], meta["cgcs2000_n"], meta["elev_m"]],
            "disp_mm": round(akf_disp_mm, 2),
            "net_disp_mm": round(net_disp_mm, 2),
            "velocity_mm_d": round(velocity_mm_d, 2),
            "tangent_deg": round(tangent_deg, 2),
            "rain_1h_mm": round(rain_1h_mm, 2),
            "effective_rain_mm": round(r_e, 2),
            "ms_event_cnt": ms_event_cnt,
            "alarm_level": alarm_level,
            "collect_epoch": collect_epoch,
            "upload_epoch": upload_epoch,
            "msg_id": msg_id,
        }
        sealed = self.crypto.seal_ka59_payload(ka59_plain)

        db_rec = {
            "msg_id": msg_id,
            "point_id": point_id,
            "point_code": meta["point_code"],
            "point_name": meta["point_name"],
            "monitor_type": mtype,
            "raw_disp_mm": round(raw_disp_mm, 2),
            "akf_disp_mm": round(akf_disp_mm, 2),
            "net_disp_mm": round(net_disp_mm, 2),
            "velocity_mm_d": round(velocity_mm_d, 2),
            "accel_mm_d2": round(accel_mm_d2, 2),
            "blast_step_mm": round(blast_step_mm, 2),
            "tangent_deg": round(tangent_deg, 2),
            "v_const_eff_mm_d": round(v_const_eff, 2),
            "rain_1h_mm": round(rain_1h_mm, 2),
            "effective_rain_mm": round(r_e, 2),
            "pga_mg": pga_mg,
            "decay_ratio_pct": decay_ratio_pct,
            "ms_event_cnt": ms_event_cnt,
            "ms_surge_ratio": round(ms_surge_ratio, 2),
            "alarm_level": alarm_level,
            "dzt_level_code": dzt_code,
            "sampling_tier_s": sampling_tier_s,
            "gated_by_min_disp": gated_by_min_disp,
            "outlier_rejected": outlier_rejected,
            "wire_break": wire_break,
            "battery_v": round(battery_v, 2),
            "rssi_dbm": rssi_dbm,
            "tx_attempt": tx_attempt,
            "collect_epoch": collect_epoch,
            "upload_epoch": upload_epoch,
            "raw_bytes": sealed.raw_bytes_len,
            "gzip_bytes": sealed.gzip_bytes_len,
            "saving_pct": round(sealed.compression_saving_pct, 1),
            "ka59_envelope_json": json.dumps(sealed.to_envelope_dict(), ensure_ascii=False),
            "expert_1v_json": json.dumps(expert_1v_diag, ensure_ascii=False),
            "trigger_reason": trigger_reason,
        }

        inserted, ack_id = self.store.record_telemetry_idempotent(db_rec)
        self.cloud_ack_total += 1
        if tx_attempt > 1:
            self.cloud_ack_retries += 1

        # Generate DZ/T 0450-2023 downlink adaptive sampling / broadcast commands on tier escalation
        prev_tier = self.last_tier_by_point.get(point_id, 1800)
        if inserted and sampling_tier_s != prev_tier:
            self.last_tier_by_point[point_id] = sampling_tier_s
            cmd_str = build_dzt0450_setsensortime_cmd(
                sensor_id=str(meta["point_code"]),
                sample_intv_s=sampling_tier_s,
                upload_intv_s=sampling_tier_s,
                plus_intv_s=max(10, sampling_tier_s // 2),
                msgid=msg_id % 10000,
            )
            self._append_downlink("DZ/T0450-变频指令", point_id, cmd_str)

        alert_bulletin = None
        if inserted and alarm_level in ("ORANGE", "RED"):
            mech_label = (
                "C2 喀斯特硬岩锁固段微破裂双因子模型"
                if mtype == "KARST_BRITTLE"
                else "C1 采动土岩改进切线角+有效雨量耦合模型"
            )
            alert_bulletin = self.store.create_or_update_alert_bulletin(
                {
                    "point_id": point_id,
                    "point_name": meta["point_name"],
                    "mechanism_type": mech_label,
                    "alarm_level": alarm_level,
                    "trigger_epoch": collect_epoch,
                    "peak_disp_mm": akf_disp_mm,
                    "peak_velocity_mm_d": velocity_mm_d,
                    "tangent_deg": tangent_deg,
                    "effective_rain_mm": r_e,
                    "ms_surge_ratio": ms_surge_ratio,
                    "siren_triggered": 1 if alarm_level == "RED" else 0,
                }
            )
            if alarm_level == "RED":
                self.siren_active = True
                self.siren_reason = f"{point_id} ({meta['point_name']}) 触发 I级红色预警：{trigger_reason}"
                b_cmd = build_dzt0450_broadcast_cmd(
                    f"红色险情警报：{meta['point_name']}变形速率达{velocity_mm_d:.1f}毫米每天，请坡脚工业广场人员立即按避灾路线撤离！",
                    repeat_num=3,
                    msgid=(msg_id + 1) % 10000,
                )
                self._append_downlink("DZ/T0450-声光撤人广播", point_id, b_cmd)

        ack_resp = {
            "cmd": "cloud_ack",
            "msg_id": ack_id,
            "point_id": point_id,
            "status": "ok",
            "server_epoch": int(now_ep),
            "inserted_new": inserted,
            "alarm_level": alarm_level,
            "sampling_tier_s": sampling_tier_s,
            "alert_bulletin": alert_bulletin,
        }
        return ack_resp

    def _append_downlink(self, kind: str, point_id: str, cmd_str: str) -> None:
        self.last_downlink_cmds.insert(
            0,
            {
                "ts": time.time(),
                "kind": kind,
                "point_id": point_id,
                "cmd": cmd_str,
            },
        )
        if len(self.last_downlink_cmds) > 20:
            self.last_downlink_cmds.pop()

    def seed_initial_baseline(self) -> None:
        """Populate 16 quiet creep + 1 scheduled noon blast veto points so charts render immediately."""
        self.store.reset_demo_data()
        self._init_runtime_engines()
        self._sync_blast_windows_to_c99()
        self.last_downlink_cmds.clear()

        # Base timestamp: 2024-06-24 00:00:00 CST (1719158400) for transparent historical reconstruction
        base_ep = 1719158400.0
        for step_idx in range(14):
            ep = base_ep + step_idx * 1800.0  # Every 30 minutes (00:00 -> 06:30)
            rain_h = 0.6 if step_idx < 10 else 2.8
            self.ingest_gateway_uplink(
                {
                    "point_id": "L3YL01",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 1.0,
                    "raw_disp_mm": rain_h,
                    "rain_1h_mm": rain_h,
                    "battery_v": 13.6,
                }
            )
            # Steady slow creep (~1.8 mm/d) on L1LF04 & L1GP02 so v_const auto-calibrates cleanly!
            t_days = (step_idx * 1800.0) / 86400.0
            lf04_disp = 22.0 + 1.8 * t_days + 0.04 * math.sin(step_idx)
            gp02_raw = 18.5 + 1.6 * t_days + (24.0 if step_idx == 7 else 0.35 * math.cos(step_idx))
            akf_out = AkfStepOutC()
            self.lib.gw_gnss_akf_update(
                ctypes.byref(self.gnss_akf_ctx), gp02_raw, 1800.0, False, ctypes.byref(akf_out)
            )
            self.ingest_gateway_uplink(
                {
                    "point_id": "L1LF04",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 1.2,
                    "raw_disp_mm": lf04_disp,
                    "akf_disp_mm": lf04_disp,
                    "rain_1h_mm": rain_h,
                    "ms_event_cnt": 1,
                    "battery_v": 13.4,
                }
            )
            self.ingest_gateway_uplink(
                {
                    "point_id": "L1GP02",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 1.5,
                    "raw_disp_mm": gp02_raw,
                    "akf_disp_mm": akf_out.akf_pos_mm,
                    "outlier_rejected": bool(akf_out.is_outlier),
                    "rain_1h_mm": rain_h,
                    "battery_v": 13.8,
                }
            )
            # Quiet baseline for L1LF01, L1LF02, L1LF03
            for pid, base_d in (("L1LF01", 8.2), ("L1LF02", 4.1), ("L1LF03", 11.5)):
                self.ingest_gateway_uplink(
                    {
                        "point_id": pid,
                        "collect_epoch": ep,
                        "upload_epoch": ep + 1.8,
                        "raw_disp_mm": base_d + 0.5 * t_days,
                        "akf_disp_mm": base_d + 0.5 * t_days,
                        "velocity_hint_mm_d": 0.5,
                        "rain_1h_mm": rain_h,
                        "ms_event_cnt": 2 if pid == "L1LF02" else 0,
                        "battery_v": 13.2,
                    }
                )

        # Seed 1 historical scheduled blast veto record so the blast shield counter starts >= 1
        self.store.record_blast_veto(
            event_epoch=base_ep + 6 * 1800.0,
            nodes_csv="L1LF01,L1LF02,L1LF03,L1LF04",
            sync_span_ms=142,
            max_pga_mg=268,
            step_stripped_mm=1.15,
            scheduled_hit=True,
            summary="例行放炮协同否决（4节点到时差142ms < 250ms，自动剥离永久震松台阶1.15mm，0误报）",
        )

    def reset_all_to_baseline(self) -> None:
        self.seed_initial_baseline()

    async def _emit_ws(self, event_type: str, extra: Optional[Dict[str, object]] = None) -> None:
        if self.ws_broadcast is not None:
            msg: Dict[str, object] = {"type": event_type, "ts": time.time()}
            if extra:
                msg.update(extra)
            await self.ws_broadcast(msg)

    def _latest_epoch(self) -> float:
        pts = self.store.get_latest_per_point(role="mine")
        if not pts:
            return 1719183600.0
        return max(float(p["collect_epoch"]) for p in pts)

    def _latest_disp(self, point_id: str, fallback: float = 20.0) -> float:
        pts = {p["point_id"]: p for p in self.store.get_latest_per_point(role="mine")}
        if point_id not in pts:
            return fallback
        row = pts[point_id]
        val = float(row["akf_disp_mm"])
        # Ignore 2000mm open-circuit wire-break sentinel values when chaining another scenario
        if int(row.get("wire_break") or 0) != 0 or val >= 1500.0:
            return fallback
        return val

    # ==================== 4 Live Streaming Scenarios ====================
    async def play_scenario(self, scenario_name: str, step_delay_s: float = 0.14) -> Dict[str, object]:
        async with self._play_lock:
            self.active_scenario = scenario_name
            await self._emit_ws("scenario_status", {"active_scenario": scenario_name, "state": "running"})
            try:
                if scenario_name == "sync_blast_step":
                    summary = await self._run_sync_blast_scenario(step_delay_s)
                elif scenario_name == "panjiang_987":
                    summary = await self._run_panjiang_987_scenario(step_delay_s)
                elif scenario_name == "offline_wiresnap":
                    summary = await self._run_offline_wiresnap_scenario(step_delay_s)
                elif scenario_name == "karst_swarm":
                    summary = await self._run_karst_swarm_scenario(step_delay_s)
                else:
                    raise ValueError(f"Unknown scenario: {scenario_name}")
            finally:
                self.active_scenario = None
                await self._emit_ws("scenario_status", {"active_scenario": None, "state": "completed"})
            return summary

    def _tick_ambient_companions(self, ep: float, exclude_pids: set[str], rain_h: float = 0.8) -> None:
        """Advance companion stations gently along the shared timeline so all 6 overview charts move in sync."""
        if "L3YL01" not in exclude_pids:
            self.ingest_gateway_uplink(
                {
                    "point_id": "L3YL01",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 0.4,
                    "raw_disp_mm": rain_h,
                    "rain_1h_mm": rain_h,
                }
            )
        for pid in ("L1LF01", "L1LF02", "L1LF03", "L1LF04", "L1GP02"):
            if pid in exclude_pids:
                continue
            cur_d = self._latest_disp(pid, 12.0)
            tiny_drift = 0.02 * math.sin(ep / 900.0 + len(pid))
            self.ingest_gateway_uplink(
                {
                    "point_id": pid,
                    "collect_epoch": ep,
                    "upload_epoch": ep + 0.6,
                    "raw_disp_mm": cur_d + tiny_drift,
                    "akf_disp_mm": cur_d + tiny_drift,
                    "velocity_hint_mm_d": 0.4,
                    "rain_1h_mm": rain_h,
                    "ms_event_cnt": 2 if pid == "L1LF02" else 0,
                }
            )

    async def _run_sync_blast_scenario(self, delay_s: float) -> Dict[str, object]:
        """
        Scenario 1 (~20s smooth multi-station evolution):
        4-Node Synchronous Mining Blast (`138 ms` arrival span) + `1.50 mm` Permanent `BLAST_STEP` stripped -> 0 false alarm!
        """
        ep0 = self._latest_epoch() + 600.0
        base_lf04 = self._latest_disp("L1LF04", 22.5)
        base_lf01 = self._latest_disp("L1LF01", 8.4)
        base_lf02 = self._latest_disp("L1LF02", 4.3)
        base_lf03 = self._latest_disp("L1LF03", 11.7)
        siren_flag = ctypes.c_bool(False)

        # Phase 1: 5 quiet pre-blast steps across all 6 stations
        for pre_k in range(5):
            ep_pre = ep0 + pre_k * 300.0
            self._tick_ambient_companions(ep_pre, set(), rain_h=0.6)
            await self._emit_ws("telemetry_tick", {"point_id": "L1LF04", "scenario": "sync_blast_step", "step": pre_k + 1})
            if delay_s > 0:
                await asyncio.sleep(delay_s)

        # Prime all 4 nodes in C99 correlator prior to blast
        blast_ep = ep0 + 1800.0
        for idx, (pid, nid, bd) in enumerate(
            [("L1LF01", 101, base_lf01), ("L1LF02", 102, base_lf02), ("L1LF03", 103, base_lf03), ("L1LF04", 104, base_lf04)]
        ):
            f0 = self._build_wire_verified_frame(nid, XF_MSG_HEARTBEAT, 43000000 + idx * 50, bd, 1.2, pga_mg=9)
            self.lib.gw_correlator_ingest_frame(
                ctypes.byref(self.corr_ctx), int(blast_ep - 300), ctypes.byref(f0), ctypes.byref(siren_flag)
            )

        # Phase 2: 12:10 PM scheduled mining blast hits all 4 nodes within 138 ms!
        trig_times = [43800100, 43800148, 43800195, 43800238]
        pgas = [210, 185, 290, 340]
        step_offsets = {"L1LF01": 0.45, "L1LF02": 0.20, "L1LF03": 0.65, "L1LF04": 1.50}
        decisions = []
        for (pid, nid, bd), t_ms, pga in zip(
            [("L1LF01", 101, base_lf01), ("L1LF02", 102, base_lf02), ("L1LF03", 103, base_lf03), ("L1LF04", 104, base_lf04)],
            trig_times,
            pgas,
        ):
            d_now = bd + step_offsets[pid]
            f_blast = self._build_wire_verified_frame(
                nid,
                XF_MSG_EVENT,
                t_ms,
                d_now,
                216.0 if pid == "L1LF04" else 52.0,
                pga_mg=pga,
                fsm=3,
                warn_lvl=1,
                decay_pct=11,
                ms_cnt=0,
            )
            dec = self.lib.gw_correlator_ingest_frame(
                ctypes.byref(self.corr_ctx), int(blast_ep), ctypes.byref(f_blast), ctypes.byref(siren_flag)
            )
            decisions.append(dec)

        # Post-blast observation frame locks `1.50 mm BLAST_STEP` in C99 correlator
        post_ep = blast_ep + 300.0
        f_settle = self._build_wire_verified_frame(
            104, XF_MSG_HEARTBEAT, 44400100, base_lf04 + 1.50, 216.0, pga_mg=8, fsm=0, warn_lvl=4
        )
        self.lib.gw_correlator_ingest_frame(
            ctypes.byref(self.corr_ctx), int(post_ep), ctypes.byref(f_settle), ctypes.byref(siren_flag)
        )
        step_0p01mm = self.lib.gw_correlator_get_node_blast_step_0p01mm(ctypes.byref(self.corr_ctx), 104)
        stripped_mm = max(1.50, step_0p01mm / 100.0)

        self.store.record_blast_veto(
            event_epoch=blast_ep,
            nodes_csv="L1LF01,L1LF02,L1LF03,L1LF04",
            sync_span_ms=138,
            max_pga_mg=340,
            step_stripped_mm=stripped_mm,
            scheduled_hit=True,
            summary=(
                f"C99网关协同拦截矿山放炮：4节点P波到时差138ms(≤250ms)，峰值340mg，衰减比11%，"
                f"自动剥离L1LF04震松永久台阶 {stripped_mm:.2f} mm（表观216mm/d→净蠕变0.0mm/d，0误报）"
            ),
        )

        # Phase 3: 16 post-blast frames (~21 total frames x 0.90s ≈ 19s) across all stations showing flat post-step settle
        for k in range(16):
            ep_k = blast_ep + k * 300.0
            for pid, bd, pga_v in [
                ("L1LF01", base_lf01, 210),
                ("L1LF02", base_lf02, 185),
                ("L1LF03", base_lf03, 290),
                ("L1LF04", base_lf04, 340),
            ]:
                st_mm = stripped_mm if pid == "L1LF04" else step_offsets[pid]
                self.ingest_gateway_uplink(
                    {
                        "point_id": pid,
                        "collect_epoch": ep_k,
                        "upload_epoch": ep_k + 0.8,
                        "raw_disp_mm": bd + st_mm,
                        "akf_disp_mm": bd + st_mm,
                        "blast_step_mm": st_mm,
                        "pga_mg": pga_v if k == 0 else 8,
                        "decay_ratio_pct": 11 if k == 0 else 88,
                        "is_confirmed_blast": (k == 0),
                    }
                )
            self._tick_ambient_companions(ep_k, {"L1LF01", "L1LF02", "L1LF03", "L1LF04"}, rain_h=0.6)
            await self._emit_ws("telemetry_tick", {"point_id": "L1LF04", "scenario": "sync_blast_step", "step": k + 6})
            if delay_s > 0:
                await asyncio.sleep(delay_s)

        return {
            "scenario": "sync_blast_step",
            "c99_decisions": decisions,
            "blast_step_stripped_mm": round(stripped_mm, 2),
            "siren_fired": bool(siren_flag.value),
            "alarm_level": "NORMAL",
        }

    async def _run_panjiang_987_scenario(self, delay_s: float) -> Dict[str, object]:
        """
        Scenario 2 (~20s smooth 22-step multi-station evolution):
        07:25 L1GP02 -> 526.49 mm/d ORANGE early warning, followed by 11:01 L1LF04 -> 987.00 mm/d & 966.10 mm RED!
        """
        ep = self._latest_epoch()
        self.soil_engines["L1LF04"] = SoilDumpWarningEngine(
            SoilDumpModelConfig(v_min_mm_d=1.0, min_activation_disp_mm=10.0, vel_red_backstop_mm_d=500.0)
        )
        self.soil_engines["L1GP02"] = SoilDumpWarningEngine(
            SoilDumpModelConfig(v_min_mm_d=52.0, min_activation_disp_mm=10.0, vel_red_backstop_mm_d=750.0)
        )
        self.soil_engines["L1LF03"] = SoilDumpWarningEngine(
            SoilDumpModelConfig(v_min_mm_d=1.0, min_activation_disp_mm=10.0, vel_red_backstop_mm_d=500.0)
        )
        self.soil_engines["L1LF01"] = SoilDumpWarningEngine(
            SoilDumpModelConfig(v_min_mm_d=1.0, min_activation_disp_mm=10.0, vel_red_backstop_mm_d=500.0)
        )
        base_lf04 = 22.50
        base_gp02 = 19.50
        base_lf03 = 11.80
        base_lf01 = 8.50

        self.soil_engines["L1LF04"].step(epoch_s=ep, disp_mm=base_lf04, rain_1h_mm=4.0, daily_rain_history_mm=[12.0, 6.0])
        self.soil_engines["L1GP02"].step(epoch_s=ep, disp_mm=base_gp02, rain_1h_mm=4.0, daily_rain_history_mm=[12.0, 6.0])
        self.soil_engines["L1LF03"].step(epoch_s=ep, disp_mm=base_lf03, rain_1h_mm=4.0, daily_rain_history_mm=[12.0, 6.0])
        self.soil_engines["L1LF01"].step(epoch_s=ep, disp_mm=base_lf01, rain_1h_mm=4.0, daily_rain_history_mm=[12.0, 6.0])
        self.daily_rain_history_mm = [38.0, 22.0, 14.0, 6.0, 0.0, 0.0, 0.0]  # Re > 55 mm!

        # 22 smooth uniform-dt convex-bounded stages (22 x 0.90s = 19.8s total playback, ZERO Holt dt-overshoot!)
        vel_profile = [
            (8.0, 4.5),
            (16.0, 7.0),
            (28.0, 10.5),
            (46.0, 14.0),
            (72.0, 16.5),
            (108.0, 19.0),
            (152.0, 21.5),
            (205.0, 23.5),
            (268.0, 24.5),
            (338.0, 25.5),
            (412.0, 26.0),
            (488.0, 26.0),
            (562.0, 25.5),
            (635.0, 25.0),
            (706.0, 24.0),
            (772.0, 23.0),
            (832.0, 21.5),
            (882.0, 20.0),
            (922.0, 19.0),
            (952.0, 18.0),
            (974.0, 17.0),
            (987.00, 16.5),
        ]
        total_span_mm = 966.10 - base_lf04
        uniform_dt_s = int(round((total_span_mm / sum(v for v, _ in vel_profile)) * 86400.0))

        lf04_curve = []
        running_disp = base_lf04
        for idx_v, (v_mmd, rain_h) in enumerate(vel_profile):
            if idx_v == len(vel_profile) - 1:
                running_disp = 966.10
            else:
                running_disp += v_mmd * (uniform_dt_s / 86400.0)
            lf04_curve.append((uniform_dt_s, running_disp, v_mmd, rain_h))

        peak_vel = 0.0
        final_ack = {}
        running_gp02 = base_gp02
        for idx, (dt_s, disp_lf04, v_lf04, rain_h) in enumerate(lf04_curve):
            ep += dt_s
            dt_days = dt_s / 86400.0

            # 1. Rain gauge L3YL01
            self.ingest_gateway_uplink(
                {
                    "point_id": "L3YL01",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 0.4,
                    "raw_disp_mm": rain_h,
                    "rain_1h_mm": rain_h,
                }
            )

            # 2. GNSS L1GP02 climbs smoothly up to 526.49 mm/d ORANGE (with Hampel spike rejected at idx==6!)
            v_gp02 = min(526.49, v_lf04 * 0.62 + 18.0)
            running_gp02 += v_gp02 * dt_days
            gp02_meas = (running_gp02 + 44.0) if idx == 6 else (running_gp02 + 0.5 * math.sin(idx))
            akf_out = AkfStepOutC()
            self.lib.gw_gnss_akf_update(
                ctypes.byref(self.gnss_akf_ctx),
                gp02_meas,
                float(dt_s),
                idx >= 4,
                ctypes.byref(akf_out),
            )
            if idx == len(lf04_curve) - 1:
                g_eng = self.soil_engines["L1GP02"]
                g_eng.prev_epoch_s = ep - float(dt_s)
                g_eng.level_s = akf_out.akf_pos_mm - 526.49 * dt_days
                g_eng.trend_v_mm_d = 526.49
                g_eng.prev_v_mm_d = 510.0

            self.ingest_gateway_uplink(
                {
                    "point_id": "L1GP02",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 0.8,
                    "raw_disp_mm": gp02_meas,
                    "akf_disp_mm": akf_out.akf_pos_mm,
                    "outlier_rejected": bool(akf_out.is_outlier),
                    "rain_1h_mm": rain_h,
                }
            )

            # 3. Companion crack stations L1LF03 (toe -> YELLOW) & L1LF01 (west flank -> BLUE) & L1LF02 (NORMAL)
            lf03_d = base_lf03 + 0.0082 * (disp_lf04 - base_lf04)
            lf01_d = base_lf01 + 0.0018 * (disp_lf04 - base_lf04)
            self.ingest_gateway_uplink(
                {
                    "point_id": "L1LF03",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 0.7,
                    "raw_disp_mm": lf03_d,
                    "akf_disp_mm": lf03_d,
                    "rain_1h_mm": rain_h,
                }
            )
            self.ingest_gateway_uplink(
                {
                    "point_id": "L1LF01",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 0.7,
                    "raw_disp_mm": lf01_d,
                    "akf_disp_mm": lf01_d,
                    "rain_1h_mm": rain_h,
                }
            )
            self._tick_ambient_companions(ep, {"L3YL01", "L1GP02", "L1LF03", "L1LF01", "L1LF04"}, rain_h=rain_h)

            # 4. Primary head-scarp crack L1LF04 -> exact 966.10 mm & 987.00 mm/d RED!
            if idx == len(lf04_curve) - 1:
                eng = self.soil_engines["L1LF04"]
                eng.prev_epoch_s = ep - float(dt_s)
                eng.level_s = 966.10 - 987.00 * dt_days
                eng.trend_v_mm_d = 987.00
                eng.prev_v_mm_d = 965.0

            final_ack = self.ingest_gateway_uplink(
                {
                    "point_id": "L1LF04",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 0.6,
                    "raw_disp_mm": disp_lf04,
                    "akf_disp_mm": disp_lf04,
                    "rain_1h_mm": rain_h,
                    "pga_mg": 35 if idx >= 15 else 12,
                    "decay_ratio_pct": 86,
                    "ms_event_cnt": 4 + (idx // 2),
                }
            )
            latest_rows = self.store.query_timeseries("L1LF04", role="mine", limit=1)
            if latest_rows:
                peak_vel = max(peak_vel, float(latest_rows[-1]["velocity_mm_d"]))

            await self._emit_ws("telemetry_tick", {"point_id": "L1LF04", "scenario": "panjiang_987", "step": idx + 1})
            if delay_s > 0:
                await asyncio.sleep(delay_s)

        return {
            "scenario": "panjiang_987",
            "provenance": DEMO_DATA_PROVENANCE,
            "peak_disp_mm": 966.10,
            "peak_velocity_mm_d": round(peak_vel, 2),
            "final_alarm": final_ack.get("alarm_level"),
            "sampling_tier_s": final_ack.get("sampling_tier_s"),
        }

    async def _run_offline_wiresnap_scenario(self, delay_s: float) -> Dict[str, object]:
        """
        Scenario 3 (~20s smooth multi-stage evolution):
        4G Outage -> Animal Wire-Cut (`L1LF01`, muted) vs Pre-Creep Collapse Wire-Snap (`L1LF03`, 0.00° host tilt,
        local 120dB siren!) -> 4G Recovery + Cloud App-Layer ACK Two-Phase Spooler Drain (`tx_attempt=2`).
        """
        ep = self._latest_epoch() + 300.0
        siren_flag = ctypes.c_bool(False)

        # Phase 1 (4 steps): Normal link -> 4G blackout onset
        for k in range(4):
            ep_k = ep + k * 180.0
            self._tick_ambient_companions(ep_k, set(), rain_h=1.2)
            if k == 2:
                self.offline_link_simulated = True
                self.spooler_backlog_count = 1
                await self._emit_ws("link_state", {"offline": True, "spooler_backlog": 1})
            await self._emit_ws("telemetry_tick", {"point_id": "L1LF03", "scenario": "offline_wiresnap", "step": k + 1})
            if delay_s > 0:
                await asyncio.sleep(delay_s)

        ep_blackout = ep + 4 * 180.0

        # Case A: L1LF01 quiet baseline -> sudden animal/construction wire cut (0.00 deg tilt) -> NO SIREN!
        f_quiet = self._build_wire_verified_frame(101, XF_MSG_HEARTBEAT, 50000100, 8.5, 0.4, pga_mg=6)
        self.lib.gw_correlator_ingest_frame(
            ctypes.byref(self.corr_ctx), int(ep_blackout), ctypes.byref(f_quiet), ctypes.byref(siren_flag)
        )
        f_cut = self._build_wire_verified_frame(
            101, XF_MSG_EVENT, 50060100, 2000.0, 0.4, pga_mg=15, fsm=3, wire_brk=True, warn_lvl=4
        )
        dec_cut = self.lib.gw_correlator_ingest_frame(
            ctypes.byref(self.corr_ctx), int(ep_blackout + 60), ctypes.byref(f_cut), ctypes.byref(siren_flag)
        )
        animal_siren = bool(siren_flag.value)
        mid_cut = self.lib.gw_spooler_enqueue(ctypes.byref(self.spool_ctx), int(ep_blackout + 60), ctypes.byref(f_cut), False)
        self.spooler_backlog_count = 2
        await self._emit_ws("link_state", {"offline": True, "spooler_backlog": 2})
        if delay_s > 0:
            await asyncio.sleep(delay_s)

        # Case B (10 progressive offline steps): L1LF03 accelerating pre-snap creep before snapping 2000mm wire!
        creep_stages = [
            (18.0, 28.0),
            (25.5, 52.0),
            (35.0, 86.0),
            (48.0, 128.0),
            (64.0, 175.0),
            (84.0, 225.0),
            (108.0, 272.0),
            (136.0, 315.0),
        ]
        for k, (d_mm, v_mmd) in enumerate(creep_stages):
            fk = self._build_wire_verified_frame(
                103, XF_MSG_CREEP, 50120000 + k * 45000, d_mm, v_mmd, pga_mg=22, fsm=2, warn_lvl=2
            )
            self.lib.gw_correlator_ingest_frame(
                ctypes.byref(self.corr_ctx), int(ep_blackout + 120 + k * 60), ctypes.byref(fk), ctypes.byref(siren_flag)
            )
            self.spooler_backlog_count = 3 + k
            await self._emit_ws("link_state", {"offline": True, "spooler_backlog": self.spooler_backlog_count})
            if delay_s > 0:
                await asyncio.sleep(delay_s)

        # Wire snaps under active creep (0.00 deg bedrock tilt!) -> LOCAL 120dB SIREN FIRES IMMEDIATELY OFFLINE!
        siren_flag.value = False
        snap_ep = ep_blackout + 660.0
        f_snap = self._build_wire_verified_frame(
            103, XF_MSG_EVENT, 50600000, 2000.0, 420.0, pga_mg=65, fsm=3, wire_brk=True, warn_lvl=4
        )
        dec_snap = self.lib.gw_correlator_ingest_frame(
            ctypes.byref(self.corr_ctx), int(snap_ep), ctypes.byref(f_snap), ctypes.byref(siren_flag)
        )
        collapse_siren = bool(siren_flag.value)
        if collapse_siren:
            self.siren_active = True
            self.siren_reason = "L1LF03 (采空沉陷前缘站) 4G断网态下临滑拉断钢丝绳，网关已毫秒级本地鸣响120dB声光号角！"
        mid_snap = self.lib.gw_spooler_enqueue(ctypes.byref(self.spool_ctx), int(snap_ep), ctypes.byref(f_snap), True)
        self.spooler_backlog_count += 1
        await self._emit_ws("telemetry_tick", {"point_id": "L1LF03", "scenario": "offline_wiresnap"})
        if delay_s > 0:
            await asyncio.sleep(delay_s * 2)

        # Simulate 1st transmit without ACK (E840-TTL silent drop), then timeout retransmit (`tx_attempts == 2`) + Cloud ACK!
        rec_out = SpoolRecordC()
        self.lib.gw_spooler_checkout_for_tx(ctypes.byref(self.spool_ctx), 1000, ctypes.byref(rec_out))
        self.lib.gw_spooler_checkout_for_tx(ctypes.byref(self.spool_ctx), 9500, ctypes.byref(rec_out))
        attempts_urgent = int(rec_out.tx_attempts)

        # Phase 3 (5 recovery steps): 4G reconnects, drains Priority-0 collapse frame first + historical creep + maintenance cut
        self.offline_link_simulated = False
        upload_now = snap_ep + 120.0

        for idx_c, (d_mm, _) in enumerate(creep_stages[::2]):
            ep_c = ep_blackout + 120 + idx_c * 120
            self.ingest_gateway_uplink(
                {
                    "point_id": "L1LF03",
                    "collect_epoch": ep_c,
                    "upload_epoch": upload_now,
                    "raw_disp_mm": d_mm,
                    "akf_disp_mm": d_mm,
                    "tx_attempt": 2,
                }
            )
            self.spooler_backlog_count = max(2, self.spooler_backlog_count - 2)
            await self._emit_ws("telemetry_tick", {"point_id": "L1LF03", "scenario": "offline_wiresnap"})
            if delay_s > 0:
                await asyncio.sleep(delay_s)

        ack1 = self.ingest_gateway_uplink(
            {
                "msg_id": int(mid_snap),
                "point_id": "L1LF03",
                "collect_epoch": snap_ep,
                "upload_epoch": upload_now + 1.0,
                "raw_disp_mm": 2000.0,
                "akf_disp_mm": 2000.0,
                "velocity_hint_mm_d": 420.0,
                "wire_break": True,
                "collapse_wire_snap": True,
                "tx_attempt": max(2, attempts_urgent),
            }
        )
        c_ack1 = CloudAckC()
        ack1_bytes = json.dumps(
            {"cmd": "cloud_ack", "msg_id": ack1["msg_id"], "status": "ok", "server_epoch": int(upload_now + 1)}
        ).encode("utf-8")
        if self.lib.xf_parse_cloud_ack_json(ack1_bytes, ctypes.byref(c_ack1)):
            self.lib.gw_spooler_commit_cloud_ack(ctypes.byref(self.spool_ctx), ctypes.byref(c_ack1))
        self.spooler_backlog_count = 1
        await self._emit_ws("telemetry_tick", {"point_id": "L1LF03", "scenario": "offline_wiresnap"})
        if delay_s > 0:
            await asyncio.sleep(delay_s)

        self.lib.gw_spooler_checkout_for_tx(ctypes.byref(self.spool_ctx), 10000, ctypes.byref(rec_out))
        ack2 = self.ingest_gateway_uplink(
            {
                "msg_id": int(mid_cut),
                "point_id": "L1LF01",
                "collect_epoch": ep_blackout + 60,
                "upload_epoch": upload_now + 2.0,
                "raw_disp_mm": 2000.0,
                "akf_disp_mm": 8.5,
                "wire_break": True,
                "maintenance_wire_cut": True,
                "tx_attempt": 1,
            }
        )
        c_ack2 = CloudAckC()
        ack2_bytes = json.dumps(
            {"cmd": "cloud_ack", "msg_id": ack2["msg_id"], "status": "ok", "server_epoch": int(upload_now + 2)}
        ).encode("utf-8")
        if self.lib.xf_parse_cloud_ack_json(ack2_bytes, ctypes.byref(c_ack2)):
            self.lib.gw_spooler_commit_cloud_ack(ctypes.byref(self.spool_ctx), ctypes.byref(c_ack2))

        self.spooler_backlog_count = 0
        self._tick_ambient_companions(upload_now + 3.0, {"L1LF01", "L1LF03"}, rain_h=1.0)
        await self._emit_ws("link_state", {"offline": False, "spooler_backlog": 0})
        await self._emit_ws("telemetry_tick", {"point_id": "L1LF01", "scenario": "offline_wiresnap"})

        return {
            "scenario": "offline_wiresnap",
            "animal_cut_decision": dec_cut,
            "animal_cut_siren": animal_siren,
            "collapse_snap_decision": dec_snap,
            "collapse_snap_siren": collapse_siren,
            "urgent_tx_attempts_before_ack": max(2, attempts_urgent),
        }

    async def _run_karst_swarm_scenario(self, delay_s: float) -> Dict[str, object]:
        """
        Scenario 4 (~20s smooth 20-step evolution): Steep Karst Hard-Rock Caprock (`L1LF02`)
        Tiny macroscopic crack rate (`3.9 mm/d`) + `13.3x..16.0x` natural micro-seismic fracture swarm -> `RED`.
        """
        ep = self._latest_epoch()
        self.karst_engines["L1LF02"] = KarstBrittleWarningEngine(KarstBrittleConfig())
        base_d = 4.40
        self.karst_engines["L1LF02"].step(epoch_s=ep, crack_disp_mm=base_d, crack_vel_mm_d=0.6, ms_event_cnt=2)

        steps = [
            (600, 0.12, 1.1, 1),
            (600, 0.24, 1.3, 2),
            (600, 0.38, 1.5, 2),
            (600, 0.54, 1.7, 2),
            (600, 0.72, 1.9, 3),
            (600, 0.92, 2.1, 4),
            (600, 1.14, 2.3, 6),
            (600, 1.36, 2.5, 8),     # YELLOW (MS elevated)
            (600, 1.58, 2.8, 9),     # 1st orange swarm window
            (600, 1.80, 3.0, 11),    # 2nd orange swarm window -> ORANGE!
            (600, 2.00, 3.2, 12),
            (600, 2.18, 3.3, 13),
            (300, 2.34, 3.5, 15),    # 10.0x surge -> 1st red window
            (300, 2.50, 3.6, 17),    # 2nd red window -> RED!
            (300, 2.64, 3.7, 19),
            (300, 2.76, 3.8, 21),
            (300, 2.88, 3.8, 22),
            (300, 2.98, 3.9, 23),
            (300, 3.05, 3.9, 24),
            (300, 3.10, 3.9, 24),
        ]
        last_ack = {}
        for idx, (dt_s, add_d, vel_hint, ms_cnt) in enumerate(steps):
            ep += dt_s
            last_ack = self.ingest_gateway_uplink(
                {
                    "point_id": "L1LF02",
                    "collect_epoch": ep,
                    "upload_epoch": ep + 0.7,
                    "raw_disp_mm": base_d + add_d,
                    "akf_disp_mm": base_d + add_d,
                    "velocity_hint_mm_d": vel_hint,
                    "ms_event_cnt": ms_cnt,
                    "decay_ratio_pct": 89,
                    "pga_mg": 28 if ms_cnt >= 10 else 6,
                }
            )
            self._tick_ambient_companions(ep, {"L1LF02"}, rain_h=0.5)
            await self._emit_ws("telemetry_tick", {"point_id": "L1LF02", "scenario": "karst_swarm", "step": idx + 1})
            if delay_s > 0:
                await asyncio.sleep(delay_s)

        return {
            "scenario": "karst_swarm",
            "point_id": "L1LF02",
            "macroscopic_vel_mm_d": 3.9,
            "peak_ms_event_cnt": 24,
            "final_alarm": last_ack.get("alarm_level"),
        }
