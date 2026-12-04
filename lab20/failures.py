"""Block 3.3 — 5-bucket MECE failure breakdown of the dev-baseline run.

Every FAILED trial (final attempt status 'fail' or 'error') gets exactly ONE bucket: the first rule that fires.

  5a Harness / Infra Error        status == 'error' OR termination_reason in {'infra_error', 'max_turns'}
  4 Simulator / Ambiguity Breakdown   audit.sim_drift_evidence(...) fires OR audit.has_uncertainty(...)
  2 Tool Schema / Arg Error       a WRITE tool call returned "Error: ..." and no LATER call to the same tool name
                                  succeeded (the agent never recovered)
  1 Policy / Reasoning Violation  replaying the successful write calls in order on a fresh env, at least one
                                  violates policy_rules.check_action (evaluated on the DB *before* that call)
  5b Harness / Infra Error        some TOOL message contains "[truncated by harness]" AND the trajectory has no
                                  successful write call (the agent never saw the data it needed)
  3 Context / State Tracking Loss  the agent performed FEWER successful write calls than the golden answer has,
                                  or wrote to an order that no golden action touches
  Other                           none of the above (should stay < 15 %)

Evaluation order: 5a -> 4 -> 2 -> 1 -> 5b -> 3 -> Other (MECE by construction).
"""
from __future__ import annotations

from collections import Counter

from benchmarks.tau2_bench_lite import RetailEnv, WRITE_TOOLS, load_fresh_db

from . import audit
from .common import FAILURE_BUCKETS, OTHER_BUCKET, tool_calls_with_results
from .ofat import final_attempts
from .policy_rules import check_action

TRUNC = "[truncated by harness]"


def classify_failure(rec: dict, task: dict, rules: dict, fresh_db: dict | None = None) -> tuple[str, str]:
    """Return (bucket, evidence) for ONE failed final attempt."""
    fresh_db = fresh_db or load_fresh_db()
    calls = tool_calls_with_results(rec)
    good_writes = audit.successful_write_calls(rec)
    # Rule 5a: Harness / Infra Error
    if rec.get("status") == "error" or rec.get("termination_reason") in {"infra_error", "max_turns"}:
        return (
            FAILURE_BUCKETS[4],
            f"status={rec.get('status')}, termination_reason={rec.get('termination_reason')}",
        )
    # Rule 4: Simulator / Ambiguity Breakdown
    sd = audit.sim_drift_evidence(rec, task, fresh_db, rules)
    if sd:
        return FAILURE_BUCKETS[3], f"simulator drift: {sd}"
    if audit.has_uncertainty(rec, rules):
        return FAILURE_BUCKETS[3], "user simulator expressed uncertainty"

    # Rule 2: Tool Schema / Arg Error (unrecovered write tool error)
    for i, (tc, res) in enumerate(calls):
        if tc["name"] in WRITE_TOOLS and res.startswith("Error:"):
            recovered = any(
                later_tc["name"] == tc["name"] and not later_res.startswith("Error")
                for later_tc, later_res in calls[i + 1:]
            )
            if not recovered:
                return FAILURE_BUCKETS[1], f"unrecovered {tc['name']} error: {res[:100]}"

    # Rule 1: Policy / Reasoning Violation
    env = RetailEnv()
    for tc in good_writes:
        viols = check_action(env.db, tc["name"], tc["arguments"])
        if viols:
            return FAILURE_BUCKETS[0], f"{tc['name']} violated {', '.join(viols)}"
        env.call(tc["name"], tc["arguments"])

    # Rule 5b: Harness / Infra Error (truncation with no successful write)
    has_trunc = any(TRUNC in m.get("content", "") for m in rec["messages"] if m["role"] == "tool")
    if has_trunc and not good_writes:
        return FAILURE_BUCKETS[4], f"tool output contains {TRUNC} and agent made 0 successful writes"

    # Rule 3: Context / State Tracking Loss
    golden_writes = [a for a in task.get("golden_actions", []) if a["name"] in WRITE_TOOLS]
    golden_orders = {a["arguments"].get("order_id") for a in golden_writes if "order_id" in a.get("arguments", {})}
    if len(good_writes) < len(golden_writes):
        return (
            FAILURE_BUCKETS[2],
            f"performed {len(good_writes)} successful writes < {len(golden_writes)} golden writes",
        )
    for tc in good_writes:
        oid = tc["arguments"].get("order_id")
        if oid not in golden_orders:
            return (
                FAILURE_BUCKETS[2],
                f"wrote to order {oid} not touched by golden actions ({sorted(o for o in golden_orders if o)})",
            )

    return OTHER_BUCKET, "end-state mismatch not matched by rules 5a/4/2/1/5b/3"


def failure_breakdown(records: list[dict], tasks: dict, rules: dict) -> list[dict]:
    """One row per failed trial, sorted by (task_id, trial): task_id, trial, attempt, status, bucket, evidence."""
    fresh = load_fresh_db()
    rows = []
    for (tid, trial), r in sorted(final_attempts(records).items()):
        if r["status"] == "pass":
            continue
        bucket, ev = classify_failure(r, tasks[tid], rules, fresh)
        rows.append({"task_id": tid, "trial": trial, "attempt": r["attempt"], "status": r["status"],
                     "bucket": bucket, "evidence": ev})
    return rows


def prioritise(rows: list[dict], leverage: dict[str, float]) -> list[dict]:
    """Frequency x Fix-Leverage matrix. One row per bucket in FAILURE_BUCKETS + [OTHER_BUCKET] with keys
    bucket, count, share (= count / total failures, round 4), leverage, priority_score (= share * leverage,
    round 4), rank (1 = highest score; ties broken by higher count, then bucket name). Sorted by rank."""
    counts = Counter(r["bucket"] for r in rows)
    total = len(rows)
    out: list[dict] = []
    for bucket in FAILURE_BUCKETS + [OTHER_BUCKET]:
        cnt = counts[bucket]
        raw_share = (cnt / total) if total > 0 else 0.0
        lev = float(leverage.get(bucket, 0.0))
        out.append({
            "bucket": bucket,
            "count": cnt,
            "share": round(raw_share, 4),
            "leverage": lev,
            "priority_score": round(raw_share * lev, 4),
        })
    out.sort(key=lambda r: (-r["priority_score"], -r["count"], r["bucket"]))
    for rank, r in enumerate(out, start=1):
        r["rank"] = rank
    return out
