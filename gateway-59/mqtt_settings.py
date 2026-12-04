"""
Configurable MQTT Broker & Credentials Loader (`gateway-59/mqtt_settings.py`)
=============================================================================
Hard Constraint #4:
  - Supports one-key profile switching (`dev_public_default` vs `private_roadshow_or_mine`)
  - Supports full environment variable override (`MINESHIELD_MQTT_PROFILE`, `MINESHIELD_MQTT_HOST`,
    `MINESHIELD_MQTT_PORT`, `MINESHIELD_MQTT_USERNAME`, `MINESHIELD_MQTT_PASSWORD`, `MINESHIELD_MQTT_TLS`)
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "mqtt_config.json"


@dataclass(frozen=True)
class MqttBrokerSettings:
    profile_name: str
    host: str
    port: int
    username: str
    password: str
    tls_enabled: bool
    ca_cert_path: str
    topic_prefix: str
    qos: int

    @property
    def uplink_topic(self) -> str:
        return f"{self.topic_prefix}/uplink"

    @property
    def downlink_ack_topic(self) -> str:
        return f"{self.topic_prefix}/downlink/ack"

    @property
    def downlink_cfg_topic(self) -> str:
        return f"{self.topic_prefix}/downlink/config"

    @property
    def is_public_dev_broker(self) -> bool:
        return "emqx.io" in self.host or "hivemq" in self.host or "mosquitto.org" in self.host


def load_mqtt_settings(
    profile_override: Optional[str] = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> MqttBrokerSettings:
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    profile = (
        profile_override
        or os.environ.get("MINESHIELD_MQTT_PROFILE")
        or raw.get("active_profile", "dev_public_default")
    )
    if profile not in raw["profiles"]:
        raise KeyError(f"Unknown MQTT profile '{profile}'. Available: {list(raw['profiles'].keys())}")

    p = raw["profiles"][profile]
    host = os.environ.get("MINESHIELD_MQTT_HOST", p["host"])
    port = int(os.environ.get("MINESHIELD_MQTT_PORT", p["port"]))
    username = os.environ.get("MINESHIELD_MQTT_USERNAME", p.get("username", ""))
    password = os.environ.get("MINESHIELD_MQTT_PASSWORD", p.get("password", ""))
    tls_env = os.environ.get("MINESHIELD_MQTT_TLS")
    tls_enabled = (tls_env.lower() in ("1", "true", "yes")) if tls_env is not None else bool(p.get("tls_enabled", False))
    topic_prefix = os.environ.get("MINESHIELD_MQTT_TOPIC_PREFIX", p["topic_prefix"]).rstrip("/")

    return MqttBrokerSettings(
        profile_name=profile,
        host=host,
        port=port,
        username=username,
        password=password,
        tls_enabled=tls_enabled,
        ca_cert_path=p.get("ca_cert_path", ""),
        topic_prefix=topic_prefix,
        qos=int(p.get("qos", 1)),
    )
