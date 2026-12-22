import json
import os
import plistlib
import tempfile
import time
import unittest
from typing import List, Optional

from src.herdr import (
    AggregationResult,
    HerdrClient,
    HerdrCommandError,
    TabRecord,
    acquire_lock,
    write_cache_atomic,
)
from src.main import build_alfred_items_json, fetch_progressive_tabs


class FakeMainHerdrClient(HerdrClient):
    def __init__(self, local_tabs: List[TabRecord], enabled_remotes: List[str]):
        self.local_tabs = local_tabs
        self.enabled_remotes = enabled_remotes

    def get_machine_data(self, machine_label: Optional[str] = None):
        if machine_label is None or machine_label == "Local":
            return {}, list(self.local_tabs), []
        return {}, [], []

    def get_enabled_saved_machines(self) -> List[str]:
        return list(self.enabled_remotes)


class TestMain(unittest.TestCase):
    def test_build_alfred_items_json_basic(self):
        tabs = [
            TabRecord(
                tab_id="t1",
                label="my-tab",
                workspace_label="default",
                machine_label="Local",
                focused=True,
                agent_status="idle",
            )
        ]
        agg = AggregationResult(tabs=tabs, failed_machines=[])
        output_json = build_alfred_items_json(agg, query="")
        data = json.loads(output_json)

        self.assertIn("items", data)
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertEqual(item["title"], "my-tab")
        self.assertIn("Local", item["subtitle"])
        self.assertIn("current tab", item["subtitle"])
        self.assertTrue(item["valid"])

        # Check arg payload
        arg_obj = json.loads(item["arg"])
        self.assertEqual(arg_obj["tab_id"], "t1")
        self.assertEqual(arg_obj["machine_label"], "Local")

        # Autocomplete must be set to @<encoded_machine>/<tab_id> with trailing space
        self.assertEqual(item["autocomplete"], "@Local/t1 ")

        # Top-level cache key must NOT be present
        self.assertNotIn("cache", data)

    def test_build_alfred_items_json_autocomplete_url_encoded(self):
        tabs = [
            TabRecord(
                tab_id="t-special",
                label="remote-tab",
                workspace_label="main",
                machine_label="build machine / 01",
                focused=False,
                agent_status=None,
            )
        ]
        agg = AggregationResult(tabs=tabs, failed_machines=[])
        data = json.loads(build_alfred_items_json(agg, query=""))
        item = data["items"][0]
        self.assertEqual(item["autocomplete"], "@build%20machine%20%2F%2001/t-special ")

    def test_prompt_mode_empty_text_is_invalid(self):
        tabs = [
            TabRecord(tab_id="t1", label="frontend", workspace_label="def", machine_label="Local", focused=True, agent_status=None),
        ]
        agg = AggregationResult(tabs=tabs, failed_machines=[])
        # User pressed Tab and has not typed text yet
        out = json.loads(build_alfred_items_json(agg, query="@Local/t1 ", rerun=1.0))
        self.assertEqual(len(out["items"]), 1)
        item = out["items"][0]
        self.assertFalse(item["valid"])
        self.assertIn("frontend", item["title"])
        # @ mode must NEVER emit rerun
        self.assertNotIn("rerun", out)

    def test_prompt_mode_with_text_produces_prompt_action_payload(self):
        tabs = [
            TabRecord(tab_id="t1", label="frontend", workspace_label="def", machine_label="build%20machine", focused=True, agent_status=None),
        ]
        agg = AggregationResult(tabs=tabs, failed_machines=[])
        out = json.loads(build_alfred_items_json(agg, query="@build%20machine/t1 Fix the build error", rerun=1.0))
        self.assertEqual(len(out["items"]), 1)
        item = out["items"][0]
        self.assertTrue(item["valid"])
        self.assertIn("Fix the build error", item["subtitle"])

        payload = json.loads(item["arg"])
        self.assertEqual(payload["action"], "prompt")
        self.assertEqual(payload["machine_label"], "build machine")
        self.assertEqual(payload["tab_id"], "t1")
        self.assertEqual(payload["prompt"], "Fix the build error")

        # @ mode must NEVER emit rerun even if rerun was requested
        self.assertNotIn("rerun", out)

    def test_rerun_emitted_when_refresh_pending(self):
        tabs = [
            TabRecord(tab_id="1", label="local", workspace_label="def", machine_label="Local", focused=True, agent_status=None),
        ]
        agg = AggregationResult(tabs=tabs, failed_machines=[])
        # Rerun requested because background refresh is pending
        out1 = json.loads(build_alfred_items_json(agg, query="", rerun=1.0))
        self.assertEqual(out1.get("rerun"), 1.0)

        # No rerun requested
        out2 = json.loads(build_alfred_items_json(agg, query="", rerun=None))
        self.assertNotIn("rerun", out2)

    def test_loading_machines_item(self):
        tabs = [
            TabRecord(tab_id="1", label="frontend", workspace_label="def", machine_label="Local", focused=True, agent_status=None),
        ]
        agg = AggregationResult(tabs=tabs, failed_machines=[])
        out = json.loads(build_alfred_items_json(agg, query="", loading_machines=["slow-remote"]))
        self.assertEqual(len(out["items"]), 2)
        loading_item = out["items"][1]
        self.assertEqual(loading_item["title"], "slow-remote")
        self.assertIn("Loading remote tabs", loading_item["subtitle"])
        self.assertFalse(loading_item["valid"])

    def test_build_alfred_items_json_with_query_filter(self):
        tabs = [
            TabRecord(tab_id="1", label="frontend", workspace_label="def", machine_label="Local", focused=False, agent_status=None),
            TabRecord(tab_id="2", label="backend", workspace_label="def", machine_label="build-box", focused=False, agent_status=None),
        ]
        agg = AggregationResult(tabs=tabs, failed_machines=[])

        # Filter "frontend"
        out1 = json.loads(build_alfred_items_json(agg, query="frontend"))
        self.assertEqual(len(out1["items"]), 1)
        self.assertEqual(out1["items"][0]["title"], "frontend")

        # Filter non-matching
        out2 = json.loads(build_alfred_items_json(agg, query="nomatch"))
        self.assertEqual(len(out2["items"]), 1)
        self.assertFalse(out2["items"][0]["valid"])
        self.assertIn("No matching", out2["items"][0]["title"])

    def test_build_alfred_items_json_failed_remote_machine(self):
        tabs = [
            TabRecord(tab_id="1", label="frontend", workspace_label="def", machine_label="Local", focused=True, agent_status=None),
        ]
        agg = AggregationResult(tabs=tabs, failed_machines=["broken-remote"])
        out = json.loads(build_alfred_items_json(agg, query=""))

        # Should have local tab and a disabled error item for broken-remote
        self.assertEqual(len(out["items"]), 2)
        local_item = out["items"][0]
        self.assertEqual(local_item["title"], "frontend")
        self.assertTrue(local_item["valid"])

        failed_item = out["items"][1]
        self.assertEqual(failed_item["title"], "broken-remote")
        self.assertIn("Connection failed", failed_item["subtitle"])
        self.assertFalse(failed_item["valid"])

    def test_fetch_progressive_tabs_fresh_cache_no_refresh(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            local_tab = TabRecord(tab_id="l1", label="local-tab", workspace_label="def", machine_label="Local", focused=True)
            client = FakeMainHerdrClient(local_tabs=[local_tab], enabled_remotes=["build-box"])

            # Pre-populate fresh cache for build-box
            remote_tab_data = {
                "tab_id": "r1",
                "label": "remote-tab",
                "workspace_label": "main",
                "machine_label": "build-box",
                "focused": False,
                "agent_status": None,
                "number": 1,
                "pane_count": 1,
            }
            write_cache_atomic("build-box", {"updated_at": time.time(), "status": "ok", "tabs": [remote_tab_data]}, cache_dir=tmpdir)

            launched_machines: List[str] = []

            def mock_launcher(m: str) -> None:
                launched_machines.append(m)

            agg, loading, rerun = fetch_progressive_tabs(
                client=client,
                cache_dir=tmpdir,
                cache_ttl=10.0,
                refresh_launcher=mock_launcher,
            )

            # Both local and cached remote tabs must be present
            self.assertEqual(len(agg.tabs), 2)
            self.assertEqual(loading, [])
            self.assertIsNone(rerun)
            self.assertEqual(launched_machines, [])

    def test_fetch_progressive_tabs_stale_cache_serves_and_refreshes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            local_tab = TabRecord(tab_id="l1", label="local-tab", workspace_label="def", machine_label="Local", focused=True)
            client = FakeMainHerdrClient(local_tabs=[local_tab], enabled_remotes=["build-box"])

            # Pre-populate stale cache (15 seconds old)
            remote_tab_data = {
                "tab_id": "r1",
                "label": "remote-tab",
                "workspace_label": "main",
                "machine_label": "build-box",
                "focused": False,
                "agent_status": None,
                "number": 1,
                "pane_count": 1,
            }
            write_cache_atomic("build-box", {"updated_at": time.time() - 15.0, "status": "ok", "tabs": [remote_tab_data]}, cache_dir=tmpdir)

            launched_machines: List[str] = []

            def mock_launcher(m: str) -> None:
                launched_machines.append(m)

            agg, loading, rerun = fetch_progressive_tabs(
                client=client,
                cache_dir=tmpdir,
                cache_ttl=10.0,
                refresh_launcher=mock_launcher,
            )

            # Stale tabs served immediately
            self.assertEqual(len(agg.tabs), 2)
            # Not in loading because stale cache exists
            self.assertEqual(loading, [])
            # Rerun must be requested (1.0 second)
            self.assertEqual(rerun, 1.0)
            # Refresh background process must be launched
            self.assertEqual(launched_machines, ["build-box"])

    def test_fetch_progressive_tabs_missing_cache_yields_loading_item(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            local_tab = TabRecord(tab_id="l1", label="local-tab", workspace_label="def", machine_label="Local", focused=True)
            client = FakeMainHerdrClient(local_tabs=[local_tab], enabled_remotes=["build-box"])

            launched_machines: List[str] = []

            def mock_launcher(m: str) -> None:
                launched_machines.append(m)

            agg, loading, rerun = fetch_progressive_tabs(
                client=client,
                cache_dir=tmpdir,
                cache_ttl=10.0,
                refresh_launcher=mock_launcher,
            )

            # Only local tabs rendered, build-box in loading
            self.assertEqual(len(agg.tabs), 1)
            self.assertEqual(loading, ["build-box"])
            self.assertEqual(rerun, 1.0)
            self.assertEqual(launched_machines, ["build-box"])

    def test_info_plist_configuration(self):
        info_plist_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "info.plist")
        with open(info_plist_path, "rb") as f:
            pl = plistlib.load(f)

        objects = pl.get("objects", [])
        # Find hd scriptfilter
        hd_obj = next((o for o in objects if o.get("config", {}).get("keyword") == "hd"), None)
        self.assertIsNotNone(hd_obj)
        self.assertFalse(hd_obj["config"]["alfredfiltersresults"])
        self.assertEqual(hd_obj["config"]["scriptargtype"], 1)
        self.assertIn('"$1"', hd_obj["config"]["script"])

        # Find hdr keyword
        hdr_kw = next((o for o in objects if o.get("config", {}).get("keyword") == "hdr"), None)
        self.assertIsNotNone(hdr_kw)
        self.assertEqual(hdr_kw["type"], "alfred.workflow.input.keyword")
        self.assertEqual(hdr_kw["config"]["argumenttype"], 2)  # No argument

        # Find jump action script connected to hdr
        hdr_uid = hdr_kw["uid"]
        connections = pl.get("connections", {})
        hdr_conns = connections.get(hdr_uid, [])
        self.assertTrue(len(hdr_conns) > 0)
        dest_uid = hdr_conns[0]["destinationuid"]

        dest_obj = next((o for o in objects if o.get("uid") == dest_uid), None)
        self.assertIsNotNone(dest_obj)
        self.assertEqual(dest_obj["type"], "alfred.workflow.action.script")
        self.assertIn("src/jump.py", dest_obj["config"]["script"])

    def test_build_sh_requirements(self):
        build_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "build.sh")
        with open(build_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Must include icon.png
        self.assertIn("icon.png", content)
        # Must fail if missing
        self.assertTrue("icon.png is missing" in content or "missing" in content.lower())


if __name__ == "__main__":
    unittest.main()
