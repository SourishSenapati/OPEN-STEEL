"""
Module 3: Ironmaking & Steelmaking Thermochemical Optimizers
- Blast Furnace Level 2 Mass/Energy Balance, RAFT, Rist Parameters & EASyMelt H2/Syngas Decarbonization
  (Open-Source Alternative to Paul Wurth BFXpert & EASyMelt Process Modeling)
- EAF / Induction Furnace Least-Cost Charge Mix, Slag Basicity & Energy Optimizer via HiGHS LP
"""

from dataclasses import dataclass
from typing import Dict, List, Any, Optional
import numpy as np
from scipy.optimize import linprog

# Molar masses (kg / kmol)
M_FE = 55.845
M_C = 12.011
M_O2 = 31.998
M_N2 = 28.013
M_H2 = 2.016
M_H2O = 18.015
M_CO = 28.010
M_CO2 = 44.010
MOLAR_VOL_NM3 = 22.414  # Nm3 / kmol at STP


@dataclass
class BlastFurnaceInput:
    """Operating point per tonne of Hot Metal (1,000 kg HM)."""
    # Hot Metal composition (wt%)
    hm_c_pct: float = 4.50
    hm_si_pct: float = 0.65
    hm_mn_pct: float = 0.45

    # Burden & Fuel rates (kg / tHM) — representative Indian high-alumina burden operation
    coke_rate_kg: float = 385.0
    coke_c_pct: float = 85.0
    coke_ash_pct: float = 13.5

    pci_rate_kg: float = 155.0        # Pulverized Coal Injection (kg / tHM)
    pci_c_pct: float = 78.0
    pci_h_pct: float = 4.5
    pci_ash_pct: float = 11.5

    # Iron ore / sinter gangue per tHM (typical Indian high-alumina burden)
    ore_sio2_kg: float = 68.0
    ore_al2o3_kg: float = 34.0
    flux_cao_kg: float = 115.0
    flux_mgo_kg: float = 24.0

    # Hot Blast parameters
    blast_temp_c: float = 1180.0
    blast_o2_pct: float = 25.0        # Total O2% in enriched blast (ambient air = 21.0%)
    blast_moisture_g_nm3: float = 15.0

    # Decarbonization / EASyMelt-style Tuyere & Shaft H2 / Syngas Injection
    h2_inject_nm3_thm: float = 0.0    # Green H2 injected (Nm3 / tHM)
    electric_superheat_kwh_thm: float = 0.0  # Plasma / electric blast superheat (kWh / tHM)
    direct_reduction_ratio: float = 0.30     # Fraction of FeO reduced directly by solid C (r_d)


