"""
Module 2: Reheating Furnace Slab Thermal & Combustion Optimizer (Open-Source Alternative to X-Pact Prometheus).

Solves 1D implicit Crank-Nicolson transient heat conduction through a moving steel slab
with temperature-dependent thermal conductivity k(T), specific heat cp(T) (including
Curie/austenite phase transformation enthalpy), radiative-convective zone boundaries,
Wagner parabolic scale oxidation loss kinetics, and stoichiometric flue-gas heat loss.
"""

from dataclasses import dataclass
from typing import List, Dict, Any, Tuple
import numpy as np

SIGMA_SB = 5.670374419e-8  # Stefan-Boltzmann constant, W / (m^2 K^4)
R_GAS = 8.314462618        # J / (mol K)


@dataclass
class SlabConfig:
    thickness_m: float = 0.220         # 220 mm continuous-cast slab thickness
    width_m: float = 1.500
    length_m: float = 9.500
    density_kg_m3: float = 7800.0
    charge_temp_c: float = 30.0        # Cold charge (30 C) or hot charge (400-600 C)
    target_dropout_c: float = 1220.0   # Rolling mill entry target average temperature
    max_skid_core_delta_c: float = 35.0
    emissivity_eff: float = 0.78       # Effective slab-furnace exchange emissivity
    h_conv_w_m2k: float = 28.0         # Convective heat transfer coefficient in furnace


@dataclass
class FurnaceZone:
    name: str
    residence_min: float
    gas_temp_c: float


