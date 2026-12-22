import json
import os
import tempfile
import time
import unittest
from typing import Any, Dict, List, Optional

from src.herdr import (
    AgentInfo,
    HerdrClient,
    HerdrCommandError,
    MachineInfo,
    TabRecord,
    acquire_lock,
    build_agent_prompt_command,
    build_tab_focus_command,
    compute_down_count,
    filter_tabs,
    format_tab_subtitle,
    get_machine_cache_path,
    get_machine_lock_path,
    is_cache_fresh,
    is_lock_active,
    parse_agents_json,
    parse_machine_list_json,
    parse_panes_json,
    parse_tabs_json,
    parse_workspaces_json,
    read_cache,
    release_lock,
    resolve_target_pane,
    write_cache_atomic,
)


class FakeCommandRunner:
    """Mock command runner for herdr CLI responses."""

    def __init__(self, responses: Optional[Dict[tuple, Any]] = None):
        # Map of (cmd_tuple) -> (stdout_str, stderr_str, exit_code) or Exception
        self.responses = responses or {}
        self.calls: List[List[str]] = []

    def __call__(self, cmd: List[str], timeout: Optional[float] = None) -> str:
        self.calls.append(cmd)
        key = tuple(cmd)
        if key not in self.responses:
            raise HerdrCommandError(f"No mock response for command: {' '.join(cmd)}")
        resp = self.responses[key]
        if isinstance(resp, Exception):
            raise resp
        stdout, stderr, code = resp
        if code != 0:
            raise HerdrCommandError(f"Command failed ({code}): {stderr}")
        return stdout


