"""
Production Multi-Threaded Level 2 Industrial Process Server for OpenSteel-L2.
Features:
- Versioned REST API (/api/v1/*) + backward-compatible /api/* cockpit routes
- Strict physical-bounds input validation (HTTP 422 on out-of-range parameters)
- Persistent SQLite WAL-mode SHA-256 hash-chained audit ledger
- Prometheus /api/v1/metrics text exposition endpoint for Grafana dashboards
- On-demand executive Excel (.xlsx) audit report download (/api/v1/report/excel)
- Optional OT DMZ Bearer Token authentication via OPENSTEEL_API_KEY env var
- Structured JSON operational logging
"""

import json
import logging
import os
import tempfile
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Dict, Any, Tuple, Optional

from . import (
    __version__,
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
from .cli import run_integrated_steelworks_chain
from .storage import AuditLedger
from .reporting import generate_plant_audit_excel

logger = logging.getLogger("opensteel_l2.server")
if not logger.handlers:
    h = logging.StreamHandler()
    h.setFormatter(logging.Formatter('{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":%(message)s}'))
    logger.addHandler(h)
    logger.setLevel(logging.INFO)


class ValidationError(ValueError):
    """Raised when an API input violates engineering bounds."""


def _num(body: Dict[str, Any], key: str, default: float, lo: float, hi: float) -> float:
    raw = body.get(key, default)
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Field '{key}' must be numeric (got {raw!r}).") from exc
    if not (lo <= val <= hi):
        raise ValidationError(f"Field '{key}'={val} outside valid engineering range [{lo}, {hi}].")
    return val


def create_server(
    host: str = "127.0.0.1",
    port: int = 8090,
    db_path: str = "data/opensteel_l2_audit.db",
    api_key: Optional[str] = None,
) -> ThreadingHTTPServer:
    ledger = AuditLedger(db_path=db_path)
    configured_key = api_key if api_key is not None else os.environ.get("OPENSTEEL_API_KEY", "").strip()
    html_path = Path(__file__).resolve().parent.parent / "cockpit" / "index.html"
    start_time = time.time()
    metrics_state = {"requests_total": 0, "errors_total": 0, "last_latency_ms": {}}

    class ProductionHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _check_auth(self) -> bool:
            if not configured_key:
                return True
            auth = self.headers.get("Authorization", "")
            return auth == f"Bearer {configured_key}"

        def _send_json(self, data: Dict[str, Any], code: int = 200):
            payload = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-OpenSteel-Mode", "READ-ONLY-L2-ADVISORY")
            self.end_headers()
            self.wfile.write(payload)

        def _send_text(self, text: str, content_type: str = "text/plain; charset=utf-8", code: int = 200):
            payload = text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            p = self.path.split("?")[0]
            if p in ("/", "/index.html") and html_path.exists():
                body = html_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if p in ("/api/health", "/api/v1/health"):
                self._send_json({
                    "status": "healthy",
                    "version": __version__,
                    "mode": "READ_ONLY_L2_ADVISORY",
                    "uptime_seconds": round(time.time() - start_time, 1),
                    "audit_db": str(ledger.db_path),
                })
                return

            if p == "/api/v1/metrics":
                counts = ledger.module_counts()
                lines = [
                    "# HELP opensteel_uptime_seconds Process uptime in seconds",
                    "# TYPE opensteel_uptime_seconds gauge",
                    f"opensteel_uptime_seconds {time.time() - start_time:.2f}",
                    "# HELP opensteel_requests_total Total POST optimization requests served",
                    "# TYPE opensteel_requests_total counter",
                    f"opensteel_requests_total {metrics_state['requests_total']}",
                    "# HELP opensteel_errors_total Total failed/invalid requests",
                    "# TYPE opensteel_errors_total counter",
                    f"opensteel_errors_total {metrics_state['errors_total']}",
                    "# HELP opensteel_audit_runs_total Persisted Level 2 advisory runs by module",
                    "# TYPE opensteel_audit_runs_total counter",
                ]
                for mod, cnt in sorted(counts.items()):
                    lines.append(f'opensteel_audit_runs_total{{module="{mod}"}} {cnt}')
                for mod, lat in sorted(metrics_state["last_latency_ms"].items()):
                    lines.append(f'opensteel_solver_latency_ms{{module="{mod}"}} {lat:.2f}')
                self._send_text("\n".join(lines) + "\n", "text/plain; version=0.0.4; charset=utf-8")
                return

            if p == "/api/v1/audit/runs":
                if not self._check_auth():
                    self._send_json({"error": "Unauthorized"}, 401)
                    return
                self._send_json({"runs": ledger.recent_runs(limit=50)})
                return

            if p == "/api/v1/audit/verify":
                if not self._check_auth():
                    self._send_json({"error": "Unauthorized"}, 401)
                    return
                self._send_json(ledger.verify_hash_chain())
                return

            if p == "/api/v1/report/excel":
                if not self._check_auth():
                    self._send_json({"error": "Unauthorized"}, 401)
                    return
                chain = run_integrated_steelworks_chain()
                with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
                    tmp_path = tf.name
                try:
                    generate_plant_audit_excel(chain, tmp_path)
                    data = Path(tmp_path).read_bytes()
                finally:
                    Path(tmp_path).unlink(missing_ok=True)
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.send_header("Content-Disposition", 'attachment; filename="OpenSteel_L2_Plant_Audit.xlsx"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            self._send_json({"error": f"Unknown GET route: {p}"}, 404)

        def do_POST(self):
            metrics_state["requests_total"] += 1
            if not self._check_auth():
                metrics_state["errors_total"] += 1
                self._send_json({"error": "Unauthorized: missing or invalid Bearer token"}, 401)
                return

            p = self.path.split("?")[0]
            # Normalize /api/v1/X and /api/X to module name X
            if p.startswith("/api/v1/"):
                mod = p[len("/api/v1/"):]
            elif p.startswith("/api/"):
                mod = p[len("/api/"):]
            else:
                metrics_state["errors_total"] += 1
                self._send_json({"error": f"Unknown POST route: {p}"}, 404)
                return

            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValidationError("Request body must be a JSON object.")
            except Exception as exc:
                metrics_state["errors_total"] += 1
                self._send_json({"error": f"Malformed JSON: {exc}"}, 400)
                return

            shift_id = str(body.get("shift_id", self.headers.get("X-Shift-ID", "SHIFT-A")))
            t0 = time.perf_counter()
            try:
                result, kpi = self._dispatch(mod, body)
                latency_ms = (time.perf_counter() - t0) * 1000.0
                metrics_state["last_latency_ms"][mod] = latency_ms
                audit_meta = ledger.log_run(
                    module=mod,
                    inputs={k: v for k, v in body.items() if k != "csv_text"},
                    outputs={"kpi": kpi},
                    kpi_summary=kpi,
                    latency_ms=latency_ms,
                    shift_id=shift_id,
                    source_mode="REST_API",
                    status="OK",
                )
                result["_audit"] = {**audit_meta, "latency_ms": round(latency_ms, 2)}
                logger.info(json.dumps({"event": "solve_ok", "module": mod, "latency_ms": round(latency_ms, 2), "run_id": audit_meta["run_id"]}))
                self._send_json(result, 200)
            except ValidationError as ve:
                metrics_state["errors_total"] += 1
                self._send_json({"error": "Validation failed", "detail": str(ve)}, 422)
            except KeyError:
                metrics_state["errors_total"] += 1
                self._send_json({"error": f"Unknown module endpoint: {mod}"}, 404)
            except Exception as exc:
                metrics_state["errors_total"] += 1
                logger.error(json.dumps({"event": "solve_err", "module": mod, "error": str(exc)}))
                self._send_json({"error": "Solver execution failed", "detail": str(exc)}, 500)

        def _dispatch(self, mod: str, body: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
            if mod == "gas":
                cfg = GasNetworkConfig(
                    price_ng_inr_per_knm3=_num(body, "ng_price", 42000.0, 5000.0, 200000.0),
                    grid_tariff_peak_inr_mwh=_num(body, "peak_tariff", 9600.0, 1000.0, 30000.0),
                    grid_tariff_offpeak_inr_mwh=_num(body, "offpeak_tariff", 5800.0, 500.0, 25000.0),
                    flare_penalty_inr_per_gj=_num(body, "flare_penalty", 180.0, 0.0, 5000.0),
                )
                csv_text = str(body.get("csv_text", "")).strip()
                res = run_gas_historian_csv_audit(csv_text, cfg) if csv_text else solve_gas_dispatch_milp(cfg)
                kpi = {
                    "daily_savings_inr": round(res["baseline_comparison"]["daily_savings_inr"], 0),
                    "flaring_gj": round(res["total_flared_gj"], 1),
                }
                return res, kpi

            if mod == "bf":
                bf_in = BlastFurnaceInput(
                    coke_rate_kg=_num(body, "coke_rate", 385.0, 180.0, 650.0),
                    pci_rate_kg=_num(body, "pci_rate", 155.0, 0.0, 260.0),
                    blast_temp_c=_num(body, "blast_temp", 1180.0, 900.0, 1350.0),
                    blast_o2_pct=_num(body, "blast_o2", 25.0, 21.0, 38.0),
                    h2_inject_nm3_thm=_num(body, "h2_inject", 0.0, 0.0, 400.0),
                    electric_superheat_kwh_thm=_num(body, "plasma_kwh", 0.0, 0.0, 500.0),
                )
                st = solve_blast_furnace(bf_in)
                sw = sweep_easymelt_hydrogen_injection(bf_in)
                return {"state": st, "easymelt_sweep": sw}, {"raft_c": round(st["raft_c"], 1), "co2_kg_thm": round(st["co2_intensity_kg_thm"], 1)}

            if mod == "meltshop":
                bof = solve_bof_static_blow(BOFConverterInput(
                    hm_temp_c=_num(body, "hm_temp", 1360.0, 1200.0, 1480.0),
                    hm_si_pct=_num(body, "hm_si", 0.65, 0.15, 1.50),
                    target_turndown_temp_c=_num(body, "td_temp", 1650.0, 1580.0, 1720.0),
                    target_slag_basicity_b2=_num(body, "bof_b2", 3.2, 2.2, 4.5),
                ))
                eaf = optimize_eaf_charge(
                    target=EAFTargetGrade(
                        c_min_pct=_num(body, "c_min", 0.18, 0.03, 0.80),
                        c_max_pct=_num(body, "c_max", 0.25, 0.05, 1.00),
                        mn_min_pct=_num(body, "mn_min", 0.65, 0.15, 1.80),
                        p_max_pct=_num(body, "p_max", 0.040, 0.015, 0.080),
                        min_slag_basicity_b2=_num(body, "eaf_b2", 2.0, 1.4, 3.5),
                    ),
                    electricity_tariff_inr_kwh=_num(body, "elec_tariff", 7.5, 2.0, 20.0),
                )
                return {"bof": bof, "eaf": eaf}, {"bof_o2_nm3_t": bof["oxygen_blow_nm3_per_t"], "eaf_cost_inr_t": eaf["total_conversion_cost_inr_per_t"]}

            if mod == "caster":
                cfg = CasterConfig(
                    slab_thickness_m=_num(body, "thickness_mm", 220.0, 90.0, 320.0) / 1000.0,
                    slab_width_m=_num(body, "width_mm", 1500.0, 600.0, 2500.0) / 1000.0,
                    casting_speed_m_min=_num(body, "cast_speed", 1.15, 0.50, 2.20),
                    tundish_temp_c=_num(body, "tundish_c", 1542.0, 1518.0, 1585.0),
                    osc_freq_cpm=_num(body, "osc_freq", 135.0, 60.0, 280.0),
                )
                res = simulate_continuous_caster(cfg)
                return res, {"met_length_m": res["metallurgical_length_m"], "breakout_risk": res["liquid_core_breakout_risk"]}

            if mod == "furnace":
                slab = SlabConfig(
                    thickness_m=_num(body, "thickness_mm", 220.0, 100.0, 320.0) / 1000.0,
                    charge_temp_c=_num(body, "charge_temp_c", 30.0, 20.0, 800.0),
                    target_dropout_c=_num(body, "target_c", 1220.0, 1050.0, 1300.0),
                )
                zones = [
                    FurnaceZone("Preheating", 45.0, _num(body, "z1_c", 920.0, 600.0, 1150.0)),
                    FurnaceZone("Heating-1", 50.0, _num(body, "z2_c", 1220.0, 900.0, 1350.0)),
                    FurnaceZone("Heating-2", 45.0, _num(body, "z3_c", 1280.0, 1000.0, 1380.0)),
                    FurnaceZone("Soaking", 35.0, _num(body, "z4_c", 1250.0, 1050.0, 1350.0)),
                ]
                rh = simulate_slab_reheating(slab, zones)
                dl = analyze_mill_delay_strategy(slab, delay_minutes=_num(body, "delay_min", 45.0, 5.0, 180.0))
                cb = combustion_flue_loss(excess_air_pct=_num(body, "excess_air_pct", 12.0, 2.0, 80.0))
                return {"reheating": rh, "delay_analysis": dl, "combustion": cb}, {"dropout_c": round(rh["dropout_mean_c"], 1), "scale_kg_t": round(rh["metallic_scale_loss_kg_per_t"], 2)}

            if mod == "mill":
                cfg = HotMillConfig(
                    entry_thickness_mm=_num(body, "h_in", 32.0, 18.0, 60.0),
                    target_exit_thickness_mm=_num(body, "h_out", 2.8, 1.2, 16.0),
                    strip_width_mm=_num(body, "width_mm", 1250.0, 600.0, 2200.0),
                    entry_temp_c=_num(body, "entry_temp", 1040.0, 920.0, 1150.0),
                    exit_speed_m_s=_num(body, "exit_speed", 11.0, 4.0, 22.0),
                    carbon_wt_pct=_num(body, "carbon_pct", 0.08, 0.01, 0.80),
                )
                res = solve_hot_mill_pass_schedule(cfg)
                return res, {"fdt_c": res["finishing_delivery_temp_c"], "power_mw": res["total_mill_power_mw"]}

            if mod == "rot":
                inp = RunoutCoolingInput(
                    strip_thickness_mm=_num(body, "h_mm", 2.8, 1.2, 16.0),
                    strip_speed_m_s=_num(body, "speed", 11.0, 4.0, 22.0),
                    fdt_c=_num(body, "fdt", 875.0, 780.0, 960.0),
                    target_coiling_temp_c=_num(body, "target_ct", 610.0, 450.0, 720.0),
                    c_pct=_num(body, "c_pct", 0.14, 0.02, 0.60),
                    mn_pct=_num(body, "mn_pct", 1.15, 0.20, 2.00),
                    si_pct=_num(body, "si_pct", 0.25, 0.02, 0.80),
                    nb_pct=_num(body, "nb_pct", 0.025, 0.0, 0.08),
                )
                res = solve_rot_cooling_and_mpm(inp)
                return res, {"ct_c": res["achieved_coiling_temp_c"], "ys_mpa": res["mechanical_properties"]["yield_strength_mpa"]}

            if mod == "utilities":
                sc = evaluate_venturi_scrubber(VenturiScrubberInput(
                    throat_velocity_m_s=_num(body, "throat_v", 115.0, 40.0, 160.0),
                    liquid_to_gas_l_per_m3=_num(body, "lg_ratio", 2.0, 0.4, 4.5),
                    inlet_dust_mg_nm3=_num(body, "inlet_dust", 2200.0, 100.0, 25000.0),
                ))
                ct = evaluate_cooling_tower(CoolingTowerInput(
                    circulating_flow_m3_h=_num(body, "circ_flow", 4500.0, 100.0, 50000.0),
                    cycles_of_concentration=_num(body, "coc", 4.5, 1.5, 10.0),
                    water_ph=_num(body, "water_ph", 7.9, 6.0, 9.5),
                    calcium_hardness_caco3_mg_l=_num(body, "ca_hard", 320.0, 20.0, 1500.0),
                ))
                return {"scrubber": sc, "cooling_tower": ct}, {"scrubber_dust_mg_nm3": sc["outlet_dust_mg_nm3"], "lsi": ct["langelier_saturation_index"]}

            if mod == "chain":
                res = run_integrated_steelworks_chain()
                return res, {
                    "gas_savings_cr_yr": round(res["gas_dispatch"]["baseline_comparison"]["annual_savings_inr_crores"], 2),
                    "fdt_c": res["hot_strip_mill"]["finishing_delivery_temp_c"],
                }

            raise KeyError(mod)

    return ThreadingHTTPServer((host, port), ProductionHandler)


def main():
    host = os.environ.get("OPENSTEEL_HOST", "0.0.0.0")
    port = int(os.environ.get("OPENSTEEL_PORT", "8090"))
    db_path = os.environ.get("OPENSTEEL_AUDIT_DB", "data/opensteel_l2_audit.db")
    srv = create_server(host=host, port=port, db_path=db_path)
    logger.info(json.dumps({"event": "server_start", "host": host, "port": port, "db": db_path, "version": __version__}))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.server_close()


if __name__ == "__main__":
    main()
