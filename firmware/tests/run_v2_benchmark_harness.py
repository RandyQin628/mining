"""
MineShield V2.0 Offline Quantitative Benchmark Harness (7 Adversarial Scenarios)
==============================================================================
Pure Python Standard Library + `ctypes` native C99 binding (zero numpy/scipy bloat).

Compiles Node (`XF-CM500`) + Protocol (`V1.1 36B`) + Gateway (`XF-GW08`) C99 sources
with strict flags (`-std=c99 -O2 -Wall -Wextra -Werror`) into a dedicated benchmark
library (`firmware/tests/build/xf_v2_bench.dll` / `.so`) so it NEVER collides with the
live Uvicorn server's Windows file lock on `xf_gw08_stage1.dll`.

Forward-compatible probing automatically detects V2.0 C99/Python upgrades as Phases 3-5
land, while recording and comparing against the frozen V1 baseline (`v1_baseline_metrics.json`).

Usage:
  python run_v2_benchmark_harness.py --save-baseline   # Freeze V1 baseline metrics
  python run_v2_benchmark_harness.py                   # Run & print V1 vs Current vs V2.0 Gate table
  python run_v2_benchmark_harness.py --enforce-v2-gates # Strict CI/Phase-6 redline gate check
"""

from __future__ import annotations

import argparse
import ctypes
import importlib
import inspect
import json
import math
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from algorithms.soil_dump_warning import SoilDumpModelConfig, SoilDumpWarningEngine
from algorithms.karst_brittle_warning import KarstBrittleConfig, KarstBrittleWarningEngine

BASELINE_JSON_PATH = Path(__file__).resolve().parent / "v1_baseline_metrics.json"

GCC_CANDIDATES = [
    r"D:\clion\CLion 2023.2.2\bin\mingw\bin\gcc.exe",
    r"D:\clion\bin\gcc.exe",
    "gcc",
]

# Keep Windows os.add_dll_directory handles alive for the lifetime of the process
_DLL_DIR_HANDLES: List[Any] = []


# ==================== Native C99 Build & Loader ====================
def find_gcc_binary() -> str:
    for cand in GCC_CANDIDATES:
        if os.path.isabs(cand):
            if Path(cand).exists():
                return cand
        else:
            found = shutil.which(cand)
            if found:
                return found
    raise RuntimeError("GCC compiler not found in GCC_CANDIDATES or PATH")


