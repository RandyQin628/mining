"""
Layer-3 Cloud Engine (V2.0): Directed Topological Spatial Voting, CSIRO TARP Consequence Weights
& Reutech-Style `Masked` Maintenance Zone Suppression (`slope_spatial_fusion.py`)
===============================================================================================
100% Pure Python Standard Library white-box spatial arbitrator:
  1. Reutech `Masked` mode: continuously archives telemetry from benches under active grading/scaling
     while completely suppressing external alarm contribution.
  2. Directed main-slip-axis topological voting (CROWN -> MID -> TOE): suppresses isolated single-node
     sensor glitches to ops field check (`YELLOW`) with explicit conflict audit logging.
  3. Life-safety single-node direct bypass: preserves immediate `ORANGE`/`RED` bypass for
     `collapse_wire_snap`, extreme velocity backstops (`>= 500 mm/d` crack / `>= 750 mm/d` GNSS),
     and C2 3-factor karst brittle rapid rupture.
  4. Legal Firewall: zero countdown or `1/v` fields in `to_mine_public_dict()`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List


ALARM_ORDER = {"NORMAL": 0, "BLUE": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}
ORDER_TO_ALARM = {v: k for k, v in ALARM_ORDER.items()}

CONSEQUENCE_WEIGHTS = {
    "HIGH": 1.00,
    "MEDIUM": 0.85,
    "LOW": 0.70,
}

TARP_ACTIONS = {
    "NORMAL": "常态巡检与数据归档",
    "BLUE": "IV级·蓝色关注：加强监测曲线复核",
    "YELLOW": "III级·黄色注意：安排现场巡查核验并加密采样",
    "ORANGE": "II级·橙色警戒：启动专家会商，暂停高危作业面非必要人员进入",
    "RED": "I级·红色撤人：立即拉响撤离警报，受影响区域人员设备全员撤离",
}


@dataclass
class SlopeNodeTopologyMeta:
    node_id: str
    zone: str = "MID"               # CROWN | MID | TOE | FLANK
    consequence: str = "HIGH"       # HIGH | MEDIUM | LOW (CSIRO TARP Consequence Domain)
    masked: bool = False            # Reutech Masked state: archive data, suppress external alarm
    main_slip_axis: bool = True     # True for core main-slip-axis nodes (2-4x weight in V2.5 D-S)


@dataclass
class SlopeSpatialFusionResult:
    slope_alarm_level: str
    corroborated_nodes: List[str] = field(default_factory=list)
    isolated_anomalies: List[str] = field(default_factory=list)
    archived_masked_nodes: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    direct_bypass_nodes: List[str] = field(default_factory=list)
    kinematic_chain_status: str = "QUIESCENT"
    conflict_audit_log: List[Dict[str, str]] = field(default_factory=list)
    tarp_action: str = TARP_ACTIONS["NORMAL"]

    def to_mine_public_dict(self) -> Dict[str, Any]:
        """Legal-safe slope-level summary for mine dashboard & Ka59/DZT0450 reports."""
        return {
            "slope_alarm_level": self.slope_alarm_level,
            "corroborated_nodes": list(self.corroborated_nodes),
            "isolated_anomalies": list(self.isolated_anomalies),
            "archived_masked_count": len(self.archived_masked_nodes),
            "archived_masked_ids": sorted(self.archived_masked_nodes.keys()),
            "direct_bypass_nodes": list(self.direct_bypass_nodes),
            "kinematic_chain_status": self.kinematic_chain_status,
            "conflict_audit_log": list(self.conflict_audit_log),
            "tarp_action": self.tarp_action,
        }


class SlopeSpatialFusionEngine:
    """Deterministic V2.0 directed-topology slope spatial voting & conflict-audit arbitrator."""

    def __init__(self) -> None:
        self.nodes: Dict[str, SlopeNodeTopologyMeta] = {}

    def register_node(
        self,
        node_id: str,
        zone: str = "MID",
        consequence: str = "HIGH",
        masked: bool = False,
        main_slip_axis: bool = True,
    ) -> None:
        self.nodes[node_id] = SlopeNodeTopologyMeta(
            node_id=node_id,
            zone=zone.upper(),
            consequence=consequence.upper(),
            masked=bool(masked),
            main_slip_axis=bool(main_slip_axis),
        )

    def set_node_masked(self, node_id: str, masked: bool) -> None:
        if node_id not in self.nodes:
            self.register_node(node_id, masked=masked)
        else:
            self.nodes[node_id].masked = bool(masked)

    def evaluate(
        self,
        node_observations: Dict[str, Dict[str, Any]],
        rain_active: bool = False,
    ) -> SlopeSpatialFusionResult:
        archived_masked: Dict[str, Dict[str, Any]] = {}
        active_obs: Dict[str, Dict[str, Any]] = {}

        for nid, obs in node_observations.items():
            meta = self.nodes.get(nid)
            is_masked = bool(obs.get("masked", False)) or (meta.masked if meta is not None else False)
            if is_masked:
                # Reutech Masked discipline: keep full raw record archived, zero alarm contribution
                archived_masked[nid] = dict(obs)
            else:
                active_obs[nid] = obs

        direct_bypass: List[str] = []
        high_nodes: List[str] = []
        elevated_nodes: List[str] = []
        blue_nodes: List[str] = []
        active_zones = set()
        conflict_log: List[Dict[str, str]] = []
        max_ord = 0

        for nid, obs in active_obs.items():
            meta = self.nodes.get(nid, SlopeNodeTopologyMeta(node_id=nid))
            lvl = str(obs.get("alarm_level", "NORMAL")).upper()
            ord_v = ALARM_ORDER.get(lvl, 0)
            vel = float(obs.get("velocity_mm_d", 0.0))
            if not math.isfinite(vel):
                vel = 0.0
            mtype = str(obs.get("monitor_type", "SOIL_CRACK")).upper()
            vel_backstop = 750.0 if mtype == "SOIL_GNSS" else 500.0

            is_collapse_snap = bool(obs.get("collapse_wire_snap", False)) or (
                bool(obs.get("wire_break", False)) and lvl == "RED"
            )
            is_extreme_vel = vel >= vel_backstop
            is_karst_3f = bool(obs.get("karst_3factor_bypass", False))

            if is_collapse_snap or is_extreme_vel or is_karst_3f:
                direct_bypass.append(nid)
                max_ord = max(max_ord, max(ord_v, 3))
            if ord_v >= 3:
                high_nodes.append(nid)
                active_zones.add(meta.zone)
            if ord_v >= 2:
                elevated_nodes.append(nid)
                active_zones.add(meta.zone)
            elif ord_v == 1:
                blue_nodes.append(nid)

        # 1. Life-Safety Direct Bypass Priority (collapse wire-snap / extreme vel / C2 3-factor)
        if direct_bypass:
            highest_bypass = max(
                ALARM_ORDER.get(str(active_obs[nid].get("alarm_level", "RED")).upper(), 4)
                for nid in direct_bypass
            )
            final_level = ORDER_TO_ALARM[max(highest_bypass, 3)]
            return SlopeSpatialFusionResult(
                slope_alarm_level=final_level,
                corroborated_nodes=sorted(set(elevated_nodes + direct_bypass)),
                isolated_anomalies=[],
                archived_masked_nodes=archived_masked,
                direct_bypass_nodes=sorted(direct_bypass),
                kinematic_chain_status="DIRECT_LIFE_SAFETY_BYPASS",
                conflict_audit_log=conflict_log,
                tarp_action=TARP_ACTIONS[final_level],
            )

        # 2. Multi-Node Corroborated High Alert (or single high + neighbor elevated / heavy rain)
        if len(high_nodes) >= 2 or (len(high_nodes) == 1 and (len(elevated_nodes) >= 2 or rain_active)):
            highest_ord = max(
                ALARM_ORDER.get(str(active_obs[nid].get("alarm_level", "ORANGE")).upper(), 3)
                for nid in high_nodes
            )
            # CSIRO Consequence Domain guard: LOW-consequence unmanned zone needs crown-to-toe chain for RED
            all_low_conseq = all(
                self.nodes.get(nid, SlopeNodeTopologyMeta(node_id=nid)).consequence == "LOW"
                for nid in high_nodes
            )
            chain_complete = ("CROWN" in active_zones and ("MID" in active_zones or "TOE" in active_zones))
            if highest_ord == 4 and all_low_conseq and not chain_complete:
                highest_ord = 3
                conflict_log.append(
                    {
                        "type": "CONSEQUENCE_DOMAIN_MODERATION",
                        "action": "MODERATED_LOW_CONSEQUENCE_TO_ORANGE",
                        "detail": f"active_zones={sorted(active_zones)}",
                    }
                )
            final_level = ORDER_TO_ALARM[highest_ord]
            chain_str = "CROWN_TO_TOE_LINKED" if chain_complete else "MULTI_POINT_CORROBORATED"
            return SlopeSpatialFusionResult(
                slope_alarm_level=final_level,
                corroborated_nodes=sorted(elevated_nodes),
                isolated_anomalies=[],
                archived_masked_nodes=archived_masked,
                direct_bypass_nodes=[],
                kinematic_chain_status=chain_str,
                conflict_audit_log=conflict_log,
                tarp_action=TARP_ACTIONS[final_level],
            )

        # 3. Isolated Single-Node Non-Extreme High Spike -> Downgrade to YELLOW Ops Verification
        if len(high_nodes) == 1 and len(elevated_nodes) == 1 and not rain_active:
            iso_id = high_nodes[0]
            reported_lvl = str(active_obs[iso_id].get("alarm_level", "ORANGE")).upper()
            conflict_log.append(
                {
                    "type": "SCALE_SENSOR_CONFLICT",
                    "node_id": iso_id,
                    "reported": reported_lvl,
                    "action": "DOWNGRADED_TO_OPS_CHECK_YELLOW",
                }
            )
            return SlopeSpatialFusionResult(
                slope_alarm_level="YELLOW",
                corroborated_nodes=[],
                isolated_anomalies=[iso_id],
                archived_masked_nodes=archived_masked,
                direct_bypass_nodes=[],
                kinematic_chain_status="ISOLATED_SINGLE_POINT_CONFLICT",
                conflict_audit_log=conflict_log,
                tarp_action=TARP_ACTIONS["YELLOW"],
            )

        # 4. Routine Yellow / Blue / Normal
        if elevated_nodes:
            final_level = "YELLOW"
            chain_str = "LOCAL_ELEVATED"
        elif blue_nodes:
            final_level = "BLUE"
            chain_str = "MILD_CREEP"
        else:
            final_level = "NORMAL"
            chain_str = "QUIESCENT"

        return SlopeSpatialFusionResult(
            slope_alarm_level=final_level,
            corroborated_nodes=sorted(elevated_nodes or blue_nodes),
            isolated_anomalies=[],
            archived_masked_nodes=archived_masked,
            direct_bypass_nodes=[],
            kinematic_chain_status=chain_str,
            conflict_audit_log=conflict_log,
            tarp_action=TARP_ACTIONS[final_level],
        )
