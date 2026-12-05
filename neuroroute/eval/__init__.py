"""Evaluation on a golden dataset (docs/DESIGN.md section 8).

    python -m neuroroute.eval                                   # offline, mock models, free
    python -m neuroroute.eval --llm openrouter --judge-model <openrouter id>

Files: dataset.py (golden items), metrics.py (recall/precision/MRR, RAG triad, correctness),
judge.py (LLM judge), baseline.py (simple fixed-model system), setup.py (isolated pipeline per run),
runner.py (runs everything), store.py (eval_results/*.json for the UI).
"""

from .dataset import GoldenItem, list_datasets, load_dataset
from .runner import EvalRunner
from .setup import EvalSetup, build_eval_setup
from .store import list_reports, load_report, save_report

__all__ = [
    "EvalRunner",
    "EvalSetup",
    "GoldenItem",
    "build_eval_setup",
    "list_datasets",
    "list_reports",
    "load_dataset",
    "load_report",
    "save_report",
]
