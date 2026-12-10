"""
Module 4: Steel Plant Chemical Utilities & Environmental Diagnostics
- Gas Cleaning Plant (GCP) Venturi Wet Scrubber (Calvert / Nukiyama-Tanasawa model)
- Closed-Loop Industrial Cooling Tower & Langelier Saturation Index (LSI) Water Chemistry
"""

from dataclasses import dataclass
from typing import Dict, Any, List
import math


@dataclass
class VenturiScrubberInput:
    """Operating parameters for a 2nd-stage BF/BOF Gas Cleaning Plant (GCP) High-Energy Venturi Scrubber."""
    gas_flow_nm3_h: float = 180000.0
    gas_temp_c: float = 110.0
    throat_velocity_m_s: float = 115.0      # High-energy steel GCP throat velocity: 90-130 m/s
    liquid_to_gas_l_per_m3: float = 2.0     # L/G ratio (L water / actual m3 gas)
    inlet_dust_mg_nm3: float = 2200.0       # Post-primary dust-catcher / cyclone dust loading
    dust_density_kg_m3: float = 3800.0      # Iron oxide / slag dust density
    cpcb_limit_mg_nm3: float = 30.0         # Indian CPCB stack emission standard


def evaluate_venturi_scrubber(inp: VenturiScrubberInput) -> Dict[str, Any]:
    """
    Evaluates Venturi scrubber pressure drop (Calvert correlation), Nukiyama-Tanasawa Sauter
    droplet diameter, fractional particulate collection efficiency, and fan power.
    """
    temp_k = inp.gas_temp_c + 273.15
    # Actual gas volumetric flow (m3/s) assuming ~1.15 bar abs at scrubber throat
    q_actual_m3_s = (inp.gas_flow_nm3_h / 3600.0) * (temp_k / 273.15) / 1.15
    rho_g = 1.29 * (273.15 / temp_k) * 1.15  # kg/m3
    mu_g = 1.85e-5 * ((temp_k / 293.15) ** 0.7)  # Pa*s
    rho_l = 995.0
    sigma_l = 0.068  # Water surface tension at ~50 C (N/m)
    mu_l = 5.5e-4    # Pa*s

    # L/G in dimensionless m3 liquid / m3 gas
    lg_ratio = inp.liquid_to_gas_l_per_m3 * 1e-3
    v_t = inp.throat_velocity_m_s

    # Calvert pressure drop correlation: dP = 0.85 * rho_l * v_t^2 * (L/G) (Pa)
    # Note: 0.85 accounts for throat drag factor f (typical 0.75-1.0 in steel GCP)
    dp_pa = 0.85 * rho_l * (v_t ** 2) * lg_ratio
    dp_kpa = dp_pa / 1000.0

    # Throat cross-sectional area & equivalent diameter
    throat_area_m2 = q_actual_m3_s / v_t
    throat_diam_m = math.sqrt(4.0 * throat_area_m2 / math.pi)

    # Nukiyama-Tanasawa Sauter mean droplet diameter (microns -> meters)
    d_drop_um = (585.0 / v_t) * math.sqrt(sigma_l / rho_l) * 1e3 + 597.0 * (
        (mu_l / math.sqrt(sigma_l * rho_l)) ** 0.45
    ) * ((1000.0 * lg_ratio) ** 1.5)
    d_drop_m = max(30e-6, d_drop_um * 1e-6)

    # Calvert fractional collection efficiency across particle size bins (microns)
    # Typical steel GCP dust size distribution (wt%): 0.5, 1.0, 2.5, 5.0, 10.0 um
    size_bins = [(0.5, 0.08), (1.0, 0.14), (2.5, 0.28), (5.0, 0.30), (10.0, 0.20)]
    f_calvert = 0.25  # Hydrophobic/wetting empirical factor (0.25 typical for industrial iron oxide)
    bin_results = []
    overall_eff = 0.0

    for d_um, wt_frac in size_bins:
        d_p = d_um * 1e-6
        # Cunningham slip correction factor (approx at 1 atm)
        c_slip = 1.0 + (0.165 / d_um)
        # Inertial impaction parameter K_p
        k_p = (c_slip * inp.dust_density_kg_m3 * (d_p ** 2) * v_t) / (9.0 * mu_g * d_drop_m)
        # Calvert penetration formula: Pt = exp( (2 * Q_l * v_t * rho_l * d_drop) / (55 * Q_g * mu_g) * F(K_p, f) )
        f_term = (1.0 / k_p) * (
            -0.7 - k_p * f_calvert + 1.4 * math.log((k_p * f_calvert + 0.7) / 0.7) + (0.49 / (0.7 + k_p * f_calvert))
        )
        exponent = (2.0 * lg_ratio * v_t * rho_l * d_drop_m) / (55.0 * mu_g) * f_term
        penetration = math.exp(max(-40.0, min(0.0, exponent)))
        eff = 1.0 - penetration
        overall_eff += wt_frac * eff
        bin_results.append({
            "particle_um": d_um,
            "mass_fraction_pct": round(wt_frac * 100.0, 1),
            "impaction_kp": round(k_p, 2),
            "collection_eff_pct": round(eff * 100.0, 3),
        })

    outlet_dust = inp.inlet_dust_mg_nm3 * (1.0 - overall_eff)
    # ID Fan electrical power required for scrubber pressure drop (72% fan+motor efficiency)
    fan_power_kw = (q_actual_m3_s * dp_pa) / (0.72 * 1000.0)

    return {
        "actual_gas_flow_m3_s": round(q_actual_m3_s, 2),
        "throat_diameter_m": round(throat_diam_m, 3),
        "pressure_drop_kpa": round(dp_kpa, 2),
        "sauter_droplet_um": round(d_drop_m * 1e6, 1),
        "overall_collection_eff_pct": round(overall_eff * 100.0, 3),
        "outlet_dust_mg_nm3": round(outlet_dust, 2),
        "cpcb_compliant": bool(outlet_dust <= inp.cpcb_limit_mg_nm3),
        "id_fan_power_kw": round(fan_power_kw, 1),
        "water_circulation_m3_h": round(q_actual_m3_s * lg_ratio * 3600.0, 1),
        "fractional_efficiency": bin_results,
    }