def build_benchmark_c99_lib() -> Tuple[Path, str, List[str]]:
    gcc_bin = find_gcc_binary()
    out_dir = ROOT_DIR / "firmware" / "tests" / "build"
    out_dir.mkdir(parents=True, exist_ok=True)

    is_win = os.name == "nt"
    lib_name = "xf_v2_bench.dll" if is_win else "libxf_v2_bench.so"
    lib_path = out_dir / lib_name

    c_sources = [
        ROOT_DIR / "firmware" / "protocol" / "lora_frame_protocol.c",
        ROOT_DIR / "firmware" / "xf_cm500" / "blast_filter_mcu.c",
        ROOT_DIR / "firmware" / "xf_cm500" / "adaptive_fsm.c",
        ROOT_DIR / "firmware" / "xf_gw08" / "gw_blast_correlator.c",
        ROOT_DIR / "firmware" / "xf_gw08" / "gw_flash_spooler.c",
        ROOT_DIR / "firmware" / "xf_gw08" / "gw_gnss_akf.c",
    ]
    rls_src = ROOT_DIR / "firmware" / "xf_gw08" / "gw_thermal_rls.c"
    if rls_src.exists():
        c_sources.append(rls_src)

    cmd = [
        gcc_bin,
        "-std=c99",
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-shared",
    ]
    if not is_win:
        cmd.append("-fPIC")
    cmd.extend(["-o", str(lib_path)])
    cmd.extend(str(p) for p in c_sources)
    if not is_win:
        cmd.append("-lm")

    env = os.environ.copy()
    if os.path.isabs(gcc_bin):
        env["PATH"] = str(Path(gcc_bin).parent) + os.pathsep + env.get("PATH", "")

    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if res.returncode != 0:
        raise RuntimeError(
            f"C99 benchmark compilation failed:\nCMD: {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return lib_path, gcc_bin, [p.name for p in c_sources]


def load_benchmark_lib(lib_path: Path, gcc_bin: str) -> ctypes.CDLL:
    if os.name == "nt" and os.path.isabs(gcc_bin) and hasattr(os, "add_dll_directory"):
        mingw_dir = str(Path(gcc_bin).parent)
        if Path(mingw_dir).is_dir():
            _DLL_DIR_HANDLES.append(os.add_dll_directory(mingw_dir))
    return ctypes.CDLL(str(lib_path))


# ==================== ctypes Mirrors of Frozen C99 Structs ====================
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


class JudgeWindowInputC(ctypes.Structure):
    _fields_ = [
        ("accel_mag_dyn_g", ctypes.POINTER(ctypes.c_float)),
        ("accel_len", ctypes.c_uint16),
        ("crack_series_mm", ctypes.POINTER(ctypes.c_float)),
        ("crack_len", ctypes.c_uint16),
        ("pre_wake_crack_mm", ctypes.c_float),
        ("pre_wake_tilt_deg", ctypes.c_float),
        ("post_wake_tilt_deg", ctypes.c_float),
        ("wire_break_sw_active", ctypes.c_bool),
    ]


class JudgeWindowResultC(ctypes.Structure):
    _fields_ = [
        ("event_class", ctypes.c_int),
        ("pga_mg", ctypes.c_uint16),
        ("hf_energy_ratio", ctypes.c_float),
        ("tail_decay_ratio", ctypes.c_float),
        ("dom_freq_hz", ctypes.c_float),
        ("residual_crack_mm", ctypes.c_float),
        ("tail_crack_rate_mm_s", ctypes.c_float),
        # Generous tail padding in case Phase 3 appends diagnostic fields (kurtosis, rise_time_s, etc.)
        ("_v2_pad", ctypes.c_uint8 * 64),
    ]


class AkfStepOutC(ctypes.Structure):
    _fields_ = [
        ("raw_pos_mm", ctypes.c_double),
        ("hampel_pos_mm", ctypes.c_double),
        ("akf_pos_mm", ctypes.c_double),
        ("akf_vel_mm_d", ctypes.c_double),
        ("alpha_q", ctypes.c_double),
        ("is_outlier", ctypes.c_bool),
        # Tail padding for future V2.0/V2.5 diagnostic fields
        ("_v2_pad", ctypes.c_uint8 * 64),
    ]


# Generous opaque context buffers
AkfCtxBuf = ctypes.c_uint8 * 2048
CorrCtxBuf = ctypes.c_uint8 * 16384
RlsCtxBuf = ctypes.c_uint8 * 1024
FsmCtxBuf = ctypes.c_uint8 * 512

# Protocol & Enum Constants
XF_MSG_HEARTBEAT = 0x01
XF_MSG_BLAST_DIGEST = 0x02
XF_MSG_CREEP_DATA = 0x03
XF_MSG_CRITICAL_BURST = 0x04
XF_MSG_WIRE_BREAK_ALERT = 0x05

XF_WARN_RED = 0
XF_WARN_ORANGE = 1
XF_WARN_YELLOW = 2
XF_WARN_BLUE = 3
XF_WARN_NORMAL = 4

XF_EXT_FLAG_PRE_SNAP_CREEP = 1 << 0
XF_EXT_FLAG_LOCAL_BLAST_HINT = 1 << 1
XF_EXT_FLAG_WIRED_RS485_SRC = 1 << 2
XF_EXT_FLAG_BLAST_STEP_COMP = 1 << 3
XF_EXT_FLAG_FREQ_0P1HZ = 1 << 4
XF_EXT_FLAG_REL_TX_DELAY = 1 << 5
XF_EXT_FLAG_ENV_SAG_SUSPECT = 1 << 6

GW_DECISION_NORMAL_TELEMETRY = 0
GW_DECISION_SINGLE_TRANSIENT = 1
GW_DECISION_CONFIRMED_MINE_BLAST = 2
GW_DECISION_MAINTENANCE_WIRE_CUT = 3
GW_DECISION_ACTIVE_CREEP_WATCH = 4
GW_DECISION_CRITICAL_EVACUATE = 5

EVT_QUIET_NOISE = 0
EVT_BLAST_IMPULSE = 1
EVT_BLAST_INDUCED_SLIP = 2
EVT_REAL_SHEAR_CREEP = 3
EVT_WIRE_BREAK_CRITICAL = 4
EVT_WIRE_BREAK_EXTERNAL = 5


def bind_c99_signatures(lib: ctypes.CDLL) -> Dict[str, bool]:
    assert ctypes.sizeof(UplinkFrame36) == 36, "UplinkFrame36 must be strictly 36 bytes"

    # Protocol bindings
    lib.xf_pack_uplink_frame.argtypes = [ctypes.POINTER(UplinkFrame36)]
    lib.xf_verify_uplink_frame.argtypes = [ctypes.POINTER(UplinkFrame36)]
    lib.xf_verify_uplink_frame.restype = ctypes.c_bool

    # Node V1 bindings
    lib.xf_classify_wakeup_window.argtypes = [
        ctypes.POINTER(JudgeWindowInputC),
        ctypes.POINTER(JudgeWindowResultC),
    ]
    lib.xf_fsm_init.argtypes = [ctypes.c_void_p, ctypes.c_float]
    lib.xf_fsm_step.argtypes = [
        ctypes.c_void_p,
        ctypes.c_float,
        ctypes.c_uint32,
        ctypes.c_bool,
        ctypes.POINTER(JudgeWindowResultC),
    ]
    lib.xf_fsm_step.restype = ctypes.c_int

    # Gateway V1 bindings
    lib.gw_gnss_akf_init.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_double, ctypes.c_double]
    lib.gw_gnss_akf_update.argtypes = [
        ctypes.c_void_p,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.c_bool,
        ctypes.POINTER(AkfStepOutC),
    ]
    lib.gw_correlator_init.argtypes = [ctypes.c_void_p]
    lib.gw_correlator_ingest_frame.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(UplinkFrame36),
        ctypes.POINTER(ctypes.c_bool),
    ]
    lib.gw_correlator_ingest_frame.restype = ctypes.c_int
    lib.gw_correlator_get_node_blast_step_0p01mm.argtypes = [ctypes.c_void_p, ctypes.c_uint16]
    lib.gw_correlator_get_node_blast_step_0p01mm.restype = ctypes.c_int32

    # Forward-compatible V2 C99 probing
    caps: Dict[str, bool] = {
        "node_rfft256": hasattr(lib, "xf_rfft256_extract_dom_freq"),
        "node_median5": hasattr(lib, "xf_median5_filter_f32"),
        "gw_thermal_rls": hasattr(lib, "gw_thermal_rls_init") and hasattr(lib, "gw_thermal_rls_step"),
        "gw_correlator_rx_v2": hasattr(lib, "gw_correlator_ingest_frame_rx"),
    }

    if caps["node_rfft256"]:
        lib.xf_rfft256_extract_dom_freq.argtypes = [
            ctypes.POINTER(ctypes.c_float),
            ctypes.c_uint16,
            ctypes.c_float,
            ctypes.c_bool,
            ctypes.c_float,
            ctypes.POINTER(ctypes.c_float),
            ctypes.POINTER(ctypes.c_float),
        ]
        lib.xf_rfft256_extract_dom_freq.restype = ctypes.c_bool

    if caps["gw_thermal_rls"]:
        lib.gw_thermal_rls_init.argtypes = [ctypes.c_void_p]
        lib.gw_thermal_rls_step.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_double,
            ctypes.c_bool,
            ctypes.POINTER(ctypes.c_double),
        ]

    if caps["gw_correlator_rx_v2"]:
        lib.gw_correlator_ingest_frame_rx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(UplinkFrame36),
            ctypes.POINTER(ctypes.c_bool),
        ]
        lib.gw_correlator_ingest_frame_rx.restype = ctypes.c_int

    # Forward-compatible Cloud V2 probing
    soil_sig = inspect.signature(SoilDumpWarningEngine.step).parameters
    karst_sig = inspect.signature(KarstBrittleWarningEngine.step).parameters
    caps["cloud_c1_3d_vector"] = "gnss_3d_disp_mm" in soil_sig and "toe_uplift_mm" in soil_sig
    caps["cloud_c2_f0_dual_track"] = "dom_freq_hz" in karst_sig
    try:
        importlib.import_module("algorithms.slope_spatial_fusion")
        caps["cloud_spatial_fusion"] = True
    except ImportError:
        caps["cloud_spatial_fusion"] = False

    return caps


def make_frame(
    lib: ctypes.CDLL,
    msg_type: int,
    node_id: int,
    seq: int,
    trig_ms: int,
    crack_mm: float,
    vel_mm_d: float,
    pga_mg: int = 12,
    tilt_x_deg: float = 0.0,
    tilt_y_deg: float = 0.0,
    dom_freq_byte: int = 40,
    fsm: int = 0,
    wire_brk: bool = False,
    warn_lvl: int = XF_WARN_NORMAL,
    decay_pct: int = 0xFF,
    ms_cnt: int = 0,
    ext_flags: int = 0,
) -> UplinkFrame36:
    f = UplinkFrame36()
    f.msg_type = msg_type
    f.node_id = node_id
    f.seq_num = seq
    f.trigger_ms_of_day = trig_ms
    f.crack_0p01mm = int(round(crack_mm * 100.0))
    f.vel_0p1mm_d = int(round(vel_mm_d * 10.0))
    f.tilt_x_0p01deg = int(round(tilt_x_deg * 100.0))
    f.tilt_y_0p01deg = int(round(tilt_y_deg * 100.0))
    f.pga_mg = pga_mg
    f.dom_freq_0p5hz = dom_freq_byte
    f.state_flags = (fsm & 0x07) | ((1 << 3) if wire_brk else 0) | ((warn_lvl & 0x07) << 5)
    f.vbat_0p1v = 132
    f.blast_reject_cnt = 0
    f.decay_ratio_pct = decay_pct
    f.ms_event_cnt = ms_cnt
    f.ext_flags = ext_flags
    lib.xf_pack_uplink_frame(ctypes.byref(f))
    return f


def rmse(a: List[float], b: List[float]) -> float:
    if not a:
        return 0.0
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a))


