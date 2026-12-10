import datetime as dt, hashlib, json, logging, os, threading, time
from zoneinfo import ZoneInfo
log = logging.getLogger("pitv")

try:  # HEIC/HEIF (iPhone photos); arm64 wheels exist for Pi OS Trixie/Bookworm
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIF = True
except Exception:  # pragma: no cover
    HEIF = False

SUPPORTED_MIMES = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/bmp", "image/tiff"}
if HEIF:
    SUPPORTED_MIMES |= {"image/heic", "image/heif"}
_EXT_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp",
             ".bmp": "image/bmp", ".tif": "image/tiff", ".tiff": "image/tiff", ".heic": "image/heic", ".heif": "image/heif"}

class OversizedImage(Exception):
    """Image would need too much RAM to decode on a 1 GB Pi; use a Drive thumbnail instead."""

# Peak-RAM budgets per decoder (pixels). Baseline JPEGs use DCT-domain scaling (draft) so any size is
# cheap; progressive JPEGs buffer all coefficients (~3 bytes/px) and HEIC/PNG decode at full size.
DECODE_LIMITS = {"animated": 4_000_000, "jpeg_baseline": 150_000_000, "jpeg_progressive": 12_500_000, "heif": 12_500_000, "other": 16_000_000}
HARD_MAX_PIXELS = 160_000_000

def _set_pil_limits():
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = HARD_MAX_PIXELS     # decompression-bomb guard (header-checked by PIL)
    if HEIF:
        pillow_heif.options.DECODE_THREADS = 1   # fewer parallel buffers on a 4-core/1 GB Pi

def decode_class(im):
    if getattr(im, "is_animated", False) or getattr(im, "n_frames", 1) > 1:
        return "animated"   # animated WebP/GIF decoders buffer more; only frame 0 is shown
    if im.format == "JPEG":
        return "jpeg_progressive" if (im.info.get("progressive") or im.info.get("progression")) else "jpeg_baseline"
    if im.format in ("HEIF", "HEIC", "AVIF"):
        return "heif"
    return "other"

def parse_taken(v):
    """EXIF/Drive capture time ("2019:12:09 14:22:01", "2019-12-09T14:22:01Z", ...) -> "2019-12-09" or None."""
    if not isinstance(v, str): return None
    v = v.strip().replace("\x00", "")
    if len(v) < 10: return None
    try:
        d = dt.date(int(v[0:4]), int(v[5:7]), int(v[8:10]))
    except ValueError:
        return None
    return d.isoformat() if 1900 <= d.year <= 2200 else None

def exif_taken(im):
    """DateTimeOriginal (Exif IFD), else DateTimeDigitized, else the base DateTime tag; None if absent."""
    try:
        ex = im.getexif()
        sub = ex.get_ifd(0x8769)
        for v in (sub.get(0x9003), sub.get(0x9004), ex.get(0x0132)):
            d = parse_taken(v)
            if d: return d
    except Exception:
        pass
    return None

WIDE_ENOUGH = 1.45   # width/height at or above this is "landscape enough": shown on black as before, no blurred fill
def needs_fill(w, h): return bool(w and h) and w / h < WIDE_ENOUGH

