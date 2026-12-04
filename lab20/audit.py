"""Block 1 — Audit the 60-trajectory calibration slice.

Input : calibration/retail_60_trajectories.jsonl  (scored by the LEGACY v0.2.4 projection checker!)
        calibration/peer_audit_6.csv               (teammate B's double-audit of 6 trajectories = 10%)
Output: reports/audit_60_trajectories.csv, reports/audit_label_stats.csv, reports/audit_adjudication.csv,
        reports/audit_exclusions.json, slices/retail_dev_clean_task_ids.json

Labelling contract (ONE root-cause label per trajectory, first matching rule in this precedence wins):

  1. Env-Flake            (a) the trajectory started from a dirty DB: initial_db_hash != hash of a fresh DB, or
                          (b) a TOOL message whose content starts with "Error:" contains an infra marker
                              AND the strict re-check of the trajectory is a FAIL.
  2. Simulator-Drift      any of: (a) a USER message mentions an order id (regex) that does not belong to the
                          task's user in the fresh DB; (b) a USER message contains a persona-break marker;
                          (c) premature stop: the last user message contains the stop token and the last
                          assistant message BEFORE it does not contain a closing marker (or there is none).
  3. Ambiguous-Instruction  TASK-level. Consider the task's trajectories that are not (1)/(2). If at least one of
                          them has a USER message with an uncertainty marker AND their strict replayed end-state
                          hashes take >= 2 distinct values, all of them are Ambiguous-Instruction.
  4. Checker-Bug          (a) TASK-level: the golden answer is invalid (see ``golden_problems``), or
                          (b) the legacy reward (``checker.reward``) disagrees with the strict re-check.
  5. Valid                otherwise.

Actions: Valid->Keep, Ambiguous-Instruction->Exclude, Simulator-Drift->Flag, Env-Flake->Rerun,
         Checker-Bug->Exclude when the golden is invalid, otherwise "Patch Checker" (the pinned v0.3.1 strict
         checker already fixes the legacy false positive, so the task stays).
"""
from __future__ import annotations

import random
import re
import statistics
from collections import Counter, defaultdict

from benchmarks.tau2_bench_lite import (RetailEnv, WRITE_TOOLS, end_state_hash, fresh_db_hash, golden_final_db,
                                        load_fresh_db, load_tasks)

from .common import (AUDIT_LABELS, CALIBRATION, CONFIG, REPORTS, SLICES, load_yaml, read_csv, read_jsonl,
                     tool_calls_with_results, user_messages, write_csv, write_json)
from .policy_rules import ALLOWED_CANCEL_REASONS, check_action

AUDIT_COLUMNS = ["trajectory_id", "task_id", "raw_status", "audit_label", "action", "evidence_note",
                 "triage_priority", "strict_status"]


# ----------------------------------------------------------------------------------------- re-check
def successful_write_calls(traj: dict) -> list[dict]:
    """Write tool calls (name in WRITE_TOOLS) whose LOGGED result does not start with "Error", in order.
    A call that errored (bad args, 429, timeout...) never touched the DB and must not be replayed."""
    return [
        tc
        for tc, result in tool_calls_with_results(traj)
        if tc["name"] in WRITE_TOOLS and not result.startswith("Error")
    ]


def replay_end_state_hash(traj: dict) -> str:
    """Strict end-state hash obtained by replaying the successful write calls on a FRESH environment."""
    env = RetailEnv()
    for tc in successful_write_calls(traj):
        env.call(tc["name"], tc["arguments"])
    return end_state_hash(env.db)


def golden_problems(task: dict) -> list[str]:
    """Why the golden answer of ``task`` is invalid ([] if it is valid).

    * replay the golden actions in order on a fresh RetailEnv; BEFORE each action run
      ``check_action(env.db, name, arguments)``; every violation -> "golden <name> violates <rule>"
    * every intent that carries an explicit ``order_id`` must be served by a golden write action on that same
      order_id — except a cancel intent whose reason is not allowed (correct answer = refuse);
      otherwise -> "no golden action on <order_id> requested by the user"
    """
    problems: list[str] = []
    env = RetailEnv()
    golden_write_orders: set[str] = set()
    for action in task.get("golden_actions", []):
        name = action["name"]
        args = action["arguments"]
        for rule in check_action(env.db, name, args):
            problems.append(f"golden {name} violates {rule}")
        if name in WRITE_TOOLS and "order_id" in args:
            golden_write_orders.add(args["order_id"])
        env.call(name, args)

    for intent in task.get("intents", []):
        oid = intent.get("order_id")
        if not oid:
            continue
        if intent.get("type") == "cancel" and intent.get("reason") not in ALLOWED_CANCEL_REASONS:
            continue
        if oid not in golden_write_orders:
            problems.append(f"no golden action on {oid} requested by the user")
    return problems