def steel_thermal_properties(temp_c: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    Temperature-dependent low-carbon steel properties:
    - k(T) in W/(m*K)
    - cp(T) in J/(kg*K), including Gaussian enthalpy spike for alpha->gamma transformation (~745 C)
    """
    t = np.clip(temp_c, 20.0, 1400.0)
    # Thermal conductivity (Eurocode 3 / BIS piecewise approximation for carbon steel)
    k = np.where(
        t < 800.0,
        54.0 - 0.0333 * t,
        27.3 + 0.004 * (t - 800.0),
    )
    # Specific heat capacity with phase-transition latent heat peak near 745 C
    cp_base = 445.0 + 0.34 * np.minimum(t, 700.0) - 0.0001 * np.maximum(0.0, t - 700.0) ** 2
    cp_base = np.where(t > 850.0, 650.0, cp_base)
    cp_phase = 520.0 * np.exp(-0.5 * ((t - 745.0) / 22.0) ** 2)
    cp = cp_base + cp_phase
    return k, cp


def wagner_scale_kp(temp_c: float) -> float:
    """
    Parabolic oxidation rate constant k_p(T) in (kg/m^2)^2 / s for low-carbon steel in reheating flue gas.
    Calibrated to standard industrial reheating furnace oxidation (~0.8-1.3% mass loss in 180 min at 1230 C).
    """
    if temp_c < 600.0:
        return 0.0
    temp_k = temp_c + 273.15
    # Arrhenius parameters (E_a = 165 kJ/mol, A_p calibrated to ~0.75-1.05% industrial slab scale loss)
    a_p = 8.2e3
    e_a = 165000.0
    return float(a_p * np.exp(-e_a / (R_GAS * temp_k)))


def _solve_tridiagonal(a: np.ndarray, b: np.ndarray, c: np.ndarray, d: np.ndarray) -> np.ndarray:
    """Thomas algorithm for tridiagonal linear system Ax = d."""
    n = len(d)
    c_p = np.zeros(n - 1)
    d_p = np.zeros(n)
    c_p[0] = c[0] / b[0]
    d_p[0] = d[0] / b[0]
    for i in range(1, n - 1):
        denom = b[i] - a[i - 1] * c_p[i - 1]
        c_p[i] = c[i] / denom
        d_p[i] = (d[i] - a[i - 1] * d_p[i - 1]) / denom
    d_p[n - 1] = (d[n - 1] - a[n - 2] * d_p[n - 2]) / (b[n - 1] - a[n - 2] * c_p[n - 2])

    x = np.zeros(n)
    x[n - 1] = d_p[n - 1]
    for i in range(n - 2, -1, -1):
        x[i] = d_p[i] - c_p[i] * x[i + 1]
    return x


def simulate_slab_reheating(
    slab: SlabConfig,
    zones: List[FurnaceZone],
    n_nodes: int = 21,
    dt_sec: float = 10.0,
) -> Dict[str, Any]:
    """
    Runs 1D implicit Crank-Nicolson heat conduction through the slab half-thickness
    (x=0 center symmetry plane -> x=L/2 exposed top/bottom heated surface).
    """
    half_L = slab.thickness_m / 2.0
    dx = half_L / (n_nodes - 1)
    T = np.full(n_nodes, slab.charge_temp_c, dtype=float)

    # Track time-series history
    times_min = [0.0]
    t_core_hist = [float(T[0])]
    t_mean_hist = [float(np.mean(T))]
    t_surf_hist = [float(T[-1])]
    t_gas_hist = [float(zones[0].gas_temp_c)]

    w_sq = 0.0  # (kg/m^2)^2 cumulative Wagner scale variable
    total_heat_j_m2_half = 0.0  # Heat absorbed per m^2 of one surface
    elapsed_sec = 0.0

    for zone in zones:
        steps = max(1, int(round((zone.residence_min * 60.0) / dt_sec)))
        dt = (zone.residence_min * 60.0) / steps
        t_gas_c = float(zone.gas_temp_c)
        t_gas_k = t_gas_c + 273.15

        for _ in range(steps):
            k_arr, cp_arr = steel_thermal_properties(T)
            alpha = k_arr / (slab.density_kg_m3 * cp_arr)
            r = alpha * dt / (2.0 * dx * dx)

            # Linearized surface radiative + convective heat transfer coefficient
            t_surf_k = T[-1] + 273.15
            h_rad = slab.emissivity_eff * SIGMA_SB * (t_gas_k ** 2 + t_surf_k ** 2) * (t_gas_k + t_surf_k)
            h_tot = slab.h_conv_w_m2k + h_rad
            q_surf = h_tot * (t_gas_c - T[-1])  # W/m^2 into surface

            a = np.zeros(n_nodes - 1)
            b = np.zeros(n_nodes)
            c = np.zeros(n_nodes - 1)
            d = np.zeros(n_nodes)

            # Node 0: Symmetry boundary (dT/dx = 0) -> ghost node T[-1] = T[1]
            b[0] = 1.0 + 2.0 * r[0]
            c[0] = -2.0 * r[0]
            d[0] = (1.0 - 2.0 * r[0]) * T[0] + 2.0 * r[0] * T[1]

            # Interior nodes 1..N-2
            for i in range(1, n_nodes - 1):
                a[i - 1] = -r[i]
                b[i] = 1.0 + 2.0 * r[i]
                c[i] = -r[i]
                d[i] = r[i] * T[i - 1] + (1.0 - 2.0 * r[i]) * T[i] + r[i] * T[i + 1]

            # Node N-1: Heated surface boundary (-k dT/dx = -h_tot (T_g - T_s))
            bi_term = 2.0 * r[-1] * (h_tot * dx / k_arr[-1])
            a[-1] = -2.0 * r[-1]
            b[-1] = 1.0 + 2.0 * r[-1] + bi_term
            d[-1] = (
                2.0 * r[-1] * T[-2]
                + (1.0 - 2.0 * r[-1] - bi_term) * T[-1]
                + 2.0 * bi_term * t_gas_c
            )

            T_new = _solve_tridiagonal(a, b, c, d)

            # Accumulate absorbed heat & parabolic scale growth
            t_surf_mid = 0.5 * (T[-1] + T_new[-1])
            w_sq += wagner_scale_kp(t_surf_mid) * dt
            total_heat_j_m2_half += max(0.0, q_surf) * dt

            T = T_new
            elapsed_sec += dt
            if int(round(elapsed_sec)) % 60 == 0 or elapsed_sec >= sum(z.residence_min for z in zones) * 60.0 - 1e-6:
                times_min.append(round(elapsed_sec / 60.0, 2))
                t_core_hist.append(round(float(T[0]), 2))
                t_mean_hist.append(round(float(np.mean(T)), 2))
                t_surf_hist.append(round(float(T[-1]), 2))
                t_gas_hist.append(round(t_gas_c, 2))

    # Slab mass & specific thermal metrics
    mass_per_m2_half = slab.density_kg_m3 * half_L  # kg of steel per m^2 of exposed top/bottom face
    steel_enthalpy_gj_per_t = (total_heat_j_m2_half / mass_per_m2_half) * 1e-6  # GJ / tonne steel
    scale_kg_per_m2 = float(np.sqrt(max(0.0, w_sq)))
    # Fe content in FeO/Fe3O4 scale is ~74% by mass -> metallic steel yield loss
    fe_loss_kg_per_t = (scale_kg_per_m2 * 0.74 / mass_per_m2_half) * 1000.0
    scale_loss_pct = (fe_loss_kg_per_t / 1000.0) * 100.0

    # Assume 62% furnace thermal efficiency for specific fuel consumption
    furnace_eff = 0.62
    specific_fuel_gj_per_t = steel_enthalpy_gj_per_t / furnace_eff

    return {
        "total_residence_min": float(sum(z.residence_min for z in zones)),
        "dropout_core_c": float(T[0]),
        "dropout_mean_c": float(np.mean(T)),
        "dropout_surface_c": float(T[-1]),
        "surface_to_core_delta_c": float(T[-1] - T[0]),
        "meets_dropout_target": bool(np.mean(T) >= slab.target_dropout_c - 15.0 and abs(T[-1] - T[0]) <= slab.max_skid_core_delta_c),
        "steel_heat_absorbed_gj_per_t": float(steel_enthalpy_gj_per_t),
        "specific_fuel_gj_per_t": float(specific_fuel_gj_per_t),
        "scale_formation_kg_per_m2": scale_kg_per_m2,
        "metallic_scale_loss_kg_per_t": float(fe_loss_kg_per_t),
        "metallic_scale_loss_pct": float(scale_loss_pct),
        "final_profile_c": [round(float(v), 2) for v in T],
        "history": {
            "time_min": times_min,
            "t_core_c": t_core_hist,
            "t_mean_c": t_mean_hist,
            "t_surface_c": t_surf_hist,
            "t_gas_c": t_gas_hist,
        },
    }


def analyze_mill_delay_strategy(
    slab: SlabConfig,
    delay_minutes: float = 45.0,
    steel_value_inr_per_t: float = 52000.0,
    fuel_cost_inr_per_gj: float = 950.0,
) -> Dict[str, Any]:
    """
    Compares unmitigated full-firing hold during a rolling mill cobble/delay vs.
    automated X-Pact-style setback delay strategy (ramp-down soak to 1120 C, then recover).
    """
    normal_zones = [
        FurnaceZone("Preheating", 45.0, 920.0),
        FurnaceZone("Heating-1", 50.0, 1220.0),
        FurnaceZone("Heating-2", 45.0, 1280.0),
        FurnaceZone("Soaking", 35.0, 1250.0),
    ]
    unmitigated_zones = normal_zones + [FurnaceZone("Unmitigated Delay Hold", delay_minutes, 1260.0)]
    setback_zones = [
        FurnaceZone("Preheating", 45.0, 920.0),
        FurnaceZone("Heating-1", 50.0, 1220.0),
        FurnaceZone("Heating-2", 45.0, 1280.0),
        FurnaceZone("Delay Setback Hold", max(5.0, delay_minutes - 15.0), 1120.0),
        FurnaceZone("Recovery Soak", 35.0 + min(15.0, delay_minutes), 1250.0),
    ]

    res_base = simulate_slab_reheating(slab, unmitigated_zones)
    res_opt = simulate_slab_reheating(slab, setback_zones)

    scale_saved_kg_t = res_base["metallic_scale_loss_kg_per_t"] - res_opt["metallic_scale_loss_kg_per_t"]
    fuel_saved_gj_t = max(0.0, (delay_minutes / 60.0) * 0.18)  # Reduced wall + flue holding heat loss during setback
    savings_inr_per_t = (scale_saved_kg_t / 1000.0) * steel_value_inr_per_t + fuel_saved_gj_t * fuel_cost_inr_per_gj

    return {
        "delay_minutes": delay_minutes,
        "unmitigated": {
            "dropout_mean_c": res_base["dropout_mean_c"],
            "scale_loss_kg_per_t": res_base["metallic_scale_loss_kg_per_t"],
            "scale_loss_pct": res_base["metallic_scale_loss_pct"],
        },
        "setback_advisory": {
            "dropout_mean_c": res_opt["dropout_mean_c"],
            "scale_loss_kg_per_t": res_opt["metallic_scale_loss_kg_per_t"],
            "scale_loss_pct": res_opt["metallic_scale_loss_pct"],
        },
        "scale_yield_saved_kg_per_t": float(scale_saved_kg_t),
        "fuel_saved_gj_per_t": float(fuel_saved_gj_t),
        "total_delay_savings_inr_per_t": float(savings_inr_per_t),
    }


def combustion_flue_loss(
    excess_air_pct: float = 15.0,
    flue_exit_temp_c: float = 420.0,
    air_preheat_temp_c: float = 350.0,
    fuel_ncv_mj_nm3: float = 17.5,
) -> Dict[str, float]:
    """
    Computes combustion flue-gas sensible heat loss and thermal efficiency for a reheating furnace
    burning COG/mixed gas as a function of excess air % and recuperator air preheat.
    """
    # Stoichiometric air ~ 4.4 Nm3 air / Nm3 COG (scales roughly linearly with NCV / 3.98)
    stoich_air = fuel_ncv_mj_nm3 / 3.98
    actual_air = stoich_air * (1.0 + excess_air_pct / 100.0)
    flue_vol_nm3 = 0.92 + actual_air  # Dry + wet combustion products per Nm3 fuel

    cp_air = 1.32e-3   # MJ / (Nm3 K)
    cp_flue = 1.48e-3  # MJ / (Nm3 K)

    preheat_credit_mj = actual_air * cp_air * max(0.0, air_preheat_temp_c - 25.0)
    flue_loss_mj = flue_vol_nm3 * cp_flue * max(0.0, flue_exit_temp_c - 25.0)
    wall_loss_mj = 0.08 * fuel_ncv_mj_nm3

    available_heat_mj = fuel_ncv_mj_nm3 + preheat_credit_mj - flue_loss_mj - wall_loss_mj
    thermal_eff_pct = 100.0 * max(0.0, available_heat_mj) / fuel_ncv_mj_nm3
    o2_dry_flue_pct = 21.0 * (excess_air_pct / (100.0 + excess_air_pct))

    return {
        "excess_air_pct": float(excess_air_pct),
        "o2_dry_flue_pct": float(o2_dry_flue_pct),
        "stoich_air_nm3_per_nm3": float(stoich_air),
        "actual_air_nm3_per_nm3": float(actual_air),
        "preheat_credit_mj_per_nm3": float(preheat_credit_mj),
        "flue_loss_mj_per_nm3": float(flue_loss_mj),
        "available_heat_mj_per_nm3": float(available_heat_mj),
        "net_thermal_efficiency_pct": float(thermal_eff_pct),
    }
