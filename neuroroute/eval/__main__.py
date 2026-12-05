"""CLI:  python -m neuroroute.eval [--llm mock|openrouter|live] [--judge-model ID] [--limit N] ...

Writes eval_results/<run>.json (open it in the UI's Evaluation tab) and prints a summary.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from ..ops.seed import PROJECT_ROOT, load_dotenv
from .dataset import DATASET_DIR, load_dataset
from .runner import EvalRunner
from .setup import LLM_MODES, build_eval_setup
from .store import save_report


def _fmt(value, pct: bool = False) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.1f}%" if pct else f"{value}"


def print_summary(report: dict) -> None:
    s = report["summary"]
    nr = s["neuroroute"]
    cfg = report["config"]
    print(f"\nRun {report['run_id']}  dataset={report['dataset']} ({report['items_count']} questions)  "
          f"llm={cfg['llm']}  kb={cfg['kb']}  reranker={cfg['reranker']}  judge={cfg['judge'] or 'heuristic'}")
    k = report["k"]
    ret = nr["retrieval"]
    print(f"\nRetrieval (top {k})      vector-only        reranked")
    for m in (f"recall@{k}", f"precision@{k}", "mrr", f"hit@{k}"):
        print(f"  {m:<20} {_fmt(ret['vector'].get(m)):<18} {_fmt(ret['reranked'].get(m))}")
    t = nr["rag_triad"]
    print(f"\nRAG triad ({t['source']}): context relevance {_fmt(t['context_relevance'])}, "
          f"groundedness {_fmt(t['groundedness'])}, answer relevance {_fmt(t['answer_relevance'])}")
    print(f"\n{'system':<34} {'correct':>8} {'pass':>7} {'p50 ms':>8} {'p95 ms':>8} {'$/1k req':>10}")
    rows = [("NeuroRoute", nr)] + list(s["baselines"].items())
    for name, a in rows:
        print(f"{name:<34} {_fmt(a['correctness'], True):>8} {_fmt(a['pass_rate'], True):>7} "
              f"{a['latency']['p50_ms']:>8} {a['latency']['p95_ms']:>8} {a['cost']['per_1k_usd']:>10}")
    print(f"\nNeuroRoute: route accuracy {_fmt(nr['route_accuracy'], True)}, cache hits "
          f"{_fmt(nr['cache_hit_rate'], True)}, escalation {_fmt(nr['escalation_rate'], True)}, "
          f"fallback {_fmt(nr['fallback_rate'], True)}, LLM calls/request {nr['llm_calls_per_request']}")
    print("\nBy question type:")
    for typ, g in nr["by_type"].items():
        print(f"  {typ:<15} n={g['n']:<3} correct {_fmt(g['correctness'], True):>7}  route ok "
              f"{_fmt(g['route_accuracy'], True):>7}  avg {g['avg_latency_ms']} ms")
    failed = [i for i in report["items"] if not i["pass"]]
    if failed:
        print("\nNot fully correct:")
        for i in failed:
            print(f"  {i['id']:<24} route={i['route']:<8} correct={i['correctness']}  {i['answer'][:90]!r}")
    if s["judge_cost_usd"]:
        print(f"\nJudge cost: ${s['judge_cost_usd']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate NeuroRoute on a golden dataset.")
    parser.add_argument("--dataset", default="golden_set", help=f"name of a file in {DATASET_DIR}")
    parser.add_argument("--llm", choices=LLM_MODES, default="mock")
    parser.add_argument("--kb", choices=("sample", "full"), default=None,
                        help="sample = built-in short KB, full = + docs/kb (default: sample for mock, full otherwise)")
    parser.add_argument("--judge-model", default=None, help="OpenRouter model id for the LLM judge")
    parser.add_argument("--limit", type=int, default=0, help="only the first N questions")
    parser.add_argument("--no-baselines", action="store_true")
    parser.add_argument("--no-judge-baselines", action="store_true", help="judge only NeuroRoute's answers")
    parser.add_argument("--env", default=str(PROJECT_ROOT / ".env"))
    args = parser.parse_args()

    load_dotenv(Path(args.env))
    name, items = load_dataset(DATASET_DIR / f"{args.dataset}.json")
    if args.limit:
        items = items[:args.limit]
    kb = args.kb or ("sample" if args.llm == "mock" else "full")
    setup = build_eval_setup(args.llm, kb, args.judge_model)
    runner = EvalRunner(setup, with_baselines=not args.no_baselines, judge_baselines=not args.no_judge_baselines,
                        progress=lambda i, n, label: print(f"\r[{i}/{n}] {label:<30}", end="", flush=True))
    report = runner.run(items, name)
    path = save_report(report)
    print_summary(report)
    print(f"\nSaved {path}")


if __name__ == "__main__":
    main()
