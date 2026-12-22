import json
import unittest
from typing import Any, Dict, List, Optional, Tuple

from src.action import (
    execute_action,
    execute_prompt_action,
    execute_tab_action,
    parse_action_arg,
    send_notification,
)
from src.herdr import AgentInfo, HerdrClient, HerdrCommandError


class FakeHerdrClient(HerdrClient):
    def __init__(
        self,
        enabled_remotes: List[str],
        machine_rows: Dict[Optional[str], int],
        failing_machines: Optional[List[str]] = None,
        agents_map: Optional[Dict[Optional[str], List[AgentInfo]]] = None,
        prompt_response: Tuple[str, str] = ("success", "ok"),
    ):
        self.enabled_remotes = enabled_remotes
        self.machine_rows = machine_rows
        self.failing_machines = failing_machines or []
        self.agents_map = agents_map or {}
        self.prompt_response = prompt_response
        self.focus_calls: List[tuple] = []
        self.prompt_calls: List[tuple] = []

    def get_enabled_saved_machines(self) -> List[str]:
        return list(self.enabled_remotes)

    def get_machine_row_count(self, machine_label: Optional[str]) -> int:
        norm = machine_label or "Local"
        if norm in self.failing_machines:
            raise HerdrCommandError(f"Failed to read machine {norm}")
        return self.machine_rows.get(machine_label, self.machine_rows.get(norm, 1))

    def focus_tab(self, tab_id: str, machine_label: Optional[str]) -> None:
        self.focus_calls.append((tab_id, machine_label))

    def get_agents(self, machine_label: Optional[str] = None) -> List[AgentInfo]:
        norm = machine_label or "Local"
        if norm in self.failing_machines:
            raise HerdrCommandError(f"Failed to get agents for {norm}")
        return self.agents_map.get(machine_label, self.agents_map.get(norm, []))

    def prompt_agent(
        self, pane_id: str, text: str, machine_label: Optional[str] = None
    ) -> Tuple[str, str]:
        self.prompt_calls.append((pane_id, text, machine_label))
        return self.prompt_response


class FakeGhosttyRunner:
    def __init__(self, tty: str = "ttys000"):
        self.tty = tty
        self.key_sequences_sent: List[str] = []
        self.focus_calls: List[str] = []

    def find_client_tty(self) -> Optional[str]:
        return self.tty

    def run_applescript(self, script: str) -> None:
        if "send key" in script:
            self.key_sequences_sent.append(script)
        if "focus targetTerminal" in script:
            self.focus_calls.append(script)


