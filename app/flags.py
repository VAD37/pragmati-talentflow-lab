"""Per-tenant feature flags written by `./lab/stack flag set <tenant> <flag> on|off`.

File: <LAB_DATA_DIR>/flags.json  ->  {"tenants": {"ten_carbon_bank": {"ai_matching": false}}}
Read on every request, cached by (mtime, size) so a flip takes effect on the next request.
A missing flag means "on". An unreadable file keeps the last good copy (fail to last known state).
"""
import json
import threading

from . import config

_LOCK = threading.Lock()
_CACHE: dict = {"sig": None, "flags": {"tenants": {}}}


def _load() -> dict:
    path = config.LAB_DATA_DIR / "flags.json"
    try:
        st = path.stat()
    except FileNotFoundError:
        with _LOCK:
            _CACHE.update(sig=None, flags={"tenants": {}})
        return _CACHE["flags"]
    sig = (st.st_mtime_ns, st.st_size)
    with _LOCK:
        if _CACHE["sig"] == sig:
            return _CACHE["flags"]
    try:
        flags = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(flags, dict):
            raise ValueError("flags.json is not an object")
    except Exception:
        return _CACHE["flags"]
    with _LOCK:
        _CACHE.update(sig=sig, flags=flags)
    return flags


def enabled(tenant_id: str, flag: str, default: bool = True) -> bool:
    value = (_load().get("tenants") or {}).get(tenant_id, {}).get(flag, default)
    return bool(value)


def ai_matching_enabled(tenant_id: str) -> bool:
    return enabled(tenant_id, "ai_matching", True)
