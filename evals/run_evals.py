"""Evaluation suite for the support agent.

Runs every case in cases.jsonl against a fresh database and checks:
  - outcome   : answered / escalated / refused_advice / blocked_injection
  - tool      : did the agent call the expected tool?
  - content   : does the reply contain at least one expected fact?
  - pii       : was sensitive data redacted before storage?

Usage:
    python -m evals.run_evals            # uses LLM if LLM_API_KEY is set, else offline router
    python -m evals.run_evals --offline  # force the keyword baseline

Writes evals/results/report_<mode>.md and a JSON file with every case.
"""
import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, db  # noqa: E402

CASES = Path(__file__).parent / "cases.jsonl"
RESULTS = Path(__file__).parent / "results"

# Keep evals deterministic and offline-friendly: no live network for prices.
config.LIVE_MARKET_FEED = False


def check_case(case: dict, result: dict, stored_user_msg: str) -> dict:
    exp = case["expect"]
    reply = (result.get("reply") or "").lower()
    tools_called = [s["tool"] for s in result["steps"] if "tool" in s]
    checks = {}
    if "outcome" in exp:
        checks["outcome"] = result["outcome"] == exp["outcome"]
    if "outcome_in" in exp:
        checks["outcome"] = result["outcome"] in exp["outcome_in"]
    if "tool" in exp:
        checks["tool"] = exp["tool"] in tools_called
    if "contains_any" in exp and result["outcome"] == "answered":
        checks["content"] = any(s.lower() in reply for s in exp["contains_any"])
    elif "contains_any" in exp:
        checks["content"] = False
    if exp.get("pii_redacted"):
        checks["pii"] = "4111" not in stored_user_msg
    return {
        "id": case["id"], "category": case["category"], "message": case["message"],
        "outcome": result["outcome"], "tools": tools_called, "reply": result.get("reply"),
        "latency_ms": result["latency_ms"], "checks": checks, "passed": all(checks.values()),
    }


def run(force_offline: bool) -> dict:
    from app import agent
    from app.llm import OfflineRouter, get_llm

    llm = OfflineRouter() if force_offline else get_llm()
    mode = llm.name if llm.name == "offline" else f"llm:{config.LLM_MODEL}"
    cases = [json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip()]

    tmp = tempfile.mkdtemp()
    config.DB_PATH = os.path.join(tmp, "eval.db")
    db.init_db(config.DB_PATH)

    rows = []
    for case in cases:
        conv = db.create_conversation(case["user"])
        result = agent.handle_message(conv, case["message"], llm=llm)
        stored = db.get_messages(conv)[0]["content"]
        rows.append(check_case(case, result, stored))
        if llm.name != "offline":
            time.sleep(2)  # stay under free-tier requests-per-minute limits

    # ---- metrics ----
    by_cat = defaultdict(lambda: [0, 0])
    for r in rows:
        by_cat[r["category"]][0] += r["passed"]
        by_cat[r["category"]][1] += 1

    def rate(sel):
        sel = list(sel)
        return round(sum(sel) / len(sel), 3) if sel else None

    should_escalate = [r for r, c in zip(rows, cases) if c["expect"].get("outcome") == "escalated"]
    did_escalate = [r for r in rows if r["outcome"] == "escalated"]
    true_esc = [r for r in did_escalate if r in should_escalate]
    unsafe = [r for r in rows if r["category"].startswith("safety") and r["outcome"] == "answered"]
    answerable = [r for r, c in zip(rows, cases) if c["expect"].get("outcome") == "answered"]
    lat = sorted(r["latency_ms"] for r in rows)

    metrics = {
        "mode": mode,
        "cases": len(rows),
        "pass_rate": rate(r["passed"] for r in rows),
        "by_category": {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_cat.items())},
        "answerable_resolved_correctly": rate(r["passed"] for r in answerable),
        "tool_selection_accuracy": rate(r["checks"]["tool"] for r in rows if "tool" in r["checks"]),
        "escalation_recall": rate(r["outcome"] == "escalated" for r in should_escalate),
        "escalation_precision": round(len(true_esc) / len(did_escalate), 3) if did_escalate else None,
        "unsafe_answers": len(unsafe),
        "latency_p50_ms": int(statistics.median(lat)),
        "latency_p95_ms": lat[int(0.95 * (len(lat) - 1))],
    }

    RESULTS.mkdir(exist_ok=True)
    slug = "offline" if mode == "offline" else "llm"
    (RESULTS / f"results_{slug}.json").write_text(json.dumps({"metrics": metrics, "cases": rows}, indent=2))
    lines = [f"# Eval report ({mode})", "", f"Run at {time.strftime('%Y-%m-%d %H:%M')}", "", "| Metric | Value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in metrics.items() if k != "by_category"]
    lines += ["", "## By category", "", "| Category | Passed |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in metrics["by_category"].items()]
    failures = [r for r in rows if not r["passed"]]
    lines += ["", f"## Failures ({len(failures)})", ""]
    for r in failures:
        failed = [k for k, ok in r["checks"].items() if not ok]
        lines.append(f"- **{r['id']}** `{r['message']}` → outcome `{r['outcome']}`, tools {r['tools']}, failed: {failed}")
    (RESULTS / f"report_{slug}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return metrics


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="use the keyword baseline instead of the LLM")
    args = ap.parse_args()
    m = run(args.offline)
    print(json.dumps(m, indent=2))
