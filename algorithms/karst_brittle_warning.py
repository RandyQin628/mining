"""
Layer-3 Cloud Engine C2 (V2.0): Karst Mining-Induced Brittle Hard-Rock Three-Factor Warning Model
=================================================================================================
Designed for steep limestone/sandstone caprock slopes above underground coal seams in Guizhou/Sichuan:
  1. Monotonic micro-crack opening (`net_opening >= 1.5 mm` & `vel >= 2.0 mm/d`)
  2. Natural micro-seismic fracture swarm (`ms_event_cnt` >= 5x / 10x background after gateway blast veto)
  3. 0.1 Hz rock-mass natural frequency `f0` dual-track thermal guard & rapid nocturnal bypass:
     - Single-factor slow degradation: `f0` drops >= 15% vs 7-day same-hour-of-day median AND persists
       across noon (>= 24 h) without thermal rebound -> YELLOW caution (0 false alarms on cold nights!).
     - Multi-factor rapid brittle bypass: `f0` drops >= 12% CONCURRENT with MS swarm (>= 5x bg) and
       monotonic micro-crack opening -> bypasses 24h wait immediately for ORANGE/RED consultation!
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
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

    # V2.0 Dual-Track natural frequency (f0) thermal guard & rapid nocturnal bypass parameters
    f0_slow_drop_pct: float = 15.0          # Single-factor irreversible drop threshold (%)
    f0_fast_bypass_drop_pct: float = 12.0   # Concurrent 3-factor rapid bypass drop threshold (%)
    f0_rebound_clear_pct: float = 8.0       # Thermal rebound recovery clears slow degradation timer
    f0_slow_hold_seconds: float = 24.0 * 3600.0  # Cross-noon 24 h persistence guard against night cooling
    hourly_f0_cap: int = 14                 # Rolling per-hour-of-day baseline depth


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
    # V2.0 natural frequency (f0) dual-track fields
    dom_freq_hz: Optional[float] = None
    f0_baseline_hz: Optional[float] = None
    f0_drop_pct: float = 0.0
    f0_sustained_hours: float = 0.0
    multifactor_bypass_active: bool = False
    _expert_internal_only: Dict[str, Optional[float]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, object]:
        """Legal-safe public dict for mine view (zero countdown or internal expert metrics)."""
        return {
            "epoch_s": self.epoch_s,
            "crack_disp_mm": round(self.crack_disp_mm, 2),
            "net_opening_mm": round(self.net_opening_mm, 2),
            "crack_vel_mm_d": round(self.crack_vel_mm_d, 2),
            "ms_event_cnt": self.ms_event_cnt,
            "bg_ms_rate": round(self.bg_ms_rate, 2),
            "ms_surge_ratio": round(self.ms_surge_ratio, 2),
            "dom_freq_hz": round(self.dom_freq_hz, 2) if self.dom_freq_hz is not None else None,
            "f0_baseline_hz": round(self.f0_baseline_hz, 2) if self.f0_baseline_hz is not None else None,
            "f0_drop_pct": round(self.f0_drop_pct, 2),
            "f0_sustained_hours": round(self.f0_sustained_hours, 2),
            "multifactor_bypass_active": self.multifactor_bypass_active,
            "alarm_level": self.alarm_level,
            "trigger_reason": self.trigger_reason,
        }

    def to_expert_review_dict(self) -> Dict[str, object]:
        """Expert internal view adding ETH/ISTerre auxiliary |df0(%)| * V cross-index."""
        base = self.to_dict()
        base["expert_karst_diag"] = dict(self._expert_internal_only)
        return base


def _median_list(vals: List[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    m = len(s) // 2
    if len(s) % 2 == 1:
        return float(s[m])
    return 0.5 * (float(s[m - 1]) + float(s[m]))


class KarstBrittleWarningEngine:
    """Three-factor brittle rock-bridge fracture warning engine with dual-track f0 thermal protection."""

    def __init__(self, cfg: Optional[KarstBrittleConfig] = None) -> None:
        self.cfg = cfg or KarstBrittleConfig()
        self.init_disp_mm: Optional[float] = None
        self.bg_ms_history: List[int] = []
        self.consec_orange_swarms: int = 0
        self.consec_red_swarms: int = 0

        # Per-hour-of-day (0..23) 7-day rolling f0 median baselines + slow degradation timer
        self.hourly_f0_hist: Dict[int, List[float]] = {h: [] for h in range(24)}
        self.all_f0_hist: List[float] = []
        self.f0_degraded_since_epoch: Optional[float] = None

    def step(
        self,
        epoch_s: float,
        crack_disp_mm: float,
        crack_vel_mm_d: float,
        ms_event_cnt: int,
        is_confirmed_blast: bool = False,
        dom_freq_hz: Optional[float] = None,
    ) -> KarstWarningResult:
        if not (math.isfinite(float(epoch_s)) and math.isfinite(float(crack_disp_mm))):
            bg_now = max(self.cfg.min_bg_rate_per_win, self._median_bg())
            return KarstWarningResult(
                epoch_s=0.0,
                crack_disp_mm=self.init_disp_mm or 0.0,
                net_opening_mm=0.0,
                crack_vel_mm_d=0.0,
                ms_event_cnt=0,
                bg_ms_rate=bg_now,
                ms_surge_ratio=0.0,
                alarm_level="NORMAL",
                trigger_reason="Rejected non-finite observation (NaN/Inf guard)",
            )
        if not math.isfinite(float(crack_vel_mm_d)):
            crack_vel_mm_d = 0.0
        if dom_freq_hz is not None and not math.isfinite(float(dom_freq_hz)):
            dom_freq_hz = None
        ms_event_cnt = max(0, int(ms_event_cnt))

        if self.init_disp_mm is None:
            self.init_disp_mm = crack_disp_mm

        net_opening = max(0.0, crack_disp_mm - self.init_disp_mm)

        # Confirmed mine blasts are VETOED before feeding rock-fracture swarm or f0 statistics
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
                trigger_reason="Vetoed confirmed mine blast (excluded from micro-seismic swarm & f0)",
            )

        bg_rate = max(self.cfg.min_bg_rate_per_win, self._median_bg())
        surge_ratio = float(ms_event_cnt) / bg_rate

        # Only update quiet background MS buffer when not inside a fracture swarm
        if surge_ratio < 3.0:
            self.bg_ms_history.append(ms_event_cnt)
            if len(self.bg_ms_history) > self.cfg.baseline_window_len:
                self.bg_ms_history.pop(0)

        # Evaluate 0.1 Hz natural frequency f0 (ignore None or 0.0 quiet-gate rejected sentinel)
        f0_valid = (dom_freq_hz is not None) and (dom_freq_hz > 0.05)
        f0_base: Optional[float] = None
        f0_drop_pct = 0.0
        f0_sustained_h = 0.0

        if f0_valid and dom_freq_hz is not None:
            hod = int(epoch_s // 3600) % 24
            hod_buf = self.hourly_f0_hist[hod]
            if len(hod_buf) >= 2:
                f0_base = _median_list(hod_buf)
            elif self.all_f0_hist:
                f0_base = _median_list(self.all_f0_hist)
            else:
                f0_base = dom_freq_hz

            if f0_base > 0.1:
                f0_drop_pct = max(0.0, ((f0_base - dom_freq_hz) / f0_base) * 100.0)

            # Only learn healthy baseline when f0 is not degraded and no MS swarm is active
            if f0_drop_pct < self.cfg.f0_rebound_clear_pct and surge_ratio < 3.0:
                hod_buf.append(dom_freq_hz)
                if len(hod_buf) > self.cfg.hourly_f0_cap:
                    hod_buf.pop(0)
                self.all_f0_hist.append(dom_freq_hz)
                if len(self.all_f0_hist) > 168:
                    self.all_f0_hist.pop(0)

            # Track cross-noon 24h non-rebounding slow degradation timer
            if f0_drop_pct >= self.cfg.f0_slow_drop_pct:
                if self.f0_degraded_since_epoch is None:
                    self.f0_degraded_since_epoch = epoch_s
                f0_sustained_h = max(0.0, (epoch_s - self.f0_degraded_since_epoch) / 3600.0)
            elif f0_drop_pct < self.cfg.f0_rebound_clear_pct:
                self.f0_degraded_since_epoch = None
                f0_sustained_h = 0.0
            elif self.f0_degraded_since_epoch is not None:
                f0_sustained_h = max(0.0, (epoch_s - self.f0_degraded_since_epoch) / 3600.0)

        active_tension = (
            net_opening >= self.cfg.min_monotonic_disp_mm
            and crack_vel_mm_d >= self.cfg.min_micro_vel_mm_d
        )

        # Track 2: Multi-factor rapid nocturnal brittle bypass (skips 24h wait!)
        multifactor_bypass = (
            f0_valid
            and f0_drop_pct >= self.cfg.f0_fast_bypass_drop_pct
            and active_tension
            and surge_ratio >= self.cfg.orange_ms_surge_ratio
        )

        if active_tension and (
            surge_ratio >= self.cfg.red_ms_surge_ratio
            or (multifactor_bypass and (surge_ratio >= 8.0 or f0_drop_pct >= 15.0))
        ):
            self.consec_red_swarms += 1
            self.consec_orange_swarms += 1
        elif active_tension and (surge_ratio >= self.cfg.orange_ms_surge_ratio or multifactor_bypass):
            self.consec_orange_swarms += 1
            self.consec_red_swarms = 0
        else:
            self.consec_orange_swarms = 0
            self.consec_red_swarms = 0

        # Track 1: Single-factor slow irreversible f0 degradation (>= 15% across >= 24h non-rebound)
        sustained_24h_f0_drop = (
            self.f0_degraded_since_epoch is not None
            and (epoch_s - self.f0_degraded_since_epoch) >= self.cfg.f0_slow_hold_seconds
        )

        if self.consec_red_swarms >= self.cfg.confirm_windows:
            level = "RED"
            if multifactor_bypass:
                reason = (
                    f"Brittle 3-factor rapid bypass RED: f0 drop -{f0_drop_pct:.1f}% + "
                    f"MS swarm {surge_ratio:.1f}x bg + opening {net_opening:.2f}mm ({crack_vel_mm_d:.1f}mm/d)"
                )
            else:
                reason = (
                    f"Brittle rock-bridge critical rupture: MS swarm {surge_ratio:.1f}x bg "
                    f"+ opening {net_opening:.2f}mm ({crack_vel_mm_d:.1f}mm/d)"
                )
        elif self.consec_orange_swarms >= self.cfg.confirm_windows:
            level = "ORANGE"
            if multifactor_bypass:
                reason = (
                    f"Brittle 3-factor rapid bypass ORANGE: f0 drop -{f0_drop_pct:.1f}% + "
                    f"MS swarm {surge_ratio:.1f}x bg + micro-opening {net_opening:.2f}mm ({crack_vel_mm_d:.1f}mm/d)"
                )
            else:
                reason = (
                    f"Brittle dual-factor precursor: MS swarm {surge_ratio:.1f}x bg "
                    f"+ micro-opening {net_opening:.2f}mm ({crack_vel_mm_d:.1f}mm/d)"
                )
        elif surge_ratio >= self.cfg.orange_ms_surge_ratio:
            level = "YELLOW"
            reason = f"Elevated rock micro-fracturing ({surge_ratio:.1f}x bg) without macroscopic opening yet"
        elif sustained_24h_f0_drop:
            level = "YELLOW"
            reason = (
                f"Irreversible rock f0 degradation (-{f0_drop_pct:.1f}% vs 7d same-hour median "
                f"persisting {f0_sustained_h:.1f}h >= 24h without thermal rebound)"
            )
        else:
            level = "NORMAL"
            reason = "Stable caprock"

        # ETH/ISTerre auxiliary cross-index |df0(%)| * V (cm/day) for internal expert review
        df0_x_vel = round(f0_drop_pct * max(0.0, crack_vel_mm_d / 10.0), 4)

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
            dom_freq_hz=dom_freq_hz if f0_valid else None,
            f0_baseline_hz=f0_base,
            f0_drop_pct=f0_drop_pct,
            f0_sustained_hours=f0_sustained_h,
            multifactor_bypass_active=multifactor_bypass,
            _expert_internal_only={"df0_x_vel_index_pct_cm_d": df0_x_vel},
        )

    def _median_bg(self) -> float:
        if not self.bg_ms_history:
            return self.cfg.min_bg_rate_per_win
        s = sorted(self.bg_ms_history)
        return float(s[len(s) // 2])