class TestAction(unittest.TestCase):
    def test_parse_action_arg(self):
        # JSON arg
        arg1 = json.dumps({"tab_id": "tab-1", "machine_label": "Local"})
        tab_id, machine = parse_action_arg(arg1)
        self.assertEqual(tab_id, "tab-1")
        self.assertEqual(machine, "Local")

        arg2 = json.dumps({"tab_id": "t2", "machine_label": "build-box"})
        tab_id, machine = parse_action_arg(arg2)
        self.assertEqual(tab_id, "t2")
        self.assertEqual(machine, "build-box")

        # Tab-delimited fallback or space fallback
        tab_id, machine = parse_action_arg("Local\ttab-100")
        self.assertEqual(tab_id, "tab-100")
        self.assertEqual(machine, "Local")

    def test_zero_enabled_remotes_skips_key_sending(self):
        """When there are no enabled remote machines, do not send any keys."""
        herdr = FakeHerdrClient(enabled_remotes=[], machine_rows={"Local": 5})
        ghostty = FakeGhosttyRunner(tty="ttys001")

        arg = json.dumps({"tab_id": "tab-1", "machine_label": "Local"})
        success = execute_tab_action(arg, herdr_client=herdr, ghostty_runner=ghostty)
        self.assertTrue(success)

        # Tab focus CLI was called
        self.assertEqual(herdr.focus_calls, [("tab-1", "Local")])
        # Ghostty terminal was focused
        self.assertEqual(len(ghostty.focus_calls), 1)
        # NO keys were sent!
        self.assertEqual(len(ghostty.key_sequences_sent), 0)

    def test_local_target_with_enabled_remotes(self):
        """When remotes exist and target is Local, down_count is 0."""
        herdr = FakeHerdrClient(
            enabled_remotes=["build-box"],
            machine_rows={"Local": 10, "build-box": 5},
        )
        ghostty = FakeGhosttyRunner(tty="ttys000")

        arg = json.dumps({"tab_id": "tab-1", "machine_label": "Local"})
        success = execute_tab_action(arg, herdr_client=herdr, ghostty_runner=ghostty)
        self.assertTrue(success)

        # Keys were sent with 0 downs
        self.assertEqual(len(ghostty.key_sequences_sent), 1)
        script = ghostty.key_sequences_sent[0]
        self.assertIn('send key "home"', script)
        self.assertNotIn('send key "arrowDown"', script)
        self.assertIn('send key "enter"', script)

    def test_remote_target_with_enabled_remotes(self):
        """Remote target receives exact down count of preceding machines."""
        herdr = FakeHerdrClient(
            enabled_remotes=["build-box", "gpu-box"],
            machine_rows={"Local": 4, "build-box": 6, "gpu-box": 3},
        )
        ghostty = FakeGhosttyRunner(tty="ttys000")

        # Target is "build-box": preceded only by Local (4 rows) => 4 downs
        arg1 = json.dumps({"tab_id": "rt-1", "machine_label": "build-box"})
        success1 = execute_tab_action(arg1, herdr_client=herdr, ghostty_runner=ghostty)
        self.assertTrue(success1)
        script1 = ghostty.key_sequences_sent[0]
        # Count occurrences of 'send key "arrowDown"'
        down_count1 = script1.count('send key "arrowDown"')
        self.assertEqual(down_count1, 4)

        # Target is "gpu-box": preceded by Local (4) + build-box (6) = 10 downs
        ghostty.key_sequences_sent.clear()
        arg2 = json.dumps({"tab_id": "gt-1", "machine_label": "gpu-box"})
        success2 = execute_tab_action(arg2, herdr_client=herdr, ghostty_runner=ghostty)
        self.assertTrue(success2)
        script2 = ghostty.key_sequences_sent[0]
        down_count2 = script2.count('send key "arrowDown"')
        self.assertEqual(down_count2, 10)

    def test_preceding_machine_error_aborts_keys(self):
        """If a preceding machine's row count cannot be read, do not send keys; return False with error."""
        herdr = FakeHerdrClient(
            enabled_remotes=["build-box", "gpu-box"],
            machine_rows={"Local": 4, "gpu-box": 3},
            failing_machines=["build-box"],  # build-box fails
        )
        ghostty = FakeGhosttyRunner(tty="ttys000")

        # Target is gpu-box, but preceding build-box fails
        arg = json.dumps({"tab_id": "gt-1", "machine_label": "gpu-box"})
        with self.assertRaises(HerdrCommandError):
            execute_tab_action(arg, herdr_client=herdr, ghostty_runner=ghostty)

        # Keys must NOT be sent
        self.assertEqual(len(ghostty.key_sequences_sent), 0)

    def test_prompt_action_success(self):
        agent = AgentInfo(
            agent="claude",
            agent_status="idle",
            focused=True,
            pane_id="w6:p3W",
            state_change_seq=1,
            tab_id="t1",
            workspace_id="w1",
        )
        herdr = FakeHerdrClient(
            enabled_remotes=[],
            machine_rows={"Local": 1},
            agents_map={"Local": [agent]},
            prompt_response=("success", "ok"),
        )
        ghostty = FakeGhosttyRunner()
        notifications: List[Tuple[str, str]] = []

        def fake_notifier(title: str, msg: str) -> None:
            notifications.append((title, msg))

        arg = json.dumps({
            "action": "prompt",
            "machine_label": "Local",
            "tab_id": "t1",
            "prompt": "build project",
        })

        success = execute_action(arg, herdr_client=herdr, ghostty_runner=ghostty, notifier=fake_notifier)
        self.assertTrue(success)

        # Prompt must have been sent
        self.assertEqual(len(herdr.prompt_calls), 1)
        self.assertEqual(herdr.prompt_calls[0], ("w6:p3W", "build project", "Local"))

        # Notification must be sent
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0][0], "herdr")
        self.assertIn("successfully", notifications[0][1])

        # MUST NOT focus tab or send ghostty keys!
        self.assertEqual(len(herdr.focus_calls), 0)
        self.assertEqual(len(ghostty.key_sequences_sent), 0)

    def test_prompt_action_agent_blocked(self):
        agent = AgentInfo(
            agent="claude",
            agent_status="blocked",
            focused=True,
            pane_id="p-blocked",
            state_change_seq=1,
            tab_id="t1",
            workspace_id="w1",
        )
        herdr = FakeHerdrClient(
            enabled_remotes=[],
            machine_rows={"Local": 1},
            agents_map={"Local": [agent]},
            prompt_response=("agent_blocked", "agent is blocked"),
        )
        notifications: List[Tuple[str, str]] = []

        arg = json.dumps({
            "action": "prompt",
            "machine_label": "Local",
            "tab_id": "t1",
            "prompt": "run command",
        })

        success = execute_prompt_action(
            arg,
            herdr_client=herdr,
            notifier=lambda t, m: notifications.append((t, m)),
        )
        self.assertFalse(success)
        self.assertEqual(len(notifications), 1)
        self.assertIn("interactive input", notifications[0][1])

    def test_prompt_action_no_agent_found(self):
        herdr = FakeHerdrClient(
            enabled_remotes=[],
            machine_rows={"Local": 1},
            agents_map={"Local": []},  # No agents in tab
        )
        notifications: List[Tuple[str, str]] = []

        arg = json.dumps({
            "action": "prompt",
            "machine_label": "Local",
            "tab_id": "nonexistent_tab",
            "prompt": "hello",
        })

        success = execute_prompt_action(
            arg,
            herdr_client=herdr,
            notifier=lambda t, m: notifications.append((t, m)),
        )
        self.assertFalse(success)
        # Should not call prompt_agent
        self.assertEqual(len(herdr.prompt_calls), 0)
        self.assertEqual(len(notifications), 1)
        self.assertIn("agent", notifications[0][1])

    def test_prompt_action_timeout_no_retry(self):
        agent = AgentInfo(
            agent="claude",
            agent_status="idle",
            focused=True,
            pane_id="p-timeout",
            state_change_seq=1,
            tab_id="t1",
            workspace_id="w1",
        )
        herdr = FakeHerdrClient(
            enabled_remotes=[],
            machine_rows={"Local": 1},
            agents_map={"Local": [agent]},
            prompt_response=("timeout", "Command timed out"),
        )
        notifications: List[Tuple[str, str]] = []

        arg = json.dumps({
            "action": "prompt",
            "machine_label": "Local",
            "tab_id": "t1",
            "prompt": "hello",
        })

        success = execute_prompt_action(
            arg,
            herdr_client=herdr,
            notifier=lambda t, m: notifications.append((t, m)),
        )
        self.assertFalse(success)
        # Must only call once (no retry on timeout)
        self.assertEqual(len(herdr.prompt_calls), 1)
        self.assertEqual(len(notifications), 1)
        self.assertIn("uncertain", notifications[0][1])

    def test_send_notification_applescript_argv(self):
        called_cmds: List[List[str]] = []

        def mock_runner(cmd: List[str]) -> None:
            called_cmds.append(cmd)

        send_notification("herdr-title", "notification message", runner=mock_runner)
        self.assertEqual(len(called_cmds), 1)
        cmd = called_cmds[0]
        self.assertEqual(cmd[0], "osascript")
        self.assertEqual(cmd[1], "-e")
        self.assertIn("on run argv", cmd[2])
        self.assertIn("display notification", cmd[2])
        # Arguments must be passed as argv, NOT embedded in script
        self.assertEqual(cmd[3], "herdr-title")
        self.assertEqual(cmd[4], "notification message")


if __name__ == "__main__":
    unittest.main()