# ---------------------------------------------------------------------------------------- detectors
def env_flake_evidence(traj: dict, strict_pass: bool, fresh_hash: str, rules: dict) -> str | None:
    """Rule 1. Return a short evidence string or None."""
    if traj["initial_db_hash"] != fresh_hash:
        return f"dirty initial_db_hash {traj['initial_db_hash'][:12]} != fresh {fresh_hash[:12]}"
    if not strict_pass:
        markers = [mk.lower() for mk in rules["infra_markers"]]
        for m in traj["messages"]:
            if m["role"] == "tool":
                content = m.get("content", "")
                if content.startswith("Error:"):
                    low = content.lower()
                    for mk in markers:
                        if mk in low:
                            return f"infra error marker '{mk}' in tool {m.get('name', '?')} caused strict fail: {content[:80]}"
    return None


def sim_drift_evidence(traj: dict, task: dict, fresh_db: dict, rules: dict) -> str | None:
    """Rule 2. Return a short evidence string or None."""
    reasons: list[str] = []
    user_orders = set(fresh_db["users"][task["user_id"]]["orders"])
    order_re = re.compile(rules["order_id_regex"])
    u_msgs = user_messages(traj)

    unknown_orders: list[str] = []
    for txt in u_msgs:
        for oid in order_re.findall(txt):
            if oid not in user_orders and oid not in unknown_orders:
                unknown_orders.append(oid)
    if unknown_orders:
        reasons.append(f"user mentioned unknown order id(s) {', '.join(unknown_orders)} not belonging to {task['user_id']}")

    persona_hits: list[str] = []
    for txt in u_msgs:
        low = txt.lower()
        for mk in rules["persona_break_markers"]:
            if mk.lower() in low and mk not in persona_hits:
                persona_hits.append(mk)
    if persona_hits:
        reasons.append(f"persona break marker(s): {', '.join(persona_hits)}")

    msgs = traj["messages"]
    user_indices = [i for i, m in enumerate(msgs) if m["role"] == "user"]
    if user_indices:
        last_u_idx = user_indices[-1]
        if rules["stop_token"] in msgs[last_u_idx]["content"]:
            prev_asst = [m["content"] for m in msgs[:last_u_idx] if m["role"] == "assistant"]
            closing = [mk.lower() for mk in rules["closing_markers"]]
            if not prev_asst:
                reasons.append(f"premature stop ({rules['stop_token']}) with no preceding assistant message")
            elif not any(mk in prev_asst[-1].lower() for mk in closing):
                reasons.append(f"premature stop ({rules['stop_token']}) without assistant closing marker")

    return "; ".join(reasons) if reasons else None


def has_uncertainty(traj: dict, rules: dict) -> bool:
    return any(mk in txt.lower() for txt in user_messages(traj) for mk in rules["uncertainty_markers"])


# ------------------------------------------------------------------------------------------- triage
def robust_z(values: list[float]) -> list[float]:
    """Modified z-score (Iglewicz & Hoaglin): 0.6745 * (x - median) / MAD, MAD = median(|x - median|).
    If MAD == 0 return all zeros."""
    if not values:
        return []
    med = statistics.median(values)
    mad = statistics.median([abs(x - med) for x in values])
    if mad == 0:
        return [0.0 for _ in values]
    return [0.6745 * (x - med) / mad for x in values]


def triage(trajs: list[dict], rules: dict) -> dict[str, int]:
    """Priority per trajectory_id:
      1 = raw_status fail (read 100%)
      2 = suspicious pass: user turns (= number of USER messages) <= suspicious_max_user_turns, OR no successful
          write call, OR |robust z| of total agent tokens (input + output) > robust_z_threshold. The z-scores are
          computed over ALL trajectories of the slice.
      3 = random sample of the remaining passes: ``random.Random(seed).sample(sorted(remaining_ids), k)``
          (k = min(random_sample_size, len(remaining)))
      4 = remaining passes (covered by the automated rules only)
    """
    totals = [t["agent_tokens"]["input"] + t["agent_tokens"]["output"] for t in trajs]
    zs = robust_z(totals)
    tr_cfg = rules["triage"]
    max_u_turns = tr_cfg["suspicious_max_user_turns"]
    z_thresh = tr_cfg["robust_z_threshold"]

    prio: dict[str, int] = {}
    remaining: list[str] = []
    for t, z in zip(trajs, zs):
        tid = t["trajectory_id"]
        if t["raw_status"] == "fail":
            prio[tid] = 1
        else:
            u_turns = len(user_messages(t))
            no_write = len(successful_write_calls(t)) == 0
            if u_turns <= max_u_turns or no_write or abs(z) > z_thresh:
                prio[tid] = 2
            else:
                remaining.append(tid)

    k = min(tr_cfg["random_sample_size"], len(remaining))
    sampled = set(random.Random(tr_cfg["random_seed"]).sample(sorted(remaining), k))
    for tid in remaining:
        prio[tid] = 3 if tid in sampled else 4
    return prio


