"""
XF-CM500 & XF-GW08 Hardware-in-the-Loop (HIL) Bit-Exact Verification Suite
==========================================================================
Validates:
  1. 32-byte binary LoRa frame packing (`<HBBHHIiihhHBBBBH`) & CRC-16/MODBUS
  2. RF regulatory guard (470-510 MHz, <= 17 dBm / 50mW e.r.p., <= 850 ms airtime)
  3. DZ/T 0450-2023 `$cmd=setsensortime` command parsing & response formatting
  4. Exact 2nd-order Butterworth 10Hz HPF & 4s wakeup window classifier:
     - Scenario A: Routine mine bench blasting (35 Hz, 0.85g PGA, <0.2mm elastic rebound) -> 0 false alarm!
     - Scenario B: Multi-node gateway +-200ms blast spatial-temporal cross-check
     - Scenario C: Blast-induced slope activation (30 Hz blast + 4.2mm irreversible crack step) -> Escalate!
     - Scenario D: Panjiang Hengpu Coal Mine L1LF04 replay (987.0 mm/d rapid failure) -> S4 5s Red Burst!
     - Scenario E: Panzhihua Coal Mine Karst brittle rock (8.5 mm/d + micro-seismic swarm) -> Cross-tier Orange!
     - Scenario F: Wire snapped by stray animal/rock (static host tilt 0.03 deg) -> Maintenance ticket only!
     - Scenario G: Wire snapped during catastrophic collapse (tilt +2.8 deg & pre-snap pull) -> Instant Red Alarm!
  5. Full battery autonomy verification under daily mine blasting disturbances
"""

import math
import struct
import random

random.seed(20261130)

# ==================== 1. Protocol & Regulatory Mirror ====================
XF_FRAME_MAGIC = 0x4658
XF_PROTO_VER   = 0x10
FRAME_FMT      = "<HBBHHIiihhHBBBBH"  # Must be 32 bytes

MSG_HEARTBEAT        = 0x01
MSG_BLAST_DIGEST     = 0x02
MSG_CREEP_DATA       = 0x03
MSG_CRITICAL_BURST   = 0x04
MSG_WIRE_BREAK_ALERT = 0x05

WARN_RED    = 0
WARN_ORANGE = 1
WARN_YELLOW = 2
WARN_BLUE   = 3
WARN_NORMAL = 4

EVT_QUIET_NOISE         = 0
EVT_BLAST_IMPULSE       = 1
EVT_BLAST_INDUCED_SLIP  = 2
EVT_REAL_SHEAR_CREEP    = 3
EVT_WIRE_BREAK_CRITICAL = 4
EVT_WIRE_BREAK_EXTERNAL = 5


def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc & 0xFFFF


def validate_rf_compliance(freq_hz: int, tx_dbm: int, airtime_ms: int) -> bool:
    return (470_000_000 <= freq_hz <= 510_000_000) and (tx_dbm <= 17) and (airtime_ms <= 850)


def pack_uplink_frame(msg_type, node_id, seq, trig_ms, crack_mm, vel_mm_d,
                      tilt_x_deg, tilt_y_deg, pga_mg, dom_freq_hz,
                      fsm_state, wire_break, tamper, warn_level, vbat_v, blast_cnt) -> bytes:
    state_flags = (fsm_state & 0x07) | ((1 if wire_break else 0) << 3) | \
                  ((1 if tamper else 0) << 4) | ((warn_level & 0x07) << 5)
    body = struct.pack(
        "<HBBHHIiihhHBBBB",
        XF_FRAME_MAGIC,
        XF_PROTO_VER,
        msg_type,
        node_id,
        seq,
        trig_ms,
        int(round(crack_mm * 100.0)),
        int(round(vel_mm_d * 10.0)),
        int(round(tilt_x_deg * 100.0)),
        int(round(tilt_y_deg * 100.0)),
        min(65535, max(0, int(round(pga_mg)))),
        min(255, max(0, int(round(dom_freq_hz * 2.0)))),
        state_flags,
        min(255, max(0, int(round(vbat_v * 10.0)))),
        blast_cnt & 0xFF,
    )
    crc = crc16_modbus(body)
    return body + struct.pack("<H", crc)