# ==================== Scenario B1: 180x Variable Cadence + Multipath + 988 mm/d ====================
def run_scenario_b1(lib: ctypes.CDLL, rng: random.Random) -> Dict[str, Any]:
    # Build piecewise continuous true trajectory across 3 cadence tiers:
    #   Tier 1 (0..36 h, dt=1800 s, 72 steps): steady 2.0 mm/d
    #   Tier 2 (36..38 h, dt=60 s, 120 steps): linear ramp 15 -> 120 mm/d
    #   Tier 3 (38..39 h, dt=10 s, 360 steps): rapid tertiary ramp 120 -> 988 mm/d
    times_s: List[float] = []
    dts_s: List[float] = []
    true_pos: List[float] = []
    true_vel_d: List[float] = []

    t = 0.0
    pos = 0.0
    # Step 0 initialization
    times_s.append(t)
    dts_s.append(1800.0)
    true_pos.append(pos)
    true_vel_d.append(2.0)

    # 0..36h at dt = 1800 s (72 steps)
    for _ in range(72):
        dt = 1800.0
        v_d = 2.0
        pos += v_d * (dt / 86400.0)
        t += dt
        times_s.append(t)
        dts_s.append(dt)
        true_pos.append(pos)
        true_vel_d.append(v_d)

    # 36..38h at dt = 60 s (120 steps): ramp 15 -> 120 mm/d
    for k in range(1, 121):
        dt = 60.0
        v_prev = 15.0 + (120.0 - 15.0) * ((k - 1) / 120.0)
        v_cur = 15.0 + (120.0 - 15.0) * (k / 120.0)
        pos += 0.5 * (v_prev + v_cur) * (dt / 86400.0)
        t += dt
        times_s.append(t)
        dts_s.append(dt)
        true_pos.append(pos)
        true_vel_d.append(v_cur)

    # 38..39h at dt = 10 s (360 steps): tertiary ramp 120 -> 988 mm/d
    for k in range(1, 361):
        dt = 10.0
        v_prev = 120.0 + (988.0 - 120.0) * ((k - 1) / 360.0)
        v_cur = 120.0 + (988.0 - 120.0) * (k / 360.0)
        pos += 0.5 * (v_prev + v_cur) * (dt / 86400.0)
        t += dt
        times_s.append(t)
        dts_s.append(dt)
        true_pos.append(pos)
        true_vel_d.append(v_cur)

    # Inject 5 severe GNSS multipath spikes (3 clusters):
    # - 2 consecutive spikes (+48, +52 mm) at 1800s cadence (idx 30, 31)
    # - 1 spike (+45 mm) right at 1800s -> 60s cadence transition (idx 73)
    # - 2 consecutive spikes (-42, -39 mm) at 60s cadence (idx 115, 116)
    spike_map = {
        30: +48.0,
        31: +52.0,
        73: +45.0,
        115: -42.0,
        116: -39.0,
    }

    ctx = AkfCtxBuf()
    lib.gw_gnss_akf_init(ctx, 13, 1.5, 2e-7)
    step_out = AkfStepOutC()

    est_pos: List[float] = []
    est_vel_d: List[float] = []
    outlier_est: List[float] = []
    outlier_true: List[float] = []

    for idx in range(len(times_s)):
        meas = true_pos[idx] + rng.gauss(0.0, 0.8) + spike_map.get(idx, 0.0)
        lib.gw_gnss_akf_update(ctx, meas, dts_s[idx], False, ctypes.byref(step_out))
        est_pos.append(step_out.akf_pos_mm)
        est_vel_d.append(step_out.akf_vel_mm_d)
        if idx in spike_map:
            outlier_est.append(step_out.akf_pos_mm)
            outlier_true.append(true_pos[idx])

    t_true_500 = next((times_s[i] for i, v in enumerate(true_vel_d) if v >= 500.0), None)
    t_est_500 = next((times_s[i] for i, v in enumerate(est_vel_d) if v >= 500.0 and times_s[i] >= 36.0 * 3600.0), None)
    if t_true_500 is not None and t_est_500 is not None:
        lag_500_s = max(0.0, t_est_500 - t_true_500)
    else:
        lag_500_s = 9999.0

    return {
        "outlier_rmse_mm": round(rmse(outlier_est, outlier_true), 4),
        "overall_rmse_mm": round(rmse(est_pos, true_pos), 4),
        "lag_500mm_d_s": round(lag_500_s, 1),
    }


# ==================== Scenario B2: 4 mm/d Steady Creep + 2.4 mm Thermal Drift -> 60 mm/d ====================
def run_scenario_b2(lib: ctypes.CDLL, caps: Dict[str, bool], rng: random.Random) -> Dict[str, Any]:
    n_steps = 10 * 48  # 10 days @ dt = 1800 s
    base_epoch = 1700000000
    t_days = [k / 48.0 for k in range(n_steps)]
    true_creep = [4.0 * t if t < 6.0 else 4.0 * t + 3.5 * ((t - 6.0) ** 2) for t in t_days]
    thermal = [
        1.0 * math.cos(2.0 * math.pi * t - 0.5) + 0.35 * math.cos(4.0 * math.pi * t - 0.2)
        for t in t_days
    ]
    s_raw = [100.0 + true_creep[k] + thermal[k] + rng.gauss(0.0, 0.05) for k in range(n_steps)]
    s_true = [100.0 + true_creep[k] for k in range(n_steps)]

    if caps["gw_thermal_rls"]:
        rls_ctx = RlsCtxBuf()
        lib.gw_thermal_rls_init(rls_ctx)
        s_comp: List[float] = []
        out_val = ctypes.c_double(0.0)
        for k in range(n_steps):
            ep = base_epoch + k * 1800
            lib.gw_thermal_rls_step(rls_ctx, ep, s_raw[k], False, ctypes.byref(out_val))
            s_comp.append(out_val.value)
    else:
        # V1 has no gateway thermal RLS -> uncompensated pass-through
        s_comp = list(s_raw)

    # Evaluate Days 2..6 (indices 96..288)
    raw_rmse = rmse(s_raw[96:288], s_true[96:288])
    comp_rmse = rmse(s_comp[96:288], s_true[96:288])
    suppression_pct = (1.0 - (comp_rmse / raw_rmse)) * 100.0 if raw_rmse > 1e-9 else 0.0
    end_bias = s_comp[-1] - s_true[-1]

    return {
        "rls_enabled": caps["gw_thermal_rls"],
        "raw_thermal_rmse_mm": round(raw_rmse, 4),
        "comp_thermal_rmse_mm": round(comp_rmse, 4),
        "thermal_suppression_pct": round(suppression_pct, 2),
        "accel_end_bias_mm": round(end_bias, 4),
    }


# ==================== Scenario B3: 4-Node Relative tx_delay_ms Blast + 2.2mm Step vs 60mm/d Reactivation ====================
def _ingest_gw_frame(
    lib: ctypes.CDLL,
    caps: Dict[str, bool],
    corr: Any,
    rx_epoch_s: int,
    rx_sub_ms: int,
    frame: UplinkFrame36,
) -> Tuple[int, bool]:
    siren = ctypes.c_bool(False)
    if caps["gw_correlator_rx_v2"]:
        dec = lib.gw_correlator_ingest_frame_rx(corr, rx_epoch_s, rx_sub_ms, ctypes.byref(frame), ctypes.byref(siren))
    else:
        dec = lib.gw_correlator_ingest_frame(corr, rx_epoch_s, ctypes.byref(frame), ctypes.byref(siren))
    return int(dec), bool(siren.value)


