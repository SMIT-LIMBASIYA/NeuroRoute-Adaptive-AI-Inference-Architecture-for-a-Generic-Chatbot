"""Save and list evaluation reports as JSON files (``eval_results/`` by default, NEUROROUTE_EVAL_DIR)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..ops.seed import PROJECT_ROOT


def results_dir() -> Path:
    path = Path(os.getenv("NEUROROUTE_EVAL_DIR", PROJECT_ROOT / "eval_results"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_report(report: dict) -> Path:
    path = results_dir() / f"{report['run_id']}_{report['dataset']}_{report['config']['llm']}.json"
    path.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    return path


def _brief(report: dict, path: Path) -> dict:
    nr = report["summary"]["neuroroute"]
    return {"run_id": report["run_id"], "created_at": report["created_at"], "dataset": report["dataset"],
            "llm": report["config"]["llm"], "kb": report["config"]["kb"], "judge": report["config"]["judge"],
            "items": report["items_count"], "correctness": nr.get("correctness"),
            "cost_per_1k_usd": nr["cost"]["per_1k_usd"], "p95_ms": nr["latency"]["p95_ms"], "file": path.name}


def list_reports(limit: int = 50) -> list[dict]:
    out = []
    for path in sorted(results_dir().glob("*.json"), reverse=True)[:limit]:
        try:
            out.append(_brief(json.loads(path.read_text(encoding="utf-8")), path))
        except (ValueError, KeyError):
            continue
    return out


def load_report(run_id: str) -> dict | None:
    if not re.fullmatch(r"[\w-]+", run_id):  # run ids are generated; refuse anything path-like
        return None
    for path in results_dir().glob(f"{run_id}_*.json"):
        return json.loads(path.read_text(encoding="utf-8"))
    return None
