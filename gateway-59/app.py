"""
MineShield Stage 2 Unified Backend (`gateway-59/app.py`)
========================================================
Single-port FastAPI + WebSocket + Optional paho-mqtt Bridge + Zero-CDN Static SPA Host:
  - Enforces Cloud App-Layer ACK (`{"cmd":"cloud_ack","msg_id":...,"status":"ok"}`)
  - Enforces Legal Firewall (`role=mine` physically strips `expert_internal_1v_diag` & countdowns)
  - Implements KuangAnZong [2023] No.59 Gzip + RSA-2048 envelope & DZ/T 0450-2023 downlink
  - Gracefully runs 100% offline on air-gapped coal mine intranets when MQTT broker is unreachable
"""

from __future__ import annotations

import asyncio
import json
import os
import ssl
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Optional, Set

import paho.mqtt.client as mqtt
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

GATEWAY_DIR = Path(__file__).resolve().parent
ROOT_DIR = GATEWAY_DIR.parent
WEB_DIR = ROOT_DIR / "web-console"

for _p in (str(ROOT_DIR), str(GATEWAY_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from audit_store import ComplianceAuditStore
from crypto_ka59 import Ka59CryptoPipeline, format_beijing_time
from mqtt_settings import DEFAULT_CONFIG_PATH, MqttBrokerSettings, load_mqtt_settings
from scenario_runner import (
    DEMO_CENTER_LAT,
    DEMO_CENTER_LON,
    DEMO_DATA_PROVENANCE,
    MINE_CREDIT_CODE,
    MINE_DISPLAY_NAME,
    STATION_CATALOG,
    MineShieldCoreOrchestrator,
)


class VerifyBulletinRequest(BaseModel):
    expert_name: str = Field(..., min_length=1, max_length=64)
    expert_opinion: str = Field(..., min_length=2, max_length=1000)
    action_directive: str = Field(..., min_length=2, max_length=1000)
    decision_status: str = Field(default="ISSUED")


class BlastScheduleItem(BaseModel):
    slot_idx: int
    label: str
    start_hhmm: str
    end_hhmm: str
    enabled: bool


class BlastScheduleUpdateRequest(BaseModel):
    schedules: List[BlastScheduleItem]


class MqttSwitchRequest(BaseModel):
    profile_name: str


class StationMaskRequest(BaseModel):
    point_id: str
    masked: bool


class UnsealVerifyRequest(BaseModel):
    envelope: Dict[str, object]


class WebSocketHub:
    def __init__(self) -> None:
        self._clients: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, message: Dict[str, object]) -> None:
        if not self._clients:
            return
        dead: List[WebSocket] = []
        raw = json.dumps(message, ensure_ascii=False)
        for ws in list(self._clients):
            try:
                await ws.send_text(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)


class OptionalMqttBridge:
    """Non-blocking background MQTT subscriber & Cloud-ACK responder."""

    def __init__(
        self,
        core: MineShieldCoreOrchestrator,
        ws_hub: WebSocketHub,
    ) -> None:
        self.core = core
        self.ws_hub = ws_hub
        self.settings: MqttBrokerSettings = load_mqtt_settings()
        self.connected: bool = False
        self.last_status_note: str = "离线沙盒就绪（待命监听硬件MQTT接入）"
        self.rx_hardware_packets: int = 0
        self.tx_cloud_acks: int = 0
        self._client: Optional[mqtt.Client] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        if os.environ.get("MINESHIELD_DISABLE_MQTT", "").lower() in ("1", "true", "yes"):
            self.connected = False
            self.last_status_note = "纯本地离线隔离模式（MQTT外联已按配置关闭）"
            return
        self._connect_with_settings(self.settings)

    def switch_profile(self, profile_name: str) -> Dict[str, object]:
        # Persist active_profile in mqtt_config.json and reconnect
        raw = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        if profile_name not in raw.get("profiles", {}):
            raise ValueError(f"Unknown MQTT profile: {profile_name}")
        raw["active_profile"] = profile_name
        DEFAULT_CONFIG_PATH.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        new_settings = load_mqtt_settings(profile_name)
        self.stop()
        self.settings = new_settings
        if os.environ.get("MINESHIELD_DISABLE_MQTT", "").lower() not in ("1", "true", "yes"):
            self._connect_with_settings(new_settings)
        return self.status_dict()

    def _connect_with_settings(self, cfg: MqttBrokerSettings) -> None:
        try:
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"mineshield-c3-{int(time.time())%10000}")
            if cfg.username:
                client.username_pw_set(cfg.username, cfg.password)
            if cfg.tls_enabled:
                if cfg.ca_cert_path and Path(cfg.ca_cert_path).exists():
                    client.tls_set(ca_certs=cfg.ca_cert_path)
                else:
                    ctx = ssl.create_default_context()
                    client.tls_set_context(ctx)

            def on_connect(cli: mqtt.Client, _ud: object, _fl: object, rc: object, _pr: object = None) -> None:
                ok = (rc == 0) or (getattr(rc, "value", 1) == 0)
                self.connected = ok
                if ok:
                    cli.subscribe(cfg.uplink_topic, qos=cfg.qos)
                    self.last_status_note = f"已连接 {cfg.host}:{cfg.port} 订阅 {cfg.uplink_topic}"
                else:
                    self.last_status_note = f"Broker鉴权/连接未就绪 ({rc})，自动保持本地沙盒模式"

            def on_disconnect(_cli: mqtt.Client, _ud: object, *_args: object) -> None:
                self.connected = False
                self.last_status_note = f"与 {cfg.host}:{cfg.port} 断开，本地沙盒无损运行中"

            def on_message(cli: mqtt.Client, _ud: object, msg: mqtt.MQTTMessage) -> None:
                try:
                    data = json.loads(msg.payload.decode("utf-8"))
                    ack = self.core.ingest_gateway_uplink(data)
                    self.rx_hardware_packets += 1
                    ack_json = json.dumps(
                        {
                            "cmd": "cloud_ack",
                            "msg_id": ack["msg_id"],
                            "status": "ok",
                            "server_epoch": ack["server_epoch"],
                        }
                    )
                    cli.publish(cfg.downlink_ack_topic, ack_json, qos=cfg.qos)
                    self.tx_cloud_acks += 1
                    if self._loop is not None:
                        asyncio.run_coroutine_threadsafe(
                            self.ws_hub.broadcast({"type": "hardware_mqtt_tick", "point_id": ack.get("point_id", data.get("point_id"))}),
                            self._loop,
                        )
                except Exception as exc:
                    self.last_status_note = f"MQTT帧解析异常已隔离: {exc}"

            client.on_connect = on_connect
            client.on_disconnect = on_disconnect
            client.on_message = on_message
            client.connect_async(cfg.host, cfg.port, keepalive=30)
            client.loop_start()
            self._client = client
            self.last_status_note = f"后台异步连接 {cfg.host}:{cfg.port} 中（断网不阻塞本地系统）"
        except Exception as exc:
            self.connected = False
            self.last_status_note = f"本地离线模式运行中（外网Broker未接入: {exc}）"

    def stop(self) -> None:
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:
                pass
            self._client = None
        self.connected = False

    def status_dict(self) -> Dict[str, object]:
        raw = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        return {
            "active_profile": self.settings.profile_name,
            "available_profiles": list(raw.get("profiles", {}).keys()),
            "host": self.settings.host,
            "port": self.settings.port,
            "tls_enabled": self.settings.tls_enabled,
            "is_public_dev_broker": self.settings.is_public_dev_broker,
            "uplink_topic": self.settings.uplink_topic,
            "downlink_ack_topic": self.settings.downlink_ack_topic,
            "connected": self.connected,
            "status_note": self.last_status_note,
            "rx_hardware_packets": self.rx_hardware_packets,
            "tx_cloud_acks": self.tx_cloud_acks,
        }


