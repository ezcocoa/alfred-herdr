import json
import unittest
from typing import Any, Dict, List, Optional, Tuple

from src.herdr import AgentInfo, HerdrClient, HerdrCommandError
from src.jump import find_notification_candidate, jump_to_recent_alert


class FakeJumpHerdrClient(HerdrClient):
    def __init__(
        self,
        enabled_remotes: List[str],
        agents_map: Dict[Optional[str], List[AgentInfo]],
        failing_machines: Optional[List[str]] = None,
    ):
        self.enabled_remotes = enabled_remotes
        self.agents_map = agents_map
        self.failing_machines = failing_machines or []
        self.queried_machines: List[Optional[str]] = []
        self.focus_calls: List[tuple] = []

    def get_enabled_saved_machines(self) -> List[str]:
        return list(self.enabled_remotes)

    def get_agents(self, machine_label: Optional[str] = None) -> List[AgentInfo]:
        norm = machine_label or "Local"
        self.queried_machines.append(norm)
        if norm in self.failing_machines:
            raise HerdrCommandError(f"Failed to query agents for {norm}")
        return self.agents_map.get(machine_label, self.agents_map.get(norm, []))

    def get_machine_row_count(self, machine_label: Optional[str]) -> int:
        return 1

    def focus_tab(self, tab_id: str, machine_label: Optional[str]) -> None:
        self.focus_calls.append((tab_id, machine_label))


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