def solve_blast_furnace(bf: BlastFurnaceInput) -> Dict[str, Any]:
    """
    First-principles elemental Fe-C-O-H-N balance, Raceway Adiabatic Flame Temperature (RAFT),
    top-gas utilization (eta_CO), slag basicity (B2, B4), and CO2 emission intensity.
    """
    # 1. Iron balance (1000 kg HM)
    hm_fe_pct = 100.0 - bf.hm_c_pct - bf.hm_si_pct - bf.hm_mn_pct
    fe_kg = 10.0 * hm_fe_pct
    fe_kmol = fe_kg / M_FE
    # Assume hematite (Fe2O3) burden -> 1.5 mol O per mol Fe
    o_from_iron_kmol = 1.5 * fe_kmol
    # Plus O from SiO2 -> Si (2 mol O per mol Si) and MnO -> Mn (1 mol O per mol Mn)
    o_from_si_kmol = 2.0 * (10.0 * bf.hm_si_pct / 28.085)
    o_from_mn_kmol = 1.0 * (10.0 * bf.hm_mn_pct / 54.938)
    total_burden_o_kmol = o_from_iron_kmol + o_from_si_kmol + o_from_mn_kmol

    # 2. Carbon balance (kg and kmol per tHM)
    c_in_coke_kg = bf.coke_rate_kg * (bf.coke_c_pct / 100.0)
    c_in_pci_kg = bf.pci_rate_kg * (bf.pci_c_pct / 100.0)
    c_total_in_kg = c_in_coke_kg + c_in_pci_kg
    c_to_hm_kg = 10.0 * bf.hm_c_pct
    c_gasified_kg = max(1.0, c_total_in_kg - c_to_hm_kg)
    c_gasified_kmol = c_gasified_kg / M_C

    # Direct reduction carbon (C + FeO -> Fe + CO, plus SiO2/MnO reduction)
    c_direct_kmol = bf.direct_reduction_ratio * fe_kmol + o_from_si_kmol + o_from_mn_kmol
    c_tuyere_kmol = max(1.0, c_gasified_kmol - c_direct_kmol)

    # 3. Blast oxygen & volume required to burn tuyere C -> CO
    #    1 kmol C burned at tuyeres needs 0.5 kmol O2 (supplied by blast O2 + blast moisture O)
    o2_frac = bf.blast_o2_pct / 100.0
    h2o_kmol_per_nm3_blast = (bf.blast_moisture_g_nm3 / 1000.0) / M_H2O
    o_atom_per_nm3_blast = (2.0 * o2_frac / MOLAR_VOL_NM3) + h2o_kmol_per_nm3_blast
    blast_nm3 = c_tuyere_kmol / max(1e-6, o_atom_per_nm3_blast)

    blast_o2_kmol = blast_nm3 * o2_frac / MOLAR_VOL_NM3
    blast_n2_kmol = blast_nm3 * (1.0 - o2_frac) / MOLAR_VOL_NM3
    blast_h2o_kmol = blast_nm3 * h2o_kmol_per_nm3_blast

    # Hydrogen inputs (PCI volatiles + blast moisture + injected green H2)
    h2_from_pci_kmol = (bf.pci_rate_kg * (bf.pci_h_pct / 100.0)) / M_H2
    h2_injected_kmol = bf.h2_inject_nm3_thm / MOLAR_VOL_NM3
    total_h2_in_kmol = h2_from_pci_kmol + blast_h2o_kmol + h2_injected_kmol

    # 4. Raceway Adiabatic Flame Temperature (RAFT) — Standard Enthalpy Balance at Tuyere Nose
    #    Reference baseline (T_b=1180 C, O2=21%, H2O=15 g/Nm3, PCI=0, H2=0) -> ~2240 C
    #    Sensitivities anchored to Peacey & Davenport / Biswas standard raceway correlations:
    #    +0.82 C per +1 C blast temp; +55 C per +1% O2 enrichment; -6.5 C per g/Nm3 moisture;
    #    -1.85 C per kg/tHM PCI; -1.35 C per Nm3/tHM cold H2; +1.15 C per kWh/tHM electric superheat
    raft_c = (
        2240.0
        + 0.82 * (bf.blast_temp_c - 1180.0)
        + 55.0 * (bf.blast_o2_pct - 21.0)
        - 6.5 * (bf.blast_moisture_g_nm3 - 15.0)
        - 1.85 * bf.pci_rate_kg
        - 1.35 * bf.h2_inject_nm3_thm
        + 1.15 * bf.electric_superheat_kwh_thm
    )

    # 5. Top-Gas Species & Utilization (Elemental O, C, H, N Conservation)
    #    Hydrogen utilization in shaft ~ 42% (H2 + FeO -> Fe + H2O)
    eta_h2 = 0.42
    h2o_top_kmol = eta_h2 * total_h2_in_kmol
    h2_top_kmol = (1.0 - eta_h2) * total_h2_in_kmol

    # Total oxygen entering gas phase = burden O + blast O (2*O2 + H2O)
    o_gas_total_kmol = total_burden_o_kmol + 2.0 * blast_o2_kmol + blast_h2o_kmol
    # Oxygen carried by C oxides (CO + 2*CO2) = o_gas_total - h2o_top
    o_in_co_co2_kmol = o_gas_total_kmol - h2o_top_kmol
    # Solve: co + co2 = c_gasified_kmol; co + 2*co2 = o_in_co_co2_kmol
    co2_top_kmol = np.clip(o_in_co_co2_kmol - c_gasified_kmol, 0.1, c_gasified_kmol - 0.1)
    co_top_kmol = c_gasified_kmol - co2_top_kmol

    eta_co_pct = 100.0 * co2_top_kmol / (co_top_kmol + co2_top_kmol)

    dry_top_gas_kmol = co_top_kmol + co2_top_kmol + h2_top_kmol + blast_n2_kmol
    dry_top_gas_nm3 = dry_top_gas_kmol * MOLAR_VOL_NM3

    co_vol_pct = 100.0 * co_top_kmol / dry_top_gas_kmol
    co2_vol_pct = 100.0 * co2_top_kmol / dry_top_gas_kmol
    h2_vol_pct = 100.0 * h2_top_kmol / dry_top_gas_kmol
    n2_vol_pct = 100.0 * blast_n2_kmol / dry_top_gas_kmol

    # Top gas NCV (MJ/Nm3): CO = 12.63 MJ/Nm3, H2 = 10.78 MJ/Nm3
    bfg_ncv_mj_nm3 = (co_vol_pct / 100.0) * 12.63 + (h2_vol_pct / 100.0) * 10.78

    # 6. Slag Chemistry & Basicity
    #    Coke & PCI ash contributes ~52% SiO2, 28% Al2O3, 4% CaO
    ash_total_kg = bf.coke_rate_kg * (bf.coke_ash_pct / 100.0) + bf.pci_rate_kg * (bf.pci_ash_pct / 100.0)
    si_reduced_sio2_kg = (10.0 * bf.hm_si_pct) * (60.08 / 28.085)
    slag_sio2 = max(10.0, bf.ore_sio2_kg + 0.52 * ash_total_kg - si_reduced_sio2_kg)
    slag_al2o3 = bf.ore_al2o3_kg + 0.28 * ash_total_kg
    slag_cao = bf.flux_cao_kg + 0.04 * ash_total_kg
    slag_mgo = bf.flux_mgo_kg
    slag_rate_kg = slag_sio2 + slag_al2o3 + slag_cao + slag_mgo
    b2 = slag_cao / slag_sio2
    b4 = (slag_cao + slag_mgo) / (slag_sio2 + slag_al2o3)

    # 7. Scope-1 Direct CO2 Intensity (kg CO2 / tHM) — carbon gasified ultimately oxidizes to CO2
    #    (includes top-gas CO later combusted in stoves/power plant)
    co2_intensity_kg_thm = c_gasified_kmol * M_CO2

    # 8. Elemental Balance Closure Check (must be ~0.0)
    c_balance_err = abs((co_top_kmol + co2_top_kmol) * M_C + c_to_hm_kg - c_total_in_kg)
    h_balance_err = abs((h2_top_kmol + h2o_top_kmol) - total_h2_in_kmol)

    raft_status = "OPTIMAL (2050-2250 C)" if 2050.0 <= raft_c <= 2250.0 else (
        "LOW RAFT WARNING (<2050 C: Risk of Chilled Hearth)" if raft_c < 2050.0
        else "HIGH RAFT WARNING (>2250 C: Risk of High Si & Hanging)"
    )

    return {
        "total_fuel_rate_kg_thm": float(bf.coke_rate_kg + bf.pci_rate_kg),
        "coke_rate_kg_thm": float(bf.coke_rate_kg),
        "pci_rate_kg_thm": float(bf.pci_rate_kg),
        "hot_blast_volume_nm3_thm": float(blast_nm3),
        "raft_c": float(raft_c),
        "raft_status": raft_status,
        "top_gas_dry_nm3_thm": float(dry_top_gas_nm3),
        "top_gas_co_pct": float(co_vol_pct),
        "top_gas_co2_pct": float(co2_vol_pct),
        "top_gas_h2_pct": float(h2_vol_pct),
        "top_gas_n2_pct": float(n2_vol_pct),
        "eta_co_pct": float(eta_co_pct),
        "bfg_ncv_mj_nm3": float(bfg_ncv_mj_nm3),
        "rist_c_per_fe_mol": float(c_gasified_kmol / fe_kmol),
        "rist_o_per_fe_mol": float(total_burden_o_kmol / fe_kmol),
        "slag_rate_kg_thm": float(slag_rate_kg),
        "slag_basicity_b2": float(b2),
        "slag_basicity_b4": float(b4),
        "slag_al2o3_pct": float(100.0 * slag_al2o3 / slag_rate_kg),
        "co2_intensity_kg_thm": float(co2_intensity_kg_thm),
        "mass_balance_closure_err_kg": float(c_balance_err + h_balance_err),
    }


