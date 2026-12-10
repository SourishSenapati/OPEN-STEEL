"""
OpenSteel-L2 v2.0 Command-Line Interface & End-to-End Integrated Plant Chain Runner.
Usage:
    py -m opensteel_l2.cli --module all
    py -m opensteel_l2.cli --module serve --port 8090
    py -m opensteel_l2.cli --csv-audit path/to/plant_gas_log.csv
"""

import argparse
import json
import sys
from pathlib import Path

from .gas_dispatch import GasNetworkConfig, solve_gas_dispatch_milp
from .furnace_thermal import SlabConfig, FurnaceZone, simulate_slab_reheating, analyze_mill_delay_strategy, combustion_flue_loss
from .iron_steel_thermo import BlastFurnaceInput, solve_blast_furnace, sweep_easymelt_hydrogen_injection, optimize_eaf_charge
from .plant_utilities import VenturiScrubberInput, evaluate_venturi_scrubber, CoolingTowerInput, evaluate_cooling_tower
from .continuous_caster import CasterConfig, simulate_continuous_caster
from .rolling_mill_psc import HotMillConfig, solve_hot_mill_pass_schedule
from .cooling_microstructure import RunoutCoolingInput, solve_rot_cooling_and_mpm
from .bof_secondary_met import BOFConverterInput, solve_bof_static_blow, run_gas_historian_csv_audit


def run_integrated_steelworks_chain() -> dict:
    """Executes the full linked Hot Metal -> BOF -> Caster -> Reheat -> Hot Mill -> ROT/MPM -> Gas/Utilities chain."""
    # 1. Ironmaking (BF + EASyMelt H2)
    bf_in = BlastFurnaceInput()
    bf_res = solve_blast_furnace(bf_in)
    easymelt_sweep = sweep_easymelt_hydrogen_injection(bf_in)

    # 2. Steelmaking (BOF Static Blow linked to BF hot metal chemistry + EAF LP)
    bof_in = BOFConverterInput(hm_c_pct=bf_in.hm_c_pct, hm_si_pct=bf_in.hm_si_pct, hm_mn_pct=bf_in.hm_mn_pct)
    bof_res = solve_bof_static_blow(bof_in)
    eaf_res = optimize_eaf_charge()

    # 3. Continuous Casting (Solid Control) -> produces 220 mm slab
    caster_cfg = CasterConfig(slab_thickness_m=0.220)
    caster_res = simulate_continuous_caster(caster_cfg)

    # 4. Reheating Furnace (Prometheus) -> reheats 220 mm cast slab
    slab = SlabConfig(thickness_m=caster_cfg.slab_thickness_m)
    zones = [
        FurnaceZone("Preheating", 45.0, 920.0),
        FurnaceZone("Heating-1", 50.0, 1220.0),
        FurnaceZone("Heating-2", 45.0, 1280.0),
        FurnaceZone("Soaking", 35.0, 1250.0),
    ]
    furnace_res = simulate_slab_reheating(slab, zones)
    delay_res = analyze_mill_delay_strategy(slab, delay_minutes=45.0)
    comb_res = combustion_flue_loss(excess_air_pct=12.0, flue_exit_temp_c=400.0, air_preheat_temp_c=380.0)

    # 5. 7-Stand Hot Strip Mill (PSC/FTC) -> rolls transfer bar to 2.8 mm HR coil
    mill_cfg = HotMillConfig(target_exit_thickness_mm=2.8, exit_speed_m_s=11.0)
    mill_res = solve_hot_mill_pass_schedule(mill_cfg)

    # 6. Runout Table Laminar Cooling & Microstructure (CSC/MPM) linked directly to Mill FDT & gauge
    rot_in = RunoutCoolingInput(
        strip_thickness_mm=mill_res["exit_thickness_mm"],
        strip_speed_m_s=mill_cfg.exit_speed_m_s,
        fdt_c=mill_res["finishing_delivery_temp_c"],
        target_coiling_temp_c=610.0,
    )
    rot_res = solve_rot_cooling_and_mpm(rot_in)

    # 7. Plant-Wide Off-Gas MILP Dispatch (Viridis)
    gas_res = solve_gas_dispatch_milp(GasNetworkConfig())

    # 8. Plant Utilities (GCP Venturi Scrubber & Cooling Tower LSI)
    scrubber_res = evaluate_venturi_scrubber(VenturiScrubberInput())
    ct_res = evaluate_cooling_tower(CoolingTowerInput())

    return {
        "blast_furnace": bf_res,
        "easymelt_h2_sweep": easymelt_sweep,
        "bof_converter": bof_res,
        "eaf_charge_lp": eaf_res,
        "continuous_caster": caster_res,
        "furnace_thermal": {"standard_cycle": furnace_res, "delay_45min": delay_res, "combustion": comb_res},
        "hot_strip_mill": mill_res,
        "rot_cooling_mpm": rot_res,
        "gas_dispatch": gas_res,
        "venturi_scrubber": scrubber_res,
        "cooling_tower": ct_res,
    }