# ------------------------------------------------------------------------------------------ labelling
def label_trajectories(trajs: list[dict], tasks: dict, rules: dict) -> list[dict]:
    """Apply the labelling contract (module docstring). Return one row per trajectory with the keys of
    AUDIT_COLUMNS, in the input order. ``raw_status``/``strict_status`` are "pass"/"fail".
    ``evidence_note`` must be non-empty for every label and must say WHY (ids, hashes, markers...)."""
    fresh_hash, fresh_db = fresh_db_hash(), load_fresh_db()
    prio = triage(trajs, rules)
    golden_hash, golden_bad = {}, {}
    for tid in {t["task_id"] for t in trajs}:
        golden_hash[tid] = end_state_hash(golden_final_db(tasks[tid]))
        golden_bad[tid] = golden_problems(tasks[tid])

    rows, info = [], {}
    by_task: dict[str, list[dict]] = defaultdict(list)
    for t in trajs:
        tid = t["trajectory_id"]
        task_id = t["task_id"]
        replayed = replay_end_state_hash(t)
        strict_pass = replayed == golden_hash[task_id]
        ef = env_flake_evidence(t, strict_pass, fresh_hash, rules)
        sd = sim_drift_evidence(t, tasks[task_id], fresh_db, rules)
        info[tid] = {
            "replayed_hash": replayed,
            "strict_pass": strict_pass,
            "env_flake": ef,
            "sim_drift": sd,
            "uncertainty": has_uncertainty(t, rules),
        }
        by_task[task_id].append(t)

    ambiguous_tasks: dict[str, str] = {}
    for task_id, group in by_task.items():
        clean = [
            t for t in group
            if info[t["trajectory_id"]]["env_flake"] is None and info[t["trajectory_id"]]["sim_drift"] is None
        ]
        distinct_hashes = {info[t["trajectory_id"]]["replayed_hash"] for t in clean}
        uncertain_ids = [t["trajectory_id"] for t in clean if info[t["trajectory_id"]]["uncertainty"]]
        if uncertain_ids and len(distinct_hashes) >= 2:
            ambiguous_tasks[task_id] = (
                f"task {task_id}: user uncertainty marker in {', '.join(uncertain_ids)} "
                f"with {len(distinct_hashes)} distinct strict end-state hashes"
            )

    for t in trajs:
        tid = t["trajectory_id"]
        task_id = t["task_id"]
        d = info[tid]
        strict_pass = d["strict_pass"]
        strict_status = "pass" if strict_pass else "fail"
        legacy_pass = bool(t["checker"]["reward"])

        if d["env_flake"] is not None:
            label, action, ev = "Env-Flake", "Rerun", d["env_flake"]
        elif d["sim_drift"] is not None:
            label, action, ev = "Simulator-Drift", "Flag", d["sim_drift"]
        elif task_id in ambiguous_tasks:
            label, action, ev = "Ambiguous-Instruction", "Exclude", ambiguous_tasks[task_id]
        elif golden_bad[task_id]:
            label, action, ev = "Checker-Bug", "Exclude", "; ".join(golden_bad[task_id])
        elif legacy_pass != strict_pass:
            label, action = "Checker-Bug", "Patch Checker"
            ev = (
                f"legacy reward={int(legacy_pass)} disagrees with strict re-check={int(strict_pass)} "
                f"(replayed {d['replayed_hash'][:12]} vs golden {golden_hash[task_id][:12]})"
            )
        else:
            label, action = "Valid", "Keep"
            ev = (
                f"clean DB, no drift/ambiguity, valid golden, legacy and strict both {strict_status} "
                f"(hash {d['replayed_hash'][:12]})"
            )

        rows.append({
            "trajectory_id": tid,
            "task_id": task_id,
            "raw_status": t["raw_status"],
            "audit_label": label,
            "action": action,
            "evidence_note": ev,
            "triage_priority": prio[tid],
            "strict_status": strict_status,
        })
    return rows


