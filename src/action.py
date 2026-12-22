import json
import os
import sys

# Ensure workflow root directory is in sys.path
WORKFLOW_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WORKFLOW_ROOT not in sys.path:
    sys.path.insert(0, WORKFLOW_ROOT)

from typing import Any, Callable, List, Optional, Tuple

from src.config import get_g_delay_seconds, get_prefix
from src.ghostty import AppleScriptCommandRunner, generate_ghostty_applescript
from src.herdr import HerdrClient, compute_down_count, resolve_target_pane


def send_notification(
    title: str, message: str, runner: Optional[Callable[[List[str]], Any]] = None
) -> None:
    """Sends a macOS notification via osascript using 'on run argv'."""
    script = """on run argv
    set notifTitle to item 1 of argv
    set notifMessage to item 2 of argv
    display notification notifMessage with title notifTitle
end run"""
    cmd = ["osascript", "-e", script, str(title), str(message)]
    if runner is not None:
        runner(cmd)
    else:
        try:
            import subprocess
            subprocess.run(cmd, capture_output=True, check=False)
        except Exception as exc:
            sys.stderr.write(f"Failed to send notification: {exc}\n")


def parse_action_arg(arg: str) -> Tuple[str, str]:
    """
    Parses the action argument passed from Alfred.
    Expected format is a JSON string with 'tab_id' and 'machine_label',
    with fallbacks for delimited strings.
    """
    arg = (arg or "").strip()
    if not arg:
        raise ValueError("Empty action argument")

    if arg.startswith("{") and arg.endswith("}"):
        try:
            data = json.loads(arg)
            tab_id = str(data.get("tab_id", ""))
            machine_label = str(data.get("machine_label", "Local"))
            return tab_id, machine_label
        except Exception:
            pass

    # Fallback: delimiter separated e.g. "machine\ttab_id" or "tab_id machine"
    if "\t" in arg:
        parts = [p.strip() for p in arg.split("\t") if p.strip()]
        if len(parts) >= 2:
            # Check which is machine vs tab_id
            if parts[0] == "Local" or "-" in parts[0]:
                return parts[1], parts[0]
            return parts[0], parts[1]

    parts = arg.split()
    if len(parts) == 1:
        return parts[0], "Local"
    if len(parts) >= 2:
        return parts[0], parts[1]

    return arg, "Local"


def execute_tab_action(
    arg: str,
    herdr_client: Optional[HerdrClient] = None,
    ghostty_runner: Optional[Any] = None,
) -> bool:
    """
    Performs the action when a tab item is selected in Alfred:
    1. Runs herdr [--machine <label>] tab focus <tab_id>.
    2. If no enabled remote machines exist, does not send keys; only focuses Ghostty terminal.
    3. If enabled remote machines exist, computes exact Down count and sends key sequence.
    """
    tab_id, machine_label = parse_action_arg(arg)
    client = herdr_client or HerdrClient()
    ghostty = ghostty_runner or AppleScriptCommandRunner()

    # Step 1: Run CLI tab focus
    client.focus_tab(tab_id=tab_id, machine_label=machine_label)

    # Step 2: Check enabled saved machines
    enabled_remotes = client.get_enabled_saved_machines()

    # Find herdr client tty
    tty = ghostty.find_client_tty()
    if not tty:
        # If tty cannot be found, we cannot send keys or focus terminal
        sys.stderr.write("Warning: herdr client tty could not be identified.\n")
        return True

    # If no enabled remotes exist, do not send any keys!
    if not enabled_remotes:
        script = generate_ghostty_applescript(
            target_tty=tty,
            down_count=None,  # focus only
            focus=True,
        )
        ghostty.run_applescript(script)
        return True

    # Step 3: Compute Down count at action time
    down_count = compute_down_count(client, machine_label)

    prefix = getattr(ghostty, "prefix", None) or get_prefix()
    delay = getattr(ghostty, "delay_seconds", None) or get_g_delay_seconds()

    script = generate_ghostty_applescript(
        target_tty=tty,
        prefix=prefix,
        down_count=down_count,
        delay_seconds=delay,
        focus=True,
    )
    ghostty.run_applescript(script)
    return True


def execute_prompt_action(
    arg: str,
    herdr_client: Optional[HerdrClient] = None,
    notifier: Optional[Callable[[str, str], None]] = None,
) -> bool:
    """
    Executes sending a prompt to an agent pane:
    1. Resolves target pane from agent list (single agent or focused agent).
    2. Runs herdr [--machine <label>] agent prompt <pane_id> <text>.
    3. Notifies via macOS notification (does not focus or send Ghostty keys).
    """
    notify = notifier or send_notification
    client = herdr_client or HerdrClient()

    try:
        data = json.loads(arg) if isinstance(arg, str) else arg
        tab_id = str(data.get("tab_id", ""))
        machine_label = str(data.get("machine_label", "Local"))
        prompt_text = str(data.get("prompt", ""))
    except Exception as exc:
        notify("herdr", f"Failed to parse prompt request: {exc}")
        return False

    if not prompt_text:
        return False

    # Resolve target pane
    try:
        agents = client.get_agents(machine_label)
    except Exception as exc:
        notify("herdr", f"Failed to fetch agent list: {exc}")
        return False

    target_pane = resolve_target_pane(agents, tab_id)
    if not target_pane:
        notify("herdr", "Cannot determine target agent")
        return False

    status, msg = client.prompt_agent(pane_id=target_pane, text=prompt_text, machine_label=machine_label)
    if status == "success":
        notify("herdr", "Prompt sent successfully")
        return True
    elif status == "agent_blocked":
        notify("herdr", "Cannot send prompt: interactive input required")
        return False
    elif status == "timeout":
        notify("herdr", "Delivery uncertain (timed out)")
        return False
    else:
        notify("herdr", f"Failed to send prompt: {msg}")
        return False


def execute_action(
    arg: str,
    herdr_client: Optional[HerdrClient] = None,
    ghostty_runner: Optional[Any] = None,
    notifier: Optional[Callable[[str, str], None]] = None,
) -> bool:
    """Dispatches action argument to prompt action or tab switch action."""
    arg_str = (arg or "").strip()
    if arg_str.startswith("{") and arg_str.endswith("}"):
        try:
            data = json.loads(arg_str)
            if data.get("action") == "prompt":
                return execute_prompt_action(arg_str, herdr_client=herdr_client, notifier=notifier)
        except Exception:
            pass

    return execute_tab_action(arg_str, herdr_client=herdr_client, ghostty_runner=ghostty_runner)


def main() -> None:
    arg_str = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        execute_action(arg_str)
    except Exception as exc:
        sys.stderr.write(f"Error executing action: {exc}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
