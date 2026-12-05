"""Evaluation routes: list datasets and past runs, start a run in the background, poll its progress.

A run builds its own isolated pipeline (see neuroroute/eval/setup.py), so it never touches the
serving cache, memory or request logs. Only one run at a time.
"""

from __future__ import annotations

import threading
import traceback

from fastapi import APIRouter, Depends, HTTPException

from ...eval import EvalRunner, build_eval_setup, list_datasets, list_reports, load_dataset, load_report, save_report
from ...eval.dataset import DATASET_DIR
from ..deps import require_admin
from ..schemas import EvalRunIn

router = APIRouter(prefix="/eval", tags=["evaluation"], dependencies=[Depends(require_admin)])


class EvalJob:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: dict = {"running": False, "done": 0, "total": 0, "current": None, "run_id": None, "error": None}

    def start(self, body: EvalRunIn) -> None:
        with self._lock:
            if self.state["running"]:
                raise HTTPException(status_code=409, detail="an evaluation is already running")
            self.state = {"running": True, "done": 0, "total": 0, "current": "building pipeline",
                          "run_id": None, "error": None, "llm": body.llm}
        threading.Thread(target=self._run, args=(body,), daemon=True).start()

    def _progress(self, done: int, total: int, label: str) -> None:
        self.state.update(done=done, total=total, current=label)

    def _run(self, body: EvalRunIn) -> None:
        try:
            name, items = load_dataset(DATASET_DIR / f"{body.dataset}.json")
            if body.limit:
                items = items[:body.limit]
            kb = body.kb or ("sample" if body.llm == "mock" else "full")
            setup = build_eval_setup(body.llm, kb, body.judge_model)
            try:
                report = EvalRunner(setup, with_baselines=body.baselines, progress=self._progress).run(items, name)
            finally:
                setup.pipeline.close()
            save_report(report)
            self.state.update(running=False, run_id=report["run_id"], current="done")
        except Exception as exc:  # report the failure to the UI instead of dying silently
            traceback.print_exc()
            self.state.update(running=False, error=f"{type(exc).__name__}: {exc}", current="failed")


job = EvalJob()


@router.get("/datasets")
def datasets() -> dict:
    return {"datasets": list_datasets()}


@router.get("/runs")
def runs() -> dict:
    return {"runs": list_reports()}


@router.get("/runs/{run_id}")
def run(run_id: str) -> dict:
    report = load_report(run_id)
    if report is None:
        raise HTTPException(status_code=404, detail="run not found")
    return report


@router.post("/run")
def start(body: EvalRunIn) -> dict:
    if body.dataset not in list_datasets():
        raise HTTPException(status_code=404, detail="dataset not found")
    job.start(body)
    return job.state


@router.get("/status")
def status() -> dict:
    return job.state
