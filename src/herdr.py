import hashlib
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.config import (
    get_cache_dir,
    get_cache_ttl_seconds,
    get_herdr_path,
    get_lock_ttl_seconds,
    get_prompt_timeout_seconds,
    get_timeout_seconds,
)


class HerdrCommandError(Exception):
    """Raised when a herdr CLI command fails, times out, or returns invalid output."""
    def __init__(self, message: str, returncode: Optional[int] = None, stderr: Optional[str] = None):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr


@dataclass
class MachineInfo:
    label: str
    enabled: bool


@dataclass
class WorkspaceInfo:
    workspace_id: str
    label: str
    focused: bool


@dataclass
class TabRecord:
    tab_id: str
    label: str
    workspace_label: str
    machine_label: str
    focused: bool
    agent_status: Optional[str] = None
    number: Optional[int] = None
    pane_count: Optional[int] = None


@dataclass
class PaneInfo:
    pane_id: str
    tab_id: Optional[str] = None


@dataclass
class AgentInfo:
    agent: str
    agent_status: str
    focused: bool
    pane_id: str
    state_change_seq: int
    tab_id: str
    workspace_id: str


@dataclass
class AggregationResult:
    tabs: List[TabRecord]
    failed_machines: List[str]


def default_command_runner(cmd: List[str], timeout: Optional[float] = None) -> str:
    """Executes a command and returns its stdout or raises HerdrCommandError."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HerdrCommandError(
            f"Command timed out after {timeout}s: {' '.join(cmd)}",
            returncode=None,
            stderr="timeout",
        ) from exc
    except Exception as exc:
        raise HerdrCommandError(f"Failed to execute command: {' '.join(cmd)} ({exc})") from exc

    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "").strip()
        raise HerdrCommandError(
            f"Command exited with code {proc.returncode}: {err_msg}",
            returncode=proc.returncode,
            stderr=proc.stderr,
        )

    return proc.stdout


def parse_machine_list_json(json_str: str) -> List[MachineInfo]:
    """Conservatively parses herdr machine list --json output and returns enabled machines."""
    try:
        data = json.loads(json_str)
    except Exception as exc:
        raise HerdrCommandError(f"Invalid JSON in machine list: {exc}") from exc

    items = []
    if isinstance(data, dict):
        if "result" in data and isinstance(data["result"], dict) and "machines" in data["result"]:
            items = data["result"]["machines"]
        elif "result" in data and isinstance(data["result"], list):
            items = data["result"]
        elif "machines" in data and isinstance(data["machines"], list):
            items = data["machines"]
    elif isinstance(data, list):
        items = data

    enabled_machines = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = item.get("label") or item.get("name")
        if not label:
            continue
        enabled = bool(item.get("enabled", False))
        if enabled:
            enabled_machines.append(MachineInfo(label=str(label), enabled=True))

    return enabled_machines


def parse_workspaces_json(json_str: str) -> Dict[str, WorkspaceInfo]:
    """Parses herdr workspace list output into a map of workspace_id -> WorkspaceInfo."""
    try:
        data = json.loads(json_str)
    except Exception as exc:
        raise HerdrCommandError(f"Invalid JSON in workspace list: {exc}") from exc

    workspaces_raw = []
    if isinstance(data, dict):
        if "result" in data and isinstance(data["result"], dict) and "workspaces" in data["result"]:
            workspaces_raw = data["result"]["workspaces"]
        elif "workspaces" in data and isinstance(data["workspaces"], list):
            workspaces_raw = data["workspaces"]
    elif isinstance(data, list):
        workspaces_raw = data

    result: Dict[str, WorkspaceInfo] = {}
    for item in workspaces_raw:
        if not isinstance(item, dict):
            continue
        ws_id = str(item.get("workspace_id", ""))
        label = str(item.get("label", ws_id or "default"))
        focused = bool(item.get("focused", False))
        if ws_id:
            result[ws_id] = WorkspaceInfo(workspace_id=ws_id, label=label, focused=focused)

    return result


def parse_tabs_json(json_str: str, machine_label: str = "Local") -> List[TabRecord]:
    """Parses herdr tab list output into TabRecord list."""
    try:
        data = json.loads(json_str)
    except Exception as exc:
        raise HerdrCommandError(f"Invalid JSON in tab list: {exc}") from exc

    tabs_raw = []
    if isinstance(data, dict):
        if "result" in data and isinstance(data["result"], dict) and "tabs" in data["result"]:
            tabs_raw = data["result"]["tabs"]
        elif "tabs" in data and isinstance(data["tabs"], list):
            tabs_raw = data["tabs"]
    elif isinstance(data, list):
        tabs_raw = data

    result: List[TabRecord] = []
    for item in tabs_raw:
        if not isinstance(item, dict):
            continue
        tab_id = str(item.get("tab_id", ""))
        ws_id = str(item.get("workspace_id", ""))
        label = str(item.get("label", f"Tab {item.get('number', tab_id)}"))
        focused = bool(item.get("focused", False))
        agent_status = item.get("agent_status")
        number = item.get("number")
        pane_count = item.get("pane_count")

        result.append(
            TabRecord(
                tab_id=tab_id,
                label=label,
                workspace_label=ws_id,
                machine_label=machine_label,
                focused=focused,
                agent_status=str(agent_status) if agent_status is not None else None,
                number=int(number) if number is not None else None,
                pane_count=int(pane_count) if pane_count is not None else None,
            )
        )
    return result


def parse_panes_json(json_str: str) -> List[PaneInfo]:
    """Parses herdr pane list output into PaneInfo list."""
    try:
        data = json.loads(json_str)
    except Exception as exc:
        raise HerdrCommandError(f"Invalid JSON in pane list: {exc}") from exc

    panes_raw = []
    if isinstance(data, dict):
        if "result" in data and isinstance(data["result"], dict) and "panes" in data["result"]:
            panes_raw = data["result"]["panes"]
        elif "panes" in data and isinstance(data["panes"], list):
            panes_raw = data["panes"]
    elif isinstance(data, list):
        panes_raw = data

    result: List[PaneInfo] = []
    for item in panes_raw:
        if not isinstance(item, dict):
            continue
        p_id = str(item.get("pane_id", ""))
        t_id = item.get("tab_id")
        result.append(PaneInfo(pane_id=p_id, tab_id=str(t_id) if t_id is not None else None))
    return result


def parse_agents_json(json_str: str) -> List[AgentInfo]:
    """Parses herdr agent list output into AgentInfo list."""
    try:
        data = json.loads(json_str)
    except Exception as exc:
        raise HerdrCommandError(f"Invalid JSON in agent list: {exc}") from exc

    agents_raw = []
    if isinstance(data, dict):
        if "result" in data and isinstance(data["result"], dict) and "agents" in data["result"]:
            agents_raw = data["result"]["agents"]
        elif "agents" in data and isinstance(data["agents"], list):
            agents_raw = data["agents"]
    elif isinstance(data, list):
        agents_raw = data

    result: List[AgentInfo] = []
    for item in agents_raw:
        if not isinstance(item, dict):
            continue
        result.append(
            AgentInfo(
                agent=str(item.get("agent", "")),
                agent_status=str(item.get("agent_status", "")),
                focused=bool(item.get("focused", False)),
                pane_id=str(item.get("pane_id", "")),
                state_change_seq=int(item.get("state_change_seq", 0)),
                tab_id=str(item.get("tab_id", "")),
                workspace_id=str(item.get("workspace_id", "")),
            )
        )
    return result


def format_tab_subtitle(tab: TabRecord) -> str:
    """Formats the subtitle for Alfred: machine · workspace · agent status · current-tab marker."""
    parts = [tab.machine_label, tab.workspace_label]
    if tab.agent_status:
        parts.append(f"agent: {tab.agent_status}")
    if tab.focused:
        parts.append("current tab")
    return " · ".join(parts)


def filter_tabs(tabs: List[TabRecord], query: str) -> List[TabRecord]:
    """Filters tabs case-insensitively where all whitespace-separated tokens match."""
    tokens = query.strip().split()
    if not tokens:
        return tabs

    filtered = []
    for tab in tabs:
        target = f"{tab.label} {tab.workspace_label} {tab.machine_label}".lower()
        if tab.agent_status:
            target += f" {tab.agent_status.lower()}"
        if all(token.lower() in target for token in tokens):
            filtered.append(tab)
    return filtered


def build_tab_focus_command(herdr_path: str, tab_id: str, machine_label: Optional[str] = None) -> List[str]:
    """Constructs the herdr tab focus CLI command for local or remote machines."""
    if machine_label and machine_label != "Local":
        return [herdr_path, "--machine", machine_label, "tab", "focus", str(tab_id)]
    return [herdr_path, "tab", "focus", str(tab_id)]


def get_machine_cache_path(machine_label: str, cache_dir: Optional[str] = None) -> str:
    """Returns the sanitized/hashed cache file path for a machine."""
    base_dir = cache_dir or get_cache_dir()
    safe_label = re.sub(r"[^a-zA-Z0-9_-]", "_", machine_label)
    label_hash = hashlib.sha256(machine_label.encode("utf-8")).hexdigest()[:8]
    filename = f"machine_{safe_label}_{label_hash}.json"
    return os.path.join(base_dir, filename)


def get_machine_lock_path(machine_label: str, cache_dir: Optional[str] = None) -> str:
    """Returns the lock file path for a machine cache refresh."""
    base_dir = cache_dir or get_cache_dir()
    safe_label = re.sub(r"[^a-zA-Z0-9_-]", "_", machine_label)
    label_hash = hashlib.sha256(machine_label.encode("utf-8")).hexdigest()[:8]
    filename = f"machine_{safe_label}_{label_hash}.lock"
    return os.path.join(base_dir, filename)


def write_cache_atomic(machine_label: str, data: dict, cache_dir: Optional[str] = None) -> None:
    """Atomically writes cache data using a temporary file and os.replace."""
    cache_path = get_machine_cache_path(machine_label, cache_dir=cache_dir)
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    tmp_path = f"{cache_path}.tmp.{os.getpid()}_{time.time()}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, cache_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def read_cache(machine_label: str, cache_dir: Optional[str] = None) -> Optional[dict]:
    """Reads cache JSON for a machine or returns None if missing/corrupt."""
    cache_path = get_machine_cache_path(machine_label, cache_dir=cache_dir)
    if not os.path.exists(cache_path):
        return None
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def is_cache_fresh(machine_label: str, ttl: Optional[float] = None, cache_dir: Optional[str] = None) -> bool:
    """Returns True if machine cache exists and is within TTL seconds."""
    cache_data = read_cache(machine_label, cache_dir=cache_dir)
    if not cache_data:
        return False
    updated_at = cache_data.get("updated_at")
    if not isinstance(updated_at, (int, float)):
        return False
    max_age = ttl if ttl is not None else get_cache_ttl_seconds()
    return (time.time() - updated_at) < max_age


def is_lock_active(machine_label: str, lock_ttl: Optional[float] = None, cache_dir: Optional[str] = None) -> bool:
    """Returns True if a valid (unexpired) lock exists for the machine."""
    lock_path = get_machine_lock_path(machine_label, cache_dir=cache_dir)
    if not os.path.exists(lock_path):
        return False
    try:
        with open(lock_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        lock_time = float(content)
    except Exception:
        try:
            lock_time = os.path.getmtime(lock_path)
        except OSError:
            return False

    max_age = lock_ttl if lock_ttl is not None else get_lock_ttl_seconds()
    if (time.time() - lock_time) < max_age:
        return True

    # Lock is expired; attempt to clean up
    try:
        os.remove(lock_path)
    except OSError:
        pass
    return False


def acquire_lock(machine_label: str, lock_ttl: Optional[float] = None, cache_dir: Optional[str] = None) -> bool:
    """
    Attempts to atomically acquire a lock for refreshing machine cache.
    Returns True if acquired, False otherwise.
    """
    lock_path = get_machine_lock_path(machine_label, cache_dir=cache_dir)
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    max_age = lock_ttl if lock_ttl is not None else get_lock_ttl_seconds()

    if os.path.exists(lock_path):
        try:
            with open(lock_path, "r", encoding="utf-8") as f:
                lock_time = float(f.read().strip())
        except Exception:
            try:
                lock_time = os.path.getmtime(lock_path)
            except OSError:
                lock_time = 0.0

        if (time.time() - lock_time) < max_age:
            return False
        try:
            os.remove(lock_path)
        except OSError:
            pass

    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
        return True
    except OSError:
        return False


def release_lock(machine_label: str, cache_dir: Optional[str] = None) -> None:
    """Releases the lock for a machine."""
    lock_path = get_machine_lock_path(machine_label, cache_dir=cache_dir)
    try:
        os.remove(lock_path)
    except OSError:
        pass


def read_lock_token(machine_label: str, cache_dir: Optional[str] = None) -> Optional[str]:
    """Returns the lock file content, which identifies the current owner."""
    try:
        with open(get_machine_lock_path(machine_label, cache_dir=cache_dir), "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def refresh_machine_cache(
    client: "HerdrClient",
    machine_label: str,
    cache_dir: Optional[str] = None,
    token: Optional[str] = None,
) -> None:
    """Fetches remote machine data and atomically writes cache file, then releases lock."""
    # Known limit (codex review, accepted): check-then-write is not atomic. Hitting it needs the lock
    # to expire and be re-acquired between these two steps; the effect is a remote list stale for one
    # cache TTL, so no cross-process mutex.
    def superseded() -> bool:
        # The lock expired and belongs to a newer worker (e.g. delayed start or sleep).
        return token is not None and read_lock_token(machine_label, cache_dir=cache_dir) != token

    late = False
    try:
        ws_map, tabs, _ = client.get_machine_data(machine_label)
        tab_dicts = []
        for t in tabs:
            ws_info = ws_map.get(t.workspace_label)
            ws_label = ws_info.label if ws_info else t.workspace_label
            t_record = TabRecord(
                tab_id=t.tab_id,
                label=t.label,
                workspace_label=ws_label,
                machine_label=machine_label,
                focused=t.focused,
                agent_status=t.agent_status,
                number=t.number,
                pane_count=t.pane_count,
            )
            tab_dicts.append(asdict(t_record))

        payload = {
            "machine_label": machine_label,
            "updated_at": time.time(),
            "status": "ok",
            "tabs": tab_dicts,
            "error": None,
        }
        late = superseded()
        if not late:
            write_cache_atomic(machine_label, payload, cache_dir=cache_dir)
    except Exception as exc:
        payload = {
            "machine_label": machine_label,
            "updated_at": time.time(),
            "status": "failed",
            "tabs": [],
            "error": str(exc),
        }
        late = superseded()
        if not late:
            try:
                write_cache_atomic(machine_label, payload, cache_dir=cache_dir)
            except Exception:
                pass
    finally:
        if not late:
            release_lock(machine_label, cache_dir=cache_dir)


def trigger_background_refresh(
    machine_label: str,
    lock_ttl: Optional[float] = None,
    cache_dir: Optional[str] = None,
    launcher: Optional[Callable[[str], None]] = None,
) -> bool:
    """
    Acquires lock and triggers detached background refresh if not already refreshing.
    Returns True if refresh was triggered, False if already locked.
    """
    if not acquire_lock(machine_label, lock_ttl=lock_ttl, cache_dir=cache_dir):
        return False

    if launcher is not None:
        launcher(machine_label)
        return True

    cmd = [sys.executable, os.path.abspath(os.path.join(os.path.dirname(__file__), "main.py")), "--refresh-machine", machine_label,
           read_lock_token(machine_label, cache_dir=cache_dir) or ""]
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        release_lock(machine_label, cache_dir=cache_dir)
        return False

    return True


def resolve_target_pane(agents: List[AgentInfo], tab_id: str) -> Optional[str]:
    """
    Resolves the target pane_id in tab_id according to spec:
    1. If exactly 1 agent in the tab, pick its pane_id.
    2. If multiple agents in the tab, pick the focused one (if exactly one is focused).
    3. Otherwise cannot determine, returns None.
    """
    tab_agents = [a for a in agents if a.tab_id == tab_id]
    if len(tab_agents) == 1:
        return tab_agents[0].pane_id or None
    elif len(tab_agents) > 1:
        focused = [a for a in tab_agents if a.focused]
        if len(focused) == 1:
            return focused[0].pane_id or None
    return None


def build_agent_prompt_command(
    herdr_path: str,
    pane_id: str,
    text: str,
    machine_label: Optional[str] = None,
) -> List[str]:
    """Constructs the herdr agent prompt CLI command for local or remote machines."""
    cmd = [herdr_path]
    if machine_label and machine_label != "Local":
        cmd.extend(["--machine", machine_label])
    cmd.extend(["agent", "prompt", str(pane_id), str(text)])
    return cmd


class HerdrClient:
    """Client for querying herdr state and executing tab focus commands."""

    def __init__(
        self,
        herdr_path: Optional[str] = None,
        timeout: Optional[float] = None,
        runner: Optional[Callable[[List[str], Optional[float]], str]] = None,
    ):
        self.herdr_path = herdr_path or get_herdr_path()
        self.timeout = timeout if timeout is not None else get_timeout_seconds()
        self.runner = runner or default_command_runner

    def _run(self, cmd: List[str]) -> str:
        return self.runner(cmd, self.timeout)

    def get_enabled_saved_machines(self) -> List[str]:
        """Returns the labels of enabled saved machines in source order."""
        try:
            stdout = self._run([self.herdr_path, "machine", "list", "--json"])
            machines = parse_machine_list_json(stdout)
            return [m.label for m in machines if m.enabled]
        except Exception:
            return []

    def get_machine_data(
        self, machine_label: Optional[str] = None
    ) -> Tuple[Dict[str, WorkspaceInfo], List[TabRecord], List[PaneInfo]]:
        """Queries workspaces, tabs, and panes for a machine (Local if None)."""
        base_cmd = [self.herdr_path]
        if machine_label and machine_label != "Local":
            base_cmd.extend(["--machine", machine_label])

        # Each remote call is a separate SSH round trip (~2s), so run them in parallel.
        with ThreadPoolExecutor(max_workers=3) as pool:
            ws_out, tabs_out, panes_out = pool.map(
                lambda kind: self._run(base_cmd + [kind, "list"]),
                ("workspace", "tab", "pane"),
            )

        workspaces = parse_workspaces_json(ws_out)
        tabs = parse_tabs_json(tabs_out, machine_label=machine_label or "Local")
        panes = parse_panes_json(panes_out)
        return workspaces, tabs, panes

    def get_machine_row_count(self, machine_label: Optional[str] = None) -> int:
        """Returns total navigator rows for a machine: 1 (header) + ws count + tab count + pane count."""
        workspaces, tabs, panes = self.get_machine_data(machine_label)
        return 1 + len(workspaces) + len(tabs) + len(panes)

    def aggregate_all_tabs(self) -> AggregationResult:
        """Aggregates all tabs across Local and enabled saved remote machines."""
        all_tabs: List[TabRecord] = []
        failed_machines: List[str] = []

        # 1. Local tabs
        try:
            ws_map, local_tabs, _ = self.get_machine_data(None)
            for t in local_tabs:
                ws_info = ws_map.get(t.workspace_label)
                if ws_info:
                    t.workspace_label = ws_info.label
                t.machine_label = "Local"
                all_tabs.append(t)
        except Exception as exc:
            failed_machines.append(f"Local ({exc})")

        # 2. Remote machines
        enabled_remotes = self.get_enabled_saved_machines()
        for r_label in enabled_remotes:
            try:
                ws_map, remote_tabs, _ = self.get_machine_data(r_label)
                for t in remote_tabs:
                    ws_info = ws_map.get(t.workspace_label)
                    if ws_info:
                        t.workspace_label = ws_info.label
                    t.machine_label = r_label
                    all_tabs.append(t)
            except Exception:
                failed_machines.append(r_label)

        return AggregationResult(tabs=all_tabs, failed_machines=failed_machines)

    def focus_tab(self, tab_id: str, machine_label: Optional[str] = None) -> None:
        """Runs herdr [--machine <label>] tab focus <tab_id>."""
        cmd = build_tab_focus_command(self.herdr_path, tab_id, machine_label)
        self._run(cmd)

    def get_agents(self, machine_label: Optional[str] = None) -> List[AgentInfo]:
        """Queries agents on the machine (Local if None or 'Local')."""
        base_cmd = [self.herdr_path]
        if machine_label and machine_label != "Local":
            base_cmd.extend(["--machine", machine_label])
        base_cmd.extend(["agent", "list"])
        stdout = self._run(base_cmd)
        return parse_agents_json(stdout)

    def prompt_agent(
        self, pane_id: str, text: str, machine_label: Optional[str] = None
    ) -> Tuple[str, str]:
        """
        Sends prompt to an agent pane via CLI.
        Returns (status, message), where status is one of:
        'success', 'agent_blocked', 'timeout', 'error'.
        """
        cmd = build_agent_prompt_command(self.herdr_path, pane_id, text, machine_label)
        timeout = get_prompt_timeout_seconds()
        try:
            self.runner(cmd, timeout)
            return "success", "Prompt sent successfully"
        except HerdrCommandError as exc:
            err_text = str(exc)
            if "timed out" in err_text.lower() or exc.stderr == "timeout":
                return "timeout", "Delivery uncertain (timed out)"
            if "agent_blocked" in err_text or (exc.stderr and "agent_blocked" in exc.stderr):
                return "agent_blocked", "Cannot send prompt: interactive input required (agent_blocked)"
            return "error", f"Failed to send prompt: {exc}"
        except Exception as exc:
            return "error", f"Failed to send prompt: {exc}"


def compute_down_count(client: HerdrClient, target_machine: Optional[str]) -> int:
    """
    Computes Down count to land on target machine header row in herdr navigator.
    Local target = 0 Downs.
    Remote target = sum of total rows (1 header + ws + tabs + panes) of all machines before it.
    If a preceding machine's row count cannot be read, raises HerdrCommandError.
    """
    norm_target = (target_machine or "Local").strip()
    if norm_target == "Local":
        return 0

    # Ordered list of machines in navigator: Local, then enabled remotes
    enabled_remotes = client.get_enabled_saved_machines()
    if norm_target not in enabled_remotes:
        raise HerdrCommandError(f"Target machine '{norm_target}' not found among enabled saved machines")

    # Preceding machines
    preceding: List[Optional[str]] = ["Local"]
    for m in enabled_remotes:
        if m == norm_target:
            break
        preceding.append(m)

    total_downs = 0
    for m in preceding:
        try:
            m_label = None if m == "Local" else m
            rows = client.get_machine_row_count(m_label)
            total_downs += rows
        except Exception as exc:
            raise HerdrCommandError(
                f"Cannot read row count for preceding machine '{m}': {exc}"
            ) from exc

    return total_downs
