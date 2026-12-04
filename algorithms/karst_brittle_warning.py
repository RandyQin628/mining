"""
Layer-3 Cloud Engine C2: Karst Mining-Induced Brittle Hard-Rock Dual-Factor Warning Model
=========================================================================================
Designed for steep limestone/sandstone caprock slopes above underground coal seams in Guizhou/Sichuan:
  - Brittle rock-bridge shearing often exhibits tiny macroscopic creep (`2..8 mm/d`) right up to collapse,
    making pure displacement Tangent-Angle late.
  - Consumes the frozen V1.1 protocol `ms_event_cnt` (natural micro-seismic fracture count AFTER gateway
    multi-node blast veto) coupled with monotonic micro-crack opening rate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass
class KarstBrittleConfig:
    baseline_window_len: int = 12
    min_bg_rate_per_win: float = 1.5        # Minimum noise floor (events/window) to prevent 0-div
    orange_ms_surge_ratio: float = 5.0      # >= 5x background micro-fracture surge
    red_ms_surge_ratio: float = 10.0        # >= 10x background micro-fracture surge
    min_monotonic_disp_mm: float = 1.5      # Minimum cumulative crack opening to confirm active tension
    min_micro_vel_mm_d: float = 2.0         # Minimum positive opening rate (even 2-5 mm/d suffices w/ MS swarm!)
    confirm_windows: int = 2                # Consecutive swarm windows required to cross-trigger


@dataclass
class KarstWarningResult:
    epoch_s: float
    crack_disp_mm: float
    net_opening_mm: float
    crack_vel_mm_d: float
    ms_event_cnt: int
    bg_ms_rate: float
    ms_surge_ratio: float
    alarm_level: str
    trigger_reason: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "epoch_s": self.epoch_s,
            "crack_disp_mm": round(self.crack_disp_mm, 2),
            "net_opening_mm": round(self.net_opening_mm, 2),
            "crack_vel_mm_d": round(self.crack_vel_mm_d, 2),
            "ms_event_cnt": self.ms_event_cnt,
            "bg_ms_rate": round(self.bg_ms_rate, 2),
            "ms_surge_ratio": round(self.ms_surge_ratio, 2),
            "alarm_level": self.alarm_level,
            "trigger_reason": self.trigger_reason,
        }


class KarstBrittleWarningEngine:
    """Dual-factor brittle rock-bridge fracture warning engine."""

    def __init__(self, cfg: Optional[KarstBrittleConfig] = None) -> None:
        self.cfg = cfg or KarstBrittleConfig()
        self.init_disp_mm: Optional[float] = None
        self.bg_ms_history: List[int] = []
        self.consec_orange_swarms: int = 0
        self.consec_red_swarms: int = 0

    def step(
        self,
        epoch_s: float,
        crack_disp_mm: float,
        crack_vel_mm_d: float,
        ms_event_cnt: int,
        is_confirmed_blast: bool = False,
    ) -> KarstWarningResult:
        if self.init_disp_mm is None:
            self.init_disp_mm = crack_disp_mm

        net_opening = max(0.0, crack_disp_mm - self.init_disp_mm)

        # Confirmed mine blasts are VETOED before feeding rock-fracture swarm statistics!
        if is_confirmed_blast:
            bg_now = max(self.cfg.min_bg_rate_per_win, self._median_bg())
            return KarstWarningResult(
                epoch_s=epoch_s,
                crack_disp_mm=crack_disp_mm,
                net_opening_mm=net_opening,
                crack_vel_mm_d=crack_vel_mm_d,
                ms_event_cnt=0,
                bg_ms_rate=bg_now,
                ms_surge_ratio=0.0,
                alarm_level="NORMAL",
                trigger_reason="Vetoed confirmed mine blast (excluded from micro-seismic swarm)",
            )

        bg_rate = max(self.cfg.min_bg_rate_per_win, self._median_bg())
        surge_ratio = float(ms_event_cnt) / bg_rate

        # Only update quiet background buffer when not inside a micro-seismic fracture swarm
        if surge_ratio < 3.0:
            self.bg_ms_history.append(ms_event_cnt)
            if len(self.bg_ms_history) > self.cfg.baseline_window_len:
                self.bg_ms_history.pop(0)

        active_tension = (
            net_opening >= self.cfg.min_monotonic_disp_mm
            and crack_vel_mm_d >= self.cfg.min_micro_vel_mm_d
        )

        if active_tension and surge_ratio >= self.cfg.red_ms_surge_ratio:
            self.consec_red_swarms += 1
            self.consec_orange_swarms += 1
        elif active_tension and surge_ratio >= self.cfg.orange_ms_surge_ratio:
            self.consec_orange_swarms += 1
            self.consec_red_swarms = 0
        else:
            self.consec_orange_swarms = 0
            self.consec_red_swarms = 0

        if self.consec_red_swarms >= self.cfg.confirm_windows:
            level = "RED"
            reason = (
                f"Brittle rock-bridge critical rupture: MS swarm {surge_ratio:.1f}x bg "
                f"+ opening {net_opening:.2f}mm ({crack_vel_mm_d:.1f}mm/d)"
            )
        elif self.consec_orange_swarms >= self.cfg.confirm_windows:
            level = "ORANGE"
            reason = (
                f"Brittle dual-factor precursor: MS swarm {surge_ratio:.1f}x bg "
                f"+ micro-opening {net_opening:.2f}mm ({crack_vel_mm_d:.1f}mm/d)"
            )
        elif surge_ratio >= self.cfg.orange_ms_surge_ratio:
            level = "YELLOW"
            reason = f"Elevated rock micro-fracturing ({surge_ratio:.1f}x bg) without macroscopic opening yet"
        else:
            level = "NORMAL"
            reason = "Stable caprock"

        return KarstWarningResult(
            epoch_s=epoch_s,
            crack_disp_mm=crack_disp_mm,
            net_opening_mm=net_opening,
            crack_vel_mm_d=crack_vel_mm_d,
            ms_event_cnt=ms_event_cnt,
            bg_ms_rate=bg_rate,
            ms_surge_ratio=surge_ratio,
            alarm_level=level,
            trigger_reason=reason,
        )

    def _median_bg(self) -> float:
        if not self.bg_ms_history:
            return self.cfg.min_bg_rate_per_win
        s = sorted(self.bg_ms_history)
        return float(s[len(s) // 2])
