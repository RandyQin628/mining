"""
Layer-3 Cloud Engine C1 (V2.0): Soil / Fractured Rock-Soil / Waste Dump Slope Process Warning Model
===================================================================================================
100% Pure Python Standard Library (`math`, `dataclasses`, `typing`) white-box geotechnical engine:
  1. Continuous-time double exponential smoothing alpha(dt), beta(dt) + out-of-order 4G spooler replay
  2. Hardened SKLGP Improved Tangent Angle T(t) = arctan(v(t) / max(v_const, v_min)) + 10 mm net disp gate
  3. GroundProbe multi-window dimensionless Velocity Ratio (VR) + SKLGP 2025 Velocity Minimum (OOA) anchor
  4. 2D continuous rainfall tightening matrix kappa_rain(R_e, I_1h) in [0.85, 1.00]
  5. Waste-dump 3D GNSS vector dip angle theta_vec & toe uplift Delta-Z consolidation vs basal-shear filter
  6. Legal Firewall: OOA-anchored Huber (IRLS) + RANSAC 1/v with Trimble Infinity Eagerness clamp &
     brittle-concavity warning strictly isolated inside `_expert_internal_only` (zero mine countdowns!)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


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
    # Legacy Holt weights retained for config backward compatibility
    holt_alpha: float = 0.45
    holt_beta: float = 0.25

    # V2.0 Continuous-time physical smoothing constants (1800 s <-> 10 s cadence invariance)
    tau_s_seconds: float = 450.0
    tau_v_seconds: float = 600.0
    alpha_max: float = 0.75
    beta_max: float = 0.55

    # Hard Constraint #3: Anti-divide-by-zero & minimum cumulative displacement gate
    v_min_mm_d: float = 1.0                 # Floor on v_const (0.5 .. 2.0 mm/d)
    min_activation_disp_mm: float = 10.0    # Net displacement required before Orange/Red T-angle unlocks

    # Baseline SKLGP Tangent Angle thresholds (degrees)
    t_blue_deg: float = 45.0
    t_yellow_deg: float = 70.0
    t_orange_deg: float = 80.0
    t_red_deg: float = 85.0

    # GroundProbe dimensionless Velocity Ratio (VR) thresholds (post-linear-creep activation)
    vr_yellow_ratio: float = 1.35
    vr_orange_ratio: float = 1.65

    # Waste-dump 3D GNSS vector dip & toe-uplift discrimination
    consolidation_dip_deg: float = 60.0     # Vertical-dominated settlement (> 60 deg)
    basal_shear_dip_deg: float = 45.0       # Flattened horizontal shear (<= 45 deg)
    toe_uplift_orange_mm: float = 5.0       # Positive toe heave (+5 mm) -> basal shear slip

    # Absolute extreme velocity backstop (e.g. Panjiang Hengpu 526..987 mm/d)
    vel_orange_backstop_mm_d: float = 200.0
    vel_red_backstop_mm_d: float = 500.0

    # Antecedent rainfall coupling (LPTIM1 0.2mm rain gauge)
    rain_decay_alpha: float = 0.80
    rain_1h_heavy_mm: float = 15.0
    rain_re_heavy_mm: float = 50.0
    rain_tighten_deg: float = 5.0           # Legacy reference shift (superseded by continuous kappa_rain)

    # Fast-attack / slow-decay hysteresis
    attack_confirm_frames: int = 2
    decay_hold_seconds: float = 1800.0      # 30 minutes minimum hold before stepping down

    # Expert-only 1/v Trimble Infinity Eagerness zero-velocity clamp
    infinity_eagerness_floor_mm_d: float = 0.5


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
    _expert_internal_only: Dict[str, Any] = field(default_factory=dict)
    # V2.0 white-box kinematic fields
    vr_ratio: float = 1.0
    kappa_rain: float = 1.0
    vector_dip_deg: Optional[float] = None
    deformation_regime: str = "STEADY"
    ooa_detected: bool = False

    def to_mine_public_dict(self) -> Dict[str, object]:
        """
        Legal-safe serializer for Mine Console & KuangAn-59 / DZ/T 0450 reports:
        NEVER exposes raw Fukuzono 1/v diagnostics or failure countdown hours!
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
            "vr_ratio": round(self.vr_ratio, 3),
            "kappa_rain": round(self.kappa_rain, 3),
            "effective_rain_mm": round(self.effective_rain_mm, 2),
            "vector_dip_deg": round(self.vector_dip_deg, 1) if self.vector_dip_deg is not None else None,
            "deformation_regime": self.deformation_regime,
            "ooa_detected": self.ooa_detected,
            "alarm_level": self.alarm_level,
            "sampling_tier_s": self.sampling_tier_s,
            "gated_by_min_disp": self.gated_by_min_disp,
            "trigger_reason": self.trigger_reason,
        }

    def to_expert_review_dict(self) -> Dict[str, object]:
        """Internal geological engineer workbench view (`role=expert`, includes Huber+RANSAC 1/v)."""
        base = self.to_mine_public_dict()
        base["expert_internal_1v_diag"] = dict(self._expert_internal_only)
        return base


