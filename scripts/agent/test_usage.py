import json
from pathlib import Path
import tempfile
import unittest

from usage import aggregate, collect, summarize, TOKEN_FIELDS


class UsageTests(unittest.TestCase):
    def write_rollout(self, directory, name, rows):
        path = Path(directory) / name
        path.write_text("".join(json.dumps(dict(type=k, payload=v)) + "\n" for k, v in rows),
                        encoding="utf-8")
        return path

    def test_child_excludes_forked_parent_and_duplicate_measurements(self):
        rows = [
            ("session_meta", {"id": "child"}),
            ("turn_context", {"turn_id": "parent-turn", "effort": "medium"}),
            ("response_item", {"type": "function_call", "name": "spawn_agent", "call_id": "fork"}),
            ("token_usage_record", {"thread_id": "parent", "turn_id": "parent-turn", "response_id": "old",
                                    "usage": {"input_tokens": 400}}),
            ("turn_context", {"turn_id": "child-turn", "effort": "low"}),
            ("response_item", {"type": "function_call", "name": "spawn_agent", "call_id": "attempt"}),
            ("response_item", {"type": "function_call_output", "call_id": "attempt", "output": "limit reached"}),
            ("event_msg", {"type": "task_complete", "turn_id": "child-turn", "duration_ms": 10}),
        ]
        receipt = {"thread_id": "child", "turn_id": "child-turn", "response_id": "new", "model": "sol",
                   "usage": {"input_tokens": 20, "cached_input_tokens": 8}}
        rows.extend([("token_usage_record", receipt)] * 2)
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_rollout(tmp, "rollout.jsonl", rows)
            report = summarize(path)
        self.assertEqual(report["tokens"]["input_tokens"], 20)
        self.assertIsNone(report["tokens"]["reasoning_output_tokens"])
        self.assertEqual(report["agent_tool_calls"], 1)
        self.assertEqual(report["children_created"], 0)
        self.assertEqual(report["completed_turn_duration_ms"], 10)
        self.assertEqual(report["model_efforts"], [{"model": "sol", "effort": "low"}])

    def test_aggregate_counts_root_and_forked_child_once(self):
        def receipt(thread, input_tokens):
            return ("token_usage_record", {
                "thread_id": thread, "turn_id": thread + "-turn", "response_id": thread + "-response",
                "model": "gpt-6.2-sol", "usage": dict.fromkeys(TOKEN_FIELDS, input_tokens),
            })

        parent_events = [
            ("turn_context", {"turn_id": "root-turn", "effort": "medium"}),
            ("response_item", {"type": "function_call", "name": "spawn_agent", "call_id": "spawn"}),
            ("response_item", {"type": "function_call_output", "call_id": "spawn",
                               "output": '{"task_name":"/root/child"}'}),
            ("response_item", {"type": "custom_tool_call", "name": "exec", "call_id": "root-tool"}),
            receipt("root", 10),
            ("event_msg", {"type": "task_complete", "turn_id": "root-turn", "duration_ms": 40}),
        ]
        child_events = [
            ("turn_context", {"turn_id": "child-turn", "effort": "high"}),
            ("response_item", {"type": "custom_tool_call", "name": "exec", "call_id": "child-tool"}),
            receipt("child", 20),
            receipt("child", 20),
            ("event_msg", {"type": "task_complete", "turn_id": "child-turn", "duration_ms": 10}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = self.write_rollout(tmp, "root.jsonl", [("session_meta", {"id": "root"}), *parent_events])
            rows = [("session_meta", {"id": "child", "parent_thread_id": "root"}), *parent_events, *child_events]
            child = self.write_rollout(tmp, "child.jsonl", rows)
            copy = self.write_rollout(tmp, "copy.jsonl", rows)
            self.assertFalse(aggregate(collect([root]))["complete_thread_tree"])
            reports = collect([root, child, child, copy])
        report = aggregate(reports)
        self.assertTrue(report["complete_thread_tree"])
        self.assertEqual(report["threads"], 2)
        self.assertEqual(report["tokens"], dict.fromkeys(TOKEN_FIELDS, 30))
        self.assertEqual(report["measured_responses"], 2)
        self.assertEqual(report["tool_calls"], 3)
        self.assertEqual(report["agent_tool_calls"], 1)
        self.assertEqual(report["children_created"], 1)
        self.assertEqual(report["completed_turn_duration_ms"], 50)

    def test_missing_receipts_leave_aggregate_tokens_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_rollout(tmp, "missing.jsonl", [("session_meta", {"id": "missing"})])
            report = aggregate(collect([path]))
        self.assertFalse(report["complete_thread_tree"])
        self.assertEqual(report["tokens"], dict.fromkeys(TOKEN_FIELDS))

    def test_selects_all_owned_responses_of_one_logical_change(self):
        def receipt(turn, root, value):
            return ("token_usage_record", {"thread_id": "child", "turn_id": turn, "root_turn_id": root,
                    "response_id": turn, "model": "sol", "usage": dict.fromkeys(TOKEN_FIELDS, value)})

        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_rollout(tmp, "session.jsonl", [
                ("session_meta", {"id": "child", "parent_thread_id": "parent"}),
                receipt("first", "change1", 7), receipt("next", "change2", 100),
                receipt("fix", "change1", 2),
            ])
            report, = collect([path, path], ["change1"])
        self.assertEqual(report["tokens"], dict.fromkeys(TOKEN_FIELDS, 9))
        self.assertEqual(report["measured_responses"], 2)
