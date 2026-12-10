"""Summarize measured Codex usage for explicitly selected local rollout files."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys


TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")
AGENT_TOOLS = {"spawn_agent", "followup_task", "send_message", "wait_agent", "list_agents", "interrupt_agent", "close_agent"}
CALL_TYPES = {"function_call", "custom_tool_call", "web_search_call", "computer_call", "mcp_call", "local_shell_call"}


def summarize(path, root_turns=()):
    settings, durations, calls, responses = {}, {}, {}, {}
    created = set()
    current_turn = None
    with path.open(encoding="utf-8") as stream:
        header = json.loads(next(stream, "{}"))
        if header.get("type") != "session_meta" or not header["payload"].get("id"):
            raise ValueError("Missing rollout header")
        thread = header["payload"]["id"]
        parent = header["payload"].get("parent_thread_id")
        if not parent and isinstance(source := header["payload"].get("source"), dict):
            parent = (source.get("subagent") or {}).get("thread_spawn", {}).get("parent_thread_id")
        for line in stream:
            row = json.loads(line)
            kind, data = row.get("type"), row.get("payload") or {}
            if kind == "turn_context":
                current_turn = data["turn_id"]
                settings[current_turn] = data.get("effort")
            elif (kind == "token_usage_record" and data.get("thread_id") == thread
                  and (not root_turns or data.get("root_turn_id", data.get("turn_id")) in root_turns)):
                responses[data["response_id"]] = (data["turn_id"], data.get("model"), data["usage"])
            elif kind == "event_msg" and data.get("type") == "task_complete":
                durations[data["turn_id"]] = data.get("duration_ms")
            elif kind == "response_item" and data.get("type") in CALL_TYPES:
                call_id = data.get("call_id") or data.get("id")
                if call_id:
                    calls[call_id] = (current_turn, data.get("name"))
            elif (kind == "response_item" and data.get("type") == "function_call_output"
                  and calls.get(data.get("call_id"), (None, None))[1] == "spawn_agent"):
                try:
                    result = json.loads(data.get("output", ""))
                except (TypeError, ValueError):
                    continue
                if isinstance(result, dict) and (result.get("agent_id") or result.get("task_name")):
                    created.add(data["call_id"])
    owned = {turn for turn, _, _ in responses.values()}
    totals = defaultdict(int)
    missing = set()
    models = set()
    for turn, model, usage in responses.values():
        models.add((model, settings.get(turn)))
        for key in TOKEN_FIELDS:
            if isinstance(usage.get(key), int):
                totals[key] += usage[key]
            else:
                missing.add(key)
    elapsed = [durations.get(turn) for turn in owned]
    return {
        "thread": thread,
        "parent_thread": parent,
        "model_efforts": [dict(model=m, effort=e) for m, e in sorted(models, key=str)],
        "tokens": {key: totals.get(key) if key not in missing else None for key in TOKEN_FIELDS},
        "measured_responses": len(responses),
        "tool_calls": sum(turn in owned for turn, _ in calls.values()) if owned else None,
        "agent_tool_calls": sum(turn in owned and name in AGENT_TOOLS for turn, name in calls.values()) if owned else None,
        "children_created": sum(calls[key][0] in owned for key in created) if owned else None,
        "completed_turn_duration_ms": sum(elapsed) if elapsed and all(isinstance(t, int) for t in elapsed) else None,
    }


def collect(paths, root_turns=()):
    reports = {}
    for path in dict.fromkeys(path.resolve() for path in paths):
        report = summarize(path, root_turns)
        thread = report["thread"]
        if thread in reports and reports[thread] != report:
            raise ValueError(f"Different snapshots for thread {thread}; supply only the latest rollout.")
        reports[thread] = report
    return list(reports.values())


def aggregate(reports):
    def measured_sum(values):
        values = list(values)
        return sum(values) if values and all(value is not None for value in values) else None

    children = defaultdict(list)
    roots = []
    for report in reports:
        if report["parent_thread"] is None:
            roots.append(report["thread"])
        else:
            children[report["parent_thread"]].append(report["thread"])
    reachable = set()
    pending = list(roots)
    while pending:
        thread = pending.pop()
        reachable.add(thread)
        pending.extend(children[thread])
    return {
        "threads": len(reports),
        "complete_thread_tree": len(roots) == 1 and len(reachable) == len(reports)
        and all(report["children_created"] == len(children[report["thread"]]) for report in reports),
        "tokens": {key: measured_sum(report["tokens"][key] for report in reports) for key in TOKEN_FIELDS},
        **{key: measured_sum(report[key] for report in reports) for key in
           ("measured_responses", "tool_calls", "agent_tool_calls", "children_created", "completed_turn_duration_ms")},
    }


def test_runs(paths):
    seen = set()
    reruns = 0
    outcomes = []
    for path in dict.fromkeys(path.resolve() for path in paths):
        run = json.loads(path.read_text(encoding="utf-8"))
        argv = run.get("argv", run.get("command"))
        if not isinstance(argv, list) or not argv or not isinstance(run.get("cwd"), str):
            raise ValueError(f"Expected a testlog run summary: {path.name}")
        invocation = (run["cwd"], tuple(argv))
        reruns += invocation in seen
        seen.add(invocation)
        outcomes.append({key: run.get(key) for key in
                         ("exit_code", "status", "counts", "tests_selected", "tests_executed",
                          "test_check_passed", "duration_seconds")})
    return {"selected_runs": len(outcomes), "repeated_commands": reruns, "outcomes": outcomes}


def printable(value):
    if isinstance(value, dict):
        return {key: printable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [printable(item) for item in value]
    return "unavailable" if value is None else value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rollout", type=Path, nargs="+")
    parser.add_argument("--aggregate", action="store_true", help="include totals for the distinct supplied threads")
    parser.add_argument("--root-turn", action="append", default=[],
                        help="include receipts for this logical change only (repeat for follow-up turns)")
    parser.add_argument("--save", type=Path, help="save a compact JSON measurement without prompts or raw logs")
    parser.add_argument("--accepted-run", help="operator-accepted successful check ID for the measured change")
    parser.add_argument("--test-summary", type=Path, action="append", default=[],
                        help="include one explicitly selected testlog summary.json (repeatable)")
    args = parser.parse_args()
    try:
        reports = collect(args.rollout, args.root_turn)
        measurement = {"threads": reports, "root_turns": args.root_turn, "billed_cost": None,
                       "model_transport_retries": None}
        if args.accepted_run:
            import check
            directory = check.run_directory(check.ROOT, args.accepted_run)
            state = check.status(check.ROOT, directory)
            if state["status"] != "success":
                raise ValueError("The accepted check needs current successful evidence")
            measured = aggregate(reports)
            measurement["accepted_change"] = {
                "run_id": state["id"], "sha": state["basis"]["sha"], "profile": state["profile"],
                "tree_fingerprint": state["basis"]["fingerprint"],
                "repair_slots_consumed": int(bool(state.get("repair"))),
                "tokens_per_accepted_change": measured["tokens"] if measured["complete_thread_tree"] else None,
            }
            print(json.dumps(printable(measurement["accepted_change"]), separators=(",", ":")))
        for report in reports:
            print(json.dumps(printable(report), separators=(",", ":")))
        if args.aggregate:
            measurement["aggregate"] = aggregate(reports)
            print(json.dumps(printable({"aggregate": measurement["aggregate"]}), separators=(",", ":")))
        if args.test_summary:
            measurement["test_runs"] = test_runs(args.test_summary)
            print(json.dumps(printable(measurement["test_runs"]), separators=(",", ":")))
        if args.save:
            args.save.write_text(json.dumps(printable(measurement), indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError) as error:
        print(f"Usage unavailable: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
