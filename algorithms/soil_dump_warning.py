"""
Layer-3 Cloud Engine C1: Soil / Fractured Rock-Soil / Waste Dump Slope Process Warning Model
============================================================================================
Deterministic white-box geotechnical warning engine implementing:
  1. Holt Double Exponential Smoothing (strips diurnal thermal wire drift & sensor micro-jitter)
  2. SKLGP Improved Tangent Angle T(t) = arctan(v(t) / max(v_const, v_min))
     - HARD GUARD #1: `v_eff = max(v_const, v_min_mm_d)` prevents division-by-near-zero explosion!
     - HARD GUARD #2: Cumulative net displacement `< min_activation_disp_mm` strictly locks out
       Tangent-Angle Orange/Red escalation (prevents millimeter thermal expansion false evacuation)!
  3. Antecedent Effective Rainfall R_e = sum(alpha^k * R_k) dynamic threshold tightening
  4. Fast-attack (2 frames) / Slow-decay (30-60 min hold) hysteresis state machine
  5. Legal Firewall: Fukuzono Inverse Velocity (1/v) convergence diagnostics are strictly isolated
     inside `_expert_internal_only` and stripped from all mine-facing outputs!
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


WARN_LEVEL_ORDER = {
    "NORMAL": 0,
    "BLUE": 1,
    "YELLOW": 2,
    "ORANGE": 3,
    "RED": 4,
}
ORDER_TO_WARN_LEVEL = {v: k for k, v in WARN_LEVEL_ORDER.items()}


@dataclass
class SoilDumpModelConfig:
    # Holt double exponential smoothing weights
    holt_alpha: float = 0.45
    holt_beta: float = 0.25

    # Hard Constraint #3: Anti-divide-by-zero & minimum cumulative displacement gate!
    v_min_mm_d: float = 1.0                 # Floor on v_const (0.5 .. 2.0 mm/d)
    min_activation_disp_mm: float = 10.0    # Net displacement required before Orange/Red T-angle unlocks!

    # Baseline SKLGP Tangent Angle thresholds (degrees)
    t_blue_deg: float = 45.0
    t_yellow_deg: float = 70.0
    t_orange_deg: float = 80.0
    t_red_deg: float = 85.0

    # Absolute extreme velocity backstop (e.g. Panjiang Hengpu 526..987 mm/d)
    vel_orange_backstop_mm_d: float = 200.0
    vel_red_backstop_mm_d: float = 500.0

    # Antecedent rainfall coupling (LPTIM1 0.2mm rain gauge)
    rain_decay_alpha: float = 0.80
    rain_1h_heavy_mm: float = 15.0
    rain_re_heavy_mm: float = 50.0
    rain_tighten_deg: float = 5.0           # Shifts Yellow/Orange thresholds earlier by 5 deg in heavy rain

    # Fast-attack / slow-decay hysteresis
    attack_confirm_frames: int = 2
    decay_hold_seconds: float = 1800.0      # 30 minutes minimum hold before stepping down


@dataclass
class SoilWarningResult:
    epoch_s: float
    raw_disp_mm: float
    net_disp_mm: float
    smoothed_disp_mm: float
    smoothed_vel_mm_d: float
    accel_mm_d2: float
    v_const_eff_mm_d: float
    tangent_angle_deg: float
    effective_rain_mm: float
    alarm_level: str
    sampling_tier_s: int
    gated_by_min_disp: bool
    trigger_reason: str
    _expert_internal_only: Dict[str, Optional[float]] = field(default_factory=dict)

    def to_mine_public_dict(self) -> Dict[str, object]:
        """
        Legal-safe serializer for Mine Console & KuangAn-59 / DZ/T 0450 reports:
        NEVER exposes raw Fukuzono failure countdown hours (`est_hours_to_instability`)!
        """
        return {
            "epoch_s": self.epoch_s,
            "raw_disp_mm": round(self.raw_disp_mm, 2),
            "net_disp_mm": round(self.net_disp_mm, 2),
            "smoothed_disp_mm": round(self.smoothed_disp_mm, 2),
            "velocity_mm_d": round(self.smoothed_vel_mm_d, 2),
            "accel_mm_d2": round(self.accel_mm_d2, 2),
            "v_const_eff_mm_d": round(self.v_const_eff_mm_d, 2),
            "tangent_angle_deg": round(self.tangent_angle_deg, 2),
            "effective_rain_mm": round(self.effective_rain_mm, 2),
            "alarm_level": self.alarm_level,
            "sampling_tier_s": self.sampling_tier_s,
            "gated_by_min_disp": self.gated_by_min_disp,
            "trigger_reason": self.trigger_reason,
        }

    def to_expert_review_dict(self) -> Dict[str, object]:
        """Internal geological engineer workbench view (includes 1/v convergence diagnostics)."""
        base = self.to_mine_public_dict()
        base["expert_internal_1v_diag"] = dict(self._expert_internal_only)
        return base


class SoilDumpWarningEngine:
    """Stateful per-sensor process warning engine for soil/fractured-rock slopes & waste dumps."""

    def __init__(self, cfg: Optional[SoilDumpModelConfig] = None) -> None:
        self.cfg = cfg or SoilDumpModelConfig()
        self.initial_disp_mm: Optional[float] = None
        self.prev_epoch_s: Optional[float] = None
        self.level_s: float = 0.0
        self.trend_v_mm_d: float = 0.0
        self.prev_v_mm_d: float = 0.0

        # Auto-calibrated constant-creep baseline buffer
        self.creep_vel_samples: List[float] = []
        self.v_const_calibrated: float = self.cfg.v_min_mm_d

        # Hysteresis state
        self.current_level_ord: int = 0
        self.pending_up_ord: int = 0
        self.pending_up_cnt: int = 0
        self.last_high_epoch_s: float = 0.0

        # Internal 1/v buffer [(time_hours, inv_vel_d_per_mm)]
        self._inv_vel_Window: List[Tuple[float, float]] = []
        self._t0_epoch_s: Optional[float] = None

    def compute_effective_rainfall(self, daily_rain_history_mm: List[float]) -> float:
        """R_e = sum_{k=0..N-1} alpha^k * R_k (index 0 = today/latest 24h)."""
        r_e = 0.0
        for k, r_mm in enumerate(daily_rain_history_mm[:8]):
            r_e += (self.cfg.rain_decay_alpha ** k) * max(0.0, r_mm)
        return r_e

    def _compute_internal_fukuzono_diag(self, epoch_s: float, vel_mm_d: float, t_deg: float) -> Dict[str, Optional[float]]:
        """Internal-only Fukuzono (1985) 1/v linear trend diagnostics (NEVER shown to mine operator)."""
        if self._t0_epoch_s is None:
            self._t0_epoch_s = epoch_s

        if t_deg >= 75.0 and vel_mm_d > 5.0:
            t_hr = (epoch_s - self._t0_epoch_s) / 3600.0
            self._inv_vel_Window.append((t_hr, 1.0 / vel_mm_d))
            if len(self._inv_vel_Window) > 12:
                self._inv_vel_Window.pop(0)

        if len(self._inv_vel_Window) < 4:
            return {"inv_v_d_per_mm": round(1.0 / vel_mm_d, 5) if vel_mm_d > 1.0 else None, "slope_1v": None, "r2": None}

        xs = [p[0] for p in self._inv_vel_Window]
        ys = [p[1] for p in self._inv_vel_Window]
        mx = sum(xs) / len(xs)
        my = sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        if sxx < 1e-9:
            return {"inv_v_d_per_mm": round(ys[-1], 5), "slope_1v": None, "r2": None}

        sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        syy = sum((y - my) ** 2 for y in ys)
        slope = sxy / sxx
        r2 = (sxy * sxy) / (sxx * syy) if syy > 1e-12 else 0.0
        return {
            "inv_v_d_per_mm": round(ys[-1], 6),
            "slope_1v": round(slope, 6),
            "r2": round(r2, 4),
            "converging_warning": bool(slope < -1e-4 and r2 >= 0.80),
        }

    def step(
        self,
        epoch_s: float,
        disp_mm: float,
        rain_1h_mm: float = 0.0,
        daily_rain_history_mm: Optional[List[float]] = None,
        blast_step_offset_mm: float = 0.0,
    ) -> SoilWarningResult:
        """
        Ingest one displacement observation (with gateway `blast_step_offset_mm` optionally subtracted
        for kinematic rate & tangent angle evaluation while keeping total displacement transparent).
        """
        eff_disp_for_kinematics = disp_mm - blast_step_offset_mm

        if self.initial_disp_mm is None or self.prev_epoch_s is None:
            self.initial_disp_mm = eff_disp_for_kinematics
            self.prev_epoch_s = epoch_s
            self.level_s = eff_disp_for_kinematics
            self.trend_v_mm_d = 0.0
            self.prev_v_mm_d = 0.0
            self.last_high_epoch_s = epoch_s
            return SoilWarningResult(
                epoch_s=epoch_s,
                raw_disp_mm=disp_mm,
                net_disp_mm=0.0,
                smoothed_disp_mm=disp_mm,
                smoothed_vel_mm_d=0.0,
                accel_mm_d2=0.0,
                v_const_eff_mm_d=max(self.v_const_calibrated, self.cfg.v_min_mm_d),
                tangent_angle_deg=0.0,
                effective_rain_mm=self.compute_effective_rainfall(daily_rain_history_mm or []),
                alarm_level="NORMAL",
                sampling_tier_s=1800,
                gated_by_min_disp=False,
                trigger_reason="Initialized baseline",
                _expert_internal_only={"inv_v_d_per_mm": None, "slope_1v": None, "r2": None},
            )

        dt_days = max((epoch_s - self.prev_epoch_s) / 86400.0, 1.0 / 86400.0)
        self.prev_epoch_s = epoch_s

        # 1. Time-normalized Holt Double Exponential Smoothing
        prev_s = self.level_s
        pred_s = prev_s + self.trend_v_mm_d * dt_days
        self.level_s = self.cfg.holt_alpha * eff_disp_for_kinematics + (1.0 - self.cfg.holt_alpha) * pred_s
        inst_v_mm_d = (self.level_s - prev_s) / dt_days
        self.trend_v_mm_d = self.cfg.holt_beta * inst_v_mm_d + (1.0 - self.cfg.holt_beta) * self.trend_v_mm_d

        pos_vel_mm_d = max(0.0, self.trend_v_mm_d)
        accel_mm_d2 = (pos_vel_mm_d - self.prev_v_mm_d) / dt_days
        self.prev_v_mm_d = pos_vel_mm_d

        net_disp_mm = max(0.0, self.level_s - self.initial_disp_mm)

        # 2. Auto-calibrate constant-rate creep velocity during steady non-accelerating regime
        #    WITH HARD FLOOR `v_min_mm_d` (prevents 0.02 mm/d denominator explosion!)
        if 0.2 <= pos_vel_mm_d <= 25.0 and abs(accel_mm_d2) < 50.0 and self.current_level_ord <= 1:
            self.creep_vel_samples.append(pos_vel_mm_d)
            if len(self.creep_vel_samples) > 48:
                self.creep_vel_samples.pop(0)
            if len(self.creep_vel_samples) >= 4:
                sorted_v = sorted(self.creep_vel_samples)
                self.v_const_calibrated = sorted_v[len(sorted_v) // 2]

        v_const_eff = max(self.v_const_calibrated, self.cfg.v_min_mm_d)

        # 3. SKLGP Improved Tangent Angle T (degrees)
        t_deg = math.degrees(math.atan(pos_vel_mm_d / v_const_eff))

        # 4. Antecedent Rainfall Threshold Tightening
        r_e = self.compute_effective_rainfall(daily_rain_history_mm or [])
        rain_active = (rain_1h_mm >= self.cfg.rain_1h_heavy_mm) or (r_e >= self.cfg.rain_re_heavy_mm)
        shift_deg = self.cfg.rain_tighten_deg if rain_active else 0.0

        th_blue = self.cfg.t_blue_deg
        th_yellow = self.cfg.t_yellow_deg - shift_deg
        th_orange = self.cfg.t_orange_deg - shift_deg
        th_red = self.cfg.t_red_deg

        # 5. Evaluate Raw Candidate Level
        cand_ord = 0
        reason = "Steady state"
        if (t_deg >= th_red and accel_mm_d2 >= 0.0) or pos_vel_mm_d >= self.cfg.vel_red_backstop_mm_d:
            cand_ord = 4
            reason = f"Critical tertiary acceleration (T={t_deg:.1f}deg >= {th_red:.1f}deg, v={pos_vel_mm_d:.1f}mm/d)"
        elif t_deg >= th_orange or pos_vel_mm_d >= self.cfg.vel_orange_backstop_mm_d:
            cand_ord = 3
            reason = f"Medium acceleration (T={t_deg:.1f}deg >= {th_orange:.1f}deg, rain_shift={shift_deg:.0f}deg)"
        elif t_deg >= th_yellow:
            cand_ord = 2
            reason = f"Onset acceleration (T={t_deg:.1f}deg >= {th_yellow:.1f}deg)"
        elif t_deg >= th_blue:
            cand_ord = 1
            reason = f"Constant-rate creep (T={t_deg:.1f}deg >= {th_blue:.1f}deg)"

        # 6. HARD GUARD #2: Minimum Cumulative Net Displacement Gate (`min_activation_disp_mm`)
        gated_by_disp = False
        if cand_ord >= 3 and net_disp_mm < self.cfg.min_activation_disp_mm:
            cand_ord = 2  # Clamp at YELLOW until net cumulative displacement crosses threshold!
            gated_by_disp = True
            reason = (
                f"Clamped at YELLOW: T={t_deg:.1f}deg high, but net_disp={net_disp_mm:.2f}mm "
                f"< activation gate {self.cfg.min_activation_disp_mm:.1f}mm"
            )

        # 7. Fast-Attack (2 frames) / Slow-Decay (30 min hold) Hysteresis
        if cand_ord > self.current_level_ord:
            if cand_ord == self.pending_up_ord:
                self.pending_up_cnt += 1
            else:
                self.pending_up_ord = cand_ord
                self.pending_up_cnt = 1

            # Immediate single-frame bypass ONLY if extreme backstop (>= 500 mm/d) AND net_disp >= gate
            bypass_confirm = (pos_vel_mm_d >= self.cfg.vel_red_backstop_mm_d and not gated_by_disp)
            if self.pending_up_cnt >= self.cfg.attack_confirm_frames or bypass_confirm:
                self.current_level_ord = cand_ord
                self.last_high_epoch_s = epoch_s
                self.pending_up_cnt = 0
        elif cand_ord == self.current_level_ord:
            self.pending_up_cnt = 0
            if cand_ord > 0:
                self.last_high_epoch_s = epoch_s
        else:
            self.pending_up_cnt = 0
            if (epoch_s - self.last_high_epoch_s) >= self.cfg.decay_hold_seconds:
                self.current_level_ord = max(cand_ord, self.current_level_ord - 1)
                self.last_high_epoch_s = epoch_s

        alarm_str = ORDER_TO_WARN_LEVEL[self.current_level_ord]
        tier_map = {"NORMAL": 1800, "BLUE": 600, "YELLOW": 300, "ORANGE": 60, "RED": 10}
        diag_1v = self._compute_internal_fukuzono_diag(epoch_s, pos_vel_mm_d, t_deg)

        return SoilWarningResult(
            epoch_s=epoch_s,
            raw_disp_mm=disp_mm,
            net_disp_mm=net_disp_mm,
            smoothed_disp_mm=self.level_s + blast_step_offset_mm,
            smoothed_vel_mm_d=pos_vel_mm_d,
            accel_mm_d2=accel_mm_d2,
            v_const_eff_mm_d=v_const_eff,
            tangent_angle_deg=t_deg,
            effective_rain_mm=r_e,
            alarm_level=alarm_str,
            sampling_tier_s=tier_map[alarm_str],
            gated_by_min_disp=gated_by_disp,
            trigger_reason=reason,
            _expert_internal_only=diag_1v,
        )
