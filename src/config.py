import os


def get_herdr_path() -> str:
    """Returns the resolved herdr executable path."""
    raw = os.environ.get("HERDR_PATH", "~/.local/bin/herdr")
    return os.path.expanduser(raw)


def get_prefix() -> str:
    """Returns the configured herdr prefix key (default: ctrl+b)."""
    return os.environ.get("PREFIX", "ctrl+b")


def get_timeout_seconds() -> float:
    """Returns the timeout in seconds for CLI commands."""
    try:
        ms = float(os.environ.get("TIMEOUT_MS", "5000"))
        return max(0.1, ms / 1000.0)
    except (ValueError, TypeError):
        return 5.0


def get_g_delay_seconds() -> float:
    """Returns the delay in seconds after pressing 'g' in navigator."""
    try:
        return float(os.environ.get("G_DELAY_SECONDS", "0.05"))
    except (ValueError, TypeError):
        return 0.05


def get_cache_dir() -> str:
    """Returns the directory used for caching remote tabs."""
    cache_dir = os.environ.get("alfred_workflow_cache")
    if not cache_dir:
        cache_dir = os.path.expanduser("~/.cache/alfred-herdr")
    os.makedirs(cache_dir, exist_ok=True)
    return cache_dir


def get_cache_ttl_seconds() -> float:
    """Returns the TTL in seconds for remote tab cache."""
    try:
        return float(os.environ.get("HERDR_CACHE_TTL", "10.0"))
    except (ValueError, TypeError):
        return 10.0


def get_lock_ttl_seconds() -> float:
    """Returns the TTL in seconds for cache refresh locks."""
    try:
        return float(os.environ.get("HERDR_LOCK_TTL", "15.0"))
    except (ValueError, TypeError):
        return 15.0


def get_rerun_seconds() -> float:
    """Returns the rerun interval in seconds when background refresh is active."""
    try:
        return float(os.environ.get("HERDR_RERUN_SECONDS", "1.0"))
    except (ValueError, TypeError):
        return 1.0


def get_prompt_timeout_seconds() -> float:
    """Returns the timeout in seconds for agent prompt command."""
    try:
        ms = float(os.environ.get("HERDR_PROMPT_TIMEOUT_MS", os.environ.get("TIMEOUT_MS", "5000")))
        return max(0.1, ms / 1000.0)
    except (ValueError, TypeError):
        return 5.0

