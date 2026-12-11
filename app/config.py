import copy, logging, os, re, yaml

class Loader(yaml.SafeLoader):
    """SafeLoader that keeps leading-zero numbers (0123, 0000, 06) as strings instead of
    YAML-1.1 octal/ints, in block and flow style alike."""
Loader.yaml_implicit_resolvers = {k: list(v) for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()}
Loader.yaml_implicit_resolvers["0"] = [("tag:yaml.org,2002:str", re.compile(r"^0[0-9_]+$"))] + \
    Loader.yaml_implicit_resolvers.get("0", [])
def _load(fh): return yaml.load(fh, Loader=Loader)
DEFAULTS = _load(open(os.path.join(os.path.dirname(__file__), "..", "config.example.yaml")))
def _merge(a, b):
    for k, v in (b or {}).items():
        a[k] = _merge(a.get(k, {}), v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return a
INT_KEYS = [("server", "port"), ("drive", "sync_interval_sec"), ("drive", "max_cache_mb"),
            ("calendar", "refresh_interval_sec"), ("slideshow", "seconds_per_photo"), ("slideshow", "max_width"),
            ("slideshow", "max_height"), ("slideshow", "jpeg_quality"), ("weather", "forecast_days"),
            ("slideshow", "favorite_weight"), ("slideshow", "on_this_day_every"), ("briefing", "minutes")]
def load_config(path=None):
    cfg = copy.deepcopy(DEFAULTS)
    path = path or os.environ.get("PITV_CONFIG", os.path.join(os.path.dirname(__file__), "..", "config.local.yaml"))
    if os.path.exists(path):
        user = _load(open(path)) or {}
        if not isinstance(user, dict):
            raise ValueError(f"{path}: top level must be a mapping")
        ucal = user.get("calendar") or {}
        if isinstance(ucal, dict) and "calendar_ids" in ucal and "calendars" not in ucal:
            cfg["calendar"].pop("calendars", None)   # legacy key wins over the example placeholder
        _merge(cfg, user)
    for sec, key in INT_KEYS:   # e.g. port: 08080 (kept as str by Loader) -> 8080
        v = (cfg.get(sec) or {}).get(key)
        if isinstance(v, str) and v.strip().isdigit():
            cfg[sec][key] = int(v.strip(), 10)
    pin = (cfg.get("settings") or {}).get("pin")
    if pin is not None and not isinstance(pin, str):
        # unquoted 0123 is YAML-octal (83) / 1234 is int: keep digits as typed where we can
        cfg["settings"]["pin"] = str(pin)   # leading zeros are already preserved by Loader
    for k in ("on_at", "off_at"):  # unquoted 06:30 in YAML 1.1 parses as base-60 int (390)
        v = cfg["night"].get(k)
        if isinstance(v, int): cfg["night"][k] = f"{v // 60:02d}:{v % 60:02d}"
    if os.environ.get("PITV_MOCK"):
        cfg["mock"] = os.environ["PITV_MOCK"] not in ("0", "false")
    return cfg

PALETTE = ["#4a90e2", "#e94e77", "#50c878", "#f5a623", "#9b59b6", "#1abc9c"]
def calendars(cfg):
    """Normalise calendar config -> [{id,name,color}]. Accepts legacy calendar_ids list.
    name is None when not configured; CalendarService then asks the calendar for its title, else "Calendar N"."""
    c = cfg["calendar"]
    items = c.get("calendars") or [{"id": i} for i in (c.get("calendar_ids") or [])]
    return [{"id": x["id"], "name": (str(x["name"]).strip() or None) if x.get("name") is not None else None, "color": x.get("color", PALETTE[i % len(PALETTE)])}
            for i, x in enumerate(items)]

import re, tempfile

def ical_feeds(cfg):
    """Normalise calendar.ical_feeds -> [{id,url,name,color}]. webcal:// becomes https://. id = hash of URL (safe to log)."""
    from .ical import normalize_url, feed_id
    n_google = len(calendars(cfg))
    out = []
    items = (cfg.get("calendar") or {}).get("ical_feeds") or []
    if isinstance(items, dict): items = [items]   # a single entry mapping
    elif isinstance(items, str):
        logging.getLogger("pitv").warning("calendar.ical_feeds should be a list of {url, name, color}; ignoring it"); items = []
    if not isinstance(items, list):
        logging.getLogger("pitv").warning("calendar.ical_feeds should be a list; ignoring it"); return []
    for i, x in enumerate(items):
        if not isinstance(x, (dict, str)):
            logging.getLogger("pitv").warning("calendar.ical_feeds entry %d is not a URL or mapping; skipping", i + 1); continue
        url = normalize_url(x.get("url") if isinstance(x, dict) else x)
        if not url: continue
        d = x if isinstance(x, dict) else {}
        name = (str(d.get("name")).strip() if d.get("name") is not None else "") or f"Feed {i + 1}"
        out.append({"id": feed_id(url), "url": url, "name": name, "color": d.get("color") or PALETTE[(n_google + i) % len(PALETTE)]})
    return out
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
CARD_NAMES = ("week", "month", "briefing")
def slideshow_cards(cfg):
    """Normalise slideshow.cards -> ordered list of cards shown between photo batches. Default week, month, briefing."""
    log, default = logging.getLogger("pitv"), list(CARD_NAMES)
    v = (cfg.get("slideshow") or {}).get("cards")
    if v is None: return default
    if isinstance(v, str): v = [x for x in re.split(r"[,\s]+", v) if x] if v.strip() not in ("", "[]") else []
    if not isinstance(v, list):
        log.warning("slideshow.cards should be a list of %s; using the default", ", ".join(CARD_NAMES)); return default
    out = []
    for x in v:
        n = str(x).strip().lower()
        if n in CARD_NAMES: out.append(n)
        else: log.warning("slideshow.cards: unknown card %r ignored (valid: %s)", str(x)[:40], ", ".join(CARD_NAMES))
    return out

def local_path():
    return os.environ.get("PITV_CONFIG", os.path.join(os.path.dirname(__file__), "..", "config.local.yaml"))
def validate_hours(on_at, off_at):
    for v in (on_at, off_at):
        if not isinstance(v, str) or not HHMM.match(v):
            raise ValueError(f"time must be HH:MM (24h), got {v!r}")
    if on_at == off_at:
        raise ValueError("on and off times must differ")
class _Dumper(yaml.SafeDumper): pass
def _str(d, v):  # always quote strings like 06:30 (YAML 1.1 would read them as base-60 ints)
    style = '"' if (HHMM.match(v) or ":" in v) else None
    return d.represent_scalar("tag:yaml.org,2002:str", v, style=style)
_Dumper.add_representer(str, _str)
def save_local(updates, path=None):
    """Deep-merge updates into config.local.yaml atomically (preserves other keys)."""
    path = path or local_path()
    cur = (_load(open(path)) or {}) if os.path.exists(path) else {}
    _merge(cur, updates)
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".cfg-", suffix=".yaml")
    with os.fdopen(fd, "w") as f:
        yaml.dump(cur, f, Dumper=_Dumper, sort_keys=False, allow_unicode=True)
    if os.path.exists(path):
        os.chmod(tmp, os.stat(path).st_mode & 0o777)
    os.replace(tmp, path)
    return cur