def main():
    parser = argparse.ArgumentParser(description="OpenSteel-L2 v2.0: Complete Open-Source Steelworks Level 2 Suite")
    parser.add_argument(
        "--module",
        choices=["all", "gas", "bf", "bof", "eaf", "caster", "furnace", "mill", "rot", "utilities", "serve"],
        default="all",
    )
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--csv-audit", type=str, default="", help="Path to 24h plant off-gas historian CSV for shadow MILP audit")
    parser.add_argument("--excel-report", type=str, default="", help="Path to export 6-sheet Executive Plant Audit Excel (.xlsx)")
    parser.add_argument("--json-out", type=str, default="")
    args = parser.parse_args()

    if args.module == "serve":
        from .api_server import create_server
        srv = create_server(host="127.0.0.1", port=args.port)
        print(f"OpenSteel-L2 Production Advisory Server listening on http://127.0.0.1:{args.port} (API v1 + Prometheus + Audit DB)")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            srv.server_close()
        return

    if args.csv_audit:
        txt = Path(args.csv_audit).read_text(encoding="utf-8")
        audit = run_gas_historian_csv_audit(txt)
        print(json.dumps(audit["baseline_comparison"], indent=2))
        if args.json_out:
            Path(args.json_out).write_text(json.dumps(audit, indent=2), encoding="utf-8")
        return

    res = run_integrated_steelworks_chain()
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    if args.excel_report:
        from .reporting import generate_plant_audit_excel
        out_xlsx = generate_plant_audit_excel(res, args.excel_report)
        print(f"Exported 6-sheet Executive Plant Audit Excel -> {out_xlsx}")

    if args.module in ("all", "bf"):
        b, sw = res["blast_furnace"], res["easymelt_h2_sweep"]
        print(f"[1] BLAST FURNACE (BFXpert/EASyMelt) : RAFT={b['raft_c']:.1f} C | eta_CO={b['eta_co_pct']:.1f}% | CO2={b['co2_intensity_kg_thm']:.0f} kg/tHM | 200Nm3 H2 -> -{sw[4]['co2_reduction_pct']}% CO2")
    if args.module in ("all", "bof"):
        bof = res["bof_converter"]
        print(f"[2] BOF CONVERTER STATIC BLOW        : HM={bof['hot_metal_kg_per_t']} kg/t + Scrap={bof['scrap_coolant_kg_per_t']} kg/t | O2={bof['oxygen_blow_nm3_per_t']} Nm3/t | Lime={bof['burnt_lime_kg_per_t']} kg/t | BOFG={bof['bofg_recoverable_nm3_per_t']} Nm3/t")
    if args.module in ("all", "eaf"):
        e = res["eaf_charge_lp"]
        print(f"[3] EAF CHARGE MIX LP                : INR {e['total_conversion_cost_inr_per_t']:,.0f}/t ({e['electrical_energy_kwh_per_t']} kWh/t) | C={e['achieved_chemistry_pct']['C']}% Mn={e['achieved_chemistry_pct']['Mn']}% B2={e['slag_metrics']['basicity_b2']}")
    if args.module in ("all", "caster"):
        cc = res["continuous_caster"]
        print(f"[4] CONTINUOUS CASTER (Solid Ctrl)   : Speed={cc['casting_speed_m_min']} m/min ({cc['strand_throughput_tph']} t/h) | Mold Shell={cc['mold_exit_shell_mm']} mm | MetLen={cc['metallurgical_length_m']}/{cc['machine_length_m']} m | MaxSafe={cc['recommended_max_speed_m_min']} m/min")
    if args.module in ("all", "furnace"):
        f, d = res["furnace_thermal"]["standard_cycle"], res["furnace_thermal"]["delay_45min"]
        print(f"[5] REHEATING FURNACE (Prometheus)   : Dropout={f['dropout_mean_c']:.1f} C (dT={f['surface_to_core_delta_c']:.1f} C) | Fuel={f['specific_fuel_gj_per_t']:.3f} GJ/t | Scale={f['metallic_scale_loss_kg_per_t']:.2f} kg/t | 45m Delay Save=INR {d['total_delay_savings_inr_per_t']:.0f}/t")
    if args.module in ("all", "mill"):
        m = res["hot_strip_mill"]
        print(f"[6] HOT STRIP MILL 7-STAND (PSC/FTC) : {m['entry_thickness_mm']}->{m['exit_thickness_mm']} mm | FDT={m['finishing_delivery_temp_c']} C | Power={m['total_mill_power_mw']} MW ({m['specific_rolling_energy_kwh_t']} kWh/t) | MaxForce={m['max_stand_force_mn']} MN | LimitsOK={m['all_stands_within_limits']}")
    if args.module in ("all", "rot"):
        r = res["rot_cooling_mpm"]
        mp = r["mechanical_properties"]
        print(f"[7] ROT COOLING & MPM (CSC/MPM)      : Headers={r['active_water_headers']}/{r['available_headers']} | CT={r['achieved_coiling_temp_c']} C | d_alpha={r['microstructure']['ferrite_grain_size_um']} um | YS={mp['yield_strength_mpa']} MPa | UTS={mp['uts_mpa']} MPa | {mp['qualified_grade']}")
    if args.module in ("all", "gas"):
        g = res["gas_dispatch"]
        bc = g["baseline_comparison"]
        print(f"[8] OFF-GAS MILP DISPATCH (Viridis)  : Flaring {bc['baseline_flared_gj']:.0f}->{g['total_flared_gj']:.0f} GJ/d ({bc['flaring_reduction_pct']:.1f}% cut) | Savings=INR {bc['daily_savings_inr']:,.0f}/d (INR {bc['annual_savings_inr_crores']:.2f} Cr/yr)")
    if args.module in ("all", "utilities"):
        sc, ct = res["venturi_scrubber"], res["cooling_tower"]
        print(f"[9] GCP SCRUBBER & COOLING TOWER     : Scrubber Out={sc['outlet_dust_mg_nm3']} mg/Nm3 (CPCB={sc['cpcb_compliant']}) | CT Heat={ct['heat_rejected_mw']} MW | Makeup={ct['makeup_water_m3_h']} m3/h | LSI={ct['langelier_saturation_index']}")


if __name__ == "__main__":
    main()