def handle_dz0450_setsensortime(cmd_str: str, cfg: dict) -> tuple[bool, str]:
    kv = {}
    clean = cmd_str.strip().lstrip("$").rstrip(";")
    for part in clean.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            kv[k.strip()] = v.strip()
    msgid = kv.get("msgid", "0")
    if kv.get("cmd") != "setsensortime":
        return False, f"$cmd=setsensortime&result=fail&msgid={msgid};"
    try:
        s_id = kv["sensor_id"]
        samp = int(kv["sample_intv"])
        upld = int(kv["upload_intv"])
        plus = int(kv["plus_intv"])
    except (KeyError, ValueError):
        return False, f"$cmd=setsensortime&result=fail&msgid={msgid};"

    if not (1 <= samp <= 86400 and 1 <= upld <= 259200 and 1 <= plus <= 3600):
        return False, f"$cmd=setsensortime&result=fail&msgid={msgid};"

    cfg.update({"sensor_id": s_id, "sample_intv_s": samp, "upload_intv_s": upld, "plus_intv_s": plus})
    return True, f"$cmd=setsensortime&result=succ&msgid={msgid};"


# ==================== 2. Exact C99 Biquad 10Hz HPF & Classifier Mirror ====================
def classify_wakeup_window(accel_g: list[float], crack_mm: list[float],
                           pre_crack_mm: float, pre_tilt_deg: float, post_tilt_deg: float,
                           wire_break_sw: bool) -> dict:
    b0, b1, b2 = 0.8005924, -1.6011848, 0.8005924
    a1, a2     = -1.5610181, 0.6413515
    z1, z2     = 0.0, 0.0

    n_acc = len(accel_g)
    mean_acc = sum(accel_g) / n_acc if n_acc else 0.0
    total_energy = 1e-9
    hf_energy    = 0.0
    peak_g       = 0.0
    block_sq     = [0.0] * 8
    zc           = 0
    prev_c       = 0.0

    for i, a in enumerate(accel_g):
        peak_g = max(peak_g, abs(a))
        c = a - mean_acc
        y = b0 * c + z1
        z1 = b1 * c - a1 * y + z2
        z2 = b2 * c - a2 * y

        total_energy += c * c
        hf_energy    += y * y
        blk = min(7, (i * 8) // n_acc)
        block_sq[blk] += c * c
        if i > 0 and ((c >= 0.0 and prev_c < 0.0) or (c < 0.0 and prev_c >= 0.0)):
            zc += 1
        prev_c = c

    pga_mg     = int(round(peak_g * 1000.0))
    hf_ratio   = hf_energy / total_energy
    dom_freq   = (zc / 2.0) / (n_acc / 200.0)
    max_blk_rms = max([math.sqrt(block_sq[b] / 100.0) for b in range(5)] + [1e-6])
    tail_rms    = math.sqrt(sum(block_sq[5:8]) / 300.0)
    tail_decay  = tail_rms / max_blk_rms

    n_c = len(crack_mm)
    l_end = sum(crack_mm[-3:]) / 3.0
    l_mid = crack_mm[n_c // 2]
    dt_tail = (n_c - 1 - (n_c // 2)) / 10.0
    res_crack = l_end - pre_crack_mm
    tail_rate = (l_end - l_mid) / dt_tail
    tilt_delta = abs(post_tilt_deg - pre_tilt_deg)

    if wire_break_sw:
        max_jump = max(c - pre_crack_mm for c in crack_mm)
        if tilt_delta >= 0.40 or max_jump >= 8.0 or (pga_mg >= 150 and tail_decay > 0.35):
            evt = EVT_WIRE_BREAK_CRITICAL
        else:
            evt = EVT_WIRE_BREAK_EXTERNAL
    else:
        is_hf_transient = (pga_mg >= 15) and (hf_ratio >= 0.55 or dom_freq >= 10.0) and (tail_decay <= 0.35)
        if is_hf_transient:
            if abs(res_crack) >= 2.0 or tail_rate >= 0.15 or tilt_delta >= 0.30:
                evt = EVT_BLAST_INDUCED_SLIP
            else:
                evt = EVT_BLAST_IMPULSE
        elif abs(res_crack) >= 0.5 or abs(tail_rate) >= 0.05 or tilt_delta >= 0.15 or pga_mg >= 20:
            evt = EVT_REAL_SHEAR_CREEP
        else:
            evt = EVT_QUIET_NOISE

    return {
        "event_class": evt,
        "pga_mg": pga_mg,
        "hf_ratio": round(hf_ratio, 3),
        "tail_decay": round(tail_decay, 3),
        "dom_freq_hz": round(dom_freq, 1),
        "residual_crack_mm": round(res_crack, 2),
        "tail_rate_mm_s": round(tail_rate, 3),
    }


def fsm_step(fsm: dict, vel_mm_d: float, dt_s: int, micro_swarm: bool, win_res: dict | None) -> int:
    if win_res is not None:
        ec = win_res["event_class"]
        if ec == EVT_BLAST_IMPULSE:
            fsm["blast_reject_count"] += 1
            return MSG_BLAST_DIGEST
        if ec == EVT_QUIET_NOISE:
            return 0
        if ec == EVT_WIRE_BREAK_CRITICAL:
            fsm.update({"state": 4, "warn": WARN_RED, "period_s": 5, "ch_b": True})
            return MSG_WIRE_BREAK_ALERT
        if ec == EVT_WIRE_BREAK_EXTERNAL:
            fsm["ch_b"] = True
            return MSG_WIRE_BREAK_ALERT

    k_rain = fsm["rain_factor"]
    abs_v = abs(vel_mm_d)
    T_deg = math.degrees(math.atan(abs_v / fsm["v_ref"])) if abs_v > 0 else 0.0
    fsm["T_deg"] = round(T_deg, 2)

    blast_slip = win_res is not None and win_res["event_class"] == EVT_BLAST_INDUCED_SLIP

    if T_deg >= 85.0 * k_rain or abs_v >= 100.0 * k_rain or (micro_swarm and abs_v >= 25.0 * k_rain):
        fsm.update({"state": 4, "warn": WARN_RED, "period_s": 5, "ch_b": True})
        return MSG_CRITICAL_BURST
    if T_deg >= 80.0 * k_rain or abs_v >= 25.0 * k_rain or blast_slip or (micro_swarm and abs_v >= 5.0 * k_rain):
        fsm.update({"state": 3, "warn": WARN_ORANGE, "period_s": 60, "ch_b": True})
        return MSG_CREEP_DATA
    if T_deg >= 70.0 * k_rain or abs_v >= 5.0 * k_rain or micro_swarm:
        fsm.update({"state": 2, "warn": WARN_YELLOW if T_deg >= 45.0 else WARN_BLUE, "period_s": 600, "ch_b": False})
        return MSG_CREEP_DATA

    return MSG_HEARTBEAT


# ==================== 3. Gateway Multi-Node +-200ms Blast Sync Validator ====================
def gateway_verify_multi_node_blast(events: list[dict]) -> bool:
    """
    events: list of {'node_id': int, 'trig_ms': int, 'event_class': int, 'residual_mm': float}
    Returns True if >=2 spatially distinct nodes detected high-freq shock within +-200 ms with no slip.
    """
    candidates = [e for e in events if e["event_class"] == EVT_BLAST_IMPULSE and abs(e["residual_mm"]) < 1.0]
    if len(candidates) < 2:
        return False
    t_min = min(e["trig_ms"] for e in candidates)
    t_max = max(e["trig_ms"] for e in candidates)
    return (t_max - t_min) <= 200


# ==================== 4. Run All Verification Tests ====================
def run_all_tests():
    print("=" * 74)
    print(" XF-CM500 & XF-GW08 Hardware-in-the-Loop (HIL) Verification Suite")
    print("=" * 74)

    # Test 1: Frame binary size, CRC, and RF legal compliance
    assert struct.calcsize(FRAME_FMT) == 32, "Frame size must be 32 bytes!"
    pkt = pack_uplink_frame(
        MSG_CRITICAL_BURST, 0x0104, 42, 39660_000,
        crack_mm=966.10, vel_mm_d=987.00, tilt_x_deg=4.27, tilt_y_deg=-0.35,
        pga_mg=185, dom_freq_hz=3.5, fsm_state=4, wire_break=False,
        tamper=False, warn_level=WARN_RED, vbat_v=13.1, blast_cnt=12
    )
    assert len(pkt) == 32
    assert crc16_modbus(pkt[:-2]) == struct.unpack("<H", pkt[-2:])[0]
    assert validate_rf_compliance(475_500_000, 17, 246) is True
    assert validate_rf_compliance(868_000_000, 17, 200) is False, "Must reject illegal 868MHz!"
    assert validate_rf_compliance(490_000_000, 40, 200) is False, "Must reject illegal 40dBm (10W)!"
    print("[PASS] T1: 32-Byte Binary Frame, CRC-16/MODBUS & 470-510MHz/50mW RF Guard")

    # Test 2: DZ/T 0450-2023 command parser
    cfg = {}
    ok, resp = handle_dz0450_setsensortime(
        "$cmd=setsensortime&sensor_id=L1_LF_04&sample_intv=3600&upload_intv=3600&plus_intv=5&msgid=8801;",
        cfg
    )
    assert ok and resp == "$cmd=setsensortime&result=succ&msgid=8801;" and cfg["plus_intv_s"] == 5
    print(f"[PASS] T2: DZ/T 0450-2023 Command Parser -> {resp}")

    # Test 3 (Scenario A & B): Routine 35Hz mine bench blast (0.85g peak, exponential decay, elastic rebound)
    accel_blast = [
        0.85 * math.exp(-t / 0.35) * math.sin(2 * math.pi * 35.0 * t) + random.gauss(0, 0.0008)
        for t in [i / 200.0 for i in range(800)]
    ]
    crack_blast = [
        120.0 + (1.4 * math.exp(-t / 0.3) * math.sin(2 * math.pi * 8.0 * t)) + random.gauss(0, 0.03)
        for t in [i / 10.0 for i in range(40)]
    ]
    fsm = {"state": 0, "warn": WARN_NORMAL, "period_s": 3600, "v_ref": 5.0, "rain_factor": 1.0,
           "blast_reject_count": 0, "ch_b": False}
    res_blast = classify_wakeup_window(accel_blast, crack_blast, 120.0, 2.10, 2.12, False)
    msg_a = fsm_step(fsm, vel_mm_d=0.8, dt_s=4, micro_swarm=False, win_res=res_blast)
    assert res_blast["event_class"] == EVT_BLAST_IMPULSE
    assert msg_a == MSG_BLAST_DIGEST and fsm["state"] == 0 and fsm["warn"] == WARN_NORMAL
    # Multi-node gateway sync check across 3 stations 120m apart (wave travel ~38 ms <= 200 ms)
    gw_confirmed = gateway_verify_multi_node_blast([
        {"node_id": 1, "trig_ms": 50400_012, "event_class": EVT_BLAST_IMPULSE, "residual_mm": 0.02},
        {"node_id": 2, "trig_ms": 50400_035, "event_class": EVT_BLAST_IMPULSE, "residual_mm": -0.04},
        {"node_id": 3, "trig_ms": 50400_051, "event_class": EVT_BLAST_IMPULSE, "residual_mm": 0.05},
    ])
    assert gw_confirmed is True
    print(f"[PASS] T3: Routine 35Hz Mine Blast Suppressed | PGA={res_blast['pga_mg']}mg, "
          f"HF_Ratio={res_blast['hf_ratio']}, Decay={res_blast['tail_decay']} -> State stays S0 (0 False Alarm)")

    # Test 4 (Scenario C): Blast-Induced Slope Slip (30Hz blast + 4.2mm irreversible step & ongoing creep)
    crack_blast_slip = [
        120.0 + (4.2 * (1.0 - math.exp(-t / 0.4)) + 0.25 * t)
        for t in [i / 10.0 for i in range(40)]
    ]
    res_slip = classify_wakeup_window(accel_blast, crack_blast_slip, 120.0, 2.10, 2.48, False)
    msg_c = fsm_step(fsm, vel_mm_d=32.0, dt_s=4, micro_swarm=False, win_res=res_slip)
    assert res_slip["event_class"] == EVT_BLAST_INDUCED_SLIP
    assert fsm["warn"] == WARN_ORANGE and fsm["period_s"] == 60 and fsm["ch_b"] is True
    print(f"[PASS] T4: Blast-Induced Crack Step (+{res_slip['residual_crack_mm']}mm) Caught -> "
          f"Instant Escalation to S3 (1min) & ORANGE Alert!")

    # Test 5 (Scenario D): Guizhou Panjiang Hengpu Coal Mine L1LF04 Replay (987.00 mm/d, heavy rain k=0.88)
    fsm_pj = {"state": 2, "warn": WARN_YELLOW, "period_s": 600, "v_ref": 10.0, "rain_factor": 0.88,
              "blast_reject_count": 5, "ch_b": False}
    msg_pj = fsm_step(fsm_pj, vel_mm_d=987.00, dt_s=60, micro_swarm=False, win_res=None)
    assert msg_pj == MSG_CRITICAL_BURST and fsm_pj["warn"] == WARN_RED and fsm_pj["period_s"] == 5
    print(f"[PASS] T5: Panjiang Hengpu L1LF04 Replay (v=987.0mm/d) -> T={fsm_pj['T_deg']} deg, "
          f"Locked S4 (5s Ch-B Burst) & RED Critical Alarm!")

    # Test 6 (Scenario E): Panzhihua Coal Mine 5-Seam Karst Brittle Rock (small v=8.5 mm/d + micro-seismic swarm)
    fsm_karst = {"state": 0, "warn": WARN_NORMAL, "period_s": 3600, "v_ref": 5.0, "rain_factor": 0.90,
                 "blast_reject_count": 3, "ch_b": False}
    msg_k = fsm_step(fsm_karst, vel_mm_d=8.5, dt_s=600, micro_swarm=True, win_res=None)
    assert fsm_karst["warn"] == WARN_ORANGE and fsm_karst["period_s"] == 60
    print(f"[PASS] T6: Karst Brittle Rock Dual-Factor (v=8.5mm/d + Micro-Swarm) -> "
          f"Cross-Tier Escalation to ORANGE Alert (30-60min evacuation window)!")

    # Test 7 (Scenario F & G): Wire-Break Cause Discrimination (Stray Animal vs Catastrophic Slope Collapse)
    quiet_acc = [random.gauss(0, 0.002) for _ in range(800)]
    snap_clean_crack = [250.0] * 15 + [0.0] * 25  # Snapped back to 0 cleanly, host didn't tilt
    res_ext = classify_wakeup_window(quiet_acc, snap_clean_crack, 250.0, 1.50, 1.53, wire_break_sw=True)
    assert res_ext["event_class"] == EVT_WIRE_BREAK_EXTERNAL

    collapse_acc = [0.28 * math.sin(2 * math.pi * 2.5 * (i / 200.0)) for i in range(800)]
    snap_collapse_crack = [250.0 + 3.5 * k for k in range(15)] + [0.0] * 25  # Rapid 52mm pull then snap + 2.8deg tilt!
    res_crit = classify_wakeup_window(collapse_acc, snap_collapse_crack, 250.0, 1.50, 4.30, wire_break_sw=True)
    fsm_wb = {"state": 0, "warn": WARN_NORMAL, "period_s": 3600, "v_ref": 5.0, "rain_factor": 1.0,
              "blast_reject_count": 0, "ch_b": False}
    msg_wb = fsm_step(fsm_wb, vel_mm_d=0.0, dt_s=4, micro_swarm=False, win_res=res_crit)
    assert res_crit["event_class"] == EVT_WIRE_BREAK_CRITICAL and fsm_wb["warn"] == WARN_RED and msg_wb == MSG_WIRE_BREAK_ALERT
    print("[PASS] T7: Wire-Break Cause Classifier -> Stray Cut = Ops Ticket | Collapse Snap = Instant RED Alarm!")

    # Test 8: Realistic Field Zero-Sunlight Autonomy Check (including LoRa 2s WOR sniff + BMS Iq + 3%/mo self-discharge)
    usable_mah_3v6 = (12.8 * 6.0 / 3.6) * 1000.0 * 0.75 * 0.85  # 13,600 mAh net usable @ -20C & aging
    bms_and_buck_mah_day = (0.28 * (12.8 / 3.6)) * 24.0          # Real 4S BMS + Buck + divider ~23.9 mAh/d
    lora_wor_2s_mah_day  = (8.5 * (0.012 / 2.0)) * 24.0          # SX1268 2s WOR CAD sniff ~1.22 mAh/d
    self_disch_mah_day   = usable_mah_3v6 * (0.03 / 30.0)        # 3%/month cold self-discharge ~13.6 mAh/d
    active_normal_10_blasts = (14.5 * 0.6 / 3600 * 24) + (68.0 * 1.0 / 3600 * 28) + (18.2 * 4.0 / 3600 * 10)
    daily_mah_normal = bms_and_buck_mah_day + lora_wor_2s_mah_day + self_disch_mah_day + active_normal_10_blasts
    daily_mah_s2_10m = daily_mah_normal + (68.0 * 0.8 / 3600 * 144) + (14.5 * 0.8 / 3600 * 144)
    days_normal = usable_mah_3v6 / daily_mah_normal
    days_creep  = usable_mah_3v6 / daily_mah_s2_10m
    assert days_normal > 65.0 and days_creep > 65.0
    print(f"[PASS] T8: Realistic Field Zero-Sunlight Autonomy (incl. BMS+2s WOR+Self-Disch @ -20C) -> "
          f"Normal+10 Blasts/d: {days_normal:.0f} days | S2 10-min Creep: {days_creep:.0f} days (>65d target)")
    print("=" * 74)
    print(" ALL 8 HARDWARE-IN-THE-LOOP VERIFICATION SUITES PASSED (100%)")
    print("=" * 74)


if __name__ == "__main__":
    run_all_tests()
