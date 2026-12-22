import json
import os
import sys
import urllib.parse
from typing import Callable, List, Optional, Tuple

# Ensure workflow root directory is in sys.path
WORKFLOW_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WORKFLOW_ROOT not in sys.path:
    sys.path.insert(0, WORKFLOW_ROOT)

from src.config import (
    get_cache_dir,
    get_cache_ttl_seconds,
    get_lock_ttl_seconds,
    get_rerun_seconds,
)
from src.herdr import (
    AggregationResult,
    HerdrClient,
    TabRecord,
    filter_tabs,
    format_tab_subtitle,
    is_cache_fresh,
    is_lock_active,
    read_cache,
    refresh_machine_cache,
    trigger_background_refresh,
)


def build_alfred_items_json(
    aggregation_result: AggregationResult,
    query: str = "",
    loading_machines: Optional[List[str]] = None,
    rerun: Optional[float] = None,
) -> str:
    """Builds Alfred Script Filter JSON from aggregated tabs and query."""
    query_str = (query or "").strip()

    # Prompt mode check: query starts with '@'
    if query_str.startswith("@"):
        target_part, has_space, prompt_text = query_str[1:].partition(" ")
        if "/" in target_part:
            encoded_machine, tab_id = target_part.split("/", 1)
            machine_label = urllib.parse.unquote(encoded_machine)
        else:
            machine_label = "Local"
            tab_id = target_part

        # Find tab label if known
        matching_tab = next((t for t in aggregation_result.tabs if t.tab_id == tab_id), None)
        target_title = matching_tab.label if matching_tab else tab_id

        trimmed_prompt = prompt_text.strip()
        if not trimmed_prompt:
            item = {
                "title": f"Send prompt to '{target_title}'",
                "subtitle": "Enter prompt to send",
                "valid": False,
            }
        else:
            arg_payload = json.dumps({
                "action": "prompt",
                "machine_label": machine_label,
                "tab_id": tab_id,
                "prompt": trimmed_prompt,
            }, ensure_ascii=False)
            item = {
                "title": f"Send to '{target_title}'",
                "subtitle": trimmed_prompt,
                "arg": arg_payload,
                "valid": True,
            }

        # Prompt mode must NEVER emit rerun per spec
        payload = {"items": [item]}
        return json.dumps(payload, ensure_ascii=False, indent=2)

    # Normal mode: filter tabs
    matching_tabs = filter_tabs(aggregation_result.tabs, query_str)
    items = []

    for tab in matching_tabs:
        arg_payload = json.dumps({"tab_id": tab.tab_id, "machine_label": tab.machine_label})
        match_str = f"{tab.label} {tab.workspace_label} {tab.machine_label}"
        if tab.agent_status:
            match_str += f" {tab.agent_status}"

        encoded_machine = urllib.parse.quote(tab.machine_label, safe="")
        autocomplete_val = f"@{encoded_machine}/{tab.tab_id} "

        item = {
            "uid": f"{tab.machine_label}:{tab.tab_id}",
            "title": tab.label,
            "subtitle": format_tab_subtitle(tab),
            "arg": arg_payload,
            "autocomplete": autocomplete_val,
            "match": match_str,
            "valid": True,
        }
        items.append(item)

    if not items and not aggregation_result.failed_machines and not loading_machines:
        items.append({
            "title": "No matching herdr tabs found",
            "subtitle": "Check your search query",
            "valid": False,
        })

    # Add loading entries for remote machines refreshing with no cache yet
    if loading_machines:
        for loading in loading_machines:
            items.append({
                "title": loading,
                "subtitle": "Loading remote tabs...",
                "valid": False,
            })

    # Add error entries for failed enabled remote machines
    for failed in aggregation_result.failed_machines:
        items.append({
            "title": failed,
            "subtitle": "Connection failed (timed out or no response)",
            "valid": False,
        })

    payload = {"items": items}
    if rerun is not None:
        payload["rerun"] = rerun

    return json.dumps(payload, ensure_ascii=False, indent=2)