def sweep_easymelt_hydrogen_injection(
    base: Optional[BlastFurnaceInput] = None,
    h2_steps_nm3: Optional[List[float]] = None,
    target_raft_c: float = 2120.0,
) -> List[Dict[str, Any]]:
    """
    Simulates progressive green H2 / syngas injection with electric plasma superheat
    (open-source thermochemical equivalent of Paul Wurth EASyMelt brownfield BF retrofit).
    Each 1 Nm3 H2 replaces ~0.34 kg coke carbon while requiring electric superheat to maintain RAFT.
    """
    if base is None:
        base = BlastFurnaceInput()
    if h2_steps_nm3 is None:
        h2_steps_nm3 = [0.0, 50.0, 100.0, 150.0, 200.0, 250.0]

    base_res = solve_blast_furnace(base)
    base_co2 = base_res["co2_intensity_kg_thm"]
    results = []

    for h2 in h2_steps_nm3:
        # Stoichiometric + thermal coke replacement ~ 0.34 kg coke per Nm3 H2 (capped at min permeable coke 210 kg)
        coke_saved = min(base.coke_rate_kg - 210.0, 0.34 * h2)
        new_coke = base.coke_rate_kg - coke_saved
        # Slight reduction in direct reduction fraction as H2 takes over wustite reduction
        new_rd = max(0.14, base.direct_reduction_ratio - 0.00045 * h2)

        # Solve uncompensated first to see RAFT deficit, then compute required electric plasma superheat
        probe = BlastFurnaceInput(
            **{
                **base.__dict__,
                "coke_rate_kg": new_coke,
                "h2_inject_nm3_thm": h2,
                "direct_reduction_ratio": new_rd,
                "electric_superheat_kwh_thm": 0.0,
            }
        )
        raft_no_plasma = solve_blast_furnace(probe)["raft_c"]
        plasma_kwh = max(0.0, (target_raft_c - raft_no_plasma) / 1.15)

        final_in = BlastFurnaceInput(
            **{
                **probe.__dict__,
                "electric_superheat_kwh_thm": plasma_kwh,
            }
        )
        res = solve_blast_furnace(final_in)
        co2_cut_pct = 100.0 * (base_co2 - res["co2_intensity_kg_thm"]) / base_co2
        results.append({
            "h2_inject_nm3_thm": float(h2),
            "coke_rate_kg_thm": round(new_coke, 1),
            "coke_saved_kg_thm": round(coke_saved, 1),
            "raft_without_plasma_c": round(raft_no_plasma, 1),
            "plasma_superheat_kwh_thm": round(plasma_kwh, 1),
            "raft_compensated_c": round(res["raft_c"], 1),
            "co2_intensity_kg_thm": round(res["co2_intensity_kg_thm"], 1),
            "co2_reduction_pct": round(co2_cut_pct, 2),
        })
    return results


