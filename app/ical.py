"""Extra iCal/ICS feeds (e.g. TeamSnap) turned into Google-style event dicts.

Feed URLs are secret (anyone with the link can read the schedule): they are never logged and never
used in filenames; the on-disk cache is named by a SHA-256 hash of the URL."""
import datetime as dt, hashlib, logging, os, time
from zoneinfo import ZoneInfo

log = logging.getLogger("pitv")
MAX_BYTES = 5 * 1024 * 1024

def normalize_url(url):
    url = str(url or "").strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    return url

def feed_id(url):
    return "ical-" + hashlib.sha256(url.encode()).hexdigest()[:12]

def _aware(v, tz):
    """icalendar date/datetime -> (date | aware datetime). Floating datetimes use tz."""
    if isinstance(v, dt.datetime):
        return (v if v.tzinfo else v.replace(tzinfo=tz)).astimezone(tz)
    return v

def _split_vevents(data):
    """Split raw ICS text into VEVENT blocks (unfolded lines), tracking nesting (VALARM etc.)."""
    raw = (data.decode("utf-8", "replace") if isinstance(data, bytes) else str(data)).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines = []
    for l in raw:   # unfold continuation lines
        if l[:1] in (" ", "\t") and lines: lines[-1] += l[1:]
        else: lines.append(l)
    blocks, cur, depth = [], None, 0
    for l in lines:
        u = l.strip().upper()
        if cur is None and u == "BEGIN:VEVENT":
            cur, depth = [l], 1; continue
        if cur is not None:
            cur.append(l)
            if u.startswith("BEGIN:"): depth += 1
            elif u.startswith("END:"):
                depth -= 1
                if depth == 0: blocks.append(cur); cur = None
    return blocks

def load_calendar(data):
    """Parse ICS bytes into a Calendar; raises if it isn't a complete iCalendar file (e.g. truncated download).
    Broken VEVENTs are dropped one by one so one bad event doesn't lose the rest of the feed."""
    import icalendar, recurring_ical_events
    cal = icalendar.Calendar.from_ical(data)   # raises on truncated / non-ICS text
    probe = (dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc), dt.datetime(2100, 1, 1, tzinfo=dt.timezone.utc))
    try:
        recurring_ical_events.of(cal).between(*probe)
        return cal
    except Exception:
        pass
    keep, skipped = [c for c in cal.subcomponents if c.name != "VEVENT"], 0
    for block in _split_vevents(data):
        try:
            ev = icalendar.Event.from_ical("\r\n".join(block))
            recurring_ical_events.of(ev).between(*probe)
            keep.append(ev)
        except Exception:
            skipped += 1
    cal.subcomponents = keep
    try:
        recurring_ical_events.of(cal).between(*probe)
    except Exception:
        if skipped == 0: raise
    if skipped: log.warning("iCal feed: skipped %d unreadable event(s)", skipped)
    return cal

def parse_ics(data, start, end, tzname):
    """Expand events (incl. recurring, with EXDATE) overlapping [start, end) into Google API event dicts."""
    import recurring_ical_events
    tz = ZoneInfo(tzname)
    cal = data if hasattr(data, "walk") else load_calendar(data)
    out = []
    for c in recurring_ical_events.of(cal).between(start, end):
        try:
            if str(c.get("STATUS", "")).upper() == "CANCELLED": continue
            s = c.get("DTSTART")
            if s is None: continue
            s = s.dt
            e = c.get("DTEND")
            if e is not None: e = e.dt
            elif c.get("DURATION") is not None: e = s + c.get("DURATION").dt
            else: e = s + (dt.timedelta(days=1) if not isinstance(s, dt.datetime) else dt.timedelta())
            uid = str(c.get("UID") or "")
            ev = {"summary": str(c.get("SUMMARY") or "")}
            if uid: ev["iCalUID"] = uid
            if c.get("LOCATION"): ev["location"] = str(c.get("LOCATION"))
            if isinstance(s, dt.datetime):   # timed
                s, e = _aware(s, tz), _aware(e, tz) if isinstance(e, dt.datetime) else dt.datetime.combine(e, dt.time(), tz)
                ev["start"], ev["end"] = {"dateTime": s.isoformat()}, {"dateTime": e.isoformat()}
            else:                            # all-day (DATE); end is exclusive, like Google
                if isinstance(e, dt.datetime): e = e.date()
                if e <= s: e = s + dt.timedelta(days=1)
                ev["start"], ev["end"] = {"date": s.isoformat()}, {"date": e.isoformat()}
            ev["id"] = f"{uid or 'ev'}_{ev['start'].get('dateTime', ev['start'].get('date'))}"
            out.append(ev)
        except Exception as ex:
            log.warning("iCal feed: skipping unreadable event (%s)", type(ex).__name__)
    return out

