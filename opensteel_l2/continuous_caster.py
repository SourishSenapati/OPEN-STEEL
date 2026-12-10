"""
Module 5: Continuous Casting Solidification, Dynamic Secondary Cooling & Mold Oscillation
(Clean-Room Open-Source Equivalent of X-Pact Solid Control).

Solves 1D enthalpy-method solidification through slab half-thickness along casting length z,
computing shell thickness s(z), metallurgical length z_met, unbending-zone ductility check
(700-900 C transverse-crack trough avoidance), mold oscillation negative strip time,
and recommended maximum safe casting speed.
"""

from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import math
import numpy as np

SIGMA_SB = 5.670374419e-8


@dataclass
class CoolingSegment:
    name: str
    length_m: float
    h_eff_w_m2k: float       # Effective spray/mold heat transfer coefficient (W/m2 K)
    ambient_temp_c: float = 35.0
    is_unbending_zone: bool = False


@dataclass
class CasterConfig:
    slab_thickness_m: float = 0.220
    slab_width_m: float = 1.500
    casting_speed_m_min: float = 1.15
    tundish_temp_c: float = 1542.0      # ~27 C superheat above liquidus
    t_liquidus_c: float = 1515.0
    t_solidus_c: float = 1475.0
    latent_heat_j_kg: float = 272000.0  # Steel latent heat of fusion
    density_kg_m3: float = 7400.0
    cp_solid_j_kgk: float = 660.0
    k_solid_w_mk: float = 30.0
    k_liquid_eff_w_mk: float = 120.0    # Enhanced effective conductivity from convective stirring
    machine_length_m: float = 28.0      # Total supported metallurgical containment length
    # Mold oscillation parameters (sinusoidal)
    osc_freq_cpm: float = 135.0         # Cycles per minute
    osc_stroke_mm: float = 7.0          # Total peak-to-peak stroke (mm)


def default_caster_segments() -> List[CoolingSegment]:
    """Standard bow-type slab caster cooling zones (Mold + 5 Secondary Spray Zones + Radiation)."""
    return [
        CoolingSegment("Copper Mold", 0.85, 1350.0, 35.0, False),
        CoolingSegment("Zone 1: Foot Rolls", 1.20, 820.0, 35.0, False),
        CoolingSegment("Zone 2: Upper Bow", 3.50, 560.0, 35.0, False),
        CoolingSegment("Zone 3: Lower Bow", 6.50, 400.0, 35.0, False),
        CoolingSegment("Zone 4: Straightener / Unbending", 4.50, 290.0, 35.0, True),
        CoolingSegment("Zone 5: Horizontal Containment", 11.45, 220.0, 35.0, False),
    ]


def _temp_from_enthalpy(H: np.ndarray, cfg: CasterConfig) -> np.ndarray:
    """Inverts volumetric/mass enthalpy H (J/kg, zero at 0 C) into temperature T (C)."""
    H_sol = cfg.cp_solid_j_kgk * cfg.t_solidus_c
    H_liq = H_sol + cfg.latent_heat_j_kg + cfg.cp_solid_j_kgk * (cfg.t_liquidus_c - cfg.t_solidus_c)
    T = np.empty_like(H)
    solid_mask = H <= H_sol
    liquid_mask = H >= H_liq
    mushy_mask = ~(solid_mask | liquid_mask)

    T[solid_mask] = H[solid_mask] / cfg.cp_solid_j_kgk
    T[liquid_mask] = cfg.t_liquidus_c + (H[liquid_mask] - H_liq) / cfg.cp_solid_j_kgk
    frac_liq = (H[mushy_mask] - H_sol) / max(1.0, H_liq - H_sol)
    T[mushy_mask] = cfg.t_solidus_c + frac_liq * (cfg.t_liquidus_c - cfg.t_solidus_c)
    return T


def _enthalpy_from_temp(T_c: float, cfg: CasterConfig) -> float:
    if T_c <= cfg.t_solidus_c:
        return cfg.cp_solid_j_kgk * T_c
    if T_c >= cfg.t_liquidus_c:
        return cfg.cp_solid_j_kgk * cfg.t_solidus_c + cfg.latent_heat_j_kg + cfg.cp_solid_j_kgk * (T_c - cfg.t_solidus_c)
    frac = (T_c - cfg.t_solidus_c) / max(1e-6, cfg.t_liquidus_c - cfg.t_solidus_c)
    return cfg.cp_solid_j_kgk * cfg.t_solidus_c + frac * (cfg.latent_heat_j_kg + cfg.cp_solid_j_kgk * (cfg.t_liquidus_c - cfg.t_solidus_c))