def fetch_progressive_tabs(
    client: HerdrClient,
    cache_dir: Optional[str] = None,
    cache_ttl: Optional[float] = None,
    lock_ttl: Optional[float] = None,
    refresh_launcher: Optional[Callable[[str], None]] = None,
) -> Tuple[AggregationResult, List[str], Optional[float]]:
    """
    Fetches local tabs synchronously and loads remote machine tabs from cache.
    Triggers detached background refresh for stale or missing caches.
    Returns (aggregation_result, loading_machines, rerun_seconds).
    """
    c_dir = cache_dir or get_cache_dir()
    c_ttl = cache_ttl if cache_ttl is not None else get_cache_ttl_seconds()
    l_ttl = lock_ttl if lock_ttl is not None else get_lock_ttl_seconds()
    rerun_sec = get_rerun_seconds()

    all_tabs: List[TabRecord] = []
    failed_machines: List[str] = []
    loading_machines: List[str] = []
    has_active_refresh = False

    # 1. Local tabs (synchronous)
    try:
        ws_map, local_tabs, _ = client.get_machine_data(None)
        for t in local_tabs:
            ws_info = ws_map.get(t.workspace_label)
            if ws_info:
                t.workspace_label = ws_info.label
            t.machine_label = "Local"
            all_tabs.append(t)
    except Exception as exc:
        failed_machines.append(f"Local ({exc})")

    # 2. Enabled remote machines
    enabled_remotes = client.get_enabled_saved_machines()
    for rm in enabled_remotes:
        cached = read_cache(rm, cache_dir=c_dir)
        fresh = is_cache_fresh(rm, ttl=c_ttl, cache_dir=c_dir)

        if cached:
            status = cached.get("status", "ok")
            if status == "ok":
                for t_dict in cached.get("tabs", []):
                    all_tabs.append(
                        TabRecord(
                            tab_id=t_dict.get("tab_id", ""),
                            label=t_dict.get("label", ""),
                            workspace_label=t_dict.get("workspace_label", ""),
                            machine_label=rm,
                            focused=bool(t_dict.get("focused", False)),
                            agent_status=t_dict.get("agent_status"),
                            number=t_dict.get("number"),
                            pane_count=t_dict.get("pane_count"),
                        )
                    )
            else:
                failed_machines.append(rm)

            if not fresh:
                # Trigger refresh for stale cache
                if trigger_background_refresh(rm, lock_ttl=l_ttl, cache_dir=c_dir, launcher=refresh_launcher):
                    has_active_refresh = True
                elif is_lock_active(rm, lock_ttl=l_ttl, cache_dir=c_dir):
                    has_active_refresh = True
        else:
            # Missing cache
            loading_machines.append(rm)
            if trigger_background_refresh(rm, lock_ttl=l_ttl, cache_dir=c_dir, launcher=refresh_launcher):
                has_active_refresh = True
            elif is_lock_active(rm, lock_ttl=l_ttl, cache_dir=c_dir):
                has_active_refresh = True

    rerun = rerun_sec if has_active_refresh else None
    agg = AggregationResult(tabs=all_tabs, failed_machines=failed_machines)
    return agg, loading_machines, rerun


def main() -> None:
    # Support background refresh worker: 'python3 -m src.main --refresh-machine <label>'
    if len(sys.argv) > 2 and sys.argv[1] == "--refresh-machine":
        machine_label = sys.argv[2]
        try:
            client = HerdrClient()
            token = sys.argv[3] if len(sys.argv) > 3 else None
            refresh_machine_cache(client, machine_label, token=token or None)
        except Exception as exc:
            sys.stderr.write(f"Refresh error for {machine_label}: {exc}\n")
            sys.exit(1)
        return

    # Support running action mode via 'python3 -m src.main --action <arg>'
    if len(sys.argv) > 1 and sys.argv[1] == "--action":
        from src.action import execute_action
        action_arg = sys.argv[2] if len(sys.argv) > 2 else ""
        try:
            execute_action(action_arg)
        except Exception as exc:
            sys.stderr.write(f"Action error: {exc}\n")
            sys.exit(1)
        return

    query = sys.argv[1] if len(sys.argv) > 1 else ""

    try:
        client = HerdrClient()
        agg, loading, rerun = fetch_progressive_tabs(client)
        output = build_alfred_items_json(agg, query=query, loading_machines=loading, rerun=rerun)
        sys.stdout.write(output)
    except Exception as exc:
        err_item = {
            "items": [
                {
                    "title": "Failed to query herdr tabs",
                    "subtitle": str(exc),
                    "valid": False,
                }
            ]
        }
        sys.stdout.write(json.dumps(err_item, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