def refresh_hours_or_default(v, default=3.0):
    """calendar.ical_refresh_hours -> float >= 0; invalid/null -> default (with a warning)."""
    try:
        h = float(v)
        if h != h or h < 0: raise ValueError
        return h
    except (TypeError, ValueError):
        log.warning("calendar.ical_refresh_hours is invalid; using default %s h", default)
        return default

class IcsFeeds:
    """feeds: [{id, url, name, color}]. get_text(start, end) -> [(feed_id, google_event_dict)]."""
    def __init__(self, feeds, cache_dir, tzname, refresh_hours=3, timeout=15, clock=time.time, getter=None):
        self.feeds, self.tzname, self.timeout = feeds, tzname, timeout
        self.dir = os.path.join(cache_dir, ".ical")
        self.refresh = refresh_hours_or_default(refresh_hours) * 3600
        self.clock, self.getter = clock, getter
        self._fetched = {}   # feed id -> time of last fetch attempt (success or failure)
        self._data = {}      # feed id -> last good bytes
    def _path(self, f): return os.path.join(self.dir, f["id"] + ".ics")   # id = hash of URL
    def _download(self, url):
        if self.getter: return self.getter(url)
        import requests
        r = requests.get(url, timeout=self.timeout, headers={"User-Agent": "pi-tv-display"})
        r.raise_for_status()
        return r.content[:MAX_BYTES]
    def _cached(self, f):
        if f["id"] in self._data: return self._data[f["id"]]
        try:
            with open(self._path(f), "rb") as fh: self._data[f["id"]] = fh.read()
            self._fetched.setdefault(f["id"], os.path.getmtime(self._path(f)))   # after restart: refresh relative to cache age
        except OSError: return None
        return self._data[f["id"]]
    def _save(self, f, data):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self._path(f) + ".tmp"
        try:
            with open(tmp, "wb") as fh: fh.write(data)
            os.replace(tmp, self._path(f))
        finally:
            if os.path.exists(tmp): os.remove(tmp)
    def _text(self, f):
        cached = self._cached(f)
        last = self._fetched.get(f["id"])
        if cached is not None and last is not None and self.clock() - last < self.refresh:
            return cached
        self._fetched[f["id"]] = self.clock()   # failed attempts also wait for the interval
        try:
            data = self._download(f["url"])
            load_calendar(data)   # validate before replacing the last good copy (truncated / broken download)
        except Exception as e:   # never log the URL (it may be inside the exception text)
            log.warning("iCal feed %r: fetch failed or unreadable (%s); %s", f["name"], type(e).__name__,
                        "using cached copy" if cached is not None else "no cached copy yet")
            return cached
        self._data[f["id"]] = data
        try: self._save(f, data)
        except OSError as e: log.warning("iCal feed %r: could not write cache (%s)", f["name"], type(e).__name__)
        return data
    def events(self, start, end):
        out = []
        for f in self.feeds:
            data = self._text(f)
            if data is None: continue
            try: out += [(f["id"], e) for e in parse_ics(data, start, end, self.tzname)]
            except Exception as e:
                log.warning("iCal feed %r: could not parse (%s)", f["name"], type(e).__name__)
        return out