def mold_oscillation_diagnostics(cfg: CasterConfig) -> Dict[str, float]:
    """
    Computes sinusoidal mold oscillation metrics:
    - Peak mold velocity v_m,max = pi * f * S
    - Negative strip time t_n (duration per cycle where mold moves downward faster than strand)
    - Negative strip ratio NSR (%) and oscillation mark pitch (mm)
    """
    v_c_mm_s = (cfg.casting_speed_m_min * 1000.0) / 60.0
    f_hz = cfg.osc_freq_cpm / 60.0
    v_m_max = math.pi * f_hz * cfg.osc_stroke_mm

    if v_c_mm_s >= v_m_max:
        t_n = 0.0
        nsr_pct = 0.0
        sticker_risk = True
    else:
        t_n = (1.0 / (math.pi * f_hz)) * math.acos(v_c_mm_s / v_m_max)
        nsr_pct = 100.0 * t_n * f_hz
        sticker_risk = t_n < 0.09  # < 0.09 s insufficient shell healing -> sticker breakout risk

    pitch_mm = v_c_mm_s / max(1e-6, f_hz)
    return {
        "cast_speed_mm_s": round(v_c_mm_s, 2),
        "mold_peak_vel_mm_s": round(v_m_max, 2),
        "negative_strip_time_s": round(t_n, 4),
        "negative_strip_ratio_pct": round(nsr_pct, 1),
        "oscillation_pitch_mm": round(pitch_mm, 2),
        "sticker_breakout_risk": bool(sticker_risk),
    }