class TestJump(unittest.TestCase):
    def test_local_candidate_chosen_skips_remotes(self):
        local_agent = AgentInfo(
            agent="claude",
            agent_status="done",
            focused=False,
            pane_id="p1",
            state_change_seq=100,
            tab_id="tab-local",
            workspace_id="w1",
        )
        remote_agent = AgentInfo(
            agent="codex",
            agent_status="blocked",
            focused=False,
            pane_id="rp1",
            state_change_seq=999,
            tab_id="tab-remote",
            workspace_id="rw1",
        )
        client = FakeJumpHerdrClient(
            enabled_remotes=["build-box"],
            agents_map={
                "Local": [local_agent],
                "build-box": [remote_agent],
            },
        )
        candidate_pair, failed = find_notification_candidate(client)
        self.assertIsNotNone(candidate_pair)
        machine, agent = candidate_pair
        self.assertEqual(machine, "Local")
        self.assertEqual(agent.tab_id, "tab-local")
        # Remote machine should NOT have been queried
        self.assertNotIn("build-box", client.queried_machines)
        self.assertEqual(failed, [])

    def test_multiple_candidates_excludes_focused(self):
        focused_candidate = AgentInfo(
            agent="claude",
            agent_status="blocked",
            focused=True,
            pane_id="p1",
            state_change_seq=5000,
            tab_id="tab-focused",
            workspace_id="w1",
        )
        unfocused_candidate = AgentInfo(
            agent="codex",
            agent_status="done",
            focused=False,
            pane_id="p2",
            state_change_seq=100,
            tab_id="tab-unfocused",
            workspace_id="w1",
        )
        client = FakeJumpHerdrClient(
            enabled_remotes=[],
            agents_map={"Local": [focused_candidate, unfocused_candidate]},
        )
        candidate_pair, failed = find_notification_candidate(client)
        self.assertIsNotNone(candidate_pair)
        machine, agent = candidate_pair
        self.assertEqual(agent.tab_id, "tab-unfocused")

    def test_only_focused_candidate_is_chosen_if_no_other(self):
        focused_candidate = AgentInfo(
            agent="claude",
            agent_status="blocked",
            focused=True,
            pane_id="p1",
            state_change_seq=5000,
            tab_id="tab-focused",
            workspace_id="w1",
        )
        client = FakeJumpHerdrClient(
            enabled_remotes=[],
            agents_map={"Local": [focused_candidate]},
        )
        candidate_pair, failed = find_notification_candidate(client)
        self.assertIsNotNone(candidate_pair)
        machine, agent = candidate_pair
        self.assertEqual(agent.tab_id, "tab-focused")

    def test_highest_seq_chosen_within_same_machine(self):
        c1 = AgentInfo(
            agent="a1",
            agent_status="blocked",
            focused=False,
            pane_id="p1",
            state_change_seq=10,
            tab_id="t1",
            workspace_id="w1",
        )
        c2 = AgentInfo(
            agent="a2",
            agent_status="done",
            focused=False,
            pane_id="p2",
            state_change_seq=50,
            tab_id="t2",
            workspace_id="w1",
        )
        client = FakeJumpHerdrClient(
            enabled_remotes=[],
            agents_map={"Local": [c1, c2]},
        )
        candidate_pair, failed = find_notification_candidate(client)
        self.assertIsNotNone(candidate_pair)
        machine, agent = candidate_pair
        self.assertEqual(agent.tab_id, "t2")

    def test_remote_scanned_in_order_when_local_has_no_candidate(self):
        idle_local = AgentInfo(
            agent="local",
            agent_status="idle",
            focused=True,
            pane_id="p1",
            state_change_seq=100,
            tab_id="tab-idle",
            workspace_id="w1",
        )
        blocked_remote = AgentInfo(
            agent="codex",
            agent_status="blocked",
            focused=False,
            pane_id="rp1",
            state_change_seq=50,
            tab_id="tab-remote-blocked",
            workspace_id="rw1",
        )
        client = FakeJumpHerdrClient(
            enabled_remotes=["build-box", "second-machine"],
            agents_map={
                "Local": [idle_local],
                "build-box": [blocked_remote],
                "second-machine": [],
            },
        )
        candidate_pair, failed = find_notification_candidate(client)
        self.assertIsNotNone(candidate_pair)
        machine, agent = candidate_pair
        self.assertEqual(machine, "build-box")
        self.assertEqual(agent.tab_id, "tab-remote-blocked")
        # second-machine should not be queried
        self.assertNotIn("second-machine", client.queried_machines)

    def test_no_candidates_anywhere_notifies_user(self):
        client = FakeJumpHerdrClient(
            enabled_remotes=["build-box"],
            agents_map={
                "Local": [
                    AgentInfo(agent="a", agent_status="idle", focused=True, pane_id="p", state_change_seq=1, tab_id="t", workspace_id="w")
                ],
                "build-box": [],
            },
        )
        ghostty = FakeGhosttyRunner()
        notifications: List[Tuple[str, str]] = []

        success = jump_to_recent_alert(
            client=client,
            ghostty_runner=ghostty,
            notifier=lambda t, m: notifications.append((t, m)),
        )
        self.assertFalse(success)
        self.assertEqual(len(notifications), 1)
        self.assertIn("alert", notifications[0][1])

    def test_partial_machine_failure_notified(self):
        client = FakeJumpHerdrClient(
            enabled_remotes=["build-box"],
            agents_map={"Local": []},
            failing_machines=["build-box"],
        )
        ghostty = FakeGhosttyRunner()
        notifications: List[Tuple[str, str]] = []

        success = jump_to_recent_alert(
            client=client,
            ghostty_runner=ghostty,
            notifier=lambda t, m: notifications.append((t, m)),
        )
        self.assertFalse(success)
        self.assertEqual(len(notifications), 1)
        # Must notify that build-box failed
        self.assertIn("build-box", notifications[0][1])

    def test_successful_jump_executes_tab_action(self):
        agent = AgentInfo(
            agent="claude",
            agent_status="done",
            focused=False,
            pane_id="p1",
            state_change_seq=100,
            tab_id="tab-target",
            workspace_id="w1",
        )
        client = FakeJumpHerdrClient(
            enabled_remotes=[],
            agents_map={"Local": [agent]},
        )
        ghostty = FakeGhosttyRunner()
        notifications: List[Tuple[str, str]] = []

        success = jump_to_recent_alert(
            client=client,
            ghostty_runner=ghostty,
            notifier=lambda t, m: notifications.append((t, m)),
        )
        self.assertTrue(success)
        # Tab focus was called
        self.assertEqual(client.focus_calls, [("tab-target", "Local")])
        # Terminal focused
        self.assertEqual(len(ghostty.focus_calls), 1)
        # No error notifications
        self.assertEqual(len(notifications), 0)


if __name__ == "__main__":
    unittest.main()
