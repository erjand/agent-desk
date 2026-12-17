"""Tests for lib/codex_stream.py: how the Codex CLI's JSONL events become the stream-json events the run supervisor and
Agent Log read, and where the desk keeps a Codex thread's transcript."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import codex_stream  # noqa: E402

THREAD = "5f1c2a9e-0000-4000-8000-000000000518"


def translate(event, elapsed=0.0):
    return list(codex_stream.events(event, elapsed))


def block(entry):
    """The one content block of a translated message."""
    [only] = entry["message"]["content"]
    return only


class EventsTest(unittest.TestCase):
    def test_a_started_thread_becomes_an_init_event_with_its_session(self):
        self.assertEqual(translate({"type": "thread.started", "thread_id": THREAD}),
                         [{"type": "system", "subtype": "init", "session_id": THREAD, "model": "Codex"}])

    def test_a_thread_id_that_is_not_a_uuid_gives_no_init(self):
        for thread in (None, 42, "", "not-a-thread", THREAD.upper(), THREAD + "0", "../" + THREAD):
            with self.subTest(thread=thread):
                self.assertEqual(translate({"type": "thread.started", "thread_id": thread}), [])

    def test_a_completed_turn_is_a_successful_result_with_its_time_in_milliseconds(self):
        self.assertEqual(translate({"type": "turn.completed"}, elapsed=12.3456),
                         [{"type": "result", "subtype": "success", "is_error": False, "duration_ms": 12346,
                           "num_turns": 1}])

    def test_a_failed_turn_says_its_error_and_then_ends_as_an_error_result(self):
        said, result = translate({"type": "turn.failed", "error": {"message": "Rate limited."}}, elapsed=2)
        self.assertEqual(said["type"], "assistant")
        self.assertEqual(block(said), {"type": "text", "text": "Rate limited."})
        self.assertEqual(result, {"type": "result", "subtype": "error", "is_error": True, "duration_ms": 2000,
                                  "num_turns": 1})

    def test_a_failed_turn_without_a_message_says_the_turn_failed(self):
        for event in ({"type": "turn.failed"}, {"type": "turn.failed", "error": None},
                      {"type": "turn.failed", "error": {"message": ""}}):
            with self.subTest(event=event):
                said, result = translate(event)
                self.assertEqual(block(said)["text"], "Codex turn failed.")
                self.assertTrue(result["is_error"])

    def test_an_error_event_is_said_as_assistant_text(self):
        [said] = translate({"type": "error", "message": "Stream disconnected."})
        self.assertEqual(said["type"], "assistant")
        self.assertEqual(block(said), {"type": "text", "text": "Stream disconnected."})
        [said] = translate({"type": "error"})
        self.assertEqual(block(said)["text"], "Codex reported an error.")

    def test_a_started_command_is_a_shell_tool_call(self):
        [call] = translate({"type": "item.started",
                            "item": {"id": "item_1", "type": "command_execution", "command": "just test"}})
        self.assertEqual(call["type"], "assistant")
        self.assertEqual(block(call), {"type": "tool_use", "id": "item_1", "name": "Shell",
                                       "input": {"command": "just test"}})

    def test_a_finished_command_is_its_tool_result_with_the_output(self):
        [answer] = translate({"type": "item.completed",
                              "item": {"id": "item_1", "type": "command_execution", "status": "completed",
                                       "exit_code": 0, "aggregated_output": "ok\n"}})
        self.assertEqual(answer["type"], "user")
        self.assertEqual(block(answer), {"type": "tool_result", "tool_use_id": "item_1", "is_error": False,
                                         "content": "ok\n"})

    def test_a_command_that_failed_or_exited_nonzero_is_an_error_result(self):
        for item in ({"status": "failed"}, {"status": "completed", "exit_code": 1}, {"exit_code": 127}):
            with self.subTest(item=item):
                [answer] = translate({"type": "item.completed",
                                      "item": {"id": "item_2", "type": "command_execution", **item}})
                self.assertTrue(block(answer)["is_error"])
                self.assertEqual(block(answer)["content"], "")

    def test_a_command_without_an_exit_code_that_did_not_fail_is_no_error(self):
        [answer] = translate({"type": "item.completed",
                              "item": {"id": "item_3", "type": "command_execution", "status": "completed"}})
        self.assertFalse(block(answer)["is_error"])

    def test_a_finished_agent_message_is_assistant_text(self):
        [said] = translate({"type": "item.completed", "item": {"id": "item_4", "type": "agent_message",
                                                               "text": "The tests pass."}})
        self.assertEqual(said["type"], "assistant")
        self.assertEqual(block(said), {"type": "text", "text": "The tests pass."})

    def test_events_the_log_does_not_show_translate_to_nothing(self):
        for event in ({"type": "turn.started"}, {"type": "item.started", "item": {"type": "agent_message"}},
                      {"type": "item.completed", "item": {"type": "reasoning", "text": "thinking"}},
                      {"type": "item.updated", "item": {"type": "command_execution", "id": "x"}},
                      {"type": "item.completed"}, {}):
            with self.subTest(event=event):
                self.assertEqual(translate(event), [])


class TranscriptTest(unittest.TestCase):
    def test_a_thread_s_transcript_lives_in_a_folder_for_its_resolved_working_directory(self):
        with tempfile.TemporaryDirectory(prefix="agent-desk-codex-stream-") as tmp:
            root = Path(tmp)
            work = root / "work"
            (work / "sub").mkdir(parents=True)
            state = root / "state"
            path = codex_stream.transcript(state, work, THREAD)
            self.assertEqual(path.name, f"{THREAD}.jsonl")
            self.assertEqual(path.parent.parent, state / "codex-logs")
            # Another spelling of the same folder shares the transcript folder, and another folder doesn't.
            self.assertEqual(codex_stream.transcript(state, f"{work}/sub/..", THREAD), path)
            self.assertNotEqual(codex_stream.transcript(state, work / "sub", THREAD).parent, path.parent)


if __name__ == "__main__":
    unittest.main()
