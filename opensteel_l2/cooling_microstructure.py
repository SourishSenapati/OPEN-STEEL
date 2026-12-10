"""
Module 7: Runout Table Laminar Cooling & Microstructure-Property Model
(Clean-Room Open-Source Equivalent of X-Pact CSC & MPM).

Models laminar water-curtain strip cooling from Finishing Delivery Temperature (FDT)
to target Coiling Temperature (CT), computes required active cooling headers,
and predicts final ferrite/pearlite/bainite phase fractions, ferrite grain size,
Yield Strength (YS), Ultimate Tensile Strength (UTS), and Elongation via
Avrami-type cooling kinetics and Pickering/Gladman structure-property equations.
"""

from dataclasses import dataclass
from typing import Dict, Any, Optional
import math


@dataclass
class RunoutCoolingInput:
    strip_thickness_mm: float = 2.8
    strip_speed_m_s: float = 11.0
    fdt_c: float = 875.0                  # Finishing Delivery Temperature leaving F7
    target_coiling_temp_c: float = 610.0  # Target Coiling Temperature (CT)
    rot_total_length_m: float = 95.0      # Total Runout Table length (m)
    num_water_headers_avail: int = 40     # Laminar cooling headers (each covers ~2.0 m)
    water_temp_c: float = 32.0
    # Steel alloy chemistry (wt%) for microstructure-property prediction
    c_pct: float = 0.14
    mn_pct: float = 1.15
    si_pct: float = 0.25
    nb_pct: float = 0.025                 # Optional microalloying (Nb/V precipitation strengthening)


