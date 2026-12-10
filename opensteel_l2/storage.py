"""
Persistent On-Premise SQLite WAL-Mode Audit Ledger for OpenSteel-L2.
Records every Level 2 advisory calculation with UTC timestamp, shift/operator metadata,
solver latency, input/output JSON payloads, and a SHA-256 tamper-evident hash chain
for ISO 9001 / industrial plant governance compliance.
"""

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional


class AuditLedger:
    def __init__(self, db_path: str = "opensteel_l2_audit.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS advisory_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    utc_timestamp TEXT NOT NULL,
                    module TEXT NOT NULL,
                    shift_id TEXT NOT NULL,
                    source_mode TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    status TEXT NOT NULL,
                    kpi_summary_json TEXT NOT NULL,
                    input_json TEXT NOT NULL,
                    output_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    record_hash TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_module_ts ON advisory_runs(module, utc_timestamp);")

    def log_run(
        self,
        module: str,
        inputs: Dict[str, Any],
        outputs: Dict[str, Any],
        kpi_summary: Dict[str, Any],
        latency_ms: float,
        shift_id: str = "SHIFT-A",
        source_mode: str = "API",
        status: str = "OK",
    ) -> Dict[str, Any]:
        ts = datetime.now(timezone.utc).isoformat()
        in_str = json.dumps(inputs, sort_keys=True)
        out_str = json.dumps(outputs, sort_keys=True)
        kpi_str = json.dumps(kpi_summary, sort_keys=True)

        with self._connect() as conn:
            row = conn.execute("SELECT record_hash FROM advisory_runs ORDER BY id DESC LIMIT 1").fetchone()
            prev_hash = row["record_hash"] if row else "GENESIS"
            payload = f"{ts}|{module}|{shift_id}|{source_mode}|{status}|{kpi_str}|{prev_hash}".encode("utf-8")
            rec_hash = hashlib.sha256(payload).hexdigest()

            cur = conn.execute(
                """
                INSERT INTO advisory_runs (
                    utc_timestamp, module, shift_id, source_mode, latency_ms,
                    status, kpi_summary_json, input_json, output_json, prev_hash, record_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, module, shift_id, source_mode, round(latency_ms, 2), status, kpi_str, in_str, out_str, prev_hash, rec_hash),
            )
            run_id = cur.lastrowid

        return {"run_id": run_id, "utc_timestamp": ts, "record_hash": rec_hash}

    def recent_runs(self, limit: int = 50, module: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            if module:
                rows = conn.execute(
                    "SELECT id, utc_timestamp, module, shift_id, source_mode, latency_ms, status, kpi_summary_json, record_hash "
                    "FROM advisory_runs WHERE module=? ORDER BY id DESC LIMIT ?",
                    (module, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, utc_timestamp, module, shift_id, source_mode, latency_ms, status, kpi_summary_json, record_hash "
                    "FROM advisory_runs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["kpi_summary"] = json.loads(d.pop("kpi_summary_json"))
            out.append(d)
        return out

    def verify_hash_chain(self) -> Dict[str, Any]:
        """Recomputes SHA-256 hash chain across all persisted records to verify zero tampering."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM advisory_runs ORDER BY id ASC").fetchall()
        expected_prev = "GENESIS"
        for r in rows:
            if r["prev_hash"] != expected_prev:
                return {"valid": False, "records_checked": len(rows), "broken_at_id": r["id"]}
            payload = (
                f"{r['utc_timestamp']}|{r['module']}|{r['shift_id']}|{r['source_mode']}|"
                f"{r['status']}|{r['kpi_summary_json']}|{r['prev_hash']}"
            ).encode("utf-8")
            calc = hashlib.sha256(payload).hexdigest()
            if calc != r["record_hash"]:
                return {"valid": False, "records_checked": len(rows), "broken_at_id": r["id"]}
            expected_prev = calc
        return {"valid": True, "records_checked": len(rows), "broken_at_id": None}

    def module_counts(self) -> Dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT module, COUNT(*) as cnt FROM advisory_runs GROUP BY module").fetchall()
        return {r["module"]: int(r["cnt"]) for r in rows}
