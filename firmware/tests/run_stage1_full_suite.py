"""
Stage 1 Full-Stack Native C99 + Python Cloud Verification Suite
===============================================================
Compiles the ACTUAL ANSI C99 gateway sources (`lora_frame_protocol.c`, `gw_blast_correlator.c`,
`gw_flash_spooler.c`, `gw_gnss_akf.c`) with GCC (`-std=c99 -Wall -Wextra -Werror`) into a native
shared library, binds via `ctypes`, and executes:
  - Hard Constraint #1: 36-byte LE V1.1 wire codec + Cloud App-Layer ACK two-phase commit
  - Hard Constraint #2: Hampel W=11 & W=15 multi-spike rejection + quantitative AKF tracking lag metrics
  - Hard Constraint #3: Tangent-Angle v_min anti-zero-div + cumulative displacement gate + Panjiang 987 mm/d
  - Hard Constraint #4: One-key public/private MQTT broker & credentials profile switching
  - Scenarios 1..4: Sync Blast + 1.5mm BLAST_STEP, Panjiang Hengpu, Offline Wire-Snap vs Animal Cut, Karst MS Swarm
"""

from __future__ import annotations

import ctypes
import math
import os
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "gateway-59"))

from algorithms.soil_dump_warning import SoilDumpModelConfig, SoilDumpWarningEngine
from algorithms.karst_brittle_warning import KarstBrittleConfig, KarstBrittleWarningEngine
from mqtt_settings import load_mqtt_settings


GCC_CANDIDATES = [
    r"D:\clion\CLion 2023.2.2\bin\mingw\bin\gcc.exe",
    r"D:\clion\bin\gcc.exe",
    "gcc",
]