class TestHerdr(unittest.TestCase):
    def test_parse_machine_list_json_various_formats(self):
        # Format 1: {"result": {"machines": [...]}}
        data1 = {
            "result": {
                "machines": [
                    {"label": "old-box", "enabled": False},
                    {"label": "build-box", "enabled": True},
                ]
            }
        }
        machines = parse_machine_list_json(json.dumps(data1))
        self.assertEqual(len(machines), 1)
        self.assertEqual(machines[0].label, "build-box")
        self.assertTrue(machines[0].enabled)

        # Format 2: {"machines": [{"name": "m1", "enabled": True}, {"name": "m2", "enabled": False}]}
        data2 = {
            "machines": [
                {"name": "m1", "enabled": True},
                {"name": "m2", "enabled": False},
            ]
        }
        machines = parse_machine_list_json(json.dumps(data2))
        self.assertEqual(len(machines), 1)
        self.assertEqual(machines[0].label, "m1")

        # Format 3: direct list
        data3 = [
            {"label": "remote-1", "enabled": True},
            {"label": "remote-2", "enabled": False},
            {"label": "remote-3", "enabled": True},
        ]
        machines = parse_machine_list_json(json.dumps(data3))
        self.assertEqual([m.label for m in machines], ["remote-1", "remote-3"])

    def test_parse_workspaces_tabs_panes(self):
        ws_json = json.dumps({
            "result": {
                "workspaces": [
                    {"workspace_id": "ws-1", "label": "main", "focused": True},
                    {"workspace_id": "ws-2", "label": "aux", "focused": False},
                ]
            }
        })
        tabs_json = json.dumps({
            "result": {
                "tabs": [
                    {
                        "tab_id": "tab-1",
                        "workspace_id": "ws-1",
                        "label": "frontend",
                        "focused": True,
                        "agent_status": "idle",
                        "number": 1,
                        "pane_count": 2,
                    },
                    {
                        "tab_id": "tab-2",
                        "workspace_id": "ws-2",
                        "label": "backend",
                        "focused": False,
                        "agent_status": None,
                        "number": 2,
                        "pane_count": 1,
                    },
                ]
            }
        })
        panes_json = json.dumps({
            "result": {
                "panes": [
                    {"pane_id": "p-1", "tab_id": "tab-1"},
                    {"pane_id": "p-2", "tab_id": "tab-1"},
                    {"pane_id": "p-3", "tab_id": "tab-2"},
                ]
            }
        })

        workspaces = parse_workspaces_json(ws_json)
        self.assertEqual(len(workspaces), 2)
        self.assertEqual(workspaces["ws-1"].label, "main")

        tabs = parse_tabs_json(tabs_json)
        self.assertEqual(len(tabs), 2)
        self.assertEqual(tabs[0].tab_id, "tab-1")
        self.assertEqual(tabs[0].agent_status, "idle")

        panes = parse_panes_json(panes_json)
        self.assertEqual(len(panes), 3)

    def test_tokenized_matching(self):
        tabs = [
            TabRecord(
                tab_id="1",
                label="frontend-ui",
                workspace_label="default",
                machine_label="Local",
                focused=True,
                agent_status="idle",
            ),
            TabRecord(
                tab_id="2",
                label="docker-build",
                workspace_label="ops",
                machine_label="build-box",
                focused=False,
                agent_status="running",
            ),
            TabRecord(
                tab_id="3",
                label="api-server",
                workspace_label="backend",
                machine_label="build-box",
                focused=False,
                agent_status=None,
            ),
        ]

        # Case-insensitive whitespace-separated matching
        # "build" matches both build-box tabs (by machine_label) and docker-build (by tab label)
        res1 = filter_tabs(tabs, "build")
        self.assertEqual(len(res1), 2)

        # "BUILD ops" matches only docker-build
        res2 = filter_tabs(tabs, "BUILD ops")
        self.assertEqual(len(res2), 1)
        self.assertEqual(res2[0].tab_id, "2")

        # Empty query returns all
        res3 = filter_tabs(tabs, "")
        self.assertEqual(len(res3), 3)

        # Multiple tokens matching different fields
        res4 = filter_tabs(tabs, "docker running ops")
        self.assertEqual(len(res4), 1)
        self.assertEqual(res4[0].tab_id, "2")

        # Non-matching token returns empty
        res5 = filter_tabs(tabs, "docker nonexistent")
        self.assertEqual(len(res5), 0)

    def test_subtitle_formatting(self):
        tab_focused = TabRecord(
            tab_id="1",
            label="frontend",
            workspace_label="main",
            machine_label="Local",
            focused=True,
            agent_status="running",
        )
        subtitle1 = format_tab_subtitle(tab_focused)
        self.assertIn("Local", subtitle1)
        self.assertIn("main", subtitle1)
        self.assertIn("running", subtitle1)
        self.assertIn("current tab", subtitle1)

        tab_unfocused = TabRecord(
            tab_id="2",
            label="backend",
            workspace_label="main",
            machine_label="build-box",
            focused=False,
            agent_status=None,
        )
        subtitle2 = format_tab_subtitle(tab_unfocused)
        self.assertIn("build-box", subtitle2)
        self.assertIn("main", subtitle2)
        self.assertNotIn("current tab", subtitle2)
        self.assertNotIn("agent:", subtitle2)

    def test_timeout_and_malformed_json_handling(self):
        # Malformed JSON should raise HerdrCommandError or handle gracefully
        with self.assertRaises(HerdrCommandError):
            parse_workspaces_json("not a valid json")
        with self.assertRaises(HerdrCommandError):
            parse_tabs_json("<html>error</html>")
        with self.assertRaises(HerdrCommandError):
            parse_panes_json("<xml></xml>")

    def test_failed_remote_machine_preserves_local_results(self):
        herdr_bin = "herdr"
        responses = {
            (herdr_bin, "machine", "list", "--json"): (
                json.dumps({
                    "result": {
                        "machines": [
                            {"label": "build-box", "enabled": True},
                            {"label": "disabled-box", "enabled": False},
                        ]
                    }
                }),
                "",
                0,
            ),
            (herdr_bin, "workspace", "list"): (
                json.dumps({"result": {"workspaces": [{"workspace_id": "w1", "label": "def", "focused": True}]}}),
                "",
                0,
            ),
            (herdr_bin, "tab", "list"): (
                json.dumps({"result": {"tabs": [{"tab_id": "t1", "workspace_id": "w1", "label": "local-tab", "focused": True, "agent_status": None, "number": 1, "pane_count": 1}]}}),
                "",
                0,
            ),
            (herdr_bin, "pane", "list"): (
                json.dumps({"result": {"panes": [{"pane_id": "p1", "tab_id": "t1"}]}}),
                "",
                0,
            ),
            # Remote machine commands fail (timeout or connection error)
            (herdr_bin, "--machine", "build-box", "workspace", "list"): HerdrCommandError("Connection timed out"),
        }
        runner = FakeCommandRunner(responses)
        client = HerdrClient(herdr_path=herdr_bin, runner=runner)

        result = client.aggregate_all_tabs()
        # Local tab must be preserved
        self.assertEqual(len(result.tabs), 1)
        self.assertEqual(result.tabs[0].label, "local-tab")
        # Failed remote machine must be noted in failed_machines
        self.assertEqual(len(result.failed_machines), 1)
        self.assertEqual(result.failed_machines[0], "build-box")
        # Disabled machine should not even be attempted
        called_cmds = [" ".join(c) for c in runner.calls]
        self.assertFalse(any("disabled-box" in cmd for cmd in called_cmds))

    def test_row_count_calculations(self):
        # Formula: 1 (machine header) + len(workspaces) + len(tabs) + len(panes)
        herdr_bin = "herdr"
        responses = {
            (herdr_bin, "workspace", "list"): (
                json.dumps({"result": {"workspaces": [{"workspace_id": "w1", "label": "def", "focused": True}, {"workspace_id": "w2", "label": "other", "focused": False}]}}),
                "",
                0,
            ),
            (herdr_bin, "tab", "list"): (
                json.dumps({"result": {"tabs": [
                    {"tab_id": "t1", "workspace_id": "w1", "label": "tab1", "focused": True, "agent_status": None, "number": 1, "pane_count": 1},
                    {"tab_id": "t2", "workspace_id": "w1", "label": "tab2", "focused": False, "agent_status": None, "number": 2, "pane_count": 2},
                    {"tab_id": "t3", "workspace_id": "w2", "label": "tab3", "focused": False, "agent_status": None, "number": 1, "pane_count": 1},
                ]}}),
                "",
                0,
            ),
            (herdr_bin, "pane", "list"): (
                json.dumps({"result": {"panes": [
                    {"pane_id": "p1", "tab_id": "t1"},
                    {"pane_id": "p2", "tab_id": "t2"},
                    {"pane_id": "p3", "tab_id": "t2"},
                    {"pane_id": "p4", "tab_id": "t3"},
                ]}}),
                "",
                0,
            ),
        }
        runner = FakeCommandRunner(responses)
        client = HerdrClient(herdr_path=herdr_bin, runner=runner)

        count = client.get_machine_row_count(machine_label=None)
        # 1 header + 2 ws + 3 tabs + 4 panes = 10 rows
        self.assertEqual(count, 10)

    def test_down_count_for_local_and_remotes(self):
        herdr_bin = "herdr"
        # Setup: Local (10 rows), Remote 1 "build-box" (6 rows), Remote 2 "gpu-box" (4 rows)
        responses = {
            (herdr_bin, "machine", "list", "--json"): (
                json.dumps({
                    "result": {
                        "machines": [
                            {"label": "build-box", "enabled": True},
                            {"label": "old-box", "enabled": False},
                            {"label": "gpu-box", "enabled": True},
                        ]
                    }
                }),
                "",
                0,
            ),
            # Local: 1 header + 1 ws + 1 tab + 1 pane = 4 rows
            (herdr_bin, "workspace", "list"): (
                json.dumps({"result": {"workspaces": [{"workspace_id": "w1", "label": "d", "focused": True}]}}),
                "",
                0,
            ),
            (herdr_bin, "tab", "list"): (
                json.dumps({"result": {"tabs": [{"tab_id": "t1", "workspace_id": "w1", "label": "t", "focused": True, "agent_status": None, "number": 1, "pane_count": 1}]}}),
                "",
                0,
            ),
            (herdr_bin, "pane", "list"): (
                json.dumps({"result": {"panes": [{"pane_id": "p1", "tab_id": "t1"}]}}),
                "",
                0,
            ),
            # build-box: 1 header + 1 ws + 2 tabs + 2 panes = 6 rows
            (herdr_bin, "--machine", "build-box", "workspace", "list"): (
                json.dumps({"result": {"workspaces": [{"workspace_id": "rw1", "label": "rd", "focused": True}]}}),
                "",
                0,
            ),
            (herdr_bin, "--machine", "build-box", "tab", "list"): (
                json.dumps({"result": {"tabs": [
                    {"tab_id": "rt1", "workspace_id": "rw1", "label": "rt1", "focused": True, "agent_status": None, "number": 1, "pane_count": 1},
                    {"tab_id": "rt2", "workspace_id": "rw1", "label": "rt2", "focused": False, "agent_status": None, "number": 2, "pane_count": 1},
                ]}}),
                "",
                0,
            ),
            (herdr_bin, "--machine", "build-box", "pane", "list"): (
                json.dumps({"result": {"panes": [{"pane_id": "rp1", "tab_id": "rt1"}, {"pane_id": "rp2", "tab_id": "rt2"}]}}),
                "",
                0,
            ),
            # gpu-box: 1 header + 1 ws + 1 tab + 1 pane = 4 rows
            (herdr_bin, "--machine", "gpu-box", "workspace", "list"): (
                json.dumps({"result": {"workspaces": [{"workspace_id": "gw1", "label": "gd", "focused": True}]}}),
                "",
                0,
            ),
            (herdr_bin, "--machine", "gpu-box", "tab", "list"): (
                json.dumps({"result": {"tabs": [{"tab_id": "gt1", "workspace_id": "gw1", "label": "gt1", "focused": True, "agent_status": None, "number": 1, "pane_count": 1}]}}),
                "",
                0,
            ),
            (herdr_bin, "--machine", "gpu-box", "pane", "list"): (
                json.dumps({"result": {"panes": [{"pane_id": "gp1", "tab_id": "gt1"}]}}),
                "",
                0,
            ),
        }
        runner = FakeCommandRunner(responses)
        client = HerdrClient(herdr_path=herdr_bin, runner=runner)

        # 1. Target Local: Down count must be 0
        down_local = compute_down_count(client, target_machine="Local")
        self.assertEqual(down_local, 0)

        # 2. Target build-box: preceded only by Local (4 rows)
        down_remote1 = compute_down_count(client, target_machine="build-box")
        self.assertEqual(down_remote1, 4)

        # 3. Target gpu-box: preceded by Local (4 rows) + build-box (6 rows) = 10
        down_remote2 = compute_down_count(client, target_machine="gpu-box")
        self.assertEqual(down_remote2, 10)

    def test_preceding_machine_failure_aborts_key_sending(self):
        herdr_bin = "herdr"
        responses = {
            (herdr_bin, "machine", "list", "--json"): (
                json.dumps({
                    "result": {
                        "machines": [
                            {"label": "build-box", "enabled": True},
                            {"label": "gpu-box", "enabled": True},
                        ]
                    }
                }),
                "",
                0,
            ),
            # Local query fails
            (herdr_bin, "workspace", "list"): HerdrCommandError("Local daemon not responding"),
        }
        runner = FakeCommandRunner(responses)
        client = HerdrClient(herdr_path=herdr_bin, runner=runner)

        with self.assertRaises(HerdrCommandError) as ctx:
            compute_down_count(client, target_machine="build-box")
        self.assertIn("Local", str(ctx.exception))

    def test_command_construction_for_tab_focus(self):
        # Local
        cmd_local = build_tab_focus_command(herdr_path="herdr", tab_id="tab-123", machine_label="Local")
        self.assertEqual(cmd_local, ["herdr", "tab", "focus", "tab-123"])

        # Remote
        cmd_remote = build_tab_focus_command(herdr_path="herdr", tab_id="tab-456", machine_label="build-box")
        self.assertEqual(cmd_remote, ["herdr", "--machine", "build-box", "tab", "focus", "tab-456"])

    def test_cache_filename_sanitization_and_hashing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Labels with slashes, spaces, colons, and special characters
            path1 = get_machine_cache_path("build/machine:1", cache_dir=tmpdir)
            path2 = get_machine_cache_path("build machine 2", cache_dir=tmpdir)
            path3 = get_machine_cache_path("remote-box", cache_dir=tmpdir)

            # None of the filenames should contain path separators inside the filename part
            self.assertEqual(os.path.dirname(path1), tmpdir)
            self.assertEqual(os.path.dirname(path2), tmpdir)
            self.assertEqual(os.path.dirname(path3), tmpdir)
            self.assertNotIn("/", os.path.basename(path1))
            self.assertTrue(path1.endswith(".json"))

            # Different labels must have different paths
            self.assertNotEqual(path1, path2)
            self.assertNotEqual(path1, path3)

            # Lock path
            lock1 = get_machine_lock_path("build/machine:1", cache_dir=tmpdir)
            self.assertTrue(lock1.endswith(".lock"))
            self.assertEqual(os.path.dirname(lock1), tmpdir)

    def test_cache_atomic_write_and_read(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            payload = {
                "machine_label": "build-box",
                "updated_at": time.time(),
                "status": "ok",
                "tabs": [
                    {
                        "tab_id": "t1",
                        "label": "test-tab",
                        "workspace_label": "ws1",
                        "machine_label": "build-box",
                        "focused": False,
                        "agent_status": "idle",
                        "number": 1,
                        "pane_count": 1,
                    }
                ],
                "error": None,
            }
            write_cache_atomic("build-box", payload, cache_dir=tmpdir)
            cached = read_cache("build-box", cache_dir=tmpdir)
            self.assertIsNotNone(cached)
            self.assertEqual(cached["status"], "ok")
            self.assertEqual(len(cached["tabs"]), 1)
            self.assertEqual(cached["tabs"][0]["tab_id"], "t1")

    def test_cache_freshness_and_locking(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Missing cache is not fresh
            self.assertFalse(is_cache_fresh("build-box", ttl=10.0, cache_dir=tmpdir))

            # Fresh cache
            now = time.time()
            write_cache_atomic("build-box", {"updated_at": now, "status": "ok", "tabs": []}, cache_dir=tmpdir)
            self.assertTrue(is_cache_fresh("build-box", ttl=10.0, cache_dir=tmpdir))

            # Stale cache (TTL 1.0, updated 10 seconds ago)
            write_cache_atomic("build-box", {"updated_at": now - 15.0, "status": "ok", "tabs": []}, cache_dir=tmpdir)
            self.assertFalse(is_cache_fresh("build-box", ttl=1.0, cache_dir=tmpdir))

            # Lock acquisition
            self.assertFalse(is_lock_active("build-box", lock_ttl=5.0, cache_dir=tmpdir))
            acquired = acquire_lock("build-box", lock_ttl=5.0, cache_dir=tmpdir)
            self.assertTrue(acquired)
            self.assertTrue(is_lock_active("build-box", lock_ttl=5.0, cache_dir=tmpdir))

            # Duplicate acquire while active fails
            self.assertFalse(acquire_lock("build-box", lock_ttl=5.0, cache_dir=tmpdir))

            # Lock release
            release_lock("build-box", cache_dir=tmpdir)
            self.assertFalse(is_lock_active("build-box", lock_ttl=5.0, cache_dir=tmpdir))

    def test_parse_agents_json_real_format(self):
        real_json = json.dumps({
            "result": {
                "agents": [
                    {
                        "agent": "claude",
                        "agent_status": "idle",
                        "focused": True,
                        "pane_id": "w6:p3W",
                        "state_change_seq": 4778,
                        "tab_id": "w6:t3K",
                        "workspace_id": "w6",
                    }
                ]
            }
        })
        agents = parse_agents_json(real_json)
        self.assertEqual(len(agents), 1)
        a = agents[0]
        self.assertEqual(a.agent, "claude")
        self.assertEqual(a.agent_status, "idle")
        self.assertTrue(a.focused)
        self.assertEqual(a.pane_id, "w6:p3W")
        self.assertEqual(a.state_change_seq, 4778)
        self.assertEqual(a.tab_id, "w6:t3K")
        self.assertEqual(a.workspace_id, "w6")

    def test_resolve_target_pane(self):
        # Case 1: single agent in tab -> resolves to that pane_id
        a1 = AgentInfo(agent="claude", agent_status="idle", focused=False, pane_id="p1", state_change_seq=1, tab_id="t1", workspace_id="w1")
        self.assertEqual(resolve_target_pane([a1], "t1"), "p1")

        # Case 2: multiple agents in tab, one focused -> resolves to focused pane_id
        a2 = AgentInfo(agent="codex", agent_status="busy", focused=True, pane_id="p2", state_change_seq=2, tab_id="t1", workspace_id="w1")
        self.assertEqual(resolve_target_pane([a1, a2], "t1"), "p2")

        # Case 3: multiple agents, none focused -> None
        a3 = AgentInfo(agent="test", agent_status="idle", focused=False, pane_id="p3", state_change_seq=3, tab_id="t1", workspace_id="w1")
        self.assertIsNone(resolve_target_pane([a1, a3], "t1"))

        # Case 4: no agent in target tab -> None
        self.assertIsNone(resolve_target_pane([a1], "other_tab"))

    def test_build_agent_prompt_command(self):
        # Local machine
        cmd_local = build_agent_prompt_command("herdr", "w6:p3W", "hello world", machine_label="Local")
        self.assertEqual(cmd_local, ["herdr", "agent", "prompt", "w6:p3W", "hello world"])

        # Remote machine with special text starting with dashes
        cmd_remote = build_agent_prompt_command("herdr", "w6:p3W", "-hello --wait", machine_label="build-box")
        self.assertEqual(cmd_remote, ["herdr", "--machine", "build-box", "agent", "prompt", "w6:p3W", "-hello --wait"])
        # Verify text is passed as single argv argument
        self.assertEqual(cmd_remote[-1], "-hello --wait")

    def test_prompt_agent_responses(self):
        herdr_bin = "herdr"
        # 1. Success
        success_runner = FakeCommandRunner({
            (herdr_bin, "agent", "prompt", "p1", "hello"): ("", "", 0),
        })
        client = HerdrClient(herdr_path=herdr_bin, runner=success_runner)
        status, msg = client.prompt_agent(pane_id="p1", text="hello", machine_label="Local")
        self.assertEqual(status, "success")

        # 2. agent_blocked error
        blocked_err = json.dumps({
            "id": "1",
            "error": {
                "code": "agent_blocked",
                "message": "agent target is blocked and requires interactive input",
            },
        })
        blocked_runner = FakeCommandRunner({
            (herdr_bin, "agent", "prompt", "p1", "hello"): HerdrCommandError(f"Command exited with code 1: {blocked_err}"),
        })
        client_blocked = HerdrClient(herdr_path=herdr_bin, runner=blocked_runner)
        status, msg = client_blocked.prompt_agent(pane_id="p1", text="hello", machine_label="Local")
        self.assertEqual(status, "agent_blocked")
        self.assertIn("agent_blocked", msg)

        # 3. Timeout error
        timeout_runner = FakeCommandRunner({
            (herdr_bin, "agent", "prompt", "p1", "hello"): HerdrCommandError("Command timed out after 5.0s"),
        })
        client_timeout = HerdrClient(herdr_path=herdr_bin, runner=timeout_runner)
        status, msg = client_timeout.prompt_agent(pane_id="p1", text="hello", machine_label="Local")
        self.assertEqual(status, "timeout")


if __name__ == "__main__":
    unittest.main()