def solve_rot_cooling_and_mpm(inp: Optional[RunoutCoolingInput] = None) -> Dict[str, Any]:
    """
    Computes optimal number of active laminar cooling headers to hit target CT,
    resulting cooling rate (C/s), austenite decomposition products, and final
    mechanical properties (YS, UTS, Elongation) checked against IS 2062 grades.
    """
    if inp is None:
        inp = RunoutCoolingInput()

    h_m = inp.strip_thickness_mm / 1000.0
    rho = 7680.0
    cp = 680.0  # Effective cp including latent heat of gamma -> alpha transformation (~75 kJ/kg)
    sigma_sb = 5.670374419e-8

    # Header length ~ 2.0 m each; heat transfer coeff under laminar water curtain ~ 1,150 W/(m2 K)
    header_len_m = 2.0
    h_water = 1150.0

    # March along ROT in 1 m steps to find exact header count hitting target_coiling_temp_c
    def simulate_headers(n_active: int):
        t = inp.fdt_c
        t_profile = [round(t, 1)]
        z_profile = [0.0]
        water_end_m = n_active * header_len_m
        dz = 1.0
        dt = dz / inp.strip_speed_m_s
        n_steps = int(round(inp.rot_total_length_m / dz))
        for s in range(1, n_steps + 1):
            z = s * dz
            in_water = z <= water_end_m
            t_k = t + 273.15
            q_rad = 0.80 * sigma_sb * (t_k ** 4 - 308.15 ** 4)
            q_conv = h_water * (t - inp.water_temp_c) if in_water else 18.0 * (t - 35.0)
            # Both top & bottom laminar jets active (bottom ~ 0.65x top effectiveness -> 1.65 factor)
            q_total_both = (1.65 * q_conv if in_water else 2.0 * q_conv) + 2.0 * q_rad
            # Transformation recalescence heat release around 720-780 C
            q_recalescence = 28000.0 if 710.0 <= t <= 775.0 else 0.0
            dT = (q_total_both - q_recalescence) * dt / (rho * cp * h_m)
            t = max(inp.water_temp_c + 10.0, t - dT)
            if s % 5 == 0 or s == n_steps:
                z_profile.append(round(z, 1))
                t_profile.append(round(t, 1))
        return t, z_profile, t_profile

    best_n = 0
    best_err = 1e9
    best_res = None
    for n_h in range(0, inp.num_water_headers_avail + 1):
        ct_val, z_p, t_p = simulate_headers(n_h)
        err = abs(ct_val - inp.target_coiling_temp_c)
        if err < best_err:
            best_err = err
            best_n = n_h
            best_res = (ct_val, z_p, t_p)

    achieved_ct, z_prof, t_prof = best_res
    total_time_s = inp.rot_total_length_m / inp.strip_speed_m_s
    avg_cooling_rate_c_s = (inp.fdt_c - achieved_ct) / max(0.5, total_time_s)

    # Water flow requirement (~45 m3/h per active top+bottom laminar header pair)
    water_flow_m3_h = best_n * 45.0

    # --- Microstructure & Mechanical Property Model (MPM) ---
    # Carbon Equivalent (IIW Ceq) for weldability check
    ceq = inp.c_pct + (inp.mn_pct / 6.0)

    # Phase fractions based on C% and Cooling Rate / Coiling Temp
    # High cooling rate (>35 C/s) or low CT (<550 C) promotes Bainite
    bainite_pct = max(0.0, min(65.0, (565.0 - achieved_ct) * 0.45 + max(0.0, avg_cooling_rate_c_s - 30.0) * 0.9))
    pearlite_base = min(35.0, (inp.c_pct / 0.77) * 100.0 * (1.0 - bainite_pct / 100.0))
    ferrite_pct = max(0.0, 100.0 - pearlite_base - bainite_pct)

    # Ferrite grain size d_alpha (microns): finer with higher cooling rate, lower CT, and Nb microalloying
    d_alpha_um = max(
        3.5,
        min(
            22.0,
            18.5 * ((max(5.0, avg_cooling_rate_c_s)) ** -0.22) * (1.0 - 3.5 * min(0.06, inp.nb_pct)) * (achieved_ct / 620.0) ** 0.35,
        ),
    )

    # Hall-Petch + Pickering Solid Solution + Precipitation + Bainite Strengthening (MPa)
    # YS = sigma_0 + solid_sol + k_y * d^(-1/2) + precipitation + bainite_boost
    ys_mpa = (
        88.0
        + 32.0 * inp.mn_pct
        + 83.0 * inp.si_pct
        + 15.1 * ((d_alpha_um / 1000.0) ** -0.5)
        + 1450.0 * min(0.05, inp.nb_pct)
        + 1.8 * bainite_pct
    )
    uts_mpa = (
        245.0
        + 28.0 * inp.mn_pct
        + 80.0 * inp.si_pct
        + 3.6 * pearlite_base
        + 3.2 * bainite_pct
        + 8.5 * ((d_alpha_um / 1000.0) ** -0.5)
        + 1200.0 * min(0.05, inp.nb_pct)
    )
    uts_mpa = max(uts_mpa, ys_mpa + 75.0)
    elongation_pct = max(14.0, min(40.0, 38.0 - 0.032 * (uts_mpa - 320.0) - 0.12 * bainite_pct))

    # Grade classification against Indian IS 2062 structural steel standards
    if ys_mpa >= 410.0 and uts_mpa >= 540.0:
        qualified_grade = "IS 2062 E410 / API 5L X60"
    elif ys_mpa >= 350.0 and uts_mpa >= 490.0:
        qualified_grade = "IS 2062 E350 (High-Strength Structural)"
    elif ys_mpa >= 250.0 and uts_mpa >= 410.0:
        qualified_grade = "IS 2062 E250 (Standard Structural)"
    else:
        qualified_grade = "Mild / Drawing Grade (Below E250)"

    return {
        "active_water_headers": best_n,
        "available_headers": inp.num_water_headers_avail,
        "laminar_water_flow_m3_h": round(water_flow_m3_h, 1),
        "achieved_coiling_temp_c": round(achieved_ct, 1),
        "target_coiling_temp_c": inp.target_coiling_temp_c,
        "ct_tracking_error_c": round(achieved_ct - inp.target_coiling_temp_c, 1),
        "avg_cooling_rate_c_s": round(avg_cooling_rate_c_s, 1),
        "microstructure": {
            "ferrite_pct": round(ferrite_pct, 1),
            "pearlite_pct": round(pearlite_base, 1),
            "bainite_pct": round(bainite_pct, 1),
            "ferrite_grain_size_um": round(d_alpha_um, 2),
        },
        "mechanical_properties": {
            "yield_strength_mpa": round(ys_mpa, 1),
            "uts_mpa": round(uts_mpa, 1),
            "elongation_pct": round(elongation_pct, 1),
            "carbon_equivalent_iiw": round(ceq, 3),
            "qualified_grade": qualified_grade,
        },
        "rot_profile": {"z_m": z_prof, "temp_c": t_prof},
    }
