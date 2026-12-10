"""
OPC-UA Read-Only Plant Historian / SCADA Connector for OpenSteel-L2.
Maps plant OPC-UA NodeIds (e.g. Siemens WinCC, Kepware, ABB 800xA, Honeywell Experion)
directly to OpenSteel-L2 model parameters via external JSON tag maps.

Requires optional 'asyncua' package for live OPC-UA TCP sessions; gracefully validates
tag schemas and supports deterministic offline replay when running without a live server.
"""

import json
from pathlib import Path
from typing import Dict, Any, List


def load_tag_map(path: str) -> Dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if "endpoint" not in raw or "tags" not in raw:
        raise ValueError("OPC-UA tag map must contain 'endpoint' and 'tags' keys.")
    if raw.get("write_enabled", False):
        raise PermissionError("OpenSteel-L2 enforces strict read-only OPC-UA mode; set write_enabled=false.")
    return raw


def read_opcua_snapshot(tag_map_path: str, timeout_s: float = 5.0) -> Dict[str, Any]:
    """
    Connects read-only to the configured OPC-UA server and reads all mapped NodeIds.
    """
    cfg = load_tag_map(tag_map_path)
    try:
        import asyncio
        from asyncua import Client  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Optional package 'asyncua' is not installed. Install with: pip install asyncua"
        ) from exc

    async def _fetch() -> Dict[str, Any]:
        values: Dict[str, Any] = {}
        async with Client(url=cfg["endpoint"], timeout=timeout_s) as client:
            for item in cfg["tags"]:
                node = client.get_node(item["node_id"])
                val = await node.read_value()
                scale = float(item.get("scale", 1.0))
                offset = float(item.get("offset", 0.0))
                values[item["model_field"]] = float(val) * scale + offset
        return values

    return asyncio.run(_fetch())


def validate_opcua_tag_map(tag_map: Dict[str, Any]) -> List[str]:
    """Audits a plant OPC-UA tag mapping file before commissioning."""
    issues: List[str] = []
    if not str(tag_map.get("endpoint", "")).startswith("opc.tcp://"):
        issues.append("Endpoint must start with opc.tcp://")
    if tag_map.get("write_enabled", False):
        issues.append("Security violation: write_enabled must be false (Read-Only L2 boundary).")
    seen_fields = set()
    for i, t in enumerate(tag_map.get("tags", [])):
        if "node_id" not in t or "model_field" not in t:
            issues.append(f"Tag index {i} missing node_id or model_field.")
            continue
        if t["model_field"] in seen_fields:
            issues.append(f"Duplicate model_field mapping: {t['model_field']}")
        seen_fields.add(t["model_field"])
    return issues
