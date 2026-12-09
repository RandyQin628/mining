"""
Stage 2 Full-Stack End-to-End Automated Verification Suite (`firmware/tests/test_stage2_e2e.py`)
================================================================================================
Verifies:
  1. 100% Zero External CDN Links across HTML/CSS/JS (air-gapped coal mine intranet guarantee)
  2. SPA static routes + WebSocket `/ws/live` real-time push
  3. Cloud App-Layer `cloud_ack` idempotency (`msg_id` duplicate retransmission protection)
  4. All 4 Native C99 (`xf_gw08_stage1.dll`) + Cloud Python scenarios (`sync=true`)
  5. Strict Legal Role Firewall (`role=mine` strips `expert_internal_1v_diag`, zero countdown hours)
  6. 5-10 Min Expert Verification &《险情快报》issuance workflow
  7. KuangAnZong [2023] No.59 `JSON -> Gzip -> RSA-2048 OAEP + AES-256-GCM` round-trip unsealing
  8. Scheduled Blasting Whitelist sync & One-Key Public/Private MQTT Broker switching
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

os.environ["MINESHIELD_DISABLE_MQTT"] = "1"

ROOT_DIR = Path(__file__).resolve().parents[2]
GATEWAY_DIR = ROOT_DIR / "gateway-59"
WEB_DIR = ROOT_DIR / "web-console"
for _p in (str(ROOT_DIR), str(GATEWAY_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fastapi.testclient import TestClient  # noqa: E402
from app import create_app  # noqa: E402


def test_zero_external_cdn_links() -> None:
    url_pat = re.compile(r"""(?:src|href|url)\s*=\s*['"]?(https?://[^'")\s]+)""", re.IGNORECASE)
    checked = 0
    for ext in ("*.html", "*.css", "*.js"):
        for fp in WEB_DIR.rglob(ext):
            checked += 1
            txt = fp.read_text(encoding="utf-8")
            hits = url_pat.findall(txt)
            assert not hits, f"Found forbidden external CDN dependency in {fp}: {hits}"
    assert checked >= 7, "Expected at least 7 frontend source files"
    print(f"[PASS] 1. Air-Gapped Zero-CDN Audit: {checked} frontend files contain 0 external URLs")


