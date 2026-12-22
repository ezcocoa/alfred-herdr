import json
import os
import sys

# Ensure workflow root directory is in sys.path
WORKFLOW_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WORKFLOW_ROOT not in sys.path:
    sys.path.insert(0, WORKFLOW_ROOT)

from typing import Any, Callable, List, Optional, Tuple

from src.action import execute_tab_action, send_notification
from src.ghostty import AppleScriptCommandRunner
from src.herdr import AgentInfo, HerdrClient


def select_best_candidate(candidates: List[AgentInfo]) -> Optional[AgentInfo]:
    """
    Selects the best candidate agent from a list of candidates on a single machine:
    - If there are other candidates, exclude focused ones.
    - Pick the candidate with the largest state_change_seq.
    """
    if not candidates:
        return None

    valid_candidates = candidates
    if len(candidates) > 1:
        unfocused = [a for a in candidates if not a.focused]
        if unfocused:
            valid_candidates = unfocused

    return max(valid_candidates, key=lambda a: a.state_change_seq)


def find_notification_candidate(
    client: HerdrClient,
) -> Tuple[Optional[Tuple[str, AgentInfo]], List[str]]:
    """
    Finds the candidate agent to jump to:
    - Queries Local first. If candidate found, does not query remotes.
    - If no candidate in Local, queries enabled saved machines in order.
    - Candidate: agent_status in ("blocked", "done").
    - If multiple candidates on the same machine, excludes focused ones if other candidates exist.
    - Picks candidate with highest state_change_seq on that machine.
    Returns: ((machine_label, agent), failed_machines)
    """
    failed_machines: List[str] = []

    # 1. Local first
    try:
        local_agents = client.get_agents("Local")
        local_candidates = [a for a in local_agents if a.agent_status in ("blocked", "done")]
        best_local = select_best_candidate(local_candidates)
        if best_local:
            return ("Local", best_local), failed_machines
    except Exception:
        failed_machines.append("Local")

    # 2. Enabled remotes in order
    try:
        enabled_remotes = client.get_enabled_saved_machines()
    except Exception:
        enabled_remotes = []

    for rm in enabled_remotes:
        try:
            rm_agents = client.get_agents(rm)
            rm_candidates = [a for a in rm_agents if a.agent_status in ("blocked", "done")]
            best_rm = select_best_candidate(rm_candidates)
            if best_rm:
                return (rm, best_rm), failed_machines
        except Exception:
            failed_machines.append(rm)

    return None, failed_machines


def jump_to_recent_alert(
    client: Optional[HerdrClient] = None,
    ghostty_runner: Optional[Any] = None,
    notifier: Optional[Callable[[str, str], None]] = None,
) -> bool:
    """
    Finds the most recent notification tab (status blocked or done) and jumps to it.
    Notifies via macOS notification on no candidate, query failure, or switch failure.
    """
    herdr = client or HerdrClient()
    ghostty = ghostty_runner or AppleScriptCommandRunner()
    notify = notifier or send_notification

    candidate_pair, failed_machines = find_notification_candidate(herdr)

    if not candidate_pair:
        if failed_machines:
            failed_str = ", ".join(failed_machines)
            notify("herdr", f"No notification tabs found (query failed: {failed_str})")
        else:
            notify("herdr", "No recent alert (blocked/done) tabs found")
        return False

    machine_label, agent = candidate_pair
    action_payload = json.dumps({
        "tab_id": agent.tab_id,
        "machine_label": machine_label,
    })

    try:
        execute_tab_action(action_payload, herdr_client=herdr, ghostty_runner=ghostty)
        return True
    except Exception as exc:
        notify("herdr", f"Failed to switch tab: {exc}")
        return False


def main() -> None:
    try:
        jump_to_recent_alert()
    except Exception as exc:
        sys.stderr.write(f"Error jumping to recent alert: {exc}\n")
        try:
            send_notification("herdr", f"Error occurred: {exc}")
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
