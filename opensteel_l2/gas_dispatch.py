"""
Module 1: Off-Gas & Energy Dispatch MILP Optimizer (Open-Source Alternative to Viridis Dispatch / Grids).

Balances integrated steel plant byproduct gases (BFG, COG, BOFG/LDG) across gasholders,
hot-blast stoves, reheating furnaces, coke oven underfiring, and captive power plant (CPP) boilers
using SciPy's HiGHS Mixed-Integer Linear Programming (MILP) solver.

All energy balances use Net Calorific Value (NCV) in GJ / (1000 Nm3) == MJ / Nm3.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Any, Optional
import numpy as np
from scipy.optimize import milp, LinearConstraint, Bounds


@dataclass
class GasNetworkConfig:
    """Physical and economic parameters for an integrated steelworks off-gas network (~2.5 MTPA)."""
    horizon_hours: int = 24
    dt_hours: float = 1.0

    # Net Calorific Values (MJ/Nm3 == GJ / kNm3)
    ncv_bfg: float = 3.40
    ncv_cog: float = 17.50
    ncv_bofg: float = 8.20
    ncv_ng: float = 36.00          # Purchased Natural Gas backup (MJ/Nm3)
    ncv_coal_gj_per_t: float = 21.0  # Indian thermal coal backup for CPP boiler (GJ/tonne)

    # Gasholder physical capacities (kNm3 = 1,000 Nm3)
    gh_bfg_min: float = 25.0
    gh_bfg_max: float = 200.0
    gh_bfg_init: float = 100.0

    gh_cog_min: float = 10.0
    gh_cog_max: float = 80.0
    gh_cog_init: float = 40.0

    gh_bofg_min: float = 8.0
    gh_bofg_max: float = 75.0
    gh_bofg_init: float = 35.0

    # Minimum blended gas NCV (MJ/Nm3) to maintain flame stability at consumers
    min_ncv_stoves: float = 4.20
    min_ncv_reheat: float = 7.50
    min_ncv_coke_oven: float = 4.00

    # Captive Power Plant (CPP) parameters
    cpp_efficiency: float = 0.34           # Electrical MWh / thermal MWh (1 MWh = 3.6 GJ)
    cpp_min_mw: float = 15.0               # Minimum stable boiler load when committed (MW)
    cpp_max_mw: float = 65.0               # Maximum CPP turbine output (MW)
    cpp_startup_cost_inr: float = 45000.0  # Boiler start-up / thermal stress penalty (INR)

    # Economic prices (INR) — representative Indian industrial tariffs
    price_ng_inr_per_knm3: float = 42000.0     # ~Rs 42 / Nm3 industrial natural gas
    price_coal_inr_per_t: float = 6800.0       # Rs 6,800 / tonne thermal coal
    flare_penalty_inr_per_gj: float = 180.0    # Explicit environmental/waste penalty per GJ flared
    grid_tariff_offpeak_inr_mwh: float = 5800.0   # Rs 5.8 / kWh
    grid_tariff_peak_inr_mwh: float = 9600.0      # Rs 9.6 / kWh (evening/morning industrial peaks)
    grid_export_inr_mwh: float = 3800.0           # Surplus export credit (below import tariff)

    # CO2 emission factors (tCO2 / GJ fuel burned or MWh grid)
    co2_grid_t_per_mwh: float = 0.72
    co2_ng_t_per_gj: float = 0.0561
    co2_coal_t_per_gj: float = 0.0946
    co2_bfg_flare_t_per_gj: float = 0.260  # Flared BFG loses displacement value


def generate_sample_plant_profile(cfg: GasNetworkConfig) -> Dict[str, np.ndarray]:
    """
    Generates a realistic 24-hour steelworks production and demand schedule.
    Captures:
    - Steady-with-drift BFG output (kNm3/h)
    - Steady COG output (kNm3/h)
    - Batch-pulsed BOFG/LDG output from converter blows (high variance)
    - Rolling mill reheating furnace schedule shifts (peak during daytime rolling)
    - Time-of-Use (ToU) electricity tariffs
    """
    T = cfg.horizon_hours
    hrs = np.arange(T, dtype=float)

    # Byproduct gas generation (kNm3/h) — calibrated to realistic 2.5 MTPA Indian integrated steelworks
    gen_bfg = 255.0 + 18.0 * np.sin(2.0 * np.pi * hrs / 24.0) + np.where((hrs >= 11) & (hrs <= 13), -22.0, 0.0)
    gen_cog = 36.0 + 2.0 * np.cos(2.0 * np.pi * hrs / 12.0)
    # BOF/LD converter operates in heat campaigns causing sharp hourly recovery swings
    bof_pattern = np.array([18, 28, 6, 25, 32, 5, 26, 30, 18, 8, 34, 28,
                            10, 32, 26, 8, 30, 34, 14, 6, 28, 32, 20, 10], dtype=float)
    gen_bofg = np.resize(bof_pattern, T)

    # Process thermal demands (GJ/h)
    dem_stoves = 380.0 + 22.0 * np.sin(2.0 * np.pi * (hrs + 2.0) / 8.0)
    dem_reheat = 520.0 + 95.0 * np.where((hrs >= 6) & (hrs <= 21), 1.0, -0.30)
    dem_coke = np.full(T, 235.0)

    # Plant electrical load (MW) — integrated steelworks is a net electricity buyer
    elec_load = 78.0 + 16.0 * np.where((hrs >= 7) & (hrs <= 22), 1.0, -0.20)

    # Time-of-Use industrial electricity tariff (INR/MWh)
    peak_mask = ((hrs >= 8) & (hrs <= 11)) | ((hrs >= 18) & (hrs <= 22))
    grid_price = np.where(peak_mask, cfg.grid_tariff_peak_inr_mwh, cfg.grid_tariff_offpeak_inr_mwh)

    return {
        "hours": hrs,
        "gen_bfg_knm3": gen_bfg,
        "gen_cog_knm3": gen_cog,
        "gen_bofg_knm3": gen_bofg,
        "dem_stoves_gj": dem_stoves,
        "dem_reheat_gj": dem_reheat,
        "dem_coke_gj": dem_coke,
        "elec_load_mw": elec_load,
        "grid_price_inr_mwh": grid_price,
    }


def solve_gas_dispatch_milp(
    cfg: GasNetworkConfig,
    profile: Optional[Dict[str, np.ndarray]] = None,
) -> Dict[str, Any]:
    """
    Formulates and solves the exact multi-period MILP for steel plant off-gas dispatch.

    Decision variables per time step t in {0..T-1} (20 variables per hour):
      0: bfg_stoves (kNm3/h)     1: cog_stoves (kNm3/h)
      2: bfg_reheat (kNm3/h)     3: cog_reheat (kNm3/h)     4: bofg_reheat (kNm3/h)   5: ng_reheat (kNm3/h)
      6: bfg_coke   (kNm3/h)     7: cog_coke   (kNm3/h)
      8: bfg_cpp    (kNm3/h)     9: cog_cpp    (kNm3/h)    10: bofg_cpp    (kNm3/h)  11: coal_cpp (t/h)
     12: flare_bfg  (kNm3/h)    13: flare_cog  (kNm3/h)    14: flare_bofg  (kNm3/h)
     15: gh_bfg     (kNm3)      16: gh_cog     (kNm3)      17: gh_bofg     (kNm3)
     18: grid_imp   (MW)        19: grid_exp   (MW)
     20: cpp_on     (binary 0/1)
    """
    if profile is None:
        profile = generate_sample_plant_profile(cfg)

    T = cfg.horizon_hours
    dt = cfg.dt_hours
    NV = 21  # variables per time step
    n_vars = T * NV

    def idx(t: int, v: int) -> int:
        return t * NV + v

    # Objective vector c (minimize total INR cost over horizon)
    c = np.zeros(n_vars)
    lb = np.zeros(n_vars)
    ub = np.full(n_vars, np.inf)
    integrality = np.zeros(n_vars, dtype=int)

    for t in range(T):
        c[idx(t, 5)] = cfg.price_ng_inr_per_knm3 * dt
        c[idx(t, 11)] = cfg.price_coal_inr_per_t * dt
        c[idx(t, 12)] = cfg.flare_penalty_inr_per_gj * cfg.ncv_bfg * dt
        c[idx(t, 13)] = cfg.flare_penalty_inr_per_gj * cfg.ncv_cog * dt
        c[idx(t, 14)] = cfg.flare_penalty_inr_per_gj * cfg.ncv_bofg * dt
        c[idx(t, 18)] = float(profile["grid_price_inr_mwh"][t]) * dt
        c[idx(t, 19)] = -cfg.grid_export_inr_mwh * dt
        c[idx(t, 20)] = 2500.0 * dt  # small fixed O&M running cost when CPP online

        # Gasholder bounds
        lb[idx(t, 15)], ub[idx(t, 15)] = cfg.gh_bfg_min, cfg.gh_bfg_max
        lb[idx(t, 16)], ub[idx(t, 16)] = cfg.gh_cog_min, cfg.gh_cog_max
        lb[idx(t, 17)], ub[idx(t, 17)] = cfg.gh_bofg_min, cfg.gh_bofg_max

        # Binary CPP commitment variable
        lb[idx(t, 20)], ub[idx(t, 20)] = 0.0, 1.0
        integrality[idx(t, 20)] = 1

        # No grid export assumed (standard Indian captive plant net-import PPA)
        ub[idx(t, 19)] = 0.0

    # Terminal gasholder neutrality: end inventory >= initial inventory (prevents free draining)
    lb[idx(T - 1, 15)] = max(cfg.gh_bfg_min, cfg.gh_bfg_init)
    lb[idx(T - 1, 16)] = max(cfg.gh_cog_min, cfg.gh_cog_init)
    lb[idx(T - 1, 17)] = max(cfg.gh_bofg_min, cfg.gh_bofg_init)

    rows_A = []
    rows_lb = []
    rows_ub = []

    def add_con(coeffs: Dict[int, float], lower: float, upper: float):
        row = np.zeros(n_vars)
        for k, v in coeffs.items():
            row[k] = v
        rows_A.append(row)
        rows_lb.append(lower)
        rows_ub.append(upper)

    # Energy conversion factor: 1 MW thermal -> 3.6 GJ/h; CPP electrical MW = (GJ/h) * eff / 3.6
    mw_per_gj = cfg.cpp_efficiency / 3.6

    for t in range(T):
        # 1. Gasholder inventory balances: V_t - V_{t-1} + dt*(sum uses + flare) = dt * gen
        # BFG
        d_bfg = {idx(t, 15): 1.0, idx(t, 0): dt, idx(t, 2): dt, idx(t, 6): dt, idx(t, 8): dt, idx(t, 12): dt}
        rhs_bfg = float(profile["gen_bfg_knm3"][t]) * dt
        if t == 0:
            rhs_bfg += cfg.gh_bfg_init
        else:
            d_bfg[idx(t - 1, 15)] = -1.0
        add_con(d_bfg, rhs_bfg, rhs_bfg)

        # COG
        d_cog = {idx(t, 16): 1.0, idx(t, 1): dt, idx(t, 3): dt, idx(t, 7): dt, idx(t, 9): dt, idx(t, 13): dt}
        rhs_cog = float(profile["gen_cog_knm3"][t]) * dt
        if t == 0:
            rhs_cog += cfg.gh_cog_init
        else:
            d_cog[idx(t - 1, 16)] = -1.0
        add_con(d_cog, rhs_cog, rhs_cog)

        # BOFG
        d_bofg = {idx(t, 17): 1.0, idx(t, 4): dt, idx(t, 10): dt, idx(t, 14): dt}
        rhs_bofg = float(profile["gen_bofg_knm3"][t]) * dt
        if t == 0:
            rhs_bofg += cfg.gh_bofg_init
        else:
            d_bofg[idx(t - 1, 17)] = -1.0
        add_con(d_bofg, rhs_bofg, rhs_bofg)

        # 2. Thermal demand satisfaction (GJ/h)
        # Hot-Blast Stoves
        add_con(
            {idx(t, 0): cfg.ncv_bfg, idx(t, 1): cfg.ncv_cog},
            float(profile["dem_stoves_gj"][t]),
            float(profile["dem_stoves_gj"][t]) * 1.001,
        )
        # Reheating Furnaces
        add_con(
            {
                idx(t, 2): cfg.ncv_bfg,
                idx(t, 3): cfg.ncv_cog,
                idx(t, 4): cfg.ncv_bofg,
                idx(t, 5): cfg.ncv_ng,
            },
            float(profile["dem_reheat_gj"][t]),
            float(profile["dem_reheat_gj"][t]) * 1.001,
        )
        # Coke Oven Underfiring
        add_con(
            {idx(t, 6): cfg.ncv_bfg, idx(t, 7): cfg.ncv_cog},
            float(profile["dem_coke_gj"][t]),
            float(profile["dem_coke_gj"][t]) * 1.001,
        )

        # 3. Minimum blended NCV (flame stability): sum((ncv_i - ncv_min) * q_i) >= 0
        add_con(
            {idx(t, 0): cfg.ncv_bfg - cfg.min_ncv_stoves, idx(t, 1): cfg.ncv_cog - cfg.min_ncv_stoves},
            0.0,
            np.inf,
        )
        add_con(
            {
                idx(t, 2): cfg.ncv_bfg - cfg.min_ncv_reheat,
                idx(t, 3): cfg.ncv_cog - cfg.min_ncv_reheat,
                idx(t, 4): cfg.ncv_bofg - cfg.min_ncv_reheat,
                idx(t, 5): cfg.ncv_ng - cfg.min_ncv_reheat,
            },
            0.0,
            np.inf,
        )
        add_con(
            {idx(t, 6): cfg.ncv_bfg - cfg.min_ncv_coke_oven, idx(t, 7): cfg.ncv_cog - cfg.min_ncv_coke_oven},
            0.0,
            np.inf,
        )

        # 4. Captive Power Plant electrical generation & load balance:
        #    CPP_MW + grid_imp - grid_exp = elec_load
        cpp_coeffs = {
            idx(t, 8): cfg.ncv_bfg * mw_per_gj,
            idx(t, 9): cfg.ncv_cog * mw_per_gj,
            idx(t, 10): cfg.ncv_bofg * mw_per_gj,
            idx(t, 11): cfg.ncv_coal_gj_per_t * mw_per_gj,
        }
        bal = dict(cpp_coeffs)
        bal[idx(t, 18)] = 1.0
        bal[idx(t, 19)] = -1.0
        add_con(bal, float(profile["elec_load_mw"][t]), float(profile["elec_load_mw"][t]))

        # 5. CPP commitment min/max bounds: cpp_min * u <= CPP_MW <= cpp_max * u
        c_min = dict(cpp_coeffs)
        c_min[idx(t, 20)] = -cfg.cpp_min_mw
        add_con(c_min, 0.0, np.inf)

        c_max = dict(cpp_coeffs)
        c_max[idx(t, 20)] = -cfg.cpp_max_mw
        add_con(c_max, -np.inf, 0.0)

    A = np.vstack(rows_A)
    constraints = LinearConstraint(A, rows_lb, rows_ub)
    res = milp(c=c, integrality=integrality, bounds=Bounds(lb, ub), constraints=constraints)

    if not res.success:
        raise RuntimeError(f"MILP optimization failed: {res.message}")

    x = res.x.reshape((T, NV))
    cpp_mw = (
        x[:, 8] * cfg.ncv_bfg
        + x[:, 9] * cfg.ncv_cog
        + x[:, 10] * cfg.ncv_bofg
        + x[:, 11] * cfg.ncv_coal_gj_per_t
    ) * mw_per_gj

    flare_gj = (
        x[:, 12] * cfg.ncv_bfg + x[:, 13] * cfg.ncv_cog + x[:, 14] * cfg.ncv_bofg
    ) * dt
    ng_cost = float(np.sum(x[:, 5] * cfg.price_ng_inr_per_knm3 * dt))
    coal_cost = float(np.sum(x[:, 11] * cfg.price_coal_inr_per_t * dt))
    grid_cost = float(np.sum((x[:, 18] * profile["grid_price_inr_mwh"] - x[:, 19] * cfg.grid_export_inr_mwh) * dt))
    flare_pen = float(np.sum(flare_gj * cfg.flare_penalty_inr_per_gj))
    direct_energy_cost = ng_cost + coal_cost + grid_cost

    # Compare against manual greedy baseline
    baseline = simulate_heuristic_dispatch(cfg, profile)
    daily_savings_inr = baseline["direct_energy_cost_inr"] - direct_energy_cost
    annual_savings_cr = (daily_savings_inr * 350.0) / 1e7  # 350 operating days/yr -> INR Crores

    return {
        "status": "OPTIMAL",
        "solver": "SciPy HiGHS MILP (Open-Source)",
        "objective_inr": float(res.fun),
        "direct_energy_cost_inr": direct_energy_cost,
        "ng_cost_inr": ng_cost,
        "coal_cost_inr": coal_cost,
        "grid_net_cost_inr": grid_cost,
        "flare_penalty_inr": flare_pen,
        "total_flared_gj": float(np.sum(flare_gj)),
        "total_flared_bfg_knm3": float(np.sum(x[:, 12] * dt)),
        "total_flared_cog_knm3": float(np.sum(x[:, 13] * dt)),
        "total_flared_bofg_knm3": float(np.sum(x[:, 14] * dt)),
        "total_ng_knm3": float(np.sum(x[:, 5] * dt)),
        "total_coal_t": float(np.sum(x[:, 11] * dt)),
        "total_grid_import_mwh": float(np.sum(x[:, 18] * dt)),
        "total_cpp_gen_mwh": float(np.sum(cpp_mw * dt)),
        "baseline_comparison": {
            "baseline_direct_cost_inr": baseline["direct_energy_cost_inr"],
            "baseline_flared_gj": baseline["total_flared_gj"],
            "daily_savings_inr": float(daily_savings_inr),
            "annual_savings_inr_crores": float(annual_savings_cr),
            "flaring_reduction_gj_per_day": float(baseline["total_flared_gj"] - float(np.sum(flare_gj))),
            "flaring_reduction_pct": float(
                100.0 * (baseline["total_flared_gj"] - float(np.sum(flare_gj))) / max(1e-6, baseline["total_flared_gj"])
            ),
        },
        "hourly_schedule": {
            "hours": profile["hours"].tolist(),
            "gh_bfg_knm3": np.round(x[:, 15], 2).tolist(),
            "gh_cog_knm3": np.round(x[:, 16], 2).tolist(),
            "gh_bofg_knm3": np.round(x[:, 17], 2).tolist(),
            "flare_gj": np.round(flare_gj, 2).tolist(),
            "cpp_mw": np.round(cpp_mw, 2).tolist(),
            "grid_import_mw": np.round(x[:, 18], 2).tolist(),
            "ng_reheat_knm3": np.round(x[:, 5], 2).tolist(),
            "coal_cpp_t": np.round(x[:, 11], 2).tolist(),
            "grid_price_inr_mwh": profile["grid_price_inr_mwh"].tolist(),
        },
    }


def simulate_heuristic_dispatch(
    cfg: GasNetworkConfig,
    profile: Dict[str, np.ndarray],
) -> Dict[str, float]:
    """
    Simulates a typical manual shift-operator rule-of-thumb dispatch without MILP look-ahead:
    - Fixed fuel mix ratios at stoves, coke oven, and reheating furnaces (uses NG whenever COG runs tight)
    - Fixed baseload CPP output (35 MW constant, coal fills deficit, no ToU tariff arbitrage)
    - Excess gas above gasholder high-level mark (75% full) is flared immediately to avoid overpressure.
    """
    T = cfg.horizon_hours
    dt = cfg.dt_hours

    v_bfg = cfg.gh_bfg_init
    v_cog = cfg.gh_cog_init
    v_bofg = cfg.gh_bofg_init

    # Operator safety alarm level (operators flare above 75% to avoid trip)
    bfg_hi = cfg.gh_bfg_min + 0.75 * (cfg.gh_bfg_max - cfg.gh_bfg_min)
    cog_hi = cfg.gh_cog_min + 0.75 * (cfg.gh_cog_max - cfg.gh_cog_min)
    bofg_hi = cfg.gh_bofg_min + 0.75 * (cfg.gh_bofg_max - cfg.gh_bofg_min)

    mw_per_gj = cfg.cpp_efficiency / 3.6
    total_ng = 0.0
    total_coal = 0.0
    total_grid_cost = 0.0
    total_flare_gj = 0.0

    for t in range(T):
        v_bfg += float(profile["gen_bfg_knm3"][t]) * dt
        v_cog += float(profile["gen_cog_knm3"][t]) * dt
        v_bofg += float(profile["gen_bofg_knm3"][t]) * dt

        # 1. Stoves: fixed 75% BFG energy + 25% COG energy (guarantees NCV > 4.2)
        d_st = float(profile["dem_stoves_gj"][t])
        q_bfg_st = min(max(0.0, v_bfg - cfg.gh_bfg_min), 0.75 * d_st / cfg.ncv_bfg)
        rem_st = max(0.0, d_st - q_bfg_st * cfg.ncv_bfg)
        q_cog_st = min(max(0.0, v_cog - cfg.gh_cog_min), rem_st / cfg.ncv_cog)
        v_bfg -= q_bfg_st
        v_cog -= q_cog_st

        # 2. Coke oven underfiring: 80% BFG + 20% COG
        d_ck = float(profile["dem_coke_gj"][t])
        q_bfg_ck = min(max(0.0, v_bfg - cfg.gh_bfg_min), 0.80 * d_ck / cfg.ncv_bfg)
        rem_ck = max(0.0, d_ck - q_bfg_ck * cfg.ncv_bfg)
        q_cog_ck = min(max(0.0, v_cog - cfg.gh_cog_min), rem_ck / cfg.ncv_cog)
        v_bfg -= q_bfg_ck
        v_cog -= q_cog_ck

        # 3. Reheating furnaces: competent operator uses BOFG + COG first, then BFG up to NCV limit, then NG backup
        d_rh = float(profile["dem_reheat_gj"][t])
        q_bofg_rh = min(max(0.0, v_bofg - cfg.gh_bofg_min), 0.55 * d_rh / cfg.ncv_bofg)
        rem_rh = max(0.0, d_rh - q_bofg_rh * cfg.ncv_bofg)
        q_cog_rh = min(max(0.0, v_cog - cfg.gh_cog_min), 0.85 * rem_rh / cfg.ncv_cog)
        rem_rh = max(0.0, rem_rh - q_cog_rh * cfg.ncv_cog)
        q_bfg_rh = min(max(0.0, v_bfg - cfg.gh_bfg_min), 0.25 * rem_rh / cfg.ncv_bfg)
        rem_rh = max(0.0, rem_rh - q_bfg_rh * cfg.ncv_bfg)
        q_ng_rh = rem_rh / cfg.ncv_ng
        v_bofg -= q_bofg_rh
        v_cog -= q_cog_rh
        v_bfg -= q_bfg_rh
        total_ng += q_ng_rh

        # 4. Fixed 48 MW CPP baseload (no ToU look-ahead); burns available surplus BFG/BOFG + coal
        target_cpp_mw = min(48.0, float(profile["elec_load_mw"][t]))
        need_gj = target_cpp_mw / mw_per_gj
        q_bfg_cpp = min(max(0.0, v_bfg - cfg.gh_bfg_min), need_gj / cfg.ncv_bfg)
        v_bfg -= q_bfg_cpp
        rem_cpp = max(0.0, need_gj - q_bfg_cpp * cfg.ncv_bfg)
        q_bofg_cpp = min(max(0.0, v_bofg - cfg.gh_bofg_min), rem_cpp / cfg.ncv_bofg)
        v_bofg -= q_bofg_cpp
        rem_cpp = max(0.0, rem_cpp - q_bofg_cpp * cfg.ncv_bofg)
        coal_t = rem_cpp / cfg.ncv_coal_gj_per_t
        total_coal += coal_t

        grid_imp = max(0.0, float(profile["elec_load_mw"][t]) - target_cpp_mw)
        total_grid_cost += grid_imp * float(profile["grid_price_inr_mwh"][t]) * dt

        # 5. Flare excess above operator high-level safety alarm
        if v_bfg > bfg_hi:
            total_flare_gj += (v_bfg - bfg_hi) * cfg.ncv_bfg
            v_bfg = bfg_hi
        if v_cog > cog_hi:
            total_flare_gj += (v_cog - cog_hi) * cfg.ncv_cog
            v_cog = cog_hi
        if v_bofg > bofg_hi:
            total_flare_gj += (v_bofg - bofg_hi) * cfg.ncv_bofg
            v_bofg = bofg_hi

    direct_cost = total_ng * cfg.price_ng_inr_per_knm3 + total_coal * cfg.price_coal_inr_per_t + total_grid_cost
    return {
        "direct_energy_cost_inr": float(direct_cost),
        "total_flared_gj": float(total_flare_gj),
        "total_ng_knm3": float(total_ng),
        "total_coal_t": float(total_coal),
    }