def run_e2e_suite() -> None:
    print("=" * 78)
    print(" STAGE 2 END-TO-END VERIFICATION SUITE (BACKEND + 4-PAGE CONSOLE + COMPLIANCE)")
    print("=" * 78)

    test_zero_external_cdn_links()

    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = Path(tmpdir) / "test_e2e_audit.db"
        test_app = create_app(db_path=db_file)

        with TestClient(test_app) as client:
            # 2. SPA Routes & Static Assets + WebSocket Handshake
            for route in ("/", "/overview", "/analysis", "/alerts", "/devices", "/styles.css", "/js/app.js"):
                r = client.get(route)
                assert r.status_code == 200, f"Route {route} failed with {r.status_code}"

            with client.websocket_connect("/ws/live") as ws:
                # Trigger an uplink while WS is connected and confirm live broadcast!
                up1 = client.post(
                    "/api/uplink",
                    json={
                        "msg_id": 880001,
                        "point_id": "L1LF04",
                        "collect_epoch": 1719200000.0,
                        "upload_epoch": 1719200001.0,
                        "raw_disp_mm": 23.15,
                        "akf_disp_mm": 23.15,
                        "rain_1h_mm": 1.2,
                    },
                )
                assert up1.status_code == 200
                ack1 = up1.json()
                assert ack1["cmd"] == "cloud_ack" and ack1["msg_id"] == 880001 and ack1["status"] == "ok"
                assert ack1["inserted_new"] is True
                ws_msg = ws.receive_json()
                assert ws_msg["type"] == "telemetry_tick" and ws_msg["point_id"] == "L1LF04"

            # 3. Cloud App-Layer ACK Idempotency (Retransmitting same msg_id MUST NOT duplicate DB row!)
            up_dup = client.post(
                "/api/uplink",
                json={
                    "msg_id": 880001,
                    "point_id": "L1LF04",
                    "collect_epoch": 1719200000.0,
                    "upload_epoch": 1719200009.0,
                    "raw_disp_mm": 23.15,
                    "akf_disp_mm": 23.15,
                },
            ).json()
            assert up_dup["cmd"] == "cloud_ack" and up_dup["msg_id"] == 880001
            assert up_dup["inserted_new"] is False, "Duplicate msg_id must be idempotently deduplicated!"

            # Verify native C99 `gw_format_ka59_json()` hardware schema maps seamlessly to L1LF02 & returns cloud_ack
            hw_pkt = client.post(
                "/api/uplink",
                json={
                    "msg_id": 880099,
                    "ack_req": True,
                    "proto_ver": "1.1",
                    "mine_code": "91520200DEMO59XXXX",
                    "slope_code": "91520200DEMO59XXXX0201",
                    "point_code": "91520200DEMO59XXXX0201LF102",
                    "monitor_type": "LF",
                    "crack_width": 6.45,
                    "crack_velocity": 3.2,
                    "pga_mg": 18,
                    "natural_freq_hz": 4.2,
                    "decay_ratio_pct": 82,
                    "ms_event_cnt": 4,
                    "alarm_level": "BLUE",
                    "wire_break": False,
                    "battery_v": 13.1,
                    "collect_epoch": 1719200120,
                    "upload_epoch": 1719200125,
                },
            ).json()
            assert hw_pkt["cmd"] == "cloud_ack" and hw_pkt["msg_id"] == 880099
            assert hw_pkt["point_id"] == "L1LF02" and hw_pkt["inserted_new"] is True
            print("[PASS] 2 & 3. SPA Routes + WebSocket Live Push + Cloud App-Layer ACK & C99 HW JSON Bridge")

            # 4. Run All 4 Scenarios Through Native C99 DLL + Python Cloud Engines
            ov_before = client.get("/api/overview?role=mine").json()
            blast_cnt_0 = ov_before["blast_veto_count"]

            s1 = client.post("/api/sandbox/play/sync_blast_step?sync=true").json()["result"]
            assert s1["blast_step_stripped_mm"] >= 1.50
            assert s1["siren_fired"] is False and s1["alarm_level"] == "NORMAL"
            ov_after_s1 = client.get("/api/overview?role=mine").json()
            assert ov_after_s1["blast_veto_count"] == blast_cnt_0 + 1

            s2 = client.post("/api/sandbox/play/panjiang_987?sync=true").json()["result"]
            assert abs(s2["peak_disp_mm"] - 966.10) < 0.05
            assert abs(s2["peak_velocity_mm_d"] - 987.00) < 1.0
            assert s2["final_alarm"] == "RED" and s2["sampling_tier_s"] == 10
            assert "2024·06·24" in s2["provenance"]

            s3 = client.post("/api/sandbox/play/offline_wiresnap?sync=true").json()["result"]
            assert s3["animal_cut_siren"] is False, "Animal wire cut must NEVER trigger evacuation siren!"
            assert s3["collapse_snap_siren"] is True, "Pre-creep collapse wire-snap (0.00 deg tilt) MUST fire local siren!"
            assert s3["urgent_tx_attempts_before_ack"] >= 2

            s4 = client.post("/api/sandbox/play/karst_swarm?sync=true").json()["result"]
            assert s4["final_alarm"] == "RED" and s4["peak_ms_event_cnt"] >= 20
            print("[PASS] 4. All 4 Live Scenarios (Blast Veto, Panjiang 987mm/d, Offline Wire-Snap, Karst Swarm)")

            # 5. Strict Legal Role Firewall Verification (`mine` vs `expert`)
            ts_mine = client.get("/api/timeseries/L1LF04?role=mine&limit=50").json()
            ts_expert = client.get("/api/timeseries/L1LF04?role=expert&limit=50").json()
            raw_mine_str = str(ts_mine)
            assert "expert_internal_1v_diag" not in raw_mine_str, "Mine view leaked 1/v internal diagnostics!"
            assert "est_hours_to_instability" not in raw_mine_str
            assert "expert_internal_1v_diag" in str(ts_expert), "Expert view must include 1/v diagnostics!"
            assert "est_hours_to_instability" not in str(ts_expert), "Countdown hours forbidden even in expert dict!"
            print("[PASS] 5. Strict Legal Role Firewall (`role=mine` vs `role=expert` physical isolation)")

            # 6. 5-10 Min Expert Verification & Official《险情快报》Issuance
            alerts = client.get("/api/alerts").json()["alerts"]
            assert len(alerts) >= 2, "Expected pending Red alerts from Panjiang & Karst scenarios"
            target_alert = alerts[0]
            signed = client.post(
                f"/api/alerts/{target_alert['id']}/verify-bulletin",
                json={
                    "expert_name": "王总工（贵州省地质灾害应急专家库）",
                    "expert_opinion": "实测切线角突破85°且速率达987.00mm/d，排除爆破干扰，判定临滑加速。",
                    "action_directive": "请矿调度室立即组织坡脚工业广场人员按避灾路线撤离并封控警戒线。",
                    "decision_status": "ISSUED",
                },
            ).json()["bulletin"]
            assert signed["status"] == "ISSUED"
            assert 0 < signed["sla_elapsed_sec"] <= 600, "Expert SLA elapsed time must be recorded within <=10min"
            print(f"[PASS] 6. Expert Verification &《险情快报》Issued ({signed['bulletin_no']}, SLA={signed['sla_elapsed_sec']}s)")

            # 7. KuangAn-59 Gzip + RSA-2048 OAEP + AES-256-GCM Round-Trip Unseal Self-Check
            pkts = client.get("/api/ka59/latest-packets?limit=10").json()["packets"]
            assert len(pkts) >= 5
            sample_pkt = pkts[0]
            assert sample_pkt["gzip_bytes"] < sample_pkt["raw_bytes"], "Gzip must compress JSON payload!"
            assert sample_pkt["collect_epoch"] <= sample_pkt["upload_epoch"], "Clock inversion forbidden!"
            unsealed_res = client.post(
                "/api/ka59/verify-unseal", json={"envelope": sample_pkt["envelope"]}
            ).json()
            assert unsealed_res["verified_ok"] is True and unsealed_res["sha256_matched"] is True
            assert unsealed_res["unsealed_payload"]["mine_code"] == "91520200DEMO59XXXX"
            assert "monitor_type" in unsealed_res["unsealed_payload"]
            assert "disp_mm" in unsealed_res["unsealed_payload"]
            assert "effective_rain_mm" in unsealed_res["unsealed_payload"]
            assert len(unsealed_res["audit_report"]["steps"]) == 4
            assert all(s["status"] == "PASS" for s in unsealed_res["audit_report"]["steps"])

            # Verify 1-byte ciphertext tampering is physically blocked at Stage 2 (AES-256-GCM InvalidTag)!
            import base64 as _b64
            tampered_env = dict(sample_pkt["envelope"])
            raw_cipher = bytearray(_b64.b64decode(tampered_env["cipher_payload_b64"]))
            raw_cipher[10] ^= 0xFF
            tampered_env["cipher_payload_b64"] = _b64.b64encode(bytes(raw_cipher)).decode("ascii")
            tampered_res = client.post("/api/ka59/verify-unseal", json={"envelope": tampered_env}).json()
            assert tampered_res["verified_ok"] is False and tampered_res["sha256_matched"] is False
            assert tampered_res["audit_report"]["failed_stage"] == 2
            assert tampered_res["audit_report"]["error_code"] == "AES_GCM_AUTH_TAG_MISMATCH"
            print(
                f"[PASS] 7. KuangAn-59 Crypto Pipeline: {sample_pkt['raw_bytes']}B -> {sample_pkt['gzip_bytes']}B "
                f"(-{sample_pkt['saving_pct']}%) + RSA-2048 OAEP Unseal & SHA-256 Verified"
            )

            # 8. Blast Windows Persistence & One-Key MQTT Profile Switching
            bw_res = client.put(
                "/api/config/blast-windows",
                json={
                    "schedules": [
                        {"slot_idx": 0, "label": "午间固定放炮窗", "start_hhmm": "12:10", "end_hhmm": "12:40", "enabled": True},
                        {"slot_idx": 1, "label": "晚间固定放炮窗", "start_hhmm": "18:00", "end_hhmm": "18:30", "enabled": True},
                    ]
                },
            )
            assert bw_res.status_code == 200 and bw_res.json()["schedules"][0]["start_hhmm"] == "12:10"

            sw_priv = client.post("/api/config/mqtt-profile", json={"profile_name": "private_roadshow_or_mine"}).json()
            assert sw_priv["active_profile"] == "private_roadshow_or_mine" and sw_priv["tls_enabled"] is True
            sw_pub = client.post("/api/config/mqtt-profile", json={"profile_name": "dev_public_default"}).json()
            assert sw_pub["active_profile"] == "dev_public_default" and sw_pub["is_public_dev_broker"] is True
            print("[PASS] 8. Scheduled Blasting Sync & One-Key Public/Private MQTT Broker Switch")

        # 9. Cross-Restart Persistence & Non-Colliding msg_id Regression Test (WITHOUT prior reset!)
        restarted_app = create_app(db_path=db_file)
        with TestClient(restarted_app) as client2:
            s2_after_restart = client2.post("/api/sandbox/play/panjiang_987?sync=true").json()["result"]
            assert s2_after_restart["final_alarm"] == "RED"
            ov2 = client2.get("/api/overview?role=mine").json()
            assert ov2["siren"]["active"] is True
            lf04_st = next(x for x in ov2["stations"] if x["point_id"] == "L1LF04")["latest"]
            assert abs(lf04_st["akf_disp_mm"] - 966.10) < 0.05
            assert abs(lf04_st["velocity_mm_d"] - 987.00) < 0.05
            assert lf04_st["alarm_level"] == "RED"
            alerts2 = client2.get("/api/alerts").json()["alerts"]
            assert any(a["point_id"] == "L1LF04" and a["alarm_level"] == "RED" for a in alerts2)
            # Verify repeat scenario run deduplicated/merged L1LF04 instead of duplicating rows!
            lf04_alerts = [a for a in alerts2 if a["point_id"] == "L1LF04"]
            assert len(lf04_alerts) == 1, f"Expected 1 merged L1LF04 alert row, got {len(lf04_alerts)}"

            # Verify L1GP02 reached ORANGE (526.49 mm/d) without conflicting with 500 mm/d crack backstop
            gp02_st = next(x for x in ov2["stations"] if x["point_id"] == "L1GP02")["latest"]
            assert gp02_st["alarm_level"] == "ORANGE" and abs(gp02_st["velocity_mm_d"] - 526.49) < 1.0

            # Verify V2.0 SlopeSpatialFusion summary & Reutech Masked toggle in /api/overview (zero 1/v leak)
            assert ov2["spatial_fusion"]["slope_alarm_level"] == "RED"
            assert "expert_internal_1v_diag" not in str(ov2)
            assert "est_hours_to_instability" not in str(ov2)
            m_on = client2.post("/api/config/station-mask", json={"point_id": "L1LF01", "masked": True})
            assert m_on.status_code == 200 and m_on.json()["masked"] is True
            ov_masked = client2.get("/api/overview?role=mine").json()
            assert "L1LF01" in ov_masked["spatial_fusion"]["archived_masked_ids"]
            m_off = client2.post("/api/config/station-mask", json={"point_id": "L1LF01", "masked": False})
            assert m_off.status_code == 200 and m_off.json()["masked"] is False

            # 10. All-Devices 2x3 Overview API Legal Firewall & Offline HD Satellite Asset Check
            all_mine = client2.get("/api/timeseries-all?role=mine&limit=30").json()
            all_exp = client2.get("/api/timeseries-all?role=expert&limit=30").json()
            assert len(all_mine["devices"]) == 6
            assert "expert_internal_1v_diag" not in str(all_mine)
            assert "expert_internal_1v_diag" in str(all_exp)

            sat_resp = client2.get("/assets/panjiang_satellite_hd.jpg")
            assert sat_resp.status_code == 200 and len(sat_resp.content) > 400_000
            print("[PASS] 9 & 10. Restart Persistence, Alert Deduplication, 6-Device API & Offline HD Satellite Verified")

    print("=" * 78)
    print(" ALL STAGE 2 AUTOMATED TESTS PASSED 100%!")
    print("=" * 78)


if __name__ == "__main__":
    run_e2e_suite()
