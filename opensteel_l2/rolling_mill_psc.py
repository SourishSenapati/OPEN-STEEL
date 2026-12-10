"""
Module 6: Multi-Stand Hot Strip Rolling Mill Pass Schedule & Finishing Temperature Model
(Clean-Room Open-Source Equivalent of X-Pact PSC & FTC).

Implements Misaka high-temperature flow stress, Hitchcock flattened work-roll radius,
Sims roll-separating force and rolling torque, motor drive power, elastic mill-stretch
AGC gap compensation, and inter-stand thermal balance (radiation + roll contact + adiabatic
deformation heating) across a 7-stand Hot Strip Finishing Mill (F1-F7).
"""

from dataclasses import dataclass
from typing import List, Dict, Any, Optional
import math


@dataclass
class HotMillConfig:
    entry_thickness_mm: float = 32.0      # Transfer bar thickness entering F1
    target_exit_thickness_mm: float = 2.8 # Target HR coil gauge leaving F7
    strip_width_mm: float = 1250.0
    entry_temp_c: float = 1040.0          # Transfer bar entry temperature after roughing
    exit_speed_m_s: float = 11.0          # F7 delivery speed (m/s)
    carbon_wt_pct: float = 0.08           # Low-carbon structural/automotive steel
    num_stands: int = 7
    work_roll_radius_mm: float = 365.0
    stand_spacing_m: float = 5.5
    mill_modulus_mn_mm: float = 5.2       # Elastic mill housing stiffness (MN / mm)
    max_stand_force_mn: float = 38.0      # Hydraulic AGC cylinder force limit per stand
    max_stand_power_mw: float = 10.5      # Main drive motor limit per stand


def misaka_flow_stress_mpa(strain: float, strain_rate_s: float, temp_c: float, carbon_pct: float) -> float:
    """
    Misaka-Yoshimoto empirical high-temperature austenite flow stress equation for C-Mn steel.
    Returns mean deformation resistance k_fm in MPa (scaled by 2/sqrt(3) for plane strain).
    """
    t_k = max(950.0, temp_c + 273.15)
    eps = max(0.05, strain)
    eps_dot = max(0.5, strain_rate_s)
    # Misaka formula gives flow stress in kgf/mm2 -> * 9.80665 for MPa
    c = max(0.01, carbon_pct)
    expo = 0.126 - 1.75 * c + 0.594 * (c ** 2) + (2851.0 + 2968.0 * c - 1120.0 * (c ** 2)) / t_k
    sigma_kgf_mm2 = math.exp(expo) * (eps ** 0.21) * (eps_dot ** 0.13)
    sigma_mpa = sigma_kgf_mm2 * 9.80665
    # Plane strain yield stress (2 / sqrt(3))
    return 1.1547 * sigma_mpa


def sims_qp_factor(r_prime_mm: float, h_in_mm: float, h_out_mm: float) -> float:
    """
    Sims geometric rolling pressure multiplier Q_p for hot strip rolling (sticking friction).
    """
    draft = max(1e-4, h_in_mm - h_out_mm)
    r_red = draft / h_in_mm
    ratio = math.sqrt(r_prime_mm / h_out_mm)
    # Standard accurate Sims approximation
    qp = 0.80 + (0.45 * r_red + 0.04) * ratio
    return max(1.0, min(3.8, qp))