def run_scenario_b3(lib: ctypes.CDLL, caps: Dict[str, bool], rng: random.Random) -> Dict[str, Any]:
    # --- Sub-case 3A: 50 trials of 4-node unsynced-clock relative tx_delay_ms blast ---
    # Blast occurs outside any scheduled blast window (14:25:00 -> no schedule configured)
    n_trials = 50
    vetoed_trials = 0
    base_epoch = 1700058300  # 14:25:00-like non-scheduled epoch
    base_lbt_delays = [4050, 4370, 4695, 5020]  # 970 ms spread, consecutive gap ~320 ms > V1 250 ms!

    for trial in range(n_trials):
        corr = CorrCtxBuf()
        lib.gw_correlator_init(corr)
        t_blast_ms = (base_epoch + trial * 300) * 1000 + 200
        confirmed_hits = 0

        # Pre-blast baseline frames (3 frames per node for two-sided median)
        for step_k in range(3):
            ep_pre = base_epoch + trial * 300 - (3 - step_k) * 60
            for idx, nid in enumerate((101, 102, 103, 104)):
                hb = make_frame(lib, XF_MSG_HEARTBEAT, nid, step_k + 1, 0, 10.00, 0.2)
                _ingest_gw_frame(lib, caps, corr, ep_pre, 100 + idx * 20, hb)

        # 4-node blast digests with relative tx_delay_ms
        for idx, nid in enumerate((101, 102, 103, 104)):
            tx_delay_ms = base_lbt_delays[idx] + rng.randint(-15, 15)
            jitter_ms = rng.randint(-35, 35)
            rx_total_ms = t_blast_ms + tx_delay_ms + jitter_ms
            rx_ep_s = rx_total_ms // 1000
            rx_sub_ms = rx_total_ms % 1000
            bf = make_frame(
                lib,
                XF_MSG_BLAST_DIGEST,
                nid,
                10,
                tx_delay_ms,
                10.02,
                0.0,
                pga_mg=420,
                dom_freq_byte=64,  # 32.0 Hz (0.5 Hz scale)
                fsm=0,
                warn_lvl=XF_WARN_NORMAL,
                decay_pct=88,
                ext_flags=XF_EXT_FLAG_LOCAL_BLAST_HINT | XF_EXT_FLAG_REL_TX_DELAY,
            )
            dec, _ = _ingest_gw_frame(lib, caps, corr, rx_ep_s, rx_sub_ms, bf)
            if dec == GW_DECISION_CONFIRMED_MINE_BLAST:
                confirmed_hits += 1

        # Expect nodes 2, 3, 4 (all 3 peers after first arrival) to be confirmed as sync blast
        if confirmed_hits >= 3:
            vetoed_trials += 1

    blast_veto_rate_pct = (vetoed_trials / n_trials) * 100.0

    # --- Benign +2.20 mm permanent loosening step -> verify 0 false Orange/Red ---
    corr_benign = CorrCtxBuf()
    lib.gw_correlator_init(corr_benign)
    soil_benign = SoilDumpWarningEngine(SoilDumpModelConfig())

    # Warm up cloud engine to net_disp = 15.0 mm (steady 2.0 mm/d over 7.5 days) so 10mm gate is unlocked
    t0 = 1700000000
    disp_base = 0.0
    for k in range(361):  # 7.5 days @ 1800 s
        ep = t0 + k * 1800
        disp_base = 2.0 * (k * 1800.0 / 86400.0)
        soil_benign.step(ep, disp_base)

    t_blast_ep = t0 + 361 * 1800
    # Feed 3 pre-blast baseline frames into gateway correlator
    for k in range(3):
        ep_pre = t_blast_ep - (3 - k) * 60
        for nid in (101, 102, 103, 104):
            hb = make_frame(lib, XF_MSG_HEARTBEAT, nid, k + 1, 0, disp_base, 2.0)
            _ingest_gw_frame(lib, caps, corr_benign, ep_pre, 100, hb)

    # Inject 4-node relative-delay blast
    t_blast_ms = t_blast_ep * 1000 + 300
    for idx, nid in enumerate((101, 102, 103, 104)):
        tx_delay_ms = base_lbt_delays[idx]
        rx_total_ms = t_blast_ms + tx_delay_ms + (idx * 10 - 15)
        bf = make_frame(
            lib,
            XF_MSG_BLAST_DIGEST,
            nid,
            10,
            tx_delay_ms,
            disp_base,
            0.0,
            pga_mg=450,
            decay_pct=90,
            ext_flags=XF_EXT_FLAG_LOCAL_BLAST_HINT | XF_EXT_FLAG_REL_TX_DELAY,
        )
        _ingest_gw_frame(lib, caps, corr_benign, rx_total_ms // 1000, rx_total_ms % 1000, bf)

    # Feed 6 post-blast 60 s frames with permanent +2.20 mm loosening step & 0 ongoing creep
    benign_false_orange_red = 0
    for k in range(1, 7):
        ep = t_blast_ep + k * 60
        raw_d = disp_base + 2.20 + (0.01 if (k % 2 == 0) else -0.01)
        raw_v = 3168.0 if k == 1 else 0.0
        pf = make_frame(lib, XF_MSG_CREEP_DATA, 101, 10 + k, 0, raw_d, raw_v, fsm=0, warn_lvl=XF_WARN_NORMAL)
        dec, siren = _ingest_gw_frame(lib, caps, corr_benign, ep, 100, pf)
        step_off_mm = lib.gw_correlator_get_node_blast_step_0p01mm(corr_benign, 101) / 100.0
        res_cloud = soil_benign.step(ep, raw_d, blast_step_offset_mm=step_off_mm)
        if siren or dec == GW_DECISION_CRITICAL_EVACUATE or res_cloud.alarm_level in ("ORANGE", "RED"):
            benign_false_orange_red += 1

    # --- Sub-case 3B: Same blast + 2.30 mm initial step + 60.0 mm/d sustained post-blast reactivation ---
    corr_react = CorrCtxBuf()
    lib.gw_correlator_init(corr_react)
    soil_react = SoilDumpWarningEngine(SoilDumpModelConfig())
    for k in range(361):
        ep = t0 + k * 1800
        disp_base = 2.0 * (k * 1800.0 / 86400.0)
        soil_react.step(ep, disp_base)

    for k in range(3):
        ep_pre = t_blast_ep - (3 - k) * 60
        for nid in (101, 102, 103, 104):
            hb = make_frame(lib, XF_MSG_HEARTBEAT, nid, k + 1, 0, disp_base, 2.0)
            _ingest_gw_frame(lib, caps, corr_react, ep_pre, 100, hb)

    for idx, nid in enumerate((101, 102, 103, 104)):
        tx_delay_ms = base_lbt_delays[idx]
        rx_total_ms = t_blast_ms + tx_delay_ms + (idx * 10 - 15)
        bf = make_frame(
            lib,
            XF_MSG_BLAST_DIGEST,
            nid,
            10,
            tx_delay_ms,
            disp_base,
            0.0,
            pga_mg=460,
            decay_pct=88,
            ext_flags=XF_EXT_FLAG_LOCAL_BLAST_HINT | XF_EXT_FLAG_REL_TX_DELAY,
        )
        _ingest_gw_frame(lib, caps, corr_react, rx_total_ms // 1000, rx_total_ms % 1000, bf)

    reactivation_detect_min = 999.0
    for k in range(1, 21):
        ep = t_blast_ep + k * 60
        # +2.30 mm initial loosening step + 60.0 mm/d sustained creep (0.04167 mm/min)
        raw_d = disp_base + 2.30 + 60.0 * (k * 60.0 / 86400.0)
        pf = make_frame(lib, XF_MSG_CREEP_DATA, 101, 10 + k, 0, raw_d, 60.0, fsm=0, warn_lvl=XF_WARN_NORMAL)
        dec, _ = _ingest_gw_frame(lib, caps, corr_react, ep, 100, pf)
        step_off_mm = lib.gw_correlator_get_node_blast_step_0p01mm(corr_react, 101) / 100.0
        res_cloud = soil_react.step(ep, raw_d, blast_step_offset_mm=step_off_mm)
        # Only count as genuine reactivation detection AFTER initial step is stripped (k >= 2)
        if k >= 2 and step_off_mm >= 1.0:
            if dec in (GW_DECISION_ACTIVE_CREEP_WATCH, GW_DECISION_CRITICAL_EVACUATE) or res_cloud.alarm_level in (
                "ORANGE",
                "RED",
            ):
                reactivation_detect_min = float(k)
                break

    return {
        "gw_rx_v2_enabled": caps["gw_correlator_rx_v2"],
        "blast_veto_rate_pct": round(blast_veto_rate_pct, 2),
        "benign_step_false_orange_red": benign_false_orange_red,
        "reactivation_detect_min": round(reactivation_detect_min, 1),
    }


# ==================== Scenario B4: Close Dual-Mode Rock f0 + Heavy Haul-Truck Rejection ====================
def run_scenario_b4(lib: ctypes.CDLL, caps: Dict[str, bool], rng: random.Random) -> Dict[str, Any]:
    # --- Sub-case 4A: 40 Monte Carlo trials of close dual-mode rock tremor (4.20 Hz + 2.80 Hz, SNR=12dB) ---
    f1_true = 4.20
    f2_sec = 2.80
    # Signal power of 1.0*sin + 0.72*sin is (1^2 + 0.72^2)/2 = 0.7592; SNR = 12 dB -> noise_var = 0.7592 / 15.849 = 0.0479 -> std = 0.219
    # Scale to realistic rock ambient tremor amplitude (~0.003 g RMS) so quiet gate (0.015 g) passes
    amp_scale = 0.0025
    noise_std = 0.219 * amp_scale

    errors_hz: List[float] = []
    for _ in range(40):
        phi1 = rng.uniform(0.0, 2.0 * math.pi)
        phi2 = rng.uniform(0.0, 2.0 * math.pi)
        if caps["node_rfft256"]:
            fs = 62.5
            n = 256
            arr = (ctypes.c_float * n)()
            for i in range(n):
                t = i / fs
                arr[i] = amp_scale * (
                    1.0 * math.sin(2.0 * math.pi * f1_true * t + phi1)
                    + 0.72 * math.sin(2.0 * math.pi * f2_sec * t + phi2)
                ) + rng.gauss(0.0, noise_std)
            dom_hz = ctypes.c_float(0.0)
            kurt = ctypes.c_float(0.0)
            ok = lib.xf_rfft256_extract_dom_freq(arr, n, fs, True, 0.015, ctypes.byref(dom_hz), ctypes.byref(kurt))
            est_hz = dom_hz.value if ok else 0.0
        else:
            # V1 path: 800 samples @ 200 Hz zero-crossing rate inside xf_classify_wakeup_window
            fs = 200.0
            n = 800
            arr = (ctypes.c_float * n)()
            for i in range(n):
                t = i / fs
                arr[i] = amp_scale * (
                    1.0 * math.sin(2.0 * math.pi * f1_true * t + phi1)
                    + 0.72 * math.sin(2.0 * math.pi * f2_sec * t + phi2)
                ) + rng.gauss(0.0, noise_std)
            crack = (ctypes.c_float * 40)(*([10.0] * 40))
            win_in = JudgeWindowInputC(
                accel_mag_dyn_g=arr,
                accel_len=n,
                crack_series_mm=crack,
                crack_len=40,
                pre_wake_crack_mm=10.0,
                pre_wake_tilt_deg=0.0,
                post_wake_tilt_deg=0.0,
                wire_break_sw_active=False,
            )
            win_out = JudgeWindowResultC()
            lib.xf_classify_wakeup_window(ctypes.byref(win_in), ctypes.byref(win_out))
            est_hz = win_out.dom_freq_hz
        errors_hz.append(abs(est_hz - f1_true))

    dual_mode_f0_mae_hz = sum(errors_hz) / len(errors_hz)

    # Check 10 noisy truck-contaminated ambient windows (RMS ~ 0.045 g > 0.015 g quiet gate)
    noisy_polluted = 0
    for _ in range(10):
        phi = rng.uniform(0.0, 2.0 * math.pi)
        if caps["node_rfft256"]:
            fs = 62.5
            n = 256
            arr = (ctypes.c_float * n)()
            for i in range(n):
                t = i / fs
                arr[i] = 0.064 * math.sin(2.0 * math.pi * 2.54 * t + phi) + rng.gauss(0.0, 0.005)
            dom_hz = ctypes.c_float(0.0)
            kurt = ctypes.c_float(0.0)
            ok = lib.xf_rfft256_extract_dom_freq(arr, n, fs, True, 0.015, ctypes.byref(dom_hz), ctypes.byref(kurt))
            if ok and dom_hz.value > 0.0:
                noisy_polluted += 1
        else:
            # V1 has no Brienz quiet-gating -> blindly reports 2.54 Hz truck frequency as f0
            noisy_polluted += 1

    # --- Sub-case 4B: 20 Monte Carlo trials of heavy haul-truck continuous vibration (2.54 Hz + 5.1 Hz) ---
    haul_truck_false_escalations = 0
    for _ in range(20):
        n_acc = 800  # 4 s @ 200 Hz
        n_crk = 40   # 4 s @ 10 Hz
        phi1 = rng.uniform(0.0, 2.0 * math.pi)
        phi2 = rng.uniform(0.0, 2.0 * math.pi)
        acc = (ctypes.c_float * n_acc)()
        for i in range(n_acc):
            t = i / 200.0
            # Slow envelope (tail_decay ~ 0.72), low-kurtosis continuous truck pass-by
            env = 0.85 + 0.15 * math.sin(2.0 * math.pi * 0.25 * t)
            acc[i] = env * (
                0.028 * math.sin(2.0 * math.pi * 2.54 * t + phi1)
                + 0.010 * math.sin(2.0 * math.pi * 5.10 * t + phi2)
            ) + rng.gauss(0.0, 0.002)
        crk = (ctypes.c_float * n_crk)()
        for j in range(n_crk):
            crk[j] = 10.00 + rng.uniform(-0.03, 0.03)
        crk[n_crk - 1] = 10.01

        win_in = JudgeWindowInputC(
            accel_mag_dyn_g=acc,
            accel_len=n_acc,
            crack_series_mm=crk,
            crack_len=n_crk,
            pre_wake_crack_mm=10.00,
            pre_wake_tilt_deg=0.0,
            post_wake_tilt_deg=0.01,
            wire_break_sw_active=False,
        )
        win_out = JudgeWindowResultC()
        lib.xf_classify_wakeup_window(ctypes.byref(win_in), ctypes.byref(win_out))

        fsm = FsmCtxBuf()
        lib.xf_fsm_init(fsm, 5.0)
        msg_type = lib.xf_fsm_step(fsm, 0.5, 60, False, ctypes.byref(win_out))
        if win_out.event_class in (EVT_REAL_SHEAR_CREEP, EVT_BLAST_INDUCED_SLIP) or msg_type in (
            XF_MSG_CREEP_DATA,
            XF_MSG_CRITICAL_BURST,
        ):
            haul_truck_false_escalations += 1

    return {
        "node_rfft256_enabled": caps["node_rfft256"],
        "dual_mode_f0_mae_hz": round(dual_mode_f0_mae_hz, 4),
        "noisy_f0_polluted_count": noisy_polluted,
        "haul_truck_false_escalations": haul_truck_false_escalations,
    }


# ==================== Scenario B5: Waste-Dump 3D Consolidation vs Basal Shear Toe Uplift ====================
def run_scenario_b5(caps: Dict[str, bool]) -> Dict[str, Any]:
    # --- Sub-case 5A: Loose-fill waste dump vertical consolidation (36 mm over 48 h, decaying rate) ---
    eng_cons = SoilDumpWarningEngine(SoilDumpModelConfig())
    t0 = 1700000000
    cons_false_orange_red = 0
    # 96 steps @ 1800 s (48 h): fast initial settling 32 mm/d decaying exponentially to 6 mm/d
    disp_total = 0.0
    for k in range(97):
        ep = t0 + k * 1800
        if k > 0:
            t_hr = k * 0.5
            vel_d = 6.0 + 28.0 * math.exp(-t_hr / 18.0)
            disp_total += vel_d * (1800.0 / 86400.0)
        # 3D vector strictly vertical-dominant (dip = 84.9 deg > 60 deg), toe uplift = 0
        scale = disp_total / 36.0 if disp_total > 0 else 0.0
        vec_3d = (2.5 * scale, 2.0 * scale, -35.8 * scale)
        if caps["cloud_c1_3d_vector"]:
            res = eng_cons.step(ep, disp_total, gnss_3d_disp_mm=vec_3d, toe_uplift_mm=0.0)
        else:
            res = eng_cons.step(ep, disp_total)
        if res.alarm_level in ("ORANGE", "RED"):
            cons_false_orange_red += 1

    # --- Sub-case 5B: Rain-induced basal shear slip + horizontal vector + toe uplift +12.5 mm ---
    eng_shear = SoilDumpWarningEngine(SoilDumpModelConfig())
    shear_detected = False
    disp_s = 0.0
    # 24 h steady 4 mm/d + 24 h rain-softening accelerating to 48 mm/d
    for k in range(97):
        ep = t0 + k * 1800
        if k > 0:
            if k <= 48:
                vel_d = 4.0
            else:
                frac = (k - 48) / 48.0
                vel_d = 4.0 + 44.0 * (frac ** 1.6)
            disp_s += vel_d * (1800.0 / 86400.0)
        is_rain = k > 48
        frac = max(0.0, (k - 48) / 48.0)
        vec_3d = (36.0 * frac, 12.0 * frac, -13.0 * frac) if is_rain else (0.5 * k / 48.0, 0.2 * k / 48.0, -3.5 * k / 48.0)
        toe_up = 12.5 * frac if is_rain else 0.0
        rain_1h = 18.0 if is_rain else 0.0
        rain_hist = [45.0, 30.0, 15.0] if is_rain else [0.0, 0.0, 0.0]
        if caps["cloud_c1_3d_vector"]:
            res = eng_shear.step(
                ep,
                disp_s,
                rain_1h_mm=rain_1h,
                daily_rain_history_mm=rain_hist,
                gnss_3d_disp_mm=vec_3d,
                toe_uplift_mm=toe_up,
            )
        else:
            res = eng_shear.step(ep, disp_s, rain_1h_mm=rain_1h, daily_rain_history_mm=rain_hist)
        if res.alarm_level in ("ORANGE", "RED"):
            shear_detected = True

    return {
        "c1_3d_vector_enabled": caps["cloud_c1_3d_vector"],
        "consolidation_false_orange_red": cons_false_orange_red,
        "basal_shear_detected": shear_detected,
    }


# ==================== Scenario B6: Karst Nocturnal Cooling vs 02:00 AM Multi-Factor Collapse ====================
def run_scenario_b6(caps: Dict[str, bool]) -> Dict[str, Any]:
    f0_supported = caps["cloud_c2_f0_dual_track"]
    # Align epoch to UTC 00:00:00
    day0_ep = 1700006400

    def _step_karst(eng: KarstBrittleWarningEngine, ep: float, disp: float, vel: float, ms: int, f0: float):
        if f0_supported:
            return eng.step(ep, disp, vel, ms, dom_freq_hz=f0)
        return eng.step(ep, disp, vel, ms)

    # --- Sub-case 6A: 7 days normal history + 8h nocturnal cold-snap reversible -16% f0 dip ---
    eng_cool = KarstBrittleWarningEngine(KarstBrittleConfig())
    for hr in range(7 * 24):
        hod = hr % 24
        # Normal diurnal thermal cycle: 5.00 Hz afternoon (14:00), 4.75 Hz pre-dawn (02:00)
        f0_norm = 4.875 + 0.125 * math.cos(2.0 * math.pi * (hod - 14.0) / 24.0)
        _step_karst(eng_cool, day0_ep + hr * 3600, 2.00, 0.1, 1, f0_norm)

    night_cooling_false_alarms = 0
    # Day 7: 00:00..07:00 cold snap (-16% f0 dip -> ~4.00 Hz), then 08:00..23:00 rebounds to 4.95 Hz
    for hod in range(24):
        ep = day0_ep + (7 * 24 + hod) * 3600
        if hod < 8:
            f0_val = 4.00
        else:
            f0_val = 4.95
        res = _step_karst(eng_cool, ep, 2.02, 0.2, 1, f0_val)
        if res.alarm_level in ("YELLOW", "ORANGE", "RED"):
            night_cooling_false_alarms += 1

    # Also test sustained -18% non-rebounding f0 degradation across 26 hours -> must trigger YELLOW
    slow_f0_yellow = False
    for hr_ext in range(26):
        ep = day0_ep + (8 * 24 + hr_ext) * 3600
        res = _step_karst(eng_cool, ep, 2.05, 0.2, 1, 3.95)
        if res.alarm_level in ("YELLOW", "ORANGE", "RED"):
            slow_f0_yellow = True

    # --- Sub-case 6B: 02:00 AM sudden -15% f0 + MS swarm (14 = 9.3x bg) + monotonic micro-crack opening ---
    eng_rupt = KarstBrittleWarningEngine(KarstBrittleConfig())
    for hr in range(7 * 24):
        hod = hr % 24
        f0_norm = 4.875 + 0.125 * math.cos(2.0 * math.pi * (hod - 14.0) / 24.0)
        _step_karst(eng_rupt, day0_ep + hr * 3600, 2.00, 0.1, 1, f0_norm)

    bypass_triggered = False
    for w in range(2):  # 2 consecutive windows at 02:00 & 02:10 AM (zero 24h wait!)
        ep = day0_ep + (7 * 24 + 2) * 3600 + w * 600
        res = _step_karst(eng_rupt, ep, 3.60 + 0.25 * w, 3.6, 14, 4.05)
        if f0_supported and res.alarm_level in ("ORANGE", "RED"):
            bypass_triggered = True

    return {
        "c2_f0_dual_track_enabled": f0_supported,
        "night_cooling_false_alarms": night_cooling_false_alarms,
        "slow_f0_degradation_yellow": slow_f0_yellow,
        "brittle_bypass_fast_alarm": bypass_triggered,
    }


# ==================== Scenario B7: Offline Siren + Out-of-Order Replay + Spatial/Masked + Legal Audit ====================
def _scan_forbidden_tokens(obj: Any, forbidden: Tuple[str, ...]) -> int:
    leaks = 0
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in forbidden):
                leaks += 1
            leaks += _scan_forbidden_tokens(v, forbidden)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            leaks += _scan_forbidden_tokens(item, forbidden)
    elif isinstance(obj, str):
        vl = obj.lower()
        if any(tok in vl for tok in forbidden):
            leaks += 1
    return leaks


def run_scenario_b7(lib: ctypes.CDLL, caps: Dict[str, bool]) -> Dict[str, Any]:
    # --- Sub-case 7A: Isolated single-node Orange spike vs Masked zone vs True Critical Siren ---
    corr = CorrCtxBuf()
    lib.gw_correlator_init(corr)

    # 1. Single isolated node Orange frame (not extreme velocity, no neighbor corroboration)
    f_iso = make_frame(
        lib,
        XF_MSG_CREEP_DATA,
        301,
        1,
        0,
        25.0,
        45.0,
        pga_mg=10,
        fsm=3,
        warn_lvl=XF_WARN_ORANGE,
    )
    dec_iso, siren_iso = _ingest_gw_frame(lib, caps, corr, 1700100000, 100, f_iso)
    isolated_spike_false_evac = 1 if siren_iso else 0

    # 2. Spatial fusion & Masked construction-zone check
    masked_zone_false_evac = 0
    spatial_public_payload: Dict[str, Any] = {}
    if caps["cloud_spatial_fusion"]:
        mod = importlib.import_module("algorithms.slope_spatial_fusion")
        fusion_cls = getattr(mod, "SlopeSpatialFusionEngine")
        fusion = fusion_cls()
        # Register 3 nodes along main slip axis + 1 masked construction node
        fusion.register_node("N1", zone="CROWN", consequence="HIGH", masked=False)
        fusion.register_node("N2", zone="MID", consequence="HIGH", masked=False)
        fusion.register_node("N3", zone="TOE", consequence="HIGH", masked=False)
        fusion.register_node("N_WORK", zone="MID", consequence="MEDIUM", masked=True)
        # Single isolated Orange on N1 (N2, N3 normal) -> must NOT escalate slope to ORANGE/RED
        out_iso = fusion.evaluate(
            {
                "N1": {"alarm_level": "ORANGE", "velocity_mm_d": 45.0, "wire_break": False},
                "N2": {"alarm_level": "NORMAL", "velocity_mm_d": 1.0, "wire_break": False},
                "N3": {"alarm_level": "NORMAL", "velocity_mm_d": 0.8, "wire_break": False},
            }
        )
        if out_iso.slope_alarm_level in ("ORANGE", "RED"):
            isolated_spike_false_evac += 1
        # Masked construction node hitting RED -> archived but slope alarm must remain NORMAL
        out_mask = fusion.evaluate(
            {
                "N1": {"alarm_level": "NORMAL", "velocity_mm_d": 1.0, "wire_break": False},
                "N2": {"alarm_level": "NORMAL", "velocity_mm_d": 1.0, "wire_break": False},
                "N_WORK": {"alarm_level": "RED", "velocity_mm_d": 600.0, "wire_break": False},
            }
        )
        if out_mask.slope_alarm_level in ("ORANGE", "RED"):
            masked_zone_false_evac += 1
        spatial_public_payload = out_iso.to_mine_public_dict()
    else:
        # V1 lacks spatial fusion & Masked suppression -> isolated cloud node / construction work alarms leak directly
        masked_zone_false_evac = 1

    # 3. Critical life-safety siren must NEVER miss:
    #    (a) Pre-snap creep wire-break -> immediate single-frame siren (<10 ms)
    corr_life = CorrCtxBuf()
    lib.gw_correlator_init(corr_life)
    f_snap = make_frame(
        lib,
        XF_MSG_WIRE_BREAK_ALERT,
        302,
        1,
        0,
        0.0,
        0.0,
        pga_mg=320,
        fsm=4,
        wire_brk=True,
        warn_lvl=XF_WARN_RED,
        ext_flags=XF_EXT_FLAG_PRE_SNAP_CREEP,
    )
    _, siren_snap = _ingest_gw_frame(lib, caps, corr_life, 1700100100, 50, f_snap)

    #    (b) Single-node isolated extreme kinematic + tilt dual-modality over 3 consecutive 10s frames
    corr_dual = CorrCtxBuf()
    lib.gw_correlator_init(corr_dual)
    siren_dual = False
    for k in range(3):
        f_ext = make_frame(
            lib,
            XF_MSG_CRITICAL_BURST,
            303,
            k + 1,
            0,
            25.0 + 0.08 * k,
            550.0,
            pga_mg=45,
            tilt_x_deg=0.45 + 0.15 * k,
            fsm=4,
            warn_lvl=XF_WARN_RED,
        )
        _, s_now = _ingest_gw_frame(lib, caps, corr_dual, 1700100200 + k * 10, 50, f_ext)
        if s_now:
            siren_dual = True

    critical_siren_missed = (0 if siren_snap else 1) + (0 if siren_dual else 1)

    # --- Sub-case 7B: Out-of-order 4G reconnect spooler replay ---
    samples = [
        (1700200000.0, 0.0),
        (1700201800.0, 0.5),
        (1700203600.0, 1.1),
        (1700205400.0, 2.0),
        (1700207200.0, 3.4),
        (1700209000.0, 5.2),
    ]
    ooo_order = [0, 1, 4, 2, 3, 5]

    eng_inorder = SoilDumpWarningEngine(SoilDumpModelConfig())
    res_in = None
    for ep, d in samples:
        res_in = eng_inorder.step(ep, d)

    eng_ooo = SoilDumpWarningEngine(SoilDumpModelConfig())
    res_ooo = None
    for idx in ooo_order:
        ep, d = samples[idx]
        res_ooo = eng_ooo.step(ep, d)

    assert res_in is not None and res_ooo is not None
    out_of_order_vel_err = abs(res_ooo.smoothed_vel_mm_d - res_in.smoothed_vel_mm_d)

    # --- Sub-case 7C: Legal Firewall Zero-Countdown Scan ---
    forbidden_tokens = (
        "countdown",
        "ttf",
        "time_to_failure",
        "est_hours",
        "failure_time",
        "slope_1v",
        "inv_v",
    )
    karst_tmp = KarstBrittleWarningEngine(KarstBrittleConfig()).step(1700200000.0, 2.0, 3.0, 5)
    legal_leak_count = (
        _scan_forbidden_tokens(res_in.to_mine_public_dict(), forbidden_tokens)
        + _scan_forbidden_tokens(karst_tmp.to_dict(), forbidden_tokens)
        + _scan_forbidden_tokens(spatial_public_payload, forbidden_tokens)
    )

    return {
        "spatial_fusion_enabled": caps["cloud_spatial_fusion"],
        "isolated_spike_false_evac": isolated_spike_false_evac,
        "masked_zone_false_evac": masked_zone_false_evac,
        "critical_siren_missed": critical_siren_missed,
        "out_of_order_vel_err_mm_d": round(out_of_order_vel_err, 4),
        "legal_leak_count": legal_leak_count,
    }


# ==================== Gate Definition & Scoreboard ====================
def evaluate_v2_gates(results: Dict[str, Dict[str, Any]]) -> List[Tuple[str, str, Any, str, bool]]:
    b1 = results["B1_akf_180x_multipath"]
    b2 = results["B2_rls_creep_thermal"]
    b3 = results["B3_blast_txdelay_cusum"]
    b4 = results["B4_node_rfft_truck"]
    b5 = results["B5_c1_dump_3d_vector"]
    b6 = results["B6_c2_karst_f0_bypass"]
    b7 = results["B7_siren_ooo_spatial_legal"]

    return [
        ("B1", "outlier_rmse_mm", b1["outlier_rmse_mm"], "<= 1.00 mm", b1["outlier_rmse_mm"] <= 1.00),
        ("B2", "thermal_suppression_pct", b2["thermal_suppression_pct"], ">= 70.0 %", b2["thermal_suppression_pct"] >= 70.0),
        ("B2", "accel_end_bias_mm", b2["accel_end_bias_mm"], "|x| <= 0.50 mm", abs(b2["accel_end_bias_mm"]) <= 0.50),
        ("B3", "blast_veto_rate_pct", b3["blast_veto_rate_pct"], ">= 98.0 %", b3["blast_veto_rate_pct"] >= 98.0),
        ("B3", "benign_step_false_orange_red", b3["benign_step_false_orange_red"], "== 0", b3["benign_step_false_orange_red"] == 0),
        ("B3", "reactivation_detect_min", b3["reactivation_detect_min"], "<= 15.0 min", b3["reactivation_detect_min"] <= 15.0),
        ("B4", "dual_mode_f0_mae_hz", b4["dual_mode_f0_mae_hz"], "< 0.050 Hz", b4["dual_mode_f0_mae_hz"] < 0.050),
        ("B4", "noisy_f0_polluted_count", b4["noisy_f0_polluted_count"], "== 0", b4["noisy_f0_polluted_count"] == 0),
        ("B4", "haul_truck_false_escalations", b4["haul_truck_false_escalations"], "== 0", b4["haul_truck_false_escalations"] == 0),
        ("B5", "consolidation_false_orange_red", b5["consolidation_false_orange_red"], "== 0", b5["consolidation_false_orange_red"] == 0),
        ("B5", "basal_shear_detected", b5["basal_shear_detected"], "== True", bool(b5["basal_shear_detected"]) is True),
        ("B6", "night_cooling_false_alarms", b6["night_cooling_false_alarms"], "== 0", b6["night_cooling_false_alarms"] == 0),
        ("B6", "slow_f0_degradation_yellow", b6["slow_f0_degradation_yellow"], "== True", bool(b6["slow_f0_degradation_yellow"]) is True),
        ("B6", "brittle_bypass_fast_alarm", b6["brittle_bypass_fast_alarm"], "== True", bool(b6["brittle_bypass_fast_alarm"]) is True),
        ("B7", "isolated_spike_false_evac", b7["isolated_spike_false_evac"], "== 0", b7["isolated_spike_false_evac"] == 0),
        ("B7", "masked_zone_false_evac", b7["masked_zone_false_evac"], "== 0", b7["masked_zone_false_evac"] == 0),
        ("B7", "critical_siren_missed", b7["critical_siren_missed"], "== 0", b7["critical_siren_missed"] == 0),
        ("B7", "out_of_order_vel_err_mm_d", b7["out_of_order_vel_err_mm_d"], "<= 0.50 mm/d", b7["out_of_order_vel_err_mm_d"] <= 0.50),
        ("B7", "legal_leak_count", b7["legal_leak_count"], "== 0", b7["legal_leak_count"] == 0),
    ]


SCENARIO_KEY_MAP = {
    "B1": "B1_akf_180x_multipath",
    "B2": "B2_rls_creep_thermal",
    "B3": "B3_blast_txdelay_cusum",
    "B4": "B4_node_rfft_truck",
    "B5": "B5_c1_dump_3d_vector",
    "B6": "B6_c2_karst_f0_bypass",
    "B7": "B7_siren_ooo_spatial_legal",
}


def print_scoreboard(
    results: Dict[str, Dict[str, Any]],
    gates: List[Tuple[str, str, Any, str, bool]],
    baseline: Optional[Dict[str, Any]],
) -> None:
    print()
    print("=" * 108)
    print(f"{'Scenario / Metric':<36} | {'V1 Baseline':<14} | {'Current Build':<14} | {'V2.0 Target Gate':<16} | {'Status'}")
    print("-" * 108)
    for sc, metric, cur_val, target_str, passed in gates:
        base_str = "-"
        if baseline is not None:
            sc_dict = baseline.get("scenarios", {}).get(SCENARIO_KEY_MAP[sc], {})
            if metric in sc_dict:
                base_str = str(sc_dict[metric])
        status = "[GATE PASS]" if passed else "[V1 GAP -> TARGET V2.0]"
        print(f"{sc + '.' + metric:<36} | {base_str:<14} | {str(cur_val):<14} | {target_str:<16} | {status}")
    print("-" * 108)
    passed_cnt = sum(1 for g in gates if g[4])
    print(f"Summary: {passed_cnt}/{len(gates)} V2.0 Redline Gates Passing")
    print("=" * 108)

    # Also display supplementary diagnostic metrics
    b1 = results["B1_akf_180x_multipath"]
    b2 = results["B2_rls_creep_thermal"]
    print(
        f"[DIAG] B1 overall_rmse={b1['overall_rmse_mm']} mm, lag@500mm/d={b1['lag_500mm_d_s']} s | "
        f"B2 raw_rmse={b2['raw_thermal_rmse_mm']} mm -> comp_rmse={b2['comp_thermal_rmse_mm']} mm"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="MineShield V2.0 7-Scenario Offline Benchmark Harness")
    parser.add_argument("--save-baseline", action="store_true", help="Write current metrics to v1_baseline_metrics.json")
    parser.add_argument("--enforce-v2-gates", action="store_true", help="Exit 1 if any V2.0 redline gate fails")
    args = parser.parse_args()

    print("=" * 108)
    print(" MINESHIELD V2.0 OFFLINE QUANTITATIVE BENCHMARK HARNESS (7 ADVERSARIAL SCENARIOS)")
    print("=" * 108)

    lib_path, gcc_bin, built_files = build_benchmark_c99_lib()
    print(f"[BUILD] Compiled {lib_path.name} cleanly (-std=c99 -O2 -Wall -Wextra -Werror): {', '.join(built_files)}")
    lib = load_benchmark_lib(lib_path, gcc_bin)
    caps = bind_c99_signatures(lib)
    print(f"[PROBE] Detected V2.0 capabilities: {json.dumps(caps)}")

    rng = random.Random(20261208)
    results: Dict[str, Dict[str, Any]] = {
        "B1_akf_180x_multipath": run_scenario_b1(lib, rng),
        "B2_rls_creep_thermal": run_scenario_b2(lib, caps, rng),
        "B3_blast_txdelay_cusum": run_scenario_b3(lib, caps, rng),
        "B4_node_rfft_truck": run_scenario_b4(lib, caps, rng),
        "B5_c1_dump_3d_vector": run_scenario_b5(caps),
        "B6_c2_karst_f0_bypass": run_scenario_b6(caps),
        "B7_siren_ooo_spatial_legal": run_scenario_b7(lib, caps),
    }

    gates = evaluate_v2_gates(results)

    if args.save_baseline:
        payload = {
            "seed": 20261208,
            "compiled_c_sources": built_files,
            "capabilities": caps,
            "scenarios": results,
        }
        BASELINE_JSON_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[SAVE] Frozen baseline metrics written to: {BASELINE_JSON_PATH}")

    baseline_data: Optional[Dict[str, Any]] = None
    if BASELINE_JSON_PATH.exists():
        baseline_data = json.loads(BASELINE_JSON_PATH.read_text(encoding="utf-8"))

    print_scoreboard(results, gates, baseline_data)

    if args.enforce_v2_gates:
        failed = [g for g in gates if not g[4]]
        if failed:
            print(f"[FAIL] {len(failed)} V2.0 redline gate(s) failed under --enforce-v2-gates:")
            for sc, metric, cur_val, target_str, _ in failed:
                print(f"  - {sc}.{metric}: got {cur_val}, required {target_str}")
            return 1
        print("[PASS] ALL 19 V2.0 REDLINE GATES PASSED 100%!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