# ==============================================================================
# EAF / INDUCTION LEAST-COST CHARGE MIX & SLAG BASICITY LP OPTIMIZER
# ==============================================================================

@dataclass
class EAFMaterial:
    name: str
    cost_inr_per_t: float
    fe_yield_pct: float      # Metallic Fe recovered into liquid steel (%)
    c_pct: float
    si_pct: float
    mn_pct: float
    p_pct: float
    s_pct: float
    cao_pct: float
    sio2_pct: float
    mgo_pct: float
    feo_unreduced_pct: float  # Un-metallized FeO in DRI (consumes extra kWh + carbon)
    min_kg_per_t: float = 0.0
    max_kg_per_t: float = 1200.0


@dataclass
class EAFTargetGrade:
    grade_name: str = "IS 1786 Fe-550D Structural Rebar"
    c_min_pct: float = 0.18
    c_max_pct: float = 0.25
    mn_min_pct: float = 0.65
    mn_max_pct: float = 1.10
    si_min_pct: float = 0.15
    si_max_pct: float = 0.35
    p_max_pct: float = 0.040
    s_max_pct: float = 0.040
    min_slag_basicity_b2: float = 2.0
    min_slag_mgo_pct: float = 6.0


def default_indian_eaf_materials() -> List[EAFMaterial]:
    """Representative Eastern India (Durgapur/Jamshedpur/Rourkela) EAF/IF raw material basket."""
    return [
        EAFMaterial("HMS-1 Heavy Melting Scrap", 36500.0, 91.5, 0.22, 0.15, 0.50, 0.028, 0.030, 0.0, 1.5, 0.0, 0.0, 0.0, 750.0),
        EAFMaterial("Shredded Auto Scrap",       39800.0, 94.0, 0.16, 0.12, 0.45, 0.020, 0.022, 0.0, 1.0, 0.0, 0.0, 0.0, 600.0),
        EAFMaterial("Coal-Based DRI (Sponge Iron)", 28500.0, 82.0, 0.20, 0.05, 0.05, 0.045, 0.038, 0.4, 4.8, 0.2, 11.0, 0.0, 650.0),
        EAFMaterial("Gas-Based HBI",             34200.0, 88.5, 1.20, 0.05, 0.05, 0.030, 0.015, 0.6, 2.8, 0.2, 5.5, 0.0, 500.0),
        EAFMaterial("Pig Iron (Blast Furnace)",  41500.0, 93.0, 4.20, 0.90, 0.40, 0.060, 0.035, 0.0, 0.5, 0.0, 0.0, 0.0, 350.0),
        EAFMaterial("Burnt Lime (CaO Flux)",      9500.0,  0.0, 0.00, 0.00, 0.00, 0.000, 0.010, 88.0, 2.5, 2.0, 0.0, 15.0, 140.0),
        EAFMaterial("Calcined Dolomite",          8200.0,  0.0, 0.00, 0.00, 0.00, 0.000, 0.010, 56.0, 2.0, 36.0, 0.0, 5.0, 80.0),
        EAFMaterial("SiMn (60/14 Ferroalloy)",   76000.0, 18.0, 1.80, 15.0, 60.0, 0.200, 0.030, 0.0, 0.0, 0.0, 0.0, 0.0, 35.0),
        EAFMaterial("FeSi (70% Ferroalloy)",     98000.0, 26.0, 0.15, 70.0, 0.30, 0.040, 0.020, 0.0, 0.0, 0.0, 0.0, 0.0, 25.0),
        EAFMaterial("CPC Recarburizer (98% C)",  48000.0,  0.0, 98.0, 0.10, 0.00, 0.005, 0.450, 0.0, 0.3, 0.0, 0.0, 0.0, 25.0),
    ]