def solve_hot_mill_pass_schedule(
    cfg: Optional[HotMillConfig] = None,
    load_distribution: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """
    Solves a balanced multi-stand Hot Strip Finishing Mill pass schedule (F1..Fn).
    Maintains constant mass flow (h_i * v_i = h_exit * v_exit), computes roll force,
    Hitchcock flattened radius, drive power, mill-stretch AGC roll gap setting, and
    stand-by-stand strip temperature ending in Finishing Delivery Temperature (FDT).
    """
    if cfg is None:
        cfg = HotMillConfig()

    n = cfg.num_stands
    # Default tapered load distribution (heavy reductions in F1-F4, light shape-control in F6-F7)
    if load_distribution is None:
        base_weights = [0.22, 0.20, 0.18, 0.15, 0.11, 0.08, 0.06]
        if n == 7:
            weights = base_weights
        else:
            weights = [1.0 / n] * n
    else:
        s = sum(load_distribution)
        weights = [w / s for w in load_distribution]

    # Log-strain allocation guarantees exact entry -> exit thickness closure
    total_log_strain = math.log(cfg.entry_thickness_mm / cfg.target_exit_thickness_mm)
    thicknesses = [cfg.entry_thickness_mm]
    for w in weights:
        thicknesses.append(thicknesses[-1] * math.exp(-w * total_log_strain))
    thicknesses[-1] = cfg.target_exit_thickness_mm

    # Constant mass flow: Q = h * v (mm * m/s)
    mass_flow = cfg.target_exit_thickness_mm * cfg.exit_speed_m_s
    # Finishing Scale Breaker (FSB) high-pressure hydraulic descaler drop (~38 C before F1)
    t_strip = cfg.entry_temp_c - 38.0
    w_m = cfg.strip_width_mm / 1000.0
    rho_steel = 7650.0
    cp_steel = 650.0
    sigma_sb = 5.670374419e-8

    stands_out = []
    total_power_mw = 0.0
    any_limit_exceeded = False

    for i in range(n):
        h_in = thicknesses[i]
        h_out = thicknesses[i + 1]
        draft = h_in - h_out
        red_pct = 100.0 * draft / h_in
        eps = math.log(h_in / h_out)
        v_out = mass_flow / h_out
        v_in = mass_flow / h_in

        # Iterative Hitchcock roll flattening (4 iterations converge to <0.1%)
        r_prime = cfg.work_roll_radius_mm
        force_mn = 15.0
        for _ in range(5):
            l_arc_mm = math.sqrt(r_prime * draft)
            t_contact_s = (l_arc_mm / 1000.0) / max(0.2, 0.5 * (v_in + v_out))
            eps_dot = eps / max(1e-4, t_contact_s)
            k_fm_mpa = misaka_flow_stress_mpa(eps, eps_dot, t_strip, cfg.carbon_wt_pct)
            qp = sims_qp_factor(r_prime, h_in, h_out)
            # Roll separating force F = k_fm * w * L_arc * Q_p (N -> MN)
            force_n = (k_fm_mpa * 1e6) * w_m * (l_arc_mm / 1000.0) * qp
            force_mn = force_n / 1e6
            # Hitchcock constant c_h for steel rolls ~ 2.16e-5 mm2/N
            c_h = 2.16e-5
            r_prime = cfg.work_roll_radius_mm * (1.0 + (c_h * (force_n / cfg.strip_width_mm)) / max(1e-3, draft))

        # Torque & Drive Power: lever arm factor ~ 0.50 * L_arc; 2 work rolls
        l_arc_m = math.sqrt(r_prime * draft) / 1000.0
        torque_knm = 2.0 * (force_mn * 1000.0) * (0.48 * l_arc_m)  # kN*m
        omega_rad_s = v_out / (cfg.work_roll_radius_mm / 1000.0)
        power_mw = (torque_knm * omega_rad_s) / 1000.0 / 0.92  # 92% mechanical/gearbox efficiency
        total_power_mw += power_mw

        # Bite angle check (max safe bite angle ~ 18-20 deg for hot rolling without skidding)
        bite_angle_deg = math.degrees(math.acos(max(-1.0, min(1.0, 1.0 - draft / (2.0 * cfg.work_roll_radius_mm)))))

        # Elastic AGC Roll Gap Setting: h_out = S_0 + F / M -> S_0 = h_out - F / M
        mill_stretch_mm = force_mn / cfg.mill_modulus_mn_mm
        unloaded_gap_mm = h_out - mill_stretch_mm

        # Thermal Evolution inside Stand + Inter-stand Flight
        # 1. Adiabatic plastic deformation heating (90% of plastic work turns to heat)
        dt_deform = (0.90 * k_fm_mpa * 1e6 * eps) / (rho_steel * cp_steel)
        # 2. Roll chill conduction during arc contact (approx h_roll ~ 18,000 W/m2K, T_roll ~ 70 C)
        h_avg_m = 0.5 * (h_in + h_out) / 1000.0
        dt_roll_chill = (2.0 * 18000.0 * (t_strip - 70.0) * t_contact_s) / (rho_steel * cp_steel * h_avg_m)
        t_after_stand = t_strip + dt_deform - dt_roll_chill

        # 3. Inter-stand radiation + inter-stand strip cooling (ISC sprays / roll cooling water)
        if i < n - 1:
            t_flight = cfg.stand_spacing_m / v_out
            t_k = t_after_stand + 273.15
            q_rad = 0.80 * sigma_sb * (t_k ** 4 - 308.15 ** 4)
            # Inter-stand cooling (ISC) convective spray equivalent (~260 W/m2K on F1-F5 interstands)
            h_isc = 260.0 if i < n - 2 else 90.0
            q_isc = h_isc * (t_after_stand - 35.0)
            dt_inter = (2.0 * (q_rad + q_isc) * t_flight) / (rho_steel * cp_steel * (h_out / 1000.0))
            t_next = t_after_stand - dt_inter
        else:
            t_next = t_after_stand

        force_ok = force_mn <= cfg.max_stand_force_mn
        power_ok = power_mw <= cfg.max_stand_power_mw
        if not (force_ok and power_ok):
            any_limit_exceeded = True

        stands_out.append({
            "stand": f"F{i + 1}",
            "h_in_mm": round(h_in, 2),
            "h_out_mm": round(h_out, 2),
            "reduction_pct": round(red_pct, 1),
            "exit_speed_m_s": round(v_out, 2),
            "entry_temp_c": round(t_strip, 1),
            "exit_temp_c": round(t_after_stand, 1),
            "flow_stress_mpa": round(k_fm_mpa, 1),
            "roll_force_mn": round(force_mn, 2),
            "drive_power_mw": round(power_mw, 2),
            "bite_angle_deg": round(bite_angle_deg, 2),
            "mill_stretch_mm": round(mill_stretch_mm, 2),
            "agc_unloaded_gap_mm": round(unloaded_gap_mm, 2),
            "within_limits": bool(force_ok and power_ok),
        })
        t_strip = t_next

    # Mill throughput (t/h) & Specific Rolling Energy (kWh/t)
    throughput_tph = ((cfg.target_exit_thickness_mm / 1000.0) * w_m * cfg.exit_speed_m_s * 3600.0 * rho_steel) / 1000.0
    specific_kwh_per_t = (total_power_mw * 1000.0) / max(1.0, throughput_tph)

    return {
        "entry_thickness_mm": cfg.entry_thickness_mm,
        "exit_thickness_mm": cfg.target_exit_thickness_mm,
        "total_reduction_pct": round(100.0 * (1.0 - cfg.target_exit_thickness_mm / cfg.entry_thickness_mm), 1),
        "finishing_delivery_temp_c": stands_out[-1]["exit_temp_c"],
        "total_mill_power_mw": round(total_power_mw, 2),
        "mill_throughput_tph": round(throughput_tph, 1),
        "specific_rolling_energy_kwh_t": round(specific_kwh_per_t, 2),
        "max_stand_force_mn": round(max(s["roll_force_mn"] for s in stands_out), 2),
        "all_stands_within_limits": not any_limit_exceeded,
        "stands": stands_out,
    }