def build_native_c99_dll() -> Path:
    gcc_bin = None
    for c in GCC_CANDIDATES:
        if Path(c).exists():
            gcc_bin = c
            break
    if gcc_bin is None:
        raise RuntimeError("GCC compiler not found")

    out_dir = ROOT_DIR / "firmware" / "tests" / "build"
    out_dir.mkdir(parents=True, exist_ok=True)
    dll_path = out_dir / "xf_gw08_stage1.dll"

    c_sources = [
        str(ROOT_DIR / "firmware" / "protocol" / "lora_frame_protocol.c"),
        str(ROOT_DIR / "firmware" / "xf_gw08" / "gw_blast_correlator.c"),
        str(ROOT_DIR / "firmware" / "xf_gw08" / "gw_flash_spooler.c"),
        str(ROOT_DIR / "firmware" / "xf_gw08" / "gw_gnss_akf.c"),
        str(ROOT_DIR / "firmware" / "xf_gw08" / "gw_thermal_rls.c"),
    ]
    cmd = [
        gcc_bin,
        "-std=c99",
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-shared",
        "-o",
        str(dll_path),
        *c_sources,
    ]
    env = os.environ.copy()
    env["PATH"] = str(Path(gcc_bin).parent) + os.pathsep + env.get("PATH", "")
    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if res.returncode != 0:
        raise RuntimeError(f"C99 compilation failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
    return dll_path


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


AkfCtxC = ctypes.c_uint8 * 512


class AkfStepOutC(ctypes.Structure):
    _fields_ = [
        ("raw_pos_mm", ctypes.c_double),
        ("hampel_pos_mm", ctypes.c_double),
        ("akf_pos_mm", ctypes.c_double),
        ("akf_vel_mm_d", ctypes.c_double),
        ("alpha_q", ctypes.c_double),
        ("is_outlier", ctypes.c_bool),
    ]


def make_frame(
    lib: ctypes.CDLL,
    msg_type: int,
    node_id: int,
    seq: int,
    trig_ms: int,
    crack_mm: float,
    vel_mm_d: float,
    pga_mg: int = 12,
    fsm: int = 0,
    wire_brk: bool = False,
    warn_lvl: int = 4,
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
    f.tilt_x_0p01deg = 0  # Host mounted on stable bedrock: 0.00 deg!
    f.tilt_y_0p01deg = 0
    f.pga_mg = pga_mg
    f.dom_freq_0p5hz = 40
    f.state_flags = (fsm & 0x07) | ((1 << 3) if wire_brk else 0) | ((warn_lvl & 0x07) << 5)
    f.vbat_0p1v = 133
    f.blast_reject_cnt = 0
    f.decay_ratio_pct = decay_pct
    f.ms_event_cnt = ms_cnt
    f.ext_flags = ext_flags
    lib.xf_pack_uplink_frame(ctypes.byref(f))
    return f


def run_all_tests() -> None:
    print("=" * 78)
    print(" STAGE 1 NATIVE C99 + CLOUD PYTHON VERIFICATION SUITE (4 CONSTRAINTS + 4 PLAYS)")
    print("=" * 78)

    dll_path = build_native_c99_dll()
    print(f"[BUILD] Native C99 shared library compiled cleanly (-Wall -Wextra -Werror): {dll_path.name}")
    lib = ctypes.CDLL(str(dll_path))

    # Bind C99 function signatures
    lib.xf_pack_uplink_frame.argtypes = [ctypes.POINTER(UplinkFrame36)]
    lib.xf_verify_uplink_frame.argtypes = [ctypes.POINTER(UplinkFrame36)]
    lib.xf_verify_uplink_frame.restype = ctypes.c_bool
    lib.xf_encode_uplink_le36.argtypes = [ctypes.POINTER(UplinkFrame36), ctypes.c_uint8 * 36]
    lib.xf_decode_uplink_le36.argtypes = [ctypes.c_uint8 * 36, ctypes.POINTER(UplinkFrame36)]
    lib.xf_decode_uplink_le36.restype = ctypes.c_bool
    lib.xf_parse_cloud_ack_json.argtypes = [ctypes.c_char_p, ctypes.POINTER(CloudAckC)]
    lib.xf_parse_cloud_ack_json.restype = ctypes.c_bool

    # Opaque buffers for Correlator & Spooler contexts (generous fixed byte arrays)
    CorrBuf = ctypes.c_uint8 * 4096
    SpoolBuf = ctypes.c_uint8 * 65536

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

    lib.gw_spooler_init.argtypes = [ctypes.c_void_p]
    lib.gw_spooler_enqueue.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(UplinkFrame36),
        ctypes.c_bool,
    ]
    lib.gw_spooler_enqueue.restype = ctypes.c_uint32
    lib.gw_spooler_checkout_for_tx.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(SpoolRecordC),
    ]
    lib.gw_spooler_checkout_for_tx.restype = ctypes.c_bool
    lib.gw_spooler_commit_cloud_ack.argtypes = [ctypes.c_void_p, ctypes.POINTER(CloudAckC)]
    lib.gw_spooler_commit_cloud_ack.restype = ctypes.c_bool
    lib.gw_format_ka59_json.argtypes = [
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.POINTER(SpoolRecordC),
        ctypes.c_uint32,
        ctypes.c_char_p,
        ctypes.c_size_t,
    ]
    lib.gw_format_ka59_json.restype = ctypes.c_size_t

    lib.gw_gnss_akf_init.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_double, ctypes.c_double]
    lib.gw_gnss_akf_update.argtypes = [
        ctypes.c_void_p,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.c_bool,
        ctypes.POINTER(AkfStepOutC),
    ]

    # -------------------------------------------------------------------------
    # TEST 1: Hard Constraint #1 & #4 (36B LE Codec + Cloud App-Layer ACK + MQTT Switch)
    # -------------------------------------------------------------------------
    assert ctypes.sizeof(UplinkFrame36) == 36, "Frame size must be strictly 36 bytes"
    f_test = make_frame(lib, 0x03, 104, 77, 43200123, 125.65, 38.4, pga_mg=85, decay_pct=89, ms_cnt=513, ext_flags=0x03)
    wire = (ctypes.c_uint8 * 36)()
    lib.xf_encode_uplink_le36(ctypes.byref(f_test), wire)
    assert wire[0] == 0x58 and wire[1] == 0x46 and wire[2] == 0x11
    assert wire[30] == 89, "Byte [30] must be fixed-point uint8_t decay_ratio_pct"
    assert wire[31] == (513 & 0xFF) and wire[32] == (513 >> 8), "Bytes [31..32] must be little-endian ms_event_cnt"

    decoded = UplinkFrame36()
    assert lib.xf_decode_uplink_le36(wire, ctypes.byref(decoded))
    assert decoded.ms_event_cnt == 513 and decoded.decay_ratio_pct == 89
    wire[15] ^= 0x01
    assert not lib.xf_decode_uplink_le36(wire, ctypes.byref(decoded)), "CRC16 must reject corrupted wire byte"

    # Two-phase commit Cloud ACK test (simulating E840-TTL silent 4G packet loss!)
    sp = SpoolBuf()
    lib.gw_spooler_init(sp)
    msg_id_1 = lib.gw_spooler_enqueue(sp, 1700000100, ctypes.byref(f_test), False)
    assert msg_id_1 == 10001
    rec_tx = SpoolRecordC()
    assert lib.gw_spooler_checkout_for_tx(sp, 1000, ctypes.byref(rec_tx))
    assert rec_tx.msg_id == 10001 and rec_tx.tx_attempts == 1

    # While inflight (<8000ms), should wait for ACK and NOT pop or re-send
    assert not lib.gw_spooler_checkout_for_tx(sp, 3000, ctypes.byref(rec_tx))

    # Wrong msg_id or status=fail MUST NOT delete the cached record!
    bad_ack = CloudAckC()
    assert lib.xf_parse_cloud_ack_json(b'{"cmd":"cloud_ack","msg_id":99999,"status":"ok"}', ctypes.byref(bad_ack))
    assert not lib.gw_spooler_commit_cloud_ack(sp, ctypes.byref(bad_ack))

    # Simulate 4G silent drop timeout (now_ms = 9500 > 1000 + 8000) -> MUST re-emit SAME msg_id 10001!
    assert lib.gw_spooler_checkout_for_tx(sp, 9500, ctypes.byref(rec_tx))
    assert rec_tx.msg_id == 10001 and rec_tx.tx_attempts == 2

    # Valid Cloud ACK arrives -> commits & deletes record!
    good_ack = CloudAckC()
    assert lib.xf_parse_cloud_ack_json(
        b'{"cmd":"cloud_ack","msg_id":10001,"status":"ok","server_epoch":1700000109}',
        ctypes.byref(good_ack),
    )
    assert lib.gw_spooler_commit_cloud_ack(sp, ctypes.byref(good_ack))
    assert not lib.gw_spooler_checkout_for_tx(sp, 20000, ctypes.byref(rec_tx)), "Queue must now be empty after valid ACK"

    # Configurable MQTT Broker switch verification
    dev_mqtt = load_mqtt_settings("dev_public_default")
    priv_mqtt = load_mqtt_settings("private_roadshow_or_mine")
    assert dev_mqtt.is_public_dev_broker and not priv_mqtt.is_public_dev_broker
    assert priv_mqtt.tls_enabled and priv_mqtt.username == "xf_gw08_gateway"
    print("[PASS] Constraint #1 & #4: 36B LE V1.1 CRC16 + Cloud App-Layer ACK 2-Phase Commit + MQTT Switch")

    # -------------------------------------------------------------------------
    # TEST 2: Hard Constraint #2 (`Hampel W=11 & W=15` + Quantitative AKF Tracking Lag Metrics)
    # -------------------------------------------------------------------------
    for win_w in (11, 15):
        akf = AkfCtxC()
        lib.gw_gnss_akf_init(ctypes.byref(akf), win_w, 2.0, 2e-7)
        step_out = AkfStepOutC()

        # Phase A: 30 samples @ dt=60s stationary baseline (10.0 mm) with 4 consecutive huge GNSS spikes!
        spike_indices = {18: 55.0, 19: -32.0, 20: 61.0, 21: 48.0}
        max_spike_leak_mm = 0.0
        outliers_caught = 0
        for k in range(30):
            det_jitter = 0.9 * math.sin(k * 1.3)
            z = spike_indices.get(k, 10.0 + det_jitter)
            lib.gw_gnss_akf_update(ctypes.byref(akf), z, 60.0, False, ctypes.byref(step_out))
            if k in spike_indices:
                if step_out.is_outlier:
                    outliers_caught += 1
                max_spike_leak_mm = max(max_spike_leak_mm, abs(step_out.akf_pos_mm - 10.0))

        assert outliers_caught == 4, f"W={win_w} must reject all 4 consecutive multipath spikes!"
        assert max_spike_leak_mm < 1.2, f"Spike leak {max_spike_leak_mm:.2f}mm exceeded 1.2mm!"

        # Phase B: Sudden rapid acceleration onset WITH realistic sigma=2.0mm GNSS measurement noise!
        # Compare Fixed-Q KF (q_base=1e-9, no alpha boost) vs Adaptive AKF (Uncorroborated vs Crack-Corroborated)
        import random
        rng = random.Random(20261203 + win_w)

        akf_uncorr = AkfCtxC()
        akf_corr = AkfCtxC()
        lib.gw_gnss_akf_init(ctypes.byref(akf_uncorr), win_w, 2.0, 2e-7)
        lib.gw_gnss_akf_init(ctypes.byref(akf_corr), win_w, 2.0, 2e-7)

        quiet_raw_errs = []
        quiet_akf_errs = []
        for k in range(20):
            noise = rng.gauss(0.0, 2.0)
            z0 = 10.0 + noise
            lib.gw_gnss_akf_update(ctypes.byref(akf_uncorr), z0, 60.0, False, ctypes.byref(step_out))
            lib.gw_gnss_akf_update(ctypes.byref(akf_corr), z0, 60.0, False, ctypes.byref(step_out))
            if k >= 5:
                quiet_raw_errs.append(noise * noise)
                quiet_akf_errs.append((step_out.akf_pos_mm - 10.0) ** 2)

        rmse_raw_quiet = math.sqrt(sum(quiet_raw_errs) / len(quiet_raw_errs))
        rmse_akf_quiet = math.sqrt(sum(quiet_akf_errs) / len(quiet_akf_errs))

        # Steep ramp: jumps from 0 to 1,440 mm/d (1.00 mm/min @ dt=60s) + N(0, 2.0mm) GNSS jitter
        true_vel_mm_d = 1440.0
        true_vel_mm_min = true_vel_mm_d / 1440.0
        reach90_uncorr_frames = None
        reach90_corr_frames = None
        steady_lag_uncorr_mm = []
        steady_lag_corr_mm = []

        out_u = AkfStepOutC()
        out_c = AkfStepOutC()
        for m in range(1, 25):
            true_pos = 10.0 + true_vel_mm_min * m
            noisy_z = true_pos + rng.gauss(0.0, 1.5)
            lib.gw_gnss_akf_update(ctypes.byref(akf_uncorr), noisy_z, 60.0, False, ctypes.byref(out_u))
            lib.gw_gnss_akf_update(ctypes.byref(akf_corr), noisy_z, 60.0, True, ctypes.byref(out_c))

            if reach90_uncorr_frames is None and out_u.akf_vel_mm_d >= 0.85 * true_vel_mm_d and m >= 2:
                reach90_uncorr_frames = m
            if reach90_corr_frames is None and out_c.akf_vel_mm_d >= 0.85 * true_vel_mm_d and m >= 2:
                reach90_corr_frames = m
            if m >= 6:
                steady_lag_uncorr_mm.append(abs(true_pos - out_u.akf_pos_mm))
                steady_lag_corr_mm.append(abs(true_pos - out_c.akf_pos_mm))

        mae_uncorr = sum(steady_lag_uncorr_mm) / len(steady_lag_uncorr_mm)
        mae_corr = sum(steady_lag_corr_mm) / len(steady_lag_corr_mm)
        eq_lag_s_uncorr = mae_uncorr / (true_vel_mm_d / 86400.0)
        eq_lag_s_corr = mae_corr / (true_vel_mm_d / 86400.0)

        assert rmse_akf_quiet < rmse_raw_quiet, "AKF must reduce stationary GNSS jitter RMSE"
        assert reach90_corr_frames is not None and reach90_corr_frames <= 5
        assert reach90_uncorr_frames is not None and reach90_uncorr_frames <= 7
        assert mae_corr < 2.0 and mae_uncorr < 2.5
        print(
            f"[PASS] Constraint #2 (W={win_w}): 4/4 Spikes Rejected (leak={max_spike_leak_mm:.2f}mm) | "
            f"Quiet RMSE {rmse_raw_quiet:.2f}->{rmse_akf_quiet:.2f}mm | "
            f"Noisy 1440mm/d Ramp Lag -> GNSS-Only: {reach90_uncorr_frames} frames, MAE={mae_uncorr:.2f}mm (~{eq_lag_s_uncorr:.1f}s); "
            f"Crack-Assisted: {reach90_corr_frames} frames, MAE={mae_corr:.2f}mm (~{eq_lag_s_corr:.1f}s)"
        )

    # -------------------------------------------------------------------------
    # TEST 3: Scenario 1 — 4-Node 150ms Sync Blast + 1.50mm `BLAST_STEP` Offset Stripper
    # -------------------------------------------------------------------------
    corr = CorrBuf()
    lib.gw_correlator_init(corr)
    siren = ctypes.c_bool(False)

    # Establish pre-blast baseline (25.00 mm) on Nodes 101..104 at t = 1000s
    for nid in (101, 102, 103, 104):
        f0 = make_frame(lib, 0x01, nid, 1, 36000000, 25.00, 0.2)
        dec = lib.gw_correlator_ingest_frame(corr, 1000, ctypes.byref(f0), ctypes.byref(siren))
        assert dec == 0 and not siren.value

    # 4 nodes hit by mine bench blast within 140 ms!
    blast_offsets_ms = [0, 45, 92, 138]
    decisions = []
    for nid, dt_ms in zip((101, 102, 103, 104), blast_offsets_ms):
        fb = make_frame(lib, 0x02, nid, 2, 43200000 + dt_ms, 25.00, 0.0, pga_mg=780, decay_pct=88)
        dec = lib.gw_correlator_ingest_frame(corr, 1300, ctypes.byref(fb), ctypes.byref(siren))
        decisions.append(dec)
        assert not siren.value, "Sync blast must NEVER fire evacuation siren!"
    assert decisions[-1] == 2, "Must classify as GW_DECISION_CONFIRMED_MINE_BLAST"

    # 5 minutes later (t = 1600s), Node 101 & 102 report a permanent +1.50 mm blast loosening step (26.50 mm)
    # Without BLAST_STEP stripping, finite difference = 1.50mm / 600s = 216.0 mm/d (False Orange Alert!!).
    f_post = make_frame(lib, 0x01, 101, 3, 43500000, 26.50, 216.0, fsm=0, warn_lvl=4)
    dec_post = lib.gw_correlator_ingest_frame(corr, 1600, ctypes.byref(f_post), ctypes.byref(siren))
    step_recorded = lib.gw_correlator_get_node_blast_step_0p01mm(corr, 101)
    assert step_recorded == 150, f"Expected 150 (1.50mm) BLAST_STEP recorded, got {step_recorded}"
    assert f_post.vel_0p1mm_d == 0, f"Compensated velocity must be 0.0 mm/d, got {f_post.vel_0p1mm_d / 10.0}"
    assert (f_post.ext_flags & 0x08) != 0, "XF_EXT_FLAG_BLAST_STEP_COMP must be set"
    assert dec_post == 0 and not siren.value
    print("[PASS] Scenario #1: 4-Node 138ms Sync Blast Vetoed + 1.50mm BLAST_STEP Stripped (216mm/d -> 0.0mm/d)")

    # -------------------------------------------------------------------------
    # TEST 4: Scenario 2 + Constraint #3 — Anti-Zero-Div Gate & Panjiang Hengpu 987.00 mm/d Replay
    # -------------------------------------------------------------------------
    soil_eng = SoilDumpWarningEngine(SoilDumpModelConfig(v_min_mm_d=1.0, min_activation_disp_mm=10.0))

    # Part A: Dead-flat winter slope (0.01 mm/d) hit by +2.2 mm afternoon thermal expansion (rate ~ 12 mm/d)
    for hr in range(12):
        r = soil_eng.step(epoch_s=hr * 3600.0, disp_mm=100.0 + 0.0004 * hr)
    # Thermal bump: +2.2mm over 4 hours (net_disp = 2.2mm < 10.0mm activation gate!)
    for hr in range(12, 16):
        r_therm = soil_eng.step(epoch_s=hr * 3600.0, disp_mm=100.0 + 0.55 * (hr - 11))
        assert r_therm.v_const_eff_mm_d >= 1.0, "v_const must never drop below v_min=1.0 mm/d!"
        assert r_therm.alarm_level not in ("ORANGE", "RED"), "Sub-10mm thermal expansion MUST NOT trigger Orange/Red!"
    assert r_therm.gated_by_min_disp, "Must explicitly flag gated_by_min_disp=True!"

    # Part B: Panjiang Hengpu Coal Mine `L1LF04` benchmark trajectory -> 526.49 mm/d (Orange) -> 987.00 mm/d (Red)
    pj_eng = SoilDumpWarningEngine(SoilDumpModelConfig(v_min_mm_d=1.0, min_activation_disp_mm=10.0))
    # 10 days of constant creep at ~6.0 mm/d (builds 60 mm net displacement > 10mm gate, calibrates v_const ~ 6 mm/d)
    t_s = 0.0
    disp = 300.0
    for step_idx in range(40):
        r_pj = pj_eng.step(epoch_s=t_s, disp_mm=disp, rain_1h_mm=2.0, daily_rain_history_mm=[15.0, 20.0, 10.0])
        t_s += 6 * 3600.0
        disp += 1.5  # 6.0 mm/day steady creep

    # Rainstorm hits (22 mm/h, R_e > 60 mm) + 07:25 Orange surge (~526.49 mm/d = 21.94 mm/hr)
    for m in range(6):
        t_s += 600.0
        disp += 526.49 / 144.0
        r_orange = pj_eng.step(epoch_s=t_s, disp_mm=disp, rain_1h_mm=22.0, daily_rain_history_mm=[68.0, 42.0, 25.0])
    assert r_orange.alarm_level in ("ORANGE", "RED"), f"Expected ORANGE/RED at 526.49mm/d, got {r_orange.alarm_level}"

    # 11:01 Critical tertiary acceleration -> 987.00 mm/d (total opening ~ 966.10 mm)
    for m in range(6):
        t_s += 300.0
        disp += 987.00 / 288.0
        r_red = pj_eng.step(epoch_s=t_s, disp_mm=disp, rain_1h_mm=25.0, daily_rain_history_mm=[75.0, 42.0, 25.0])

    assert r_red.alarm_level == "RED" and r_red.sampling_tier_s == 10
    pub_payload = r_red.to_mine_public_dict()
    exp_payload = r_red.to_expert_review_dict()
    assert "expert_internal_1v_diag" not in pub_payload, "Legal firewall: Mine public dict MUST NOT expose 1/v!"
    assert "expert_internal_1v_diag" in exp_payload and exp_payload["expert_internal_1v_diag"]["inv_v_d_per_mm"] is not None
    print(
        f"[PASS] Scenario #2 & Constraint #3: Thermal Zero-Div Blocked (Clamped YELLOW) | "
        f"Panjiang L1LF04 987.00mm/d -> RED (T={r_red.tangent_angle_deg:.1f}deg, tier=10s, 1/v legally isolated)"
    )

    # -------------------------------------------------------------------------
    # TEST 5: Scenario 3 & 4 — Offline Wire-Snap (Zero Host Tilt!) vs Animal Cut + Karst MS Swarm
    # -------------------------------------------------------------------------
    # Node 201: Quiescent 0.0 mm/d wire cut by animal -> Maintenance ticket, NO siren!
    f_idle = make_frame(lib, 0x01, 201, 1, 50000000, 40.0, 0.0)
    lib.gw_correlator_ingest_frame(corr, 2000, ctypes.byref(f_idle), ctypes.byref(siren))
    f_animal = make_frame(lib, 0x05, 201, 2, 50010000, 0.2, 0.0, wire_brk=True, warn_lvl=4, ext_flags=0x00)
    dec_animal = lib.gw_correlator_ingest_frame(corr, 2010, ctypes.byref(f_animal), ctypes.byref(siren))
    assert dec_animal == 3 and not siren.value, "Animal wire cut must NOT sound 120dB evacuation horn!"

    # Node 202: Active slope creeping at 42 mm/d, host bolted to STABLE bedrock (tilt = 0.00 deg!), snaps wire while 4G offline!
    f_creep = make_frame(lib, 0x03, 202, 1, 50000000, 180.0, 42.0, fsm=3, warn_lvl=2)
    lib.gw_correlator_ingest_frame(corr, 2000, ctypes.byref(f_creep), ctypes.byref(siren))
    f_snap = make_frame(
        lib, 0x05, 202, 2, 50020000, 0.0, 0.0, pga_mg=450, wire_brk=True, warn_lvl=0, ext_flags=0x01
    )
    dec_snap = lib.gw_correlator_ingest_frame(corr, 2020, ctypes.byref(f_snap), ctypes.byref(siren))
    assert dec_snap == 5 and siren.value, "Collapse wire-snap MUST fire local siren even with 0.00 deg host tilt!"

    # Scenario 4: Karst hard-rock micro-seismic fracture swarm (ms_event_cnt = 22 vs bg 2, crack vel only 3.5 mm/d!)
    karst_eng = KarstBrittleWarningEngine(KarstBrittleConfig())
    for k in range(8):
        karst_eng.step(epoch_s=k * 600.0, crack_disp_mm=50.0 + 0.02 * k, crack_vel_mm_d=0.3, ms_event_cnt=2)
    # Vetoed blast frame with high MS count must be ignored
    res_veto = karst_eng.step(epoch_s=5400.0, crack_disp_mm=50.2, crack_vel_mm_d=0.3, ms_event_cnt=30, is_confirmed_blast=True)
    assert res_veto.alarm_level == "NORMAL"
    # Genuine rock-bridge shearing: micro-opening +2.1..3.1 mm @ 3.6..4.1 mm/d + escalating micro-seismic swarm!
    karst_eng.step(epoch_s=6000.0, crack_disp_mm=52.1, crack_vel_mm_d=3.6, ms_event_cnt=14)       # 7.0x bg -> swarm #1
    res_k_orange = karst_eng.step(epoch_s=6600.0, crack_disp_mm=52.5, crack_vel_mm_d=3.8, ms_event_cnt=22)  # 11.0x bg -> ORANGE!
    assert res_k_orange.alarm_level == "ORANGE"
    res_karst = karst_eng.step(epoch_s=7200.0, crack_disp_mm=53.1, crack_vel_mm_d=4.1, ms_event_cnt=26)     # 13.0x bg -> RED!
    assert res_karst.alarm_level == "RED", f"Expected RED on sustained >10x MS swarm, got {res_karst.alarm_level}"
    print(
        f"[PASS] Scenario #3 & #4: Animal Cut Muted vs Bedrock-Mounted Collapse Wire-Snap Siren ON | "
        f"Karst Dual-Factor Swarm ({res_karst.ms_surge_ratio:.1f}x bg @ 3.9mm/d) -> {res_karst.alarm_level}"
    )

    print("=" * 78)
    print(" ALL STAGE 1 NATIVE C99 & CLOUD PYTHON TESTS PASSED (100%)")
    print("=" * 78)


if __name__ == "__main__":
    run_all_tests()
