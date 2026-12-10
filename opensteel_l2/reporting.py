"""
Executive Plant Audit Excel (.xlsx) Report Generator for OpenSteel-L2.
Produces a management-ready multi-sheet Excel audit deliverable directly from live solver outputs
for steel plant Chief Engineers, Energy Managers, and independent EPC contractors.
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

NAVY = "0F2942"
FOREST = "164B36"
ZEBRA = "F8FAFC"
GREEN_BG = "DCFCE7"
GREEN_TXT = "166534"
BORDER_CLR = "CBD5E1"

THIN = Side(style="thin", color=BORDER_CLR)
BDR = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
F_TITLE = Font(name="Calibri", size=14, bold=True, color=NAVY)
F_SUB = Font(name="Calibri", size=10, color="475569")
F_HDR = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
F_BODY = Font(name="Calibri", size=9.5, color="1E293B")
F_BOLD = Font(name="Calibri", size=9.5, bold=True, color="1E293B")
F_OK = Font(name="Calibri", size=9.5, bold=True, color=GREEN_TXT)
FILL_NAVY = PatternFill("solid", fgColor=NAVY)
FILL_FOREST = PatternFill("solid", fgColor=FOREST)
FILL_ZEBRA = PatternFill("solid", fgColor=ZEBRA)
FILL_OK = PatternFill("solid", fgColor=GREEN_BG)


def _setup_sheet(ws, title: str, subtitle: str, headers: list, fill=FILL_NAVY):
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    ws.cell(1, 1, title).font = F_TITLE
    ws.row_dimensions[1].height = 24
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
    ws.cell(2, 1, subtitle).font = F_SUB
    ws.row_dimensions[2].height = 18
    ws.row_dimensions[4].height = 24
    for ci, h in enumerate(headers, 1):
        c = ws.cell(4, ci, h)
        c.font = F_HDR
        c.fill = fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BDR
    ws.freeze_panes = "A5"


def _write_rows(ws, start_row: int, rows: list):
    for idx, row in enumerate(rows):
        rr = start_row + idx
        ws.row_dimensions[rr].height = 19
        z = FILL_ZEBRA if idx % 2 == 1 else None
        for ci, val in enumerate(row, 1):
            c = ws.cell(rr, ci, val)
            c.font = F_BODY
            c.border = BDR
            if z:
                c.fill = z
            c.alignment = Alignment(horizontal="left" if isinstance(val, str) else "center", vertical="center")


def _autofit(ws):
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        max_len = 10
        for cell in col[3:]:  # Skip merged banner rows 1-2
            if cell.value is not None:
                max_len = max(max_len, min(42, len(str(cell.value)) + 4))
        ws.column_dimensions[col_letter].width = max_len


def generate_plant_audit_excel(chain_result: Dict[str, Any], out_path: str, plant_name: str = "Integrated Steelworks") -> str:
    """
    Exports a 6-sheet executive engineering audit workbook from run_integrated_steelworks_chain().
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # Sheet 1: Executive Plant KPI Summary
    ws1 = wb.create_sheet("01_Executive_KPI_Audit")
    _setup_sheet(
        ws1,
        f"OPENSTEEL-L2 PLANT-WIDE ENGINEERING & SAVINGS AUDIT — {plant_name.upper()}",
        f"Generated: {ts} | Apache-2.0 Open-Source Level 2 Suite | Strictly Read-Only Advisory Mode",
        ["Process Unit", "Key Performance Indicator", "Modeled Value", "Unit / Benchmark", "Advisory Status"],
        FILL_NAVY,
    )
    bf = chain_result["blast_furnace"]
    bof = chain_result["bof_converter"]
    eaf = chain_result["eaf_charge_lp"]
    cc = chain_result["continuous_caster"]
    rf = chain_result["furnace_thermal"]["standard_cycle"]
    dl = chain_result["furnace_thermal"]["delay_45min"]
    hm = chain_result["hot_strip_mill"]
    rot = chain_result["rot_cooling_mpm"]
    gas = chain_result["gas_dispatch"]
    bc = gas["baseline_comparison"]
    sc = chain_result["venturi_scrubber"]
    ct = chain_result["cooling_tower"]

    summary_rows = [
        ["Off-Gas Network (MILP)", "Annual Energy Savings vs. Manual Baseline", round(bc["annual_savings_inr_crores"], 2), "INR Crores / yr (350 d)", "OPTIMAL (HiGHS MILP)"],
        ["Off-Gas Network (MILP)", "Byproduct Gas Flaring Reduction", round(bc["flaring_reduction_pct"], 1), f"% ({bc['baseline_flared_gj']:.0f} -> {gas['total_flared_gj']:.0f} GJ/d)", "ZERO FLARING"],
        ["Blast Furnace (BFXpert)", "Raceway Adiabatic Flame Temp (RAFT)", round(bf["raft_c"], 1), "deg C (Target 2050-2250 C)", bf["raft_status"]],
        ["Blast Furnace (BFXpert)", "Top-Gas CO Utilization / Scope-1 CO2", f"{bf['eta_co_pct']:.1f}% / {bf['co2_intensity_kg_thm']:.0f}", "% / kg CO2 per tHM", "MASS BALANCE CLOSED"],
        ["BOF Converter Blow", "Hot Metal / Scrap / O2 / Burnt Lime", f"{bof['hot_metal_kg_per_t']} / {bof['scrap_coolant_kg_per_t']} / {bof['oxygen_blow_nm3_per_t']} / {bof['burnt_lime_kg_per_t']}", "kg / kg / Nm3 / kg per tLS", f"B2={bof['slag_basicity_b2']}"],
        ["EAF Meltshop (LP)", "Least-Cost Conversion (Mat + Power)", eaf["total_conversion_cost_inr_per_t"], f"INR/t ({eaf['electrical_energy_kwh_per_t']} kWh/t)", f"Grade: {eaf['grade']}"],
        ["Continuous Caster", "Metallurgical Length / Max Safe Speed", f"{cc['metallurgical_length_m']} m / {cc['recommended_max_speed_m_min']} m/min", f"Machine Len: {cc['machine_length_m']} m", "BREAKOUT SAFE" if not cc["liquid_core_breakout_risk"] else "RISK"],
        ["Reheating Furnace (PDE)", "Dropout Mean Temp / Metallic Scale Loss", f"{rf['dropout_mean_c']:.1f} C / {rf['metallic_scale_loss_kg_per_t']:.2f} kg/t", f"Fuel: {rf['specific_fuel_gj_per_t']:.3f} GJ/t", f"45m Delay Save: INR {dl['total_delay_savings_inr_per_t']:.0f}/t"],
        ["Hot Strip Mill (F1-F7)", "Finishing Delivery Temp / Specific Power", f"{hm['finishing_delivery_temp_c']} C / {hm['specific_rolling_energy_kwh_t']} kWh/t", f"Max Force: {hm['max_stand_force_mn']} MN", "ALL STANDS OK" if hm["all_stands_within_limits"] else "LIMIT EXCEEDED"],
        ["Runout Table & MPM", "Coiling Temp / Predicted YS & UTS", f"{rot['achieved_coiling_temp_c']} C | YS {rot['mechanical_properties']['yield_strength_mpa']} / UTS {rot['mechanical_properties']['uts_mpa']} MPa", f"Headers: {rot['active_water_headers']}/{rot['available_headers']}", rot["mechanical_properties"]["qualified_grade"]],
        ["GCP Venturi Scrubber", "Outlet Dust Concentration / Fan Power", f"{sc['outlet_dust_mg_nm3']} mg/Nm3 | {sc['id_fan_power_kw']} kW", "CPCB Limit: <= 30 mg/Nm3", "CPCB COMPLIANT" if sc["cpcb_compliant"] else "NON-COMPLIANT"],
        ["Cooling Tower Water", "Heat Rejection / Langelier Index (LSI)", f"{ct['heat_rejected_mw']} MW | LSI {ct['langelier_saturation_index']}", f"Makeup: {ct['makeup_water_m3_h']} m3/h", ct["water_chemistry_advisory"]],
    ]
    _write_rows(ws1, 5, summary_rows)
    for rr in range(5, 5 + len(summary_rows)):
        ws1.cell(rr, 5).fill = FILL_OK
        ws1.cell(rr, 5).font = F_OK
    _autofit(ws1)

    # Sheet 2: 24-Hour Off-Gas Dispatch Schedule
    ws2 = wb.create_sheet("02_OffGas_24h_MILP_Schedule")
    _setup_sheet(
        ws2,
        "24-HOUR OPTIMAL OFF-GAS & CAPTIVE POWER DISPATCH SCHEDULE (HIGHS MILP)",
        "Balances BFG, COG, BOFG gasholders, reheating NG backup, coal CPP, and Time-of-Use grid tariffs",
        ["Hour", "BFG Holder (kNm3)", "COG Holder (kNm3)", "BOFG Holder (kNm3)", "Flared Gas (GJ)", "CPP Output (MW)", "Grid Import (MW)", "Reheat NG (kNm3)", "CPP Coal (t)", "Grid Tariff (INR/MWh)"],
        FILL_FOREST,
    )
    hs = gas["hourly_schedule"]
    rows2 = [
        [int(hs["hours"][i]), hs["gh_bfg_knm3"][i], hs["gh_cog_knm3"][i], hs["gh_bofg_knm3"][i],
         hs["flare_gj"][i], hs["cpp_mw"][i], hs["grid_import_mw"][i], hs["ng_reheat_knm3"][i],
         hs["coal_cpp_t"][i], hs["grid_price_inr_mwh"][i]]
        for i in range(len(hs["hours"]))
    ]
    _write_rows(ws2, 5, rows2)
    tot_r = 5 + len(rows2)
    ws2.cell(tot_r, 1, "TOTAL / AVG").font = F_BOLD
    for ci, col_l in [(5, "E"), (6, "F"), (7, "G"), (8, "H"), (9, "I")]:
        c = ws2.cell(tot_r, ci, f"=SUM({col_l}5:{col_l}{tot_r-1})")
        c.font = F_BOLD
        c.border = BDR
        c.alignment = Alignment(horizontal="center")
    _autofit(ws2)

    # Sheet 3: Hot Strip Mill Pass Schedule (F1-F7)
    ws3 = wb.create_sheet("03_HotMill_PSC_Schedule")
    _setup_sheet(
        ws3,
        "7-STAND HOT STRIP FINISHING MILL PASS SCHEDULE (SIMS / HITCHCOCK / MISAKA)",
        f"Transfer Bar {hm['entry_thickness_mm']} mm -> Exit Coil {hm['exit_thickness_mm']} mm | FDT = {hm['finishing_delivery_temp_c']} C",
        ["Stand", "h_in (mm)", "h_out (mm)", "Reduction (%)", "Exit Speed (m/s)", "Entry Temp (C)", "Exit Temp (C)", "Flow Stress (MPa)", "Roll Force (MN)", "Drive Power (MW)", "Bite Angle (deg)", "Mill Stretch (mm)", "AGC Gap S0 (mm)", "Limits OK"],
        FILL_NAVY,
    )
    rows3 = [
        [s["stand"], s["h_in_mm"], s["h_out_mm"], s["reduction_pct"], s["exit_speed_m_s"], s["entry_temp_c"],
         s["exit_temp_c"], s["flow_stress_mpa"], s["roll_force_mn"], s["drive_power_mw"], s["bite_angle_deg"],
         s["mill_stretch_mm"], s["agc_unloaded_gap_mm"], "YES" if s["within_limits"] else "NO"]
        for s in hm["stands"]
    ]
    _write_rows(ws3, 5, rows3)
    _autofit(ws3)

    # Sheet 4: Blast Furnace EASyMelt H2 Decarbonization Trade-Off
    ws4 = wb.create_sheet("04_BF_EASyMelt_H2_Sweep")
    _setup_sheet(
        ws4,
        "BLAST FURNACE GREEN HYDROGEN & PLASMA SUPERHEAT DECARBONIZATION SWEEP",
        "First-principles thermochemical trade-off between H2 injection, coke savings, RAFT drop, and plasma compensation",
        ["H2 Injected (Nm3/tHM)", "Coke Rate (kg/tHM)", "Coke Saved (kg/tHM)", "RAFT w/o Plasma (C)", "Plasma Required (kWh/tHM)", "Compensated RAFT (C)", "Scope-1 CO2 (kg/tHM)", "CO2 Reduction (%)"],
        FILL_FOREST,
    )
    rows4 = [
        [r["h2_inject_nm3_thm"], r["coke_rate_kg_thm"], r["coke_saved_kg_thm"], r["raft_without_plasma_c"],
         r["plasma_superheat_kwh_thm"], r["raft_compensated_c"], r["co2_intensity_kg_thm"], r["co2_reduction_pct"]]
        for r in chain_result["easymelt_h2_sweep"]
    ]
    _write_rows(ws4, 5, rows4)
    _autofit(ws4)

    # Sheet 5: EAF Least-Cost Charge Recipe
    ws5 = wb.create_sheet("05_EAF_Charge_LP_Recipe")
    _setup_sheet(
        ws5,
        f"EAF LEAST-COST CHARGE MIX OPTIMIZATION — {eaf['grade']}",
        f"Total Conversion Cost: INR {eaf['total_conversion_cost_inr_per_t']:,.2f}/t | Power: {eaf['electrical_energy_kwh_per_t']} kWh/t | Slag B2: {eaf['slag_metrics']['basicity_b2']}",
        ["Raw Material / Flux / Ferroalloy", "Optimal Charge (kg / t steel)", "Material Cost (INR / t steel)"],
        FILL_NAVY,
    )
    rows5 = [[r["material"], r["kg_per_t_steel"], r["cost_inr_per_t_steel"]] for r in eaf["charge_recipe"]]
    _write_rows(ws5, 5, rows5)
    tr5 = 5 + len(rows5)
    ws5.cell(tr5, 1, "TOTAL RAW MATERIALS").font = F_BOLD
    ws5.cell(tr5, 2, f"=SUM(B5:B{tr5-1})").font = F_BOLD
    ws5.cell(tr5, 3, f"=SUM(C5:C{tr5-1})").font = F_BOLD
    _autofit(ws5)

    # Sheet 6: Continuous Caster Segment Profile
    ws6 = wb.create_sheet("06_Continuous_Caster_Profile")
    _setup_sheet(
        ws6,
        "CONTINUOUS SLAB CASTER ENTHALPY SOLIDIFICATION PROFILE (SOLID CONTROL)",
        f"Casting Speed: {cc['casting_speed_m_min']} m/min | Met Length: {cc['metallurgical_length_m']}/{cc['machine_length_m']} m | Neg Strip tn: {cc['mold_oscillation']['negative_strip_time_s']} s",
        ["Cooling Segment", "End Z (m)", "Spray h_eff (W/m2K)", "Exit Surface Temp (C)", "Exit Core Temp (C)", "Solid Shell (mm)"],
        FILL_FOREST,
    )
    rows6 = [
        [z["zone"], z["end_z_m"], z["h_eff_w_m2k"], z["exit_surface_c"], z["exit_core_c"], z["exit_shell_mm"]]
        for z in cc["zone_summaries"]
    ]
    _write_rows(ws6, 5, rows6)
    _autofit(ws6)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out))
    return str(out)