@dataclass
class CoolingTowerInput:
    """Closed-loop cooling tower parameters (e.g., Blast Furnace staves / Continuous Caster spray cooling)."""
    circulating_flow_m3_h: float = 4500.0
    hot_water_in_c: float = 43.0
    cold_water_out_c: float = 33.0
    ambient_wet_bulb_c: float = 27.5
    cycles_of_concentration: float = 4.5
    drift_loss_pct: float = 0.02            # Modern drift eliminator: 0.005-0.02%
    # Circulating water chemistry for Langelier Saturation Index (LSI)
    water_ph: float = 7.9
    tds_mg_l: float = 1250.0
    calcium_hardness_caco3_mg_l: float = 320.0
    m_alkalinity_caco3_mg_l: float = 210.0


def evaluate_cooling_tower(ct: CoolingTowerInput) -> Dict[str, Any]:
    """
    Computes cooling tower thermal performance (Range, Approach, Effectiveness, Heat Rejection),
    water mass balance (Evaporation, Blowdown, Drift, Makeup), and Langelier Saturation Index (LSI).
    """
    ct_range = ct.hot_water_in_c - ct.cold_water_out_c
    approach = ct.cold_water_out_c - ct.ambient_wet_bulb_c
    effectiveness_pct = 100.0 * ct_range / max(0.1, ct_range + approach)

    # Heat rejected: Q = m * cp * dT (MW)
    heat_rejected_mw = (ct.circulating_flow_m3_h * 1000.0 / 3600.0) * 4.184 * ct_range / 1000.0

    # Evaporation loss (Perry's / CTI standard: ~0.00085 * 1.8 * Q_circ * Range_C)
    evap_m3_h = 0.00085 * 1.8 * ct.circulating_flow_m3_h * ct_range
    drift_m3_h = (ct.drift_loss_pct / 100.0) * ct.circulating_flow_m3_h

    # COC = Makeup / (Blowdown + Drift) and Makeup = Evap + Blowdown + Drift
    # => Blowdown + Drift = Evap / (COC - 1)
    coc = max(1.1, ct.cycles_of_concentration)
    blowdown_m3_h = max(0.0, (evap_m3_h / (coc - 1.0)) - drift_m3_h)
    makeup_m3_h = evap_m3_h + blowdown_m3_h + drift_m3_h

    # Langelier Saturation Index (Standard APHA / Carrier formulation at hot-skin temperature)
    t_skin_c = ct.hot_water_in_c
    a_val = (math.log10(max(10.0, ct.tds_mg_l)) - 1.0) / 10.0
    b_val = -13.12 * math.log10(t_skin_c + 273.15) + 34.55
    c_val = math.log10(max(1.0, ct.calcium_hardness_caco3_mg_l)) - 0.4
    d_val = math.log10(max(1.0, ct.m_alkalinity_caco3_mg_l))
    ph_s = (9.3 + a_val + b_val) - (c_val + d_val)
    lsi = ct.water_ph - ph_s

    if lsi > 0.5:
        water_status = "SCALING RISK (LSI > +0.5): Reduce COC / Increase Blowdown or Acid Dosing"
    elif lsi < -0.5:
        water_status = "CORROSION RISK (LSI < -0.5): Monitor Stave/Exchanger Corrosion Inhibitor"
    else:
        water_status = "BALANCED (-0.5 <= LSI <= +0.5): Optimal Scaling/Corrosion Window"

    return {
        "range_c": round(ct_range, 2),
        "approach_c": round(approach, 2),
        "effectiveness_pct": round(effectiveness_pct, 1),
        "heat_rejected_mw": round(heat_rejected_mw, 2),
        "evaporation_m3_h": round(evap_m3_h, 2),
        "drift_m3_h": round(drift_m3_h, 3),
        "blowdown_m3_h": round(blowdown_m3_h, 2),
        "makeup_water_m3_h": round(makeup_m3_h, 2),
        "makeup_pct_of_circulation": round(100.0 * makeup_m3_h / ct.circulating_flow_m3_h, 2),
        "ph_saturation": round(ph_s, 2),
        "langelier_saturation_index": round(lsi, 2),
        "water_chemistry_advisory": water_status,
    }