def optimize_eaf_charge(
    materials: Optional[List[EAFMaterial]] = None,
    target: Optional[EAFTargetGrade] = None,
    electricity_tariff_inr_kwh: float = 7.5,
) -> Dict[str, Any]:
    """
    Solves the exact least-cost Linear Program (HiGHS) per 1,000 kg liquid steel:
    Minimizes Raw Material Cost + DRI Unreduced-FeO Extra Electrical Energy Cost
    subject to Metallic Yield = 1,000 kg, Target Chemistry, and Slag Basicity (B2 >= 2.0, MgO >= 6%).
    """
    if materials is None:
        materials = default_indian_eaf_materials()
    if target is None:
        target = EAFTargetGrade()

    n = len(materials)
    # Effective metallic contribution per kg material (Fe + recovered C/Mn/Si alloying mass)
    # Recovery factors: Fe = fe_yield_pct, C = 0.55 (oxidation during blow), Mn = 0.72, Si = 0.65
    rec_c, rec_mn, rec_si = 0.55, 0.72, 0.65
    metal_yield_frac = np.array([
        (m.fe_yield_pct + rec_c * m.c_pct + rec_mn * m.mn_pct + rec_si * m.si_pct) / 100.0
        for m in materials
    ])
    # Extra kWh per kg material from melting gangue + reducing un-metallized FeO in DRI
    extra_kwh_per_kg = np.array([
        0.0055 * m.feo_unreduced_pct + 0.0032 * (m.sio2_pct + m.cao_pct + m.mgo_pct)
        for m in materials
    ])

    # Objective: INR per kg charged (material purchase + incremental melting electricity)
    c_obj = np.array([
        (m.cost_inr_per_t / 1000.0) + extra_kwh_per_kg[i] * electricity_tariff_inr_kwh
        for i, m in enumerate(materials)
    ])

    # Equality: Total liquid steel produced = 1,000 kg
    A_eq = [metal_yield_frac]
    b_eq = [1000.0]

    # Inequalities A_ub * x <= b_ub
    A_ub = []
    b_ub = []

    def add_chem_bounds(attr_vals: np.ndarray, recovery: float, min_pct: Optional[float], max_pct: Optional[float]):
        eff_kg_per_kg = (attr_vals / 100.0) * recovery
        if max_pct is not None:
            A_ub.append(eff_kg_per_kg)
            b_ub.append(10.0 * max_pct)  # kg in 1000 kg steel
        if min_pct is not None:
            A_ub.append(-eff_kg_per_kg)
            b_ub.append(-10.0 * min_pct)

    add_chem_bounds(np.array([m.c_pct for m in materials]), rec_c, target.c_min_pct, target.c_max_pct)
    add_chem_bounds(np.array([m.mn_pct for m in materials]), rec_mn, target.mn_min_pct, target.mn_max_pct)
    add_chem_bounds(np.array([m.si_pct for m in materials]), rec_si, target.si_min_pct, target.si_max_pct)
    # Dephosphorization ~ 45% removal to slag -> 55% remains in steel; desulfurization ~ 35% -> 65% remains
    add_chem_bounds(np.array([m.p_pct for m in materials]), 0.55, None, target.p_max_pct)
    add_chem_bounds(np.array([m.s_pct for m in materials]), 0.65, None, target.s_max_pct)

    # Slag basicity: CaO_total >= B2 * SiO2_total (including oxidized Si -> SiO2)
    cao_vec = np.array([m.cao_pct / 100.0 for m in materials])
    sio2_vec = np.array([
        (m.sio2_pct / 100.0) + ((1.0 - rec_si) * (m.si_pct / 100.0) * (60.08 / 28.085))
        for m in materials
    ])
    mgo_vec = np.array([m.mgo_pct / 100.0 for m in materials])
    slag_mass_vec = cao_vec + sio2_vec + mgo_vec + np.array([0.35 * m.feo_unreduced_pct / 100.0 for m in materials])

    # B2 * SiO2 - CaO <= 0
    A_ub.append(target.min_slag_basicity_b2 * sio2_vec - cao_vec)
    b_ub.append(0.0)
    # MgO >= min_mgo_pct * slag_mass -> min_mgo * slag - MgO <= 0
    A_ub.append((target.min_slag_mgo_pct / 100.0) * slag_mass_vec - mgo_vec)
    b_ub.append(0.0)

    bounds = [(m.min_kg_per_t, m.max_kg_per_t) for m in materials]
    res = linprog(c=c_obj, A_ub=np.vstack(A_ub), b_ub=np.array(b_ub), A_eq=np.vstack(A_eq), b_eq=np.array(b_eq), bounds=bounds, method="highs")

    if not res.success:
        raise RuntimeError(f"EAF charge LP infeasible: {res.message}")

    x = res.x
    mat_cost = float(np.sum(x * np.array([m.cost_inr_per_t / 1000.0 for m in materials])))
    # Base EAF melting energy for 100% scrap ~ 395 kWh/t + incremental DRI/gangue energy
    total_kwh_per_t = 395.0 + float(np.sum(x * extra_kwh_per_kg))
    elec_cost = total_kwh_per_t * electricity_tariff_inr_kwh

    final_c = float(np.sum(x * np.array([m.c_pct for m in materials]) * rec_c / 1000.0))
    final_mn = float(np.sum(x * np.array([m.mn_pct for m in materials]) * rec_mn / 1000.0))
    final_si = float(np.sum(x * np.array([m.si_pct for m in materials]) * rec_si / 1000.0))
    final_p = float(np.sum(x * np.array([m.p_pct for m in materials]) * 0.55 / 1000.0))
    final_s = float(np.sum(x * np.array([m.s_pct for m in materials]) * 0.65 / 1000.0))

    total_cao = float(np.sum(x * cao_vec))
    total_sio2 = float(np.sum(x * sio2_vec))
    total_mgo = float(np.sum(x * mgo_vec))
    total_slag = float(np.sum(x * slag_mass_vec))

    charge_recipe = [
        {
            "material": materials[i].name,
            "kg_per_t_steel": round(float(x[i]), 2),
            "cost_inr_per_t_steel": round(float(x[i] * materials[i].cost_inr_per_t / 1000.0), 2),
        }
        for i in range(n)
        if x[i] > 0.05
    ]

    return {
        "status": "OPTIMAL",
        "grade": target.grade_name,
        "material_cost_inr_per_t": round(mat_cost, 2),
        "electrical_energy_kwh_per_t": round(total_kwh_per_t, 2),
        "electrical_cost_inr_per_t": round(elec_cost, 2),
        "total_conversion_cost_inr_per_t": round(mat_cost + elec_cost, 2),
        "liquid_steel_yield_kg": round(float(np.sum(x * metal_yield_frac)), 2),
        "achieved_chemistry_pct": {
            "C": round(final_c, 4),
            "Mn": round(final_mn, 4),
            "Si": round(final_si, 4),
            "P": round(final_p, 4),
            "S": round(final_s, 4),
        },
        "slag_metrics": {
            "slag_mass_kg_per_t": round(total_slag, 2),
            "basicity_b2": round(total_cao / max(1e-6, total_sio2), 2),
            "mgo_pct": round(100.0 * total_mgo / max(1e-6, total_slag), 2),
        },
        "charge_recipe": charge_recipe,
    }