def simulate_continuous_caster(
    cfg: Optional[CasterConfig] = None,
    segments: Optional[List[CoolingSegment]] = None,
    n_nodes: int = 23,
) -> Dict[str, Any]:
    """
    Explicit enthalpy-method 1D solidification march along the strand length z = v_c * t.
    Tracks shell thickness, surface/core temperatures, metallurgical length, and crack risks.
    """
    if cfg is None:
        cfg = CasterConfig()
    if segments is None:
        segments = default_caster_segments()

    v_c = cfg.casting_speed_m_min / 60.0  # m/s
    half_L = cfg.slab_thickness_m / 2.0
    dx = half_L / (n_nodes - 1)
    H = np.full(n_nodes, _enthalpy_from_temp(cfg.tundish_temp_c, cfg), dtype=float)
    T = _temp_from_enthalpy(H, cfg)

    # Stability time step for explicit enthalpy scheme
    alpha_max = cfg.k_liquid_eff_w_mk / (cfg.density_kg_m3 * cfg.cp_solid_j_kgk)
    dt_stable = 0.35 * (dx * dx) / alpha_max

    z_hist = [0.0]
    shell_mm_hist = [0.0]
    t_surf_hist = [float(T[-1])]
    t_core_hist = [float(T[0])]

    z = 0.0
    mold_exit_shell_mm = 0.0
    met_length_m = None
    unbending_surf_temps = []
    zone_summaries = []

    for seg in segments:
        t_seg = seg.length_m / v_c
        n_steps = max(2, int(math.ceil(t_seg / dt_stable)))
        dt = t_seg / n_steps
        dz = seg.length_m / n_steps

        for _ in range(n_steps):
            T = _temp_from_enthalpy(H, cfg)
            # Effective conductivity transitions between solid and liquid
            k_arr = np.where(T <= cfg.t_solidus_c, cfg.k_solid_w_mk,
                             np.where(T >= cfg.t_liquidus_c, cfg.k_liquid_eff_w_mk,
                                      0.5 * (cfg.k_solid_w_mk + cfg.k_liquid_eff_w_mk)))
            # Interface conductivities (harmonic mean)
            k_mid = 2.0 * k_arr[:-1] * k_arr[1:] / (k_arr[:-1] + k_arr[1:])
            flux_int = -k_mid * (T[1:] - T[:-1]) / dx  # W/m2 in +x direction

            # Surface heat flux leaving strand (convective spray + radiation)
            t_s_k = T[-1] + 273.15
            t_a_k = seg.ambient_temp_c + 273.15
            q_rad = 0.80 * SIGMA_SB * (t_s_k ** 4 - t_a_k ** 4)
            q_surf = seg.h_eff_w_m2k * (T[-1] - seg.ambient_temp_c) + q_rad

            dH = np.zeros(n_nodes)
            # Center node (symmetry: left flux = 0, control volume width dx/2)
            dH[0] = (-flux_int[0]) / (cfg.density_kg_m3 * (0.5 * dx)) * dt
            # Interior nodes
            dH[1:-1] = (flux_int[:-1] - flux_int[1:]) / (cfg.density_kg_m3 * dx) * dt
            # Surface node (width dx/2)
            dH[-1] = (flux_int[-1] - q_surf) / (cfg.density_kg_m3 * (0.5 * dx)) * dt

            H += dH
            z += dz

            T_now = _temp_from_enthalpy(H, cfg)
            if seg.is_unbending_zone:
                unbending_surf_temps.append(float(T_now[-1]))

            # Determine solid shell thickness (distance from surface where T <= T_solidus)
            solid_idx = np.where(T_now <= cfg.t_solidus_c)[0]
            if len(solid_idx) == 0:
                shell_m = 0.0
            elif solid_idx[0] == 0:
                shell_m = half_L
                if met_length_m is None:
                    met_length_m = z
            else:
                # Linear interpolation at solidification front
                i_front = solid_idx[0]
                t_hi, t_lo = T_now[i_front - 1], T_now[i_front]
                frac = (t_hi - cfg.t_solidus_c) / max(1e-6, t_hi - t_lo)
                x_front = (i_front - 1 + frac) * dx
                shell_m = half_L - x_front

        if seg.name.startswith("Copper Mold"):
            mold_exit_shell_mm = shell_m * 1000.0

        z_hist.append(round(z, 2))
        shell_mm_hist.append(round(shell_m * 1000.0, 2))
        t_surf_hist.append(round(float(T_now[-1]), 1))
        t_core_hist.append(round(float(T_now[0]), 1))
        zone_summaries.append({
            "zone": seg.name,
            "end_z_m": round(z, 2),
            "h_eff_w_m2k": seg.h_eff_w_m2k,
            "exit_surface_c": round(float(T_now[-1]), 1),
            "exit_core_c": round(float(T_now[0]), 1),
            "exit_shell_mm": round(shell_m * 1000.0, 2),
        })

    # Solidification K-factor at mold exit: s_mm = K * sqrt(t_mold_min)
    t_mold_min = segments[0].length_m / cfg.casting_speed_m_min
    k_factor_mold = mold_exit_shell_mm / math.sqrt(max(1e-6, t_mold_min))

    # Containment safety & ductility trough check (700-900 C at unbending)
    if met_length_m is None:
        met_length_m = z * (half_L / max(1e-4, shell_m)) ** 2
        liquid_core_breakout_risk = True
    else:
        liquid_core_breakout_risk = met_length_m > (cfg.machine_length_m - 0.5)

    unbend_min_c = min(unbending_surf_temps) if unbending_surf_temps else float(T_now[-1])
    unbend_max_c = max(unbending_surf_temps) if unbending_surf_temps else float(T_now[-1])
    transverse_crack_risk = (700.0 <= unbend_min_c <= 900.0)

    # Throughput (tonnes / hour per strand)
    throughput_tph = (cfg.slab_thickness_m * cfg.slab_width_m * v_c * 3600.0 * cfg.density_kg_m3) / 1000.0

    # Recommended safe max casting speed (keeps met_length <= 0.92 * machine_length)
    max_safe_speed = cfg.casting_speed_m_min * (0.92 * cfg.machine_length_m / max(1.0, met_length_m))

    osc = mold_oscillation_diagnostics(cfg)

    return {
        "casting_speed_m_min": cfg.casting_speed_m_min,
        "strand_throughput_tph": round(throughput_tph, 1),
        "mold_exit_shell_mm": round(mold_exit_shell_mm, 2),
        "mold_k_factor_mm_min05": round(k_factor_mold, 2),
        "metallurgical_length_m": round(float(met_length_m), 2),
        "machine_length_m": cfg.machine_length_m,
        "liquid_core_breakout_risk": bool(liquid_core_breakout_risk),
        "recommended_max_speed_m_min": round(float(max_safe_speed), 2),
        "unbending_surface_range_c": [round(unbend_min_c, 1), round(unbend_max_c, 1)],
        "transverse_crack_trough_warning": bool(transverse_crack_risk),
        "mold_oscillation": osc,
        "zone_summaries": zone_summaries,
        "profile": {
            "z_m": z_hist,
            "shell_mm": shell_mm_hist,
            "t_surface_c": t_surf_hist,
            "t_core_c": t_core_hist,
        },
    }