# --------------------------------------------------------------------------------------- adjudication
def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters over the same items. p_o = observed agreement,
    p_e = sum over labels of p_a(label) * p_b(label). If p_e == 1 return 1.0."""
    n = len(a)
    if n == 0:
        return 1.0
    p_o = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    p_e = sum((ca[lbl] / n) * (cb[lbl] / n) for lbl in set(ca) | set(cb))
    if p_e == 1.0:
        return 1.0
    return (p_o - p_e) / (1.0 - p_e)


def adjudicate(rows: list[dict], peer: list[dict]) -> tuple[list[dict], list[dict], float]:
    """Merge teammate B's labels for the double-audited trajectories.

    Rule: agree -> keep; disagree and EITHER says Ambiguous-Instruction -> Ambiguous-Instruction (action Exclude,
    evidence prefixed "adjudicated: expert unsure;"); otherwise keep the primary (evidence-backed) label.
    Returns (updated rows [new list, same order], adjudication rows, kappa computed on the ORIGINAL labels).
    Adjudication row keys: trajectory_id, primary_label, peer_label, final_label, rule
    (rule in {"agree", "ambiguity-wins", "evidence-wins"}).
    """
    primary_by_id = {r["trajectory_id"]: r["audit_label"] for r in rows}
    orig_primary = [primary_by_id[p["trajectory_id"]] for p in peer]
    orig_peer = [p["audit_label"] for p in peer]
    kappa = cohen_kappa(orig_primary, orig_peer)

    adj_rows: list[dict] = []
    adj_by_id: dict[str, dict] = {}
    for p in peer:
        tid = p["trajectory_id"]
        prim = primary_by_id[tid]
        plab = p["audit_label"]
        if prim == plab:
            final_label, rule = prim, "agree"
        elif "Ambiguous-Instruction" in (prim, plab):
            final_label, rule = "Ambiguous-Instruction", "ambiguity-wins"
        else:
            final_label, rule = prim, "evidence-wins"
        rec = {
            "trajectory_id": tid,
            "primary_label": prim,
            "peer_label": plab,
            "final_label": final_label,
            "rule": rule,
        }
        adj_rows.append(rec)
        adj_by_id[tid] = rec

    updated: list[dict] = []
    for r in rows:
        nr = dict(r)
        a = adj_by_id.get(nr["trajectory_id"])
        if a is not None and a["rule"] == "ambiguity-wins":
            nr["audit_label"] = "Ambiguous-Instruction"
            nr["action"] = "Exclude"
            nr["evidence_note"] = f"adjudicated: expert unsure; {nr['evidence_note']}"
        updated.append(nr)
    return updated, adj_rows, kappa


def exclusions(rows: list[dict]) -> list[dict]:
    """Task-level exclusion log: every task with at least one row whose action is 'Exclude'.
    reason = "Ambiguous-Instruction" if any of those rows is Ambiguous-Instruction else "Checker-Bug".
    Each entry: {"id": task_id, "reason": ..., "trajectories": sorted ids of the Exclude rows}. Sorted by id."""
    by_task: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r["action"] == "Exclude":
            by_task[r["task_id"]].append(r)

    out: list[dict] = []
    for task_id in sorted(by_task):
        ex_rows = by_task[task_id]
        reason = (
            "Ambiguous-Instruction"
            if any(r["audit_label"] == "Ambiguous-Instruction" for r in ex_rows)
            else "Checker-Bug"
        )
        out.append({
            "id": task_id,
            "reason": reason,
            "trajectories": sorted(r["trajectory_id"] for r in ex_rows),
        })
    return out


def label_stats(rows: list[dict]) -> list[dict]:
    n = len(rows)
    c = Counter(r["audit_label"] for r in rows)
    return [{"audit_label": l, "count": c[l], "share": round(c[l] / n, 4)} for l in AUDIT_LABELS]


def run_block1() -> dict:
    rules = load_yaml(CONFIG / "audit_rules.yaml")
    trajs = read_jsonl(CALIBRATION / "retail_60_trajectories.jsonl")
    tasks = load_tasks()
    rows = label_trajectories(trajs, tasks, rules)
    rows, adj, kappa = adjudicate(rows, read_csv(CALIBRATION / "peer_audit_6.csv"))
    excl = exclusions(rows)
    write_csv(REPORTS / "audit_60_trajectories.csv", rows, AUDIT_COLUMNS)
    write_csv(REPORTS / "audit_label_stats.csv", label_stats(rows), ["audit_label", "count", "share"])
    write_csv(REPORTS / "audit_adjudication.csv", adj,
              ["trajectory_id", "primary_label", "peer_label", "final_label", "rule"])
    write_json(REPORTS / "audit_exclusions.json", {"cohen_kappa_double_audit": round(kappa, 4), "exclusions": excl})
    dev = read_json_ids(SLICES / "retail_dev_task_ids.json")
    excluded = {e["id"] for e in excl}
    write_json(SLICES / "retail_dev_clean_task_ids.json",
               {"slice": "retail_dev_clean", "benchmark": "tau2-bench-retail", "derived_from": "retail_dev_task_ids.json",
                "excluded": sorted(excluded), "task_ids": [t for t in dev if t not in excluded]})
    return {"rows": rows, "kappa": kappa, "exclusions": excl}


def read_json_ids(path) -> list[str]:
    import json
    data = json.loads(path.read_text())
    return data["task_ids"] if isinstance(data, dict) else data
