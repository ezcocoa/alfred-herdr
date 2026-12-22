import os
import subprocess
from typing import Callable, List, Optional, Tuple

from src.config import get_g_delay_seconds, get_prefix


def escape_applescript_string(s: str) -> str:
    """Escapes quotes and backslashes for AppleScript string literals."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def parse_prefix(prefix: str) -> Tuple[str, Optional[str]]:
    """
    Parses prefix string like 'ctrl+b' into (key, modifiers).
    E.g. 'ctrl+b' -> ('b', 'control').
    """
    prefix = prefix.strip().lower()
    if "+" not in prefix:
        return prefix, None

    parts = prefix.split("+")
    key = parts[-1].strip()
    raw_mods = [p.strip() for p in parts[:-1]]

    mod_map = {
        "ctrl": "control",
        "control": "control",
        "cmd": "command",
        "command": "command",
        "alt": "option",
        "opt": "option",
        "option": "option",
        "shift": "shift",
    }
    mapped_mods = [mod_map.get(m, m) for m in raw_mods]
    mods_str = ", ".join(mapped_mods) if mapped_mods else None
    return key, mods_str


def find_herdr_client_tty(ps_output: Optional[str] = None, runner: Optional[Callable[[List[str]], str]] = None) -> Optional[str]:
    """
    Finds the tty of the interactive herdr client process from ps output.
    The client process command is 'herdr' with no subcommand (e.g. 'ttys000 herdr').
    The server ('herdr server') and remote bridge ('herdr remote-bridge') are excluded.
    """
    if ps_output is None:
        if runner is None:
            proc = subprocess.run(["ps", "-axo", "tty=,command="], capture_output=True, text=True, check=False)
            ps_output = proc.stdout
        else:
            ps_output = runner(["ps", "-axo", "tty=,command="])

    subcommands_to_exclude = {
        "server",
        "remote-bridge",
        "tab",
        "workspace",
        "pane",
        "machine",
        "session",
        "config",
        "help",
    }

    for line in ps_output.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        tty_cand, cmd_cand = parts[0].strip(), parts[1].strip()

        # Must have an active tty
        if tty_cand in ("?", "??", "-", ""):
            continue

        tokens = cmd_cand.split()
        if not tokens:
            continue

        base_cmd = os.path.basename(tokens[0])
        if base_cmd != "herdr":
            continue

        # Check for subcommands
        has_subcommand = False
        for tok in tokens[1:]:
            tok_lower = tok.lower()
            if tok_lower in subcommands_to_exclude or not tok.startswith("-"):
                has_subcommand = True
                break

        if not has_subcommand:
            return tty_cand

    return None


def build_key_sequence(prefix: str, down_count: int, delay_seconds: float = 0.05) -> List[Tuple]:
    """
    Constructs the exact key sequence:
    PREFIX (ctrl+b), 'g', delay, 'home', 'down' x N, 'enter'.
    """
    key, mods = parse_prefix(prefix)
    seq: List[Tuple] = [
        ("send_key", key, mods),
        ("send_key", "g", None),
        ("delay", delay_seconds),
        ("send_key", "home", None),
    ]
    for _ in range(down_count):
        seq.append(("send_key", "arrowDown", None))
    seq.append(("send_key", "enter", None))
    return seq


def generate_ghostty_applescript(
    target_tty: str,
    prefix: str = "ctrl+b",
    down_count: Optional[int] = None,
    delay_seconds: float = 0.05,
    focus: bool = True,
) -> str:
    """
    Generates Ghostty AppleScript strictly matching the Ghostty AppleScript dictionary.
    If down_count is None, no keys are sent (focus only).
    """
    clean_tty = target_tty.strip()
    short_tty = clean_tty.replace("/dev/", "")
    dev_tty = "/dev/" + short_tty

    esc_short = escape_applescript_string(short_tty)
    esc_dev = escape_applescript_string(dev_tty)

    lines = [
        'tell application "Ghostty"',
        "    set targetTerminal to missing value",
        "    repeat with t in terminals",
        "        set currentTty to tty of t",
        f'        if (currentTty is "{esc_dev}") or (currentTty is "{esc_short}") then',
        "            set targetTerminal to t",
        "            exit repeat",
        "        end if",
        "    end repeat",
        "    if targetTerminal is not missing value then",
    ]

    if down_count is not None:
        seq = build_key_sequence(prefix, down_count, delay_seconds)
        for action in seq:
            act_type = action[0]
            if act_type == "send_key":
                _, k_name, k_mods = action
                k_esc = escape_applescript_string(k_name)
                if k_mods:
                    m_esc = escape_applescript_string(k_mods)
                    lines.append(f'        send key "{k_esc}" modifiers "{m_esc}" to targetTerminal')
                else:
                    lines.append(f'        send key "{k_esc}" to targetTerminal')
            elif act_type == "delay":
                _, d_sec = action
                lines.append(f"        delay {d_sec}")

    if focus:
        lines.append("        focus targetTerminal")
        lines.append("        activate")

    lines.append("    end if")
    lines.append("end tell")
    return "\n".join(lines)


class AppleScriptCommandRunner:
    """Helper for executing AppleScript against Ghostty."""

    def __init__(
        self,
        prefix: Optional[str] = None,
        delay_seconds: Optional[float] = None,
        runner: Optional[Callable[[List[str]], str]] = None,
    ):
        self.prefix = prefix or get_prefix()
        self.delay_seconds = delay_seconds if delay_seconds is not None else get_g_delay_seconds()
        self.runner = runner

    def find_client_tty(self) -> Optional[str]:
        return find_herdr_client_tty(runner=self.runner)

    def run_applescript(self, script: str) -> str:
        cmd = ["osascript", "-e", script]
        if self.runner is not None:
            return self.runner(cmd)
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"osascript failed: {err}")
        return proc.stdout


class GhosttyKeySequence:
    """Placeholder class for typing and test imports."""
    pass