def _median_float(vals: List[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    m = len(s) // 2
    if len(s) % 2 == 1:
        return s[m]
    return 0.5 * (s[m - 1] + s[m])


def _weighted_ols(xs: List[float], ys: List[float], ws: List[float]) -> Tuple[float, float, float]:
    """Pure stdlib weighted linear regression returning (slope, intercept, weighted_r2)."""
    wsum = sum(ws)
    if wsum <= 1e-12:
        return 0.0, 0.0, 0.0
    mx = sum(w * x for w, x in zip(ws, xs)) / wsum
    my = sum(w * y for w, y in zip(ws, ys)) / wsum
    sxx = sum(w * ((x - mx) ** 2) for w, x in zip(ws, xs))
    if sxx <= 1e-12:
        return 0.0, my, 0.0
    sxy = sum(w * (x - mx) * (y - my) for w, x, y in zip(ws, xs, ys))
    syy = sum(w * ((y - my) ** 2) for w, y in zip(ws, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 1e-12 else 0.0
    return slope, intercept, min(1.0, max(0.0, r2))


def _fit_huber_irls(xs: List[float], ys: List[float], n_iter: int = 5) -> Tuple[float, float, float]:
    """Pure stdlib Iteratively Reweighted Least Squares (IRLS) with Huber loss."""
    n = len(xs)
    ws = [1.0] * n
    slope, intercept, r2 = _weighted_ols(xs, ys, ws)
    for _ in range(n_iter):
        resids = [abs(y - (slope * x + intercept)) for x, y in zip(xs, ys)]
        mad = 1.4826 * _median_float(resids)
        delta = max(1.345 * mad, 1e-5)
        ws = [1.0 if r <= delta else (delta / r) for r in resids]
        slope, intercept, r2 = _weighted_ols(xs, ys, ws)
    return slope, intercept, r2


def _fit_deterministic_ransac(xs: List[float], ys: List[float]) -> float:
    """Deterministic all-pairs 2-point RANSAC linear slope (exact for N <= 16, zero randomness)."""
    n = len(xs)
    if n < 2:
        return 0.0
    # Baseline residual scale from median absolute deviation around Huber fit
    h_slope, h_int, _ = _fit_huber_irls(xs, ys, n_iter=3)
    base_resids = [abs(y - (h_slope * x + h_int)) for x, y in zip(xs, ys)]
    tol = max(1.5 * 1.4826 * _median_float(base_resids), 1e-4)

    best_inliers: List[int] = []
    best_err = float("inf")
    for i in range(n):
        for j in range(i + 1, n):
            dx = xs[j] - xs[i]
            if abs(dx) < 1e-9:
                continue
            m = (ys[j] - ys[i]) / dx
            b = ys[i] - m * xs[i]
            inliers = []
            err_sum = 0.0
            for k in range(n):
                r = abs(ys[k] - (m * xs[k] + b))
                if r <= tol:
                    inliers.append(k)
                    err_sum += r
            if len(inliers) > len(best_inliers) or (len(inliers) == len(best_inliers) and err_sum < best_err):
                best_inliers = inliers
                best_err = err_sum

    if len(best_inliers) >= 2:
        ix = [xs[k] for k in best_inliers]
        iy = [ys[k] for k in best_inliers]
        slope, _, _ = _weighted_ols(ix, iy, [1.0] * len(ix))
        return slope
    return h_slope


class SoilDumpWarningEngine:
    """Stateful per-sensor V2.0 white-box process warning engine for soil/fractured-rock slopes & waste dumps."""

    def __init__(self, cfg: Optional[SoilDumpModelConfig] = None) -> None:
        self.cfg = cfg or SoilDumpModelConfig()
        self._obs_log: List[
            Tuple[float, float, float, List[float], float, Optional[Tuple[float, float, float]], Optional[float]]
        ] = []
        self._in_replay: bool = False
        self._reset_kinematic_state()

    def _reset_kinematic_state(self) -> None:
        self.initial_disp_mm: Optional[float] = None
        self.prev_epoch_s: Optional[float] = None
        self.level_s: float = 0.0
        self.trend_v_mm_d: float = 0.0
        self.prev_v_mm_d: float = 0.0
        self.prev_accel_mm_d2: float = 0.0

        # Auto-calibrated constant-creep baseline buffer
        self.creep_vel_samples: List[float] = []
        self.v_const_calibrated: float = self.cfg.v_min_mm_d

        # Multi-window kinematic history [(epoch_s, level_s, pos_vel_mm_d, accel_mm_d2)]
        self._kinematic_hist: List[Tuple[float, float, float, float]] = []

        # SKLGP 2025 Velocity Minimum Inflection (OOA) tracker
        self._pos_accel_consec: int = 0
        self.ooa_epoch_s: Optional[float] = None

        # Hysteresis state
        self.current_level_ord: int = 0
        self.pending_up_ord: int = 0
        self.pending_up_cnt: int = 0
        self.last_high_epoch_s: float = 0.0

        # Internal expert-only 1/v buffer [(time_hours, inv_vel_d_per_mm)]
        self._inv_vel_Window: List[Tuple[float, float]] = []
        self._t0_epoch_s: Optional[float] = None

    def compute_effective_rainfall(self, daily_rain_history_mm: List[float]) -> float:
        """R_e = sum_{k=0..N-1} alpha^k * R_k (index 0 = today/latest 24h)."""
        r_e = 0.0
        for k, r_mm in enumerate(daily_rain_history_mm[:8]):
            r_e += (self.cfg.rain_decay_alpha ** k) * max(0.0, r_mm)
        return r_e

    def compute_kappa_rain(self, r_e_mm: float, rain_1h_mm: float) -> float:
        """2D continuous rainfall tightening matrix kappa_rain(R_e, I_1h) in [0.85, 1.00]."""
        s_re = min(1.0, max(0.0, (r_e_mm - 15.0) / 55.0))
        s_i1 = min(1.0, max(0.0, (rain_1h_mm - 5.0) / 20.0))
        sev = min(1.0, max(s_re, s_i1, 0.6 * s_re + 0.6 * s_i1))
        return 1.0 - 0.15 * sev

    def _compute_internal_fukuzono_diag(
        self, epoch_s: float, vel_mm_d: float, t_deg: float
    ) -> Dict[str, Any]:
        """Internal-only (`role=expert`) OOA-anchored Huber + RANSAC 1/v diagnostics (NEVER shown to mine)."""
        if self._t0_epoch_s is None:
            self._t0_epoch_s = epoch_s

        # Trimble Infinity Eagerness zero-velocity clamp prevents 1/v -> infinity spikes
        v_clamped = max(vel_mm_d, self.cfg.infinity_eagerness_floor_mm_d)
        inv_v_now = 1.0 / v_clamped if vel_mm_d > self.cfg.infinity_eagerness_floor_mm_d else None

        if (t_deg >= 72.0 or self.ooa_epoch_s is not None) and vel_mm_d > 3.0:
            t_anchor = self.ooa_epoch_s if self.ooa_epoch_s is not None else self._t0_epoch_s
            t_hr = (epoch_s - t_anchor) / 3600.0
            self._inv_vel_Window.append((t_hr, 1.0 / v_clamped))
            if len(self._inv_vel_Window) > 16:
                self._inv_vel_Window.pop(0)

        concavity_note = "脆性岩体下凹型1/v存在偏晚乐观滞后偏差，仅供内部专家趋势研判，严禁作确定性坍塌时刻承诺"
        if len(self._inv_vel_Window) < 4:
            return {
                "inv_v_d_per_mm": round(inv_v_now, 6) if inv_v_now is not None else None,
                "slope_1v": None,
                "huber_slope_1v": None,
                "ransac_slope_1v": None,
                "r2": None,
                "ooa_anchored": self.ooa_epoch_s is not None,
                "brittle_concavity_warning": concavity_note,
            }

        xs = [p[0] for p in self._inv_vel_Window]
        ys = [p[1] for p in self._inv_vel_Window]
        if max(xs) - min(xs) < 1e-6:
            return {
                "inv_v_d_per_mm": round(ys[-1], 6),
                "slope_1v": None,
                "huber_slope_1v": None,
                "ransac_slope_1v": None,
                "r2": None,
                "ooa_anchored": self.ooa_epoch_s is not None,
                "brittle_concavity_warning": concavity_note,
            }

        huber_slope, _, huber_r2 = _fit_huber_irls(xs, ys, n_iter=5)
        ransac_slope = _fit_deterministic_ransac(xs, ys)
        return {
            "inv_v_d_per_mm": round(ys[-1], 6),
            "slope_1v": round(huber_slope, 6),
            "huber_slope_1v": round(huber_slope, 6),
            "ransac_slope_1v": round(ransac_slope, 6),
            "r2": round(huber_r2, 4),
            "converging_warning": bool(huber_slope < -1e-4 and huber_r2 >= 0.78),
            "ooa_anchored": self.ooa_epoch_s is not None,
            "brittle_concavity_warning": concavity_note,
        }

    def step(
        self,
        epoch_s: float,
        disp_mm: float,
        rain_1h_mm: float = 0.0,
        daily_rain_history_mm: Optional[List[float]] = None,
        blast_step_offset_mm: float = 0.0,
        gnss_3d_disp_mm: Optional[Tuple[float, float, float]] = None,
        toe_uplift_mm: Optional[float] = None,
    ) -> SoilWarningResult:
        """
        Ingest one displacement observation (with gateway `blast_step_offset_mm` optionally subtracted
        for kinematics, optional 3D GNSS vector `(dE, dN, dZ)` & `toe_uplift_mm` for waste-dump
        consolidation vs basal-shear discrimination, and automatic out-of-order replay sorting).
        """
        ep_f = float(epoch_s)
        d_f = float(disp_mm)
        if not (math.isfinite(ep_f) and math.isfinite(d_f)):
            safe_ep = self.prev_epoch_s if self.prev_epoch_s is not None else 0.0
            safe_d = self.level_s if self.level_s is not None else 0.0
            return SoilWarningResult(
                epoch_s=safe_ep,
                raw_disp_mm=safe_d,
                net_disp_mm=max(0.0, safe_d - (self.initial_disp_mm or safe_d)),
                smoothed_disp_mm=safe_d,
                smoothed_vel_mm_d=self.trend_v_mm_d,
                accel_mm_d2=0.0,
                v_const_eff_mm_d=max(self.v_const_calibrated, self.cfg.v_min_mm_d),
                tangent_angle_deg=0.0,
                effective_rain_mm=0.0,
                alarm_level="NORMAL",
                sampling_tier_s=1800,
                gated_by_min_disp=False,
                trigger_reason="Rejected non-finite observation (NaN/Inf guard)",
                _expert_internal_only={"inv_v_d_per_mm": None, "slope_1v": None, "r2": None},
                vr_ratio=1.0,
                kappa_rain=1.0,
                vector_dip_deg=None,
                deformation_regime="INVALID_NON_FINITE",
                ooa_detected=self.ooa_epoch_s is not None,
            )

        r1h_f = float(rain_1h_mm)
        if not math.isfinite(r1h_f) or r1h_f < 0.0:
            r1h_f = 0.0
        bs_f = float(blast_step_offset_mm)
        if not math.isfinite(bs_f):
            bs_f = 0.0
        rain_copy = [
            float(x) for x in (daily_rain_history_mm or [])
            if isinstance(x, (int, float)) and math.isfinite(float(x)) and float(x) >= 0.0
        ]
        safe_3d: Optional[Tuple[float, float, float]] = None
        if gnss_3d_disp_mm is not None and len(gnss_3d_disp_mm) == 3:
            vec = (float(gnss_3d_disp_mm[0]), float(gnss_3d_disp_mm[1]), float(gnss_3d_disp_mm[2]))
            if all(math.isfinite(v) for v in vec):
                safe_3d = vec
        safe_toe = float(toe_uplift_mm) if (toe_uplift_mm is not None and math.isfinite(float(toe_uplift_mm))) else None

        obs = (
            ep_f,
            d_f,
            r1h_f,
            rain_copy,
            bs_f,
            safe_3d,
            safe_toe,
        )

        # Out-of-order 4G spooler reconnect replay: chronologically sort & deterministically recompute!
        if not self._in_replay and self.prev_epoch_s is not None and epoch_s < self.prev_epoch_s:
            # Replace duplicate epoch if present, else append and sort by collect timestamp
            replaced = False
            for idx, existing in enumerate(self._obs_log):
                if abs(existing[0] - obs[0]) < 1e-6:
                    self._obs_log[idx] = obs
                    replaced = True
                    break
            if not replaced:
                self._obs_log.append(obs)
            self._obs_log.sort(key=lambda item: item[0])
            if len(self._obs_log) > 256:
                self._obs_log = self._obs_log[-256:]

            self._reset_kinematic_state()
            self._in_replay = True
            last_res: Optional[SoilWarningResult] = None
            try:
                for item in self._obs_log:
                    last_res = self._step_inorder(*item)
            finally:
                self._in_replay = False
            assert last_res is not None
            return last_res

        if not self._in_replay:
            self._obs_log.append(obs)
            if len(self._obs_log) > 256:
                self._obs_log.pop(0)

        return self._step_inorder(*obs)

    def _step_inorder(
        self,
        epoch_s: float,
        disp_mm: float,
        rain_1h_mm: float,
        daily_rain_history_mm: List[float],
        blast_step_offset_mm: float,
        gnss_3d_disp_mm: Optional[Tuple[float, float, float]],
        toe_uplift_mm: Optional[float],
    ) -> SoilWarningResult:
        eff_disp_for_kinematics = disp_mm - blast_step_offset_mm
        r_e = self.compute_effective_rainfall(daily_rain_history_mm)
        kappa_rain = self.compute_kappa_rain(r_e, rain_1h_mm)

        if self.initial_disp_mm is None or self.prev_epoch_s is None:
            self.initial_disp_mm = eff_disp_for_kinematics
            self.prev_epoch_s = epoch_s
            self.level_s = eff_disp_for_kinematics
            self.trend_v_mm_d = 0.0
            self.prev_v_mm_d = 0.0
            self.prev_accel_mm_d2 = 0.0
            self.last_high_epoch_s = epoch_s
            self._kinematic_hist.append((epoch_s, self.level_s, 0.0, 0.0))
            return SoilWarningResult(
                epoch_s=epoch_s,
                raw_disp_mm=disp_mm,
                net_disp_mm=0.0,
                smoothed_disp_mm=disp_mm,
                smoothed_vel_mm_d=0.0,
                accel_mm_d2=0.0,
                v_const_eff_mm_d=max(self.v_const_calibrated, self.cfg.v_min_mm_d),
                tangent_angle_deg=0.0,
                effective_rain_mm=r_e,
                alarm_level="NORMAL",
                sampling_tier_s=1800,
                gated_by_min_disp=False,
                trigger_reason="Initialized baseline",
                _expert_internal_only={"inv_v_d_per_mm": None, "slope_1v": None, "r2": None},
                vr_ratio=1.0,
                kappa_rain=kappa_rain,
                vector_dip_deg=None,
                deformation_regime="STEADY",
                ooa_detected=False,
            )

        dt_s = max(epoch_s - self.prev_epoch_s, 1.0)
        dt_days = dt_s / 86400.0
        self.prev_epoch_s = epoch_s

        # 1. Continuous-Time Double Exponential Smoothing alpha(dt), beta(dt)
        alpha_dt = min(self.cfg.alpha_max, 1.0 - math.exp(-dt_s / max(self.cfg.tau_s_seconds, 1.0)))
        beta_dt = min(self.cfg.beta_max, 1.0 - math.exp(-dt_s / max(self.cfg.tau_v_seconds, 1.0)))

        prev_s = self.level_s
        pred_s = prev_s + self.trend_v_mm_d * dt_days
        self.level_s = alpha_dt * eff_disp_for_kinematics + (1.0 - alpha_dt) * pred_s
        inst_v_mm_d = (self.level_s - prev_s) / dt_days
        self.trend_v_mm_d = beta_dt * inst_v_mm_d + (1.0 - beta_dt) * self.trend_v_mm_d

        pos_vel_mm_d = max(0.0, self.trend_v_mm_d)
        accel_mm_d2 = (pos_vel_mm_d - self.prev_v_mm_d) / dt_days
        self.prev_v_mm_d = pos_vel_mm_d

        net_disp_mm = max(0.0, self.level_s - self.initial_disp_mm)

        # 2. Auto-calibrate constant-rate creep velocity with hard floor `v_min_mm_d`
        if 0.2 <= pos_vel_mm_d <= 25.0 and abs(accel_mm_d2) < 50.0 and self.current_level_ord <= 1:
            self.creep_vel_samples.append(pos_vel_mm_d)
            if len(self.creep_vel_samples) > 48:
                self.creep_vel_samples.pop(0)
            if len(self.creep_vel_samples) >= 4:
                self.v_const_calibrated = _median_float(self.creep_vel_samples)

        v_const_eff = max(self.v_const_calibrated, self.cfg.v_min_mm_d)

        # 3. Record kinematic history, GroundProbe VR & SKLGP 2025 Velocity Minimum (OOA)
        self._kinematic_hist.append((epoch_s, self.level_s, pos_vel_mm_d, accel_mm_d2))
        if len(self._kinematic_hist) > 256:
            self._kinematic_hist.pop(0)

        vr_ratio = 1.0
        if net_disp_mm >= self.cfg.min_activation_disp_mm and pos_vel_mm_d >= 5.0:
            vr_ratio = pos_vel_mm_d / max(v_const_eff, self.cfg.v_min_mm_d)

        if accel_mm_d2 > 2.0 and pos_vel_mm_d > 1.2 * v_const_eff and net_disp_mm >= 5.0:
            self._pos_accel_consec += 1
            if self._pos_accel_consec >= 2 and self.ooa_epoch_s is None:
                self.ooa_epoch_s = epoch_s
        elif pos_vel_mm_d <= v_const_eff:
            self._pos_accel_consec = 0
            self.ooa_epoch_s = None
        else:
            self._pos_accel_consec = 0
        self.prev_accel_mm_d2 = accel_mm_d2

        # 4. SKLGP Improved Tangent Angle T (degrees) & 2D Continuous Rainfall Tightening
        t_deg = math.degrees(math.atan(pos_vel_mm_d / v_const_eff))

        th_blue = self.cfg.t_blue_deg
        th_yellow = self.cfg.t_yellow_deg * kappa_rain
        th_orange = self.cfg.t_orange_deg * kappa_rain
        th_red = self.cfg.t_red_deg

        # 5. Evaluate Raw Candidate Level (Tangent Angle + Velocity Ratio + Extreme Backstops)
        cand_ord = 0
        reason = "Steady state"
        if (t_deg >= th_red and accel_mm_d2 >= 0.0) or pos_vel_mm_d >= self.cfg.vel_red_backstop_mm_d:
            cand_ord = 4
            reason = f"Critical tertiary acceleration (T={t_deg:.1f}deg >= {th_red:.1f}deg, v={pos_vel_mm_d:.1f}mm/d)"
        elif (
            t_deg >= th_orange
            or pos_vel_mm_d >= self.cfg.vel_orange_backstop_mm_d
            or (vr_ratio >= self.cfg.vr_orange_ratio and t_deg >= th_yellow and accel_mm_d2 >= 0.0)
        ):
            cand_ord = 3
            reason = (
                f"Medium acceleration (T={t_deg:.1f}deg >= {th_orange:.1f}deg, "
                f"VR={vr_ratio:.2f}, kappa_rain={kappa_rain:.2f})"
            )
        elif t_deg >= th_yellow or (vr_ratio >= self.cfg.vr_yellow_ratio and accel_mm_d2 >= 0.0):
            cand_ord = 2
            reason = f"Onset acceleration (T={t_deg:.1f}deg >= {th_yellow:.1f}deg, VR={vr_ratio:.2f})"
        elif t_deg >= th_blue:
            cand_ord = 1
            reason = f"Constant-rate creep (T={t_deg:.1f}deg >= {th_blue:.1f}deg)"

        # 6. Waste-Dump 3D GNSS Vector Dip Angle & Toe Uplift Discriminator
        vector_dip_deg: Optional[float] = None
        regime = "ACCELERATING" if cand_ord >= 3 else ("CREEP" if cand_ord >= 1 else "STEADY")
        if gnss_3d_disp_mm is not None:
            de, dn, dz = gnss_3d_disp_mm
            horiz_mm = math.hypot(de, dn)
            tot_3d_mm = math.hypot(horiz_mm, dz)
            if tot_3d_mm >= 0.5:
                vector_dip_deg = math.degrees(math.atan2(abs(dz), max(horiz_mm, 1e-6)))

            no_toe_uplift = (toe_uplift_mm is None) or (toe_uplift_mm <= 2.0)
            not_violent_accel = not (accel_mm_d2 > 20.0 and pos_vel_mm_d > 50.0)
            if (
                dz < -0.5
                and vector_dip_deg is not None
                and vector_dip_deg > self.cfg.consolidation_dip_deg
                and no_toe_uplift
                and pos_vel_mm_d < self.cfg.vel_orange_backstop_mm_d
                and not_violent_accel
            ):
                regime = "CONSOLIDATION_SETTLEMENT"
                if cand_ord >= 3:
                    cand_ord = 2  # Strictly suppress false Orange/Red on vertical waste-dump compaction
                    reason = (
                        f"Waste-dump vertical consolidation settlement (dip={vector_dip_deg:.1f}deg > "
                        f"{self.cfg.consolidation_dip_deg:.0f}deg, no toe uplift) -> clamped <= YELLOW"
                    )
            elif (toe_uplift_mm is not None and toe_uplift_mm >= self.cfg.toe_uplift_orange_mm) or (
                vector_dip_deg is not None
                and tot_3d_mm >= 8.0
                and vector_dip_deg <= self.cfg.basal_shear_dip_deg
                and pos_vel_mm_d >= 12.0
            ):
                regime = "BASAL_SHEAR_SLIP"
                if cand_ord < 3:
                    cand_ord = 3
                    reason = (
                        f"Waste-dump basal softening shear slip (dip={vector_dip_deg:.1f}deg, "
                        f"toe_uplift={toe_uplift_mm or 0.0:+.1f}mm)"
                    )

        # 7. HARD GUARD #2: Minimum Cumulative Net Displacement Gate (`min_activation_disp_mm`)
        gated_by_disp = False
        if cand_ord >= 3 and net_disp_mm < self.cfg.min_activation_disp_mm:
            cand_ord = 2  # Clamp at YELLOW until net cumulative displacement crosses threshold
            gated_by_disp = True
            reason = (
                f"Clamped at YELLOW: T={t_deg:.1f}deg high, but net_disp={net_disp_mm:.2f}mm "
                f"< activation gate {self.cfg.min_activation_disp_mm:.1f}mm"
            )

        # 8. Fast-Attack (2 frames) / Slow-Decay (30 min hold) Hysteresis
        if cand_ord > self.current_level_ord:
            if cand_ord == self.pending_up_ord:
                self.pending_up_cnt += 1
            else:
                self.pending_up_ord = cand_ord
                self.pending_up_cnt = 1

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
            vr_ratio=vr_ratio,
            kappa_rain=kappa_rain,
            vector_dip_deg=vector_dip_deg,
            deformation_regime=regime,
            ooa_detected=(self.ooa_epoch_s is not None),
        )