def create_app(db_path: Optional[Path] = None) -> FastAPI:
    ws_hub = WebSocketHub()
    store = ComplianceAuditStore(db_path=db_path)
    crypto = Ka59CryptoPipeline()
    core = MineShieldCoreOrchestrator(store=store, crypto=crypto, ws_broadcast=ws_hub.broadcast)
    mqtt_bridge = OptionalMqttBridge(core=core, ws_hub=ws_hub)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        loop = asyncio.get_running_loop()
        mqtt_bridge.start(loop)
        yield
        mqtt_bridge.stop()
        store.close()

    app = FastAPI(
        title="险峰-矿盾 MineShield 双规预警引擎与工作台",
        version="2.0.0",
        lifespan=lifespan,
    )
    app.state.core = core
    app.state.store = store
    app.state.crypto = crypto
    app.state.mqtt_bridge = mqtt_bridge

    @app.get("/api/overview")
    async def api_overview(role: str = Query(default="mine", pattern="^(mine|expert)$")) -> Dict[str, object]:
        latest_by_id = {row["point_id"]: row for row in store.get_latest_per_point(role=role)}
        stations = []
        for pid, meta in STATION_CATALOG.items():
            merged = dict(meta)
            merged["masked"] = bool(core.spatial_fusion.nodes[pid].masked) if pid in core.spatial_fusion.nodes else False
            tel = latest_by_id.get(pid)
            if tel:
                merged["latest"] = tel
                # Estimate zero-sunshine battery autonomy days based on active sampling tier
                tier_s = int(tel["sampling_tier_s"])
                cap_ah = float(meta["battery_ah"])
                daily_ah = 0.28 if meta["monitor_type"] != "SOIL_GNSS" else (1.45 if tier_s <= 60 else 0.55)
                merged["autonomy_days"] = round((cap_ah * 0.85) / max(0.1, daily_ah), 1)
                merged["collect_time_bj"] = format_beijing_time(float(tel["collect_epoch"]))
            else:
                merged["latest"] = None
                merged["autonomy_days"] = 30.0
                merged["collect_time_bj"] = "--"
            stations.append(merged)

        return {
            "mine": {
                "credit_code": MINE_CREDIT_CODE,
                "name": MINE_DISPLAY_NAME,
                "center_lon": DEMO_CENTER_LON,
                "center_lat": DEMO_CENTER_LAT,
                "coord_crs": "CGCS2000 (104.67135°E, 26.34771°N · 测点相对位置为示意布设)",
                "compliance": ["矿安综〔2023〕59号", "DZ/T 0450—2023", "GB/T 38509—2020"],
                "provenance": DEMO_DATA_PROVENANCE,
            },
            "role": role,
            "stations": stations,
            "spatial_fusion": core.evaluate_spatial_fusion(latest_by_id),
            "blast_veto_count": store.get_blast_count(),
            "blast_events": store.get_blast_events(limit=20),
            "alerts": store.get_alerts(limit=20),
            "siren": {
                "active": core.siren_active,
                "reason": core.siren_reason,
            },
            "link": {
                "offline_simulated": core.offline_link_simulated,
                "spooler_backlog": core.spooler_backlog_count,
                "cloud_ack_total": core.cloud_ack_total,
                "cloud_ack_retries": core.cloud_ack_retries,
            },
            "downlink_cmds": core.last_downlink_cmds[:12],
            "mqtt": mqtt_bridge.status_dict(),
            "active_scenario": core.active_scenario,
        }

    @app.get("/api/timeseries/{point_id}")
    async def api_timeseries(
        point_id: str,
        role: str = Query(default="mine", pattern="^(mine|expert)$"),
        limit: int = Query(default=120, ge=5, le=500),
    ) -> Dict[str, object]:
        if point_id not in STATION_CATALOG:
            raise HTTPException(status_code=404, detail=f"Unknown station {point_id}")
        series = store.query_timeseries(point_id=point_id, role=role, limit=limit)
        for item in series:
            item["collect_time_bj"] = format_beijing_time(float(item["collect_epoch"]))
        return {
            "point_id": point_id,
            "meta": STATION_CATALOG[point_id],
            "role": role,
            "provenance": DEMO_DATA_PROVENANCE,
            "series": series,
            "blast_events": store.get_blast_events(limit=20),
            "thresholds": {
                "t_blue_deg": 45.0,
                "t_yellow_deg": 70.0,
                "t_yellow_rain_deg": 65.0,
                "t_orange_deg": 80.0,
                "t_orange_rain_deg": 75.0,
                "t_red_deg": 85.0,
                "min_activation_disp_mm": 10.0,
                "v_min_mm_d": 1.0,
            },
        }

    @app.get("/api/timeseries-all")
    async def api_timeseries_all(
        role: str = Query(default="mine", pattern="^(mine|expert)$"),
        limit: int = Query(default=48, ge=5, le=200),
    ) -> Dict[str, object]:
        latest_by_id = {row["point_id"]: row for row in store.get_latest_per_point(role=role)}
        devices = []
        for pid, meta in STATION_CATALOG.items():
            series = store.query_timeseries(point_id=pid, role=role, limit=limit)
            for item in series:
                item["collect_time_bj"] = format_beijing_time(float(item["collect_epoch"]))
            lat_obj = latest_by_id.get(pid)
            if lat_obj is not None:
                lat_obj["collect_time_bj"] = format_beijing_time(float(lat_obj["collect_epoch"]))
            devices.append(
                {
                    "point_id": pid,
                    "meta": meta,
                    "latest": lat_obj,
                    "series": series,
                }
            )
        return {
            "role": role,
            "provenance": DEMO_DATA_PROVENANCE,
            "devices": devices,
            "blast_events": store.get_blast_events(limit=20),
        }

    @app.post("/api/uplink")
    async def api_uplink(payload: Dict[str, object]) -> Dict[str, object]:
        ack = core.ingest_gateway_uplink(payload)
        await ws_hub.broadcast({"type": "telemetry_tick", "point_id": ack.get("point_id", payload.get("point_id"))})
        return {
            "cmd": "cloud_ack",
            "msg_id": ack["msg_id"],
            "point_id": ack.get("point_id"),
            "status": "ok",
            "server_epoch": ack["server_epoch"],
            "inserted_new": ack["inserted_new"],
            "alarm_level": ack["alarm_level"],
            "sampling_tier_s": ack["sampling_tier_s"],
        }

    @app.get("/api/alerts")
    async def api_alerts() -> Dict[str, object]:
        rows = store.get_alerts(limit=30)
        for r in rows:
            r["trigger_time_bj"] = format_beijing_time(float(r["trigger_epoch"]))
            r["verified_time_bj"] = (
                format_beijing_time(float(r["verified_epoch"])) if float(r["verified_epoch"]) > 0 else "--"
            )
        return {"alerts": rows}

    @app.post("/api/alerts/{bulletin_id}/verify-bulletin")
    async def api_verify_bulletin(bulletin_id: int, req: VerifyBulletinRequest) -> Dict[str, object]:
        updated = store.sign_and_issue_bulletin(
            bulletin_id=bulletin_id,
            expert_name=req.expert_name,
            expert_opinion=req.expert_opinion,
            action_directive=req.action_directive,
            decision_status=req.decision_status,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Alert bulletin not found")
        updated["trigger_time_bj"] = format_beijing_time(float(updated["trigger_epoch"]))
        updated["verified_time_bj"] = format_beijing_time(float(updated["verified_epoch"]))
        await ws_hub.broadcast({"type": "bulletin_issued", "bulletin_id": bulletin_id})
        return {"bulletin": updated}

    @app.post("/api/siren/acknowledge")
    async def api_ack_siren() -> Dict[str, object]:
        core.siren_active = False
        await ws_hub.broadcast({"type": "siren_cleared"})
        return {"siren_active": False}

    @app.get("/api/config/blast-windows")
    async def api_get_blast_windows() -> Dict[str, object]:
        return {"schedules": store.get_blast_schedules()}

    @app.put("/api/config/blast-windows")
    async def api_put_blast_windows(req: BlastScheduleUpdateRequest) -> Dict[str, object]:
        updated = core.update_blast_schedules([s.model_dump() for s in req.schedules])
        await ws_hub.broadcast({"type": "blast_windows_updated"})
        return {"schedules": updated}

    @app.get("/api/config/mqtt-profile")
    async def api_get_mqtt_profile() -> Dict[str, object]:
        return mqtt_bridge.status_dict()

    @app.post("/api/config/mqtt-profile")
    async def api_post_mqtt_profile(req: MqttSwitchRequest) -> Dict[str, object]:
        try:
            st = mqtt_bridge.switch_profile(req.profile_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        await ws_hub.broadcast({"type": "mqtt_switched", "profile": req.profile_name})
        return st

    @app.post("/api/config/station-mask")
    async def api_post_station_mask(req: StationMaskRequest) -> Dict[str, object]:
        try:
            res = core.set_station_masked(req.point_id, req.masked)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        await ws_hub.broadcast({"type": "station_mask_updated", **res})
        return res

    @app.get("/api/ka59/latest-packets")
    async def api_ka59_latest_packets(limit: int = Query(default=15, ge=1, le=50)) -> Dict[str, object]:
        pkts = store.get_latest_ka59_packets(limit=limit)
        for p in pkts:
            p["collect_time_bj"] = format_beijing_time(float(p["collect_epoch"]))
            p["upload_time_bj"] = format_beijing_time(float(p["upload_epoch"]))
        return {"packets": pkts}

    @app.post("/api/ka59/verify-unseal")
    async def api_ka59_verify_unseal(req: UnsealVerifyRequest) -> Dict[str, object]:
        report = crypto.inspect_and_unseal_ka59_envelope(req.envelope)
        return {
            "verified_ok": report["verified_ok"],
            "sha256_matched": report["sha256_matched"],
            "unsealed_payload": report["unsealed_payload"],
            "audit_report": report,
        }

    @app.post("/api/sandbox/play/{scenario_name}")
    async def api_sandbox_play(
        scenario_name: str,
        sync: bool = Query(default=False),
    ) -> Dict[str, object]:
        valid = {"sync_blast_step", "panjiang_987", "offline_wiresnap", "karst_swarm"}
        if scenario_name not in valid:
            raise HTTPException(status_code=400, detail=f"Invalid scenario '{scenario_name}'")
        if core.active_scenario is not None:
            return {"status": "busy", "active_scenario": core.active_scenario}

        if sync:
            res = await core.play_scenario(scenario_name, step_delay_s=0.0)
            return {"status": "completed", "result": res}

        # ~20s smooth multi-station evolution (~22 frames x 0.90s = 19.8s)
        asyncio.create_task(core.play_scenario(scenario_name, step_delay_s=0.90))
        return {"status": "started", "scenario": scenario_name}

    @app.post("/api/sandbox/reset")
    async def api_sandbox_reset() -> Dict[str, object]:
        core.reset_all_to_baseline()
        await ws_hub.broadcast({"type": "sandbox_reset"})
        return {"status": "reset_ok"}

    @app.websocket("/ws/live")
    async def ws_live(ws: WebSocket) -> None:
        await ws_hub.connect(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            ws_hub.disconnect(ws)
        except Exception:
            ws_hub.disconnect(ws)

    # SPA routes (`/overview`, `/analysis`, `/alerts`, `/devices`) + Static Asset Mount
    for spa_route in ("/", "/overview", "/analysis", "/alerts", "/devices"):

        @app.get(spa_route, include_in_schema=False)
        async def _serve_spa() -> FileResponse:
            return FileResponse(WEB_DIR / "index.html")

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web_console")

    return app


app = create_app()