def make_fill(src, dest, screen_w=1920, screen_h=1080, out_w=320):
    """Pre-blurred, darkened backdrop for a photo that doesn't fill a 16:9 screen (portrait, square, 4:3).
    Made once at sync from the already-downscaled cache JPEG, as a tiny (320x180) JPEG the browser just
    stretches, so the Pi never blurs anything live. Cover-crops the photo to the screen aspect first."""
    from PIL import Image, ImageFilter, ImageEnhance
    _set_pil_limits()
    out_h = max(1, round(out_w * screen_h / screen_w))
    with Image.open(src) as im:
        im.draft("RGB", (out_w * 2, out_h * 2))          # DCT downscale on decode: cheap even on a Pi 3
        im = im.convert("RGB"); w, h = im.size
        target = screen_w / screen_h
        if w / h < target:   # too tall: keep a centred band
            ch = max(1, round(w / target)); top = (h - ch) // 2; im = im.crop((0, top, w, top + ch))
        else:
            cw = max(1, round(h * target)); left = (w - cw) // 2; im = im.crop((left, 0, left + cw, h))
        im = im.resize((out_w, out_h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(8))
        im = ImageEnhance.Brightness(im).enhance(0.55)
        tmp = dest + ".part"
        im.save(tmp, "JPEG", quality=80)
        os.replace(tmp, dest)

def downscale(src, dest, max_w=1920, max_h=1080, quality=85, limits=None):
    """Fix EXIF orientation, shrink to fit max_w x max_h, save JPEG. Never upscales.
    Returns {"w", "h", "taken"}: output size and the EXIF capture date ("YYYY-MM-DD") if the file has one.
    Dimensions are read from the header first; images whose decoder would exceed the RAM budget
    raise OversizedImage *before* decoding. Baseline JPEGs decode at reduced scale via draft()."""
    from PIL import Image, ImageOps
    _set_pil_limits(); limits = limits or DECODE_LIMITS
    try:
        im_cm = Image.open(src)                  # lazy: header only
    except Image.DecompressionBombError as e:
        raise OversizedImage(f"exceeds Pillow pixel limit: {e}") from None
    with im_cm as im:
        w, h = im.size; kind = decode_class(im)
        if kind == "animated":
            im.seek(0)
        if w * h > limits[kind]:
            raise OversizedImage(f"{w}x{h} {kind} exceeds {limits[kind] // 1_000_000} MP decode budget")
        try:
            orient = im.getexif().get(0x0112, 1)
        except Exception:
            orient = 1
        taken = exif_taken(im)
        req = (max_h, max_w) if orient in (5, 6, 7, 8) else (max_w, max_h)  # pre-rotation box
        if im.format == "JPEG":
            im.draft("RGB", req)          # DCT scaling: 8000x6000 decodes as 2000x1500
        im.thumbnail(req, Image.LANCZOS)  # shrink BEFORE rotate/convert to keep RAM low
        im = ImageOps.exif_transpose(im)  # (pillow-heif already applies HEIF irot/imir on decode)
        if im.mode not in ("RGB", "L"):
            rgba = im.convert("RGBA"); bg = Image.new("RGB", im.size, (0, 0, 0))
            bg.paste(rgba, mask=rgba.split()[-1]); im = bg
        im.thumbnail((max_w, max_h), Image.LANCZOS)
        im.save(dest, "JPEG", quality=quality, optimize=True, progressive=True)
        return {"w": im.size[0], "h": im.size[1], "taken": taken}

class PhotoSync:
    """Mirrors a Drive folder into cache_dir, one image at a time.
    Manifest: name -> {mod, state: ok|capped|skipped, size, err}. Atomic writes; removed files pruned;
    unsupported/broken files are recorded as skipped (retried only if modified on Drive);
    cache size cap keeps the newest photos and re-admits capped ones when space frees up;
    Drive failures keep the existing cache (offline-safe)."""
    def __init__(self, drive, cache_dir, max_w=1920, max_h=1080, quality=85, max_cache_mb=500):
        self.drive, self.cache = drive, cache_dir
        self.max_w, self.max_h, self.quality, self.max_bytes = max_w, max_h, quality, max_cache_mb * 1024 * 1024
        os.makedirs(cache_dir, exist_ok=True)
        self.manifest_path = os.path.join(cache_dir, ".manifest.json")
        self.fill_dir = os.path.join(cache_dir, ".fill")      # pre-blurred backdrops (dot-dir: survives stray cleanup)
        os.makedirs(self.fill_dir, exist_ok=True)
        self.manifest = {}
        if os.path.exists(self.manifest_path):
            try:
                raw = json.load(open(self.manifest_path))
                for k, v in raw.items():  # migrate old {name: mod} format
                    self.manifest[k] = v if isinstance(v, dict) else {"mod": v, "state": "capped" if v == "__capped__" else "ok"}
            except Exception:
                log.warning("manifest unreadable; rebuilding")
        self.last_error, self.last_sync, self.skipped = None, None, []
        self.offline, self.warnings = False, []
        self.lock = threading.Lock()

    @staticmethod
    def local_name(f):
        return os.path.splitext(f["id"].replace("/", "_"))[0] + ".jpg"   # everything re-encoded to JPEG

    @staticmethod
    def mime_of(f):
        m = (f.get("mimeType") or "").lower()
        if m in ("", "application/octet-stream"):
            m = _EXT_MIME.get(os.path.splitext(f.get("name", ""))[1].lower(), m)
        return m

    def _thumb(self, f, raw, tmp):
        if not hasattr(self.drive, "thumbnail"):
            raise OversizedImage("too large to decode on this Pi and no Drive thumbnail available")
        self.drive.thumbnail(f["id"], raw, max(self.max_w, self.max_h))
        return downscale(raw, tmp, self.max_w, self.max_h, self.quality)

    def _describe(self, f, name, info=None):
        """Display metadata kept in the manifest: size (portrait detection), capture date, blurred fill.
        info comes from downscale(); for photos cached before this existed it is read from the cached
        JPEG's header (EXIF is not kept in the cache, so the date then comes from Drive only)."""
        path = os.path.join(self.cache, name)
        if info is None:
            from PIL import Image
            with Image.open(path) as im: info = {"w": im.size[0], "h": im.size[1], "taken": None}
        drive_time = parse_taken((f.get("imageMediaMetadata") or {}).get("time"))
        meta = {"w": info["w"], "h": info["h"], "taken": info.get("taken") or drive_time, "fill": False}
        if needs_fill(meta["w"], meta["h"]):
            try:
                make_fill(path, os.path.join(self.fill_dir, name), self.max_w, self.max_h); meta["fill"] = True
            except Exception as e:
                log.warning("blurred fill for %s failed: %s", f.get("name", name), e)
        return meta

    def _fetch(self, f, name):
        dest = os.path.join(self.cache, name); tmp = dest + ".part"; raw = tmp + ".raw"
        meta = f.get("imageMediaMetadata") or {}
        known_px = (meta.get("width") or 0) * (meta.get("height") or 0)
        try:
            if known_px > min(DECODE_LIMITS.values()) and hasattr(self.drive, "thumbnail"):
                info = self._thumb(f, raw, tmp)          # skip downloading a huge original at all
            else:
                self.drive.download(f["id"], raw)
                try:
                    info = downscale(raw, tmp, self.max_w, self.max_h, self.quality)
                except OversizedImage as e:
                    if not hasattr(self.drive, "thumbnail"):
                        raise OversizedImage(f"{e}; no Drive thumbnail available") from None
                    log.info("%s: %s; using Drive thumbnail", f.get("name"), e)
                    os.remove(raw); info = self._thumb(f, raw, tmp)
            os.replace(tmp, dest)
            self._last_meta = self._describe(f, name, info)
            return os.path.getsize(dest)
        finally:
            for p in (raw, tmp):
                if os.path.exists(p): os.remove(p)

    def sync(self):
        with self.lock:
            try:
                files = self.drive.list_images()
            except Exception as e:
                self.last_error = f"Drive list failed: {e}"; self.offline = True
                log.warning(self.last_error); return False
            errors = []
            files = sorted(files, key=lambda f: f.get("modifiedTime") or "", reverse=True)  # newest first
            wanted = {}
            for f in files:
                name, mod = self.local_name(f), f.get("modifiedTime")
                wanted[name] = f
                ent = self.manifest.get(name)
                if ent and ent.get("mod") == mod and ent["state"] == "skipped":
                    continue
                if self.mime_of(f) not in SUPPORTED_MIMES:
                    self.manifest[name] = {"mod": mod, "state": "skipped", "err": f"unsupported type {self.mime_of(f)}"}
                    continue
                if ent and ent.get("mod") == mod and ent["state"] in ("ok", "capped") and \
                        (ent["state"] == "capped" or os.path.exists(os.path.join(self.cache, name))):
                    continue
                self.manifest[name] = {"mod": mod, "state": "pending"}
            # cache cap: newest-first; admit while it fits (capped ones are re-checked every sync)
            total = 0
            for f in files:
                name = self.local_name(f); ent = self.manifest[name]
                if ent["state"] == "skipped": continue
                path = os.path.join(self.cache, name)
                size = os.path.getsize(path) if ent["state"] == "ok" and os.path.exists(path) else ent.get("size")
                if size is not None and total + size > self.max_bytes:
                    if os.path.exists(path): os.remove(path)
                    ent.update(state="capped", size=size); continue
                if ent["state"] in ("pending", "capped") or not os.path.exists(path):
                    try:
                        size = self._fetch(f, name)
                    except Exception as e:
                        msg = f"{f.get('name', name)}: {e}"; errors.append(msg); log.warning("photo skipped: %s", msg)
                        self.manifest[name] = {"mod": f.get("modifiedTime"), "state": "skipped", "err": str(e)[:200]}
                        continue
                    if total + size > self.max_bytes:
                        os.remove(path); ent.update(state="capped", size=size); continue
                    ent.update(self._last_meta)
                elif "w" not in ent:   # cached before display metadata existed: fill it in once, no re-download
                    try: ent.update(self._describe(f, name))
                    except Exception as e: log.warning("metadata for %s: %s", name, e)
                elif not ent.get("taken"):   # Drive may report a capture time the cached JPEG no longer carries
                    ent["taken"] = parse_taken((f.get("imageMediaMetadata") or {}).get("time"))
                if ent.get("w") and needs_fill(ent["w"], ent.get("h")) and not os.path.exists(os.path.join(self.fill_dir, name)):
                    try:   # backdrop missing (folder deleted, earlier failure): rebuild it from the cached photo
                        os.makedirs(self.fill_dir, exist_ok=True)
                        make_fill(os.path.join(self.cache, name), os.path.join(self.fill_dir, name), self.max_w, self.max_h)
                        ent["fill"] = True
                    except Exception as e:
                        ent["fill"] = False; log.warning("blurred fill for %s failed: %s", name, e)
                ent.update(state="ok", size=size); total += size
            for name in list(self.manifest):
                if name not in wanted:
                    self.manifest.pop(name)
                    try: os.remove(os.path.join(self.cache, name))
                    except FileNotFoundError: pass
            for n in os.listdir(self.cache):   # stray files (old formats, crashed temp files)
                if not n.startswith(".") and n not in self.manifest:
                    try: os.remove(os.path.join(self.cache, n))
                    except OSError: pass
            os.makedirs(self.fill_dir, exist_ok=True)   # may have been deleted while running
            for n in os.listdir(self.fill_dir):   # backdrops of removed/capped/landscape photos
                e = self.manifest.get(n)
                if not (e and e.get("state") == "ok" and e.get("fill")):
                    try: os.remove(os.path.join(self.fill_dir, n))
                    except OSError: pass
            tmp = self.manifest_path + ".tmp"
            with open(tmp, "w") as fh: json.dump(self.manifest, fh)
            os.replace(tmp, self.manifest_path)
            self.skipped = [n for n, e in self.manifest.items() if e["state"] == "skipped"]
            self.last_sync = time.time()
            self.offline, self.last_error = False, None
            self.warnings = [f"skipped {n}: {self.manifest[n].get('err', '')}" for n in self.skipped][:20]
            return True

    def photos(self):
        return sorted(n for n, e in self.manifest.items()
                      if e.get("state") == "ok" and os.path.exists(os.path.join(self.cache, n)))
    def meta(self, name):
        """Compact per-photo display info for the browser: w/h, capture date, has a blurred fill."""
        e = self.manifest.get(name, {})
        return {"w": e.get("w"), "h": e.get("h"), "taken": e.get("taken"), "fill": bool(e.get("fill"))}
    def has_fill(self, name):
        e = self.manifest.get(name, {})
        return e.get("state") == "ok" and bool(e.get("fill")) and os.path.exists(os.path.join(self.fill_dir, name))
    def on_this_day(self, today, names=None):
        """Photos taken on today's month/day in an earlier year, oldest first. Undated photos are left out."""
        md, out = today.strftime("-%m-%d"), []
        for n in (self.photos() if names is None else names):
            t = self.manifest.get(n, {}).get("taken")
            if t and t[4:] == md and int(t[:4]) < today.year: out.append((t, n))
        return [n for _, n in sorted(out)]
    def version(self, name):
        e = self.manifest.get(name, {})
        return hashlib.sha1(f"{e.get('mod')}:{e.get('size')}".encode()).hexdigest()[:10]

def _parse(t, tz):
    """Google event time -> (date|aware datetime, all_day). Naive dateTimes use the event's timeZone, else tz."""
    if "date" in t:
        return dt.date.fromisoformat(t["date"]), True
    d = dt.datetime.fromisoformat(t["dateTime"].replace("Z", "+00:00"))
    if d.tzinfo is None:
        try: d = d.replace(tzinfo=ZoneInfo(t["timeZone"])) if t.get("timeZone") else d.replace(tzinfo=tz)
        except Exception: d = d.replace(tzinfo=tz)
    return d.astimezone(tz), False

class CalendarService:
    """Fetches events for a window, normalises to local tz, dedupes by iCalUID.
    Malformed events are skipped (and reported). Keeps last good data on fetch error."""
    def __init__(self, cal, calendar_ids, tzname, ics_feeds=None):
        self.cal, self.tz = cal, ZoneInfo(tzname)
        self.ics = ics_feeds   # optional IcsFeeds (extra iCal/ICS subscriptions)
        self.cals = [dict(c) if isinstance(c, dict) else {"id": c, "name": None, "color": "#4a90e2"} for c in calendar_ids]
        self._name_tries = {}   # calendar id -> (failures, next try time)
        self._named = set()   # calendars whose name came from config or the calendar itself
        for i, c in enumerate(self.cals):
            if c.get("name"): self._named.add(c["id"])
            else: c["name"] = f"Calendar {i + 1}"   # fallback until (unless) the calendar reports its title
        self.ids = [c["id"] for c in self.cals]
        for f in (ics_feeds.feeds if ics_feeds else []):
            self.cals.append({"id": f["id"], "name": f["name"], "color": f["color"]}); self._named.add(f["id"])
        self.color = {c["id"]: c["color"] for c in self.cals}
        self.events, self.last_error, self.last_fetch, self.bad_events = [], None, None, 0
        self.offline, self.warnings = False, []
    def refresh(self, today=None):
        today = today or dt.datetime.now(self.tz).date()
        start = dt.datetime.combine(today.replace(day=1) - dt.timedelta(days=7), dt.time(), self.tz)
        end = start + dt.timedelta(days=50)
        try:
            raw = []
            for cid in self.ids:
                raw += [(cid, e) for e in (self.cal.list_events(cid, start, end) or [])]
        except Exception as e:
            self.last_error = f"Calendar fetch failed: {e}"; self.offline = True
            log.warning(self.last_error); return False
        if self.ics:
            raw += self.ics.events(start, end)
        self._resolve_names()
        evs, seen, bad = [], set(), 0
        for cid, e in raw:
            try:
                if e.get("status") == "cancelled": continue
                s, allday = _parse(e["start"], self.tz)
                en, _ = _parse(e["end"], self.tz)
                key = (e["iCalUID"], s.isoformat()) if e.get("iCalUID") else (cid, e.get("id"), s.isoformat())
                if key in seen: continue
                seen.add(key)
                evs.append({"id": e.get("id") or e.get("iCalUID") or f"ev{len(evs)}", "calendar": cid,
                            "color": self.color.get(cid), "title": e.get("summary") or "(no title)",
                            "all_day": allday, "start": s.isoformat(), "end": en.isoformat()})
            except Exception as ex:
                bad += 1; log.warning("skipping malformed event %r: %s", e.get("id") if isinstance(e, dict) else e, ex)
        evs.sort(key=lambda x: (x["start"][:10], not x["all_day"], x["start"]))
        self.events, self.last_fetch, self.bad_events = evs, time.time(), bad
        self.offline, self.last_error = False, None
        self.warnings = [f"skipped {bad} malformed event(s)"] if bad else []
        return True
    def _resolve_names(self):
        """For calendars with no configured name, use the calendar's own title (Google 'summary') once."""
        if not hasattr(self.cal, "calendar_name"): return
        for c in self.cals:
            if c["id"] in self._named: continue
            tries = self._name_tries.get(c["id"], (0, 0.0))
            if time.time() < tries[1]: continue   # backing off after a failed lookup
            try:
                t = self.cal.calendar_name(c["id"])
                if t: c["name"] = str(t)[:40]
                self._named.add(c["id"])
            except Exception as e:
                n = tries[0] + 1   # retry after 10 min, then 20, 40 ... up to 6 h
                self._name_tries[c["id"]] = (n, time.time() + min(6 * 3600, 600 * 2 ** (n - 1)))
                log.info("calendar name lookup failed (%s); showing %s", e, c["name"])
    def legend(self):
        """[{name, color}] for the on-screen legend (no calendar IDs: those are private)."""
        return [{"name": c["name"], "color": c["color"]} for c in self.cals]
    def days_for(self, ev):
        """Local dates an event covers (all-day end is exclusive; timed end at 00:00 exclusive)."""
        if ev["all_day"]:
            s, e = dt.date.fromisoformat(ev["start"]), dt.date.fromisoformat(ev["end"])
            e = e - dt.timedelta(days=1)
        else:
            s = dt.datetime.fromisoformat(ev["start"]).date()
            ed = dt.datetime.fromisoformat(ev["end"])
            e = (ed - dt.timedelta(microseconds=1)).date() if ed > dt.datetime.fromisoformat(ev["start"]) else s
        days, d = [], s
        while d <= max(s, e):
            days.append(d.isoformat()); d += dt.timedelta(days=1)
        return days
    def agenda(self, now=None, n=3):
        """Next n events that haven't ended (all-day events count for their whole day)."""
        now = now or dt.datetime.now(self.tz)
        out = []
        for ev in self.events:
            end = (dt.datetime.combine(dt.date.fromisoformat(ev["end"]), dt.time(), self.tz) if ev["all_day"]
                   else dt.datetime.fromisoformat(ev["end"]))
            if end > now: out.append(ev)
        out.sort(key=lambda e: e["start"] if not e["all_day"] else e["start"] + "T00:00:00")
        return out[:n]
    def by_day(self):
        out = {}
        for ev in self.events:
            for d in self.days_for(ev):
                out.setdefault(d, []).append(ev)
        return out

class PhotoPrefs:
    """Hidden / favorite photos, chosen from the phone settings page. Stored locally (never on Drive) in
    <cache_dir>/.prefs.json, so it survives restarts and syncs (the dot-file is ignored by the stray-file
    cleanup, and cache/ is gitignored). Keyed by the cache name, which is derived from the stable Drive file
    ID, so renaming a photo on Drive keeps its state. `rev` bumps on every change so the TV can refresh."""
    def __init__(self, path):
        self.path, self.lock, self.rev = path, threading.Lock(), 0
        self.hidden, self.favorite = {}, {}
        def clean(d):   # {name: unix time}; anything of the wrong type is dropped / coerced, never raised
            if not isinstance(d, dict): return {}
            return {k: (v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0) for k, v in d.items() if isinstance(k, str)}
        try:
            raw = json.load(open(path))
            self.hidden, self.favorite = clean(raw.get("hidden")), clean(raw.get("favorite"))
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("photo prefs unreadable (%s); starting empty", e)
    def _save(self):
        d = os.path.dirname(os.path.abspath(self.path)); os.makedirs(d, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as fh: json.dump({"hidden": self.hidden, "favorite": self.favorite}, fh)
        os.replace(tmp, self.path)
    def apply(self, action, name):
        with self.lock:
            now = int(time.time())
            if action == "hide": self.hidden[name] = now
            elif action == "unhide": self.hidden.pop(name, None)
            elif action == "favorite": self.favorite[name] = now
            elif action == "unfavorite": self.favorite.pop(name, None)
            else: raise ValueError(f"unknown action {action!r}")
            self._save(); self.rev += 1
    def is_hidden(self, n): return n in self.hidden
    def is_favorite(self, n): return n in self.favorite

class CompanyMode:
    """Company mode: while guests are over the TV shows only the photo slideshow (no calendar views, agenda, or
    briefing). It is on for ONE LOCAL DAY: we store the local date it was switched on and treat it as active only
    while the Pi's local date still equals that date, so it ends at local midnight by itself (nothing has to run
    at midnight) and a restart later the same day brings it back, but one the next day does not. State lives in
    its own dot-file, <cache_dir>/.company.json (not .prefs.json, which PhotoPrefs rewrites wholesale); an
    unreadable or malformed file just means "off". A stored date in the FUTURE (Pi booted with a stale clock
    before NTP) is inactive but kept, so it comes back once the clock is right; a past date is deleted."""
    def __init__(self, path, tz, clock=None):
        self.path, self.tz, self.lock, self.rev = path, tz, threading.Lock(), 0
        self.clock = clock or (lambda: dt.datetime.now(tz))
        self.date, self.since = None, None
        try:
            with open(path) as fh: raw = json.load(fh)
            self.date = dt.date.fromisoformat(raw["date"]) if isinstance(raw["date"], str) else None
            s = raw.get("since")
            self.since = s if isinstance(s, str) else None
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("company mode state unreadable (%s); starting off", e)
            self.date = self.since = None
    def _now(self):
        n = self.clock()
        return n.astimezone(self.tz) if n.tzinfo else n.replace(tzinfo=self.tz)
    def _save(self):
        if self.date is None:
            try: os.remove(self.path)
            except FileNotFoundError: pass
            return
        d = os.path.dirname(os.path.abspath(self.path)); os.makedirs(d, exist_ok=True)
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as fh: json.dump({"date": self.date.isoformat(), "since": self.since}, fh)
            os.replace(tmp, self.path)
        except BaseException:   # never leave a stale .company.json.tmp behind
            try: os.remove(tmp)
            except OSError: pass
            raise
    def active(self):
        with self.lock:
            if self.date is None: return False
            today = self._now().date()
            if self.date < today:   # a new day began: forget it
                self.date = self.since = None
                try: self._save(); self.rev += 1
                except OSError as e: log.warning("company mode state not cleaned up: %s", e)
                return False
            return self.date == today
    def set(self, on):
        with self.lock:
            now = self._now()
            if on:
                if self.date != now.date():
                    self.date, self.since = now.date(), now.isoformat(); self.rev += 1
            elif self.date is not None:
                self.date = self.since = None; self.rev += 1
            try: self._save()
            except OSError as e: log.warning("company mode state not saved (%s); it will not survive a restart", e)
    def ends_at(self):
        """The next local midnight (when it switches itself off), or None when off."""
        if not self.active(): return None
        n = self._now()
        return dt.datetime.combine(n.date() + dt.timedelta(days=1), dt.time(0), self.tz)
    def state(self):
        e = self.ends_at()
        return {"active": e is not None, "since": self.since if e else None, "ends_at": e.isoformat() if e else None}

def briefing_window(now, cfg, woke_at=None, manual_at=None, dismissed_until=None):
    """Morning briefing: (active, until). It runs for briefing.minutes from whichever of these started last
    and is still running: today's night.on_at (used even when night.enabled is false, so it still happens
    with night screen-off disabled), the moment the app actually switched the screen back on from off
    (woke_at; covers a late or retried wake), or a manual "briefing" control (manual_at). Never while the
    night screen-off is in effect. dismissed_until: a phone control dismissed this run early."""
    b, n = cfg.get("briefing") or {}, cfg["night"]
    try: minutes = min(240, int(b.get("minutes", 15)))
    except (TypeError, ValueError): minutes = 15
    scheduled = b.get("enabled", True) and minutes > 0     # minutes: 0 turns the scheduled briefing off
    minutes = minutes if minutes > 0 else 15                 # (a manual one from the phone still lasts 15)
    if n.get("enabled") and in_night(now, n["off_at"], n["on_at"]):
        return False, None
    starts = []
    if manual_at: starts.append(manual_at)
    if scheduled:
        try:   # yesterday's on_at too, so an on_at just before midnight isn't cut off at 00:00
            for back in (0, 1):
                starts.append(dt.datetime.combine(now.date() - dt.timedelta(days=back), dt.time.fromisoformat(n["on_at"]), now.tzinfo))
        except (TypeError, ValueError, KeyError): pass
        if woke_at: starts.append(woke_at)
    best = None
    for st in starts:
        until = st + dt.timedelta(minutes=minutes)
        if st <= now < until and (best is None or until > best): best = until
    if best is None or (dismissed_until and best <= dismissed_until):
        return False, None
    return True, best

def in_night(now, off, on):
    off, on = dt.time.fromisoformat(off), dt.time.fromisoformat(on)
    t = now.time()
    return (off <= t or t < on) if off > on else (off <= t < on)

class Background:
    def __init__(self): self.threads = []
    def every(self, sec, fn):
        def loop():
            while True:
                try: fn()
                except Exception: log.exception("bg task")
                time.sleep(sec)
        t = threading.Thread(target=loop, daemon=True); t.start(); self.threads.append(t)

class ScreenController:
    """Turns the physical display on/off based on live config (checked every tick)."""
    def __init__(self, cfg_getter, tz, runner=None):
        self.cfg, self.tz, self.state = cfg_getter, tz, None
        self.runner = runner or self._run
        self.woke_at = None   # when the screen last went off -> on (starts the morning briefing)
    TIMEOUT = 30   # screen.sh keeps its own CEC waits well under this (see scripts/screen.sh)
    def _run(self, mode):
        import subprocess, signal
        cmd = self.cfg()["night"].get("screen_command", "./scripts/screen.sh")
        root = os.path.join(os.path.dirname(__file__), "..")
        # Own session so a timeout can kill the whole script tree (e.g. a hung cec-client), not just bash.
        p = subprocess.Popen([cmd, mode], cwd=root, start_new_session=True)
        try:
            p.wait(timeout=self.TIMEOUT)
        except subprocess.TimeoutExpired:
            try: os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            p.wait()
            raise
    def tick(self, now=None):
        n = self.cfg()["night"]
        now = now or dt.datetime.now(self.tz)
        want = "off" if (n.get("enabled") and in_night(now, n["off_at"], n["on_at"])) else "on"
        if not n.get("control_display", True):
            return want
        if want != self.state:
            try:
                self.runner(want)
                if self.state == "off" and want == "on": self.woke_at = now
                self.state = want
            except Exception as e: log.warning("screen %s failed: %s", want, e)
        return want
