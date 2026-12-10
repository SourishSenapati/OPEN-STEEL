"""
Zero-Dependency Local HTTP Advisory Cockpit Server for OpenSteel-L2 v2.0.
Exposes all 8 clean-room Level 2 metallurgical engines + live CSV historian shadow audit.
Strictly Read-Only Level 2 Advisory Mode (never writes to Level 1 PLC registers).
"""

import json
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from opensteel_l2 import (
    GasNetworkConfig,
    solve_gas_dispatch_milp,
    SlabConfig,
    FurnaceZone,
    simulate_slab_reheating,
    analyze_mill_delay_strategy,
    combustion_flue_loss,
    BlastFurnaceInput,
    solve_blast_furnace,
    sweep_easymelt_hydrogen_injection,
    EAFTargetGrade,
    optimize_eaf_charge,
    VenturiScrubberInput,
    evaluate_venturi_scrubber,
    CoolingTowerInput,
    evaluate_cooling_tower,
    CasterConfig,
    simulate_continuous_caster,
    HotMillConfig,
    solve_hot_mill_pass_schedule,
    RunoutCoolingInput,
    solve_rot_cooling_and_mpm,
    BOFConverterInput,
    solve_bof_static_blow,
    run_gas_historian_csv_audit,
)

HTML_PATH = Path(__file__).resolve().parent / "index.html"


class CockpitHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, data: dict, code: int = 200):
        payload = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            body = HTML_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/health":
            self._send_json({"status": "ok", "version": "2.0.0", "mode": "READ_ONLY_L2_ADVISORY"})
        else:
            self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"error": "Invalid JSON"}, 400)
            return

        try:
            if self.path == "/api/gas":
                cfg = GasNetworkConfig(
                    price_ng_inr_per_knm3=float(body.get("ng_price", 42000.0)),
                    grid_tariff_peak_inr_mwh=float(body.get("peak_tariff", 9600.0)),
                    grid_tariff_offpeak_inr_mwh=float(body.get("offpeak_tariff", 5800.0)),
                    flare_penalty_inr_per_gj=float(body.get("flare_penalty", 180.0)),
                )
                csv_text = body.get("csv_text", "").strip()
                if csv_text:
                    self._send_json(run_gas_historian_csv_audit(csv_text, cfg))
                else:
                    self._send_json(solve_gas_dispatch_milp(cfg))
            elif self.path == "/api/bf":
                bf_in = BlastFurnaceInput(
                    coke_rate_kg=float(body.get("coke_rate", 385.0)),
                    pci_rate_kg=float(body.get("pci_rate", 155.0)),
                    blast_temp_c=float(body.get("blast_temp", 1180.0)),
                    blast_o2_pct=float(body.get("blast_o2", 25.0)),
                    h2_inject_nm3_thm=float(body.get("h2_inject", 0.0)),
                    electric_superheat_kwh_thm=float(body.get("plasma_kwh", 0.0)),
                )
                self._send_json({
                    "state": solve_blast_furnace(bf_in),
                    "easymelt_sweep": sweep_easymelt_hydrogen_injection(bf_in),
                })
            elif self.path == "/api/meltshop":
                bof = solve_bof_static_blow(BOFConverterInput(
                    hm_temp_c=float(body.get("hm_temp", 1360.0)),
                    hm_si_pct=float(body.get("hm_si", 0.65)),
                    target_turndown_temp_c=float(body.get("td_temp", 1650.0)),
                    target_slag_basicity_b2=float(body.get("bof_b2", 3.2)),
                ))
                eaf = optimize_eaf_charge(
                    target=EAFTargetGrade(
                        c_min_pct=float(body.get("c_min", 0.18)),
                        c_max_pct=float(body.get("c_max", 0.25)),
                        mn_min_pct=float(body.get("mn_min", 0.65)),
                        p_max_pct=float(body.get("p_max", 0.040)),
                        min_slag_basicity_b2=float(body.get("eaf_b2", 2.0)),
                    ),
                    electricity_tariff_inr_kwh=float(body.get("elec_tariff", 7.5)),
                )
                self._send_json({"bof": bof, "eaf": eaf})
            elif self.path == "/api/caster":
                cfg = CasterConfig(
                    slab_thickness_m=float(body.get("thickness_mm", 220.0)) / 1000.0,
                    slab_width_m=float(body.get("width_mm", 1500.0)) / 1000.0,
                    casting_speed_m_min=float(body.get("cast_speed", 1.15)),
                    tundish_temp_c=float(body.get("tundish_c", 1542.0)),
                    osc_freq_cpm=float(body.get("osc_freq", 135.0)),
                )
                self._send_json(simulate_continuous_caster(cfg))
            elif self.path == "/api/furnace":
                slab = SlabConfig(
                    thickness_m=float(body.get("thickness_mm", 220.0)) / 1000.0,
                    charge_temp_c=float(body.get("charge_temp_c", 30.0)),
                    target_dropout_c=float(body.get("target_c", 1220.0)),
                )
                zones = [
                    FurnaceZone("Preheating", 45.0, float(body.get("z1_c", 920.0))),
                    FurnaceZone("Heating-1", 50.0, float(body.get("z2_c", 1220.0))),
                    FurnaceZone("Heating-2", 45.0, float(body.get("z3_c", 1280.0))),
                    FurnaceZone("Soaking", 35.0, float(body.get("z4_c", 1250.0))),
                ]
                self._send_json({
                    "reheating": simulate_slab_reheating(slab, zones),
                    "delay_analysis": analyze_mill_delay_strategy(slab, delay_minutes=float(body.get("delay_min", 45.0))),
                    "combustion": combustion_flue_loss(excess_air_pct=float(body.get("excess_air_pct", 12.0))),
                })
            elif self.path == "/api/mill":
                cfg = HotMillConfig(
                    entry_thickness_mm=float(body.get("h_in", 32.0)),
                    target_exit_thickness_mm=float(body.get("h_out", 2.8)),
                    strip_width_mm=float(body.get("width_mm", 1250.0)),
                    entry_temp_c=float(body.get("entry_temp", 1040.0)),
                    exit_speed_m_s=float(body.get("exit_speed", 11.0)),
                    carbon_wt_pct=float(body.get("carbon_pct", 0.08)),
                )
                self._send_json(solve_hot_mill_pass_schedule(cfg))
            elif self.path == "/api/rot":
                inp = RunoutCoolingInput(
                    strip_thickness_mm=float(body.get("h_mm", 2.8)),
                    strip_speed_m_s=float(body.get("speed", 11.0)),
                    fdt_c=float(body.get("fdt", 875.0)),
                    target_coiling_temp_c=float(body.get("target_ct", 610.0)),
                    c_pct=float(body.get("c_pct", 0.14)),
                    mn_pct=float(body.get("mn_pct", 1.15)),
                    si_pct=float(body.get("si_pct", 0.25)),
                    nb_pct=float(body.get("nb_pct", 0.025)),
                )
                self._send_json(solve_rot_cooling_and_mpm(inp))
            elif self.path == "/api/utilities":
                sc = evaluate_venturi_scrubber(VenturiScrubberInput(
                    throat_velocity_m_s=float(body.get("throat_v", 115.0)),
                    liquid_to_gas_l_per_m3=float(body.get("lg_ratio", 2.0)),
                    inlet_dust_mg_nm3=float(body.get("inlet_dust", 2200.0)),
                ))
                ct = evaluate_cooling_tower(CoolingTowerInput(
                    circulating_flow_m3_h=float(body.get("circ_flow", 4500.0)),
                    cycles_of_concentration=float(body.get("coc", 4.5)),
                    water_ph=float(body.get("water_ph", 7.9)),
                    calcium_hardness_caco3_mg_l=float(body.get("ca_hard", 320.0)),
                ))
                self._send_json({"scrubber": sc, "cooling_tower": ct})
            else:
                self._send_json({"error": "Unknown API endpoint"}, 404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, 500)


def run_server(host: str = "127.0.0.1", port: int = 8090):
    server = HTTPServer((host, port), CockpitHandler)
    print(f"OpenSteel-L2 v2.0 Advisory Cockpit listening on http://{host}:{port} (Read-Only L2 Mode)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down OpenSteel-L2 server.")
        server.server_close()


if __name__ == "__main__":
    run_server()
