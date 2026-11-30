"""Per-tenant feature flags written by `./lab/stack flag set <tenant> <flag> on|off`.

File: <LAB_DATA_DIR>/flags.json  ->  {"tenants": {"ten_carbon_bank": {"ai_matching": false}}}
Read on every request, cached by (path, mtime, size) so a flip takes effect on the next request.

Parsing is strict: False, "off", "false", "0", "no", "disabled" (any case, any whitespace) and 0 switch a flag
off; True, "on", "true", "1", "yes", "enabled" and 1 switch it on. Any other value (null, a typo, a list) keeps
the flag's default instead of guessing (and is logged). Tenant entries that are not objects are ignored, never
a 500. Tenant ids are matched canonically (stripped, lowercased), the same way the API boundary normalises them.

Failure policy (chosen deliberately):
- No file ever seen at this path (fresh deployment): defaults, i.e. AI matching on. Fail-open is right here:
  a deployment without a flags file must still serve both tenants.
- A file we already read becomes unreadable, invalid JSON, or disappears: keep the last good copy. An
  operator who switched AI off for a tenant must not see it silently come back on because the file was
  mid-rewrite, truncated, or deleted by a cleanup job. Only a new valid file changes the state.
"""
import json
import logging
import threading

from . import config

log = logging.getLogger("talentflow.flags")

_LOCK = threading.Lock()
_CACHE: dict = {"path": None, "sig": None, "flags": {"tenants": {}}}

_OFF = frozenset({"off", "false", "0", "no", "disabled"})
_ON = frozenset({"on", "true", "1", "yes", "enabled"})


def _canon(tenant_id) -> str:
    return str(tenant_id or "").strip().lower()


def _normalise(raw: dict) -> dict:
    tenants = raw.get("tenants")
    out: dict = {}
    if isinstance(tenants, dict):
        for tenant, entry in tenants.items():
            if isinstance(entry, dict):
                out.setdefault(_canon(tenant), {}).update(entry)
            else:
                log.warning("flags.json: ignoring non-object entry for tenant %r", tenant)
    return {"tenants": out}


def _load() -> dict:
    path = config.LAB_DATA_DIR / "flags.json"
    key = str(path)
    with _LOCK:
        if _CACHE["path"] != key:  # a different flags location (re-configured): start from defaults
            _CACHE.update(path=key, sig=None, flags={"tenants": {}})
    try:
        st = path.stat()
    except OSError:
        with _LOCK:
            return _CACHE["flags"]  # never seen a file here: defaults; had one: last good state
    sig = (st.st_mtime_ns, st.st_size)
    with _LOCK:
        if _CACHE["sig"] == sig:
            return _CACHE["flags"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("flags.json is not an object")
        flags = _normalise(raw)
    except Exception as exc:
        log.warning("flags.json unreadable (%s); keeping the last good flags", exc)
        with _LOCK:
            return _CACHE["flags"]
    with _LOCK:
        if _CACHE["path"] == key:
            _CACHE.update(sig=sig, flags=flags)
    return flags


def reset() -> None:
    """Forget the cached state (tests, or a deliberate operator reset)."""
    with _LOCK:
        _CACHE.update(path=None, sig=None, flags={"tenants": {}})


def parse_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in _OFF:
            return False
        if v in _ON:
            return True
    log.warning("flags.json: unrecognised flag value %r; using default %s", value, default)
    return default


def enabled(tenant_id: str, flag: str, default: bool = True) -> bool:
    entry = _load()["tenants"].get(_canon(tenant_id))
    if not isinstance(entry, dict) or flag not in entry:
        return default
    return parse_bool(entry[flag], default)


def ai_matching_enabled(tenant_id: str) -> bool:
    return enabled(tenant_id, "ai_matching", True)
