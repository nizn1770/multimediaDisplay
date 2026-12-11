import datetime as dt, logging, os, time
from zoneinfo import ZoneInfo
import ipaddress
from flask import Flask, jsonify, send_from_directory, abort, request
from .config import load_config, calendars, ical_feeds, save_local, validate_hours, local_path, slideshow_cards
from .clients import make_clients
from .ical import IcsFeeds
from .services import PhotoSync, CalendarService, Background, in_night, ScreenController, PhotoPrefs, CompanyMode, briefing_window
STATIC = os.path.join(os.path.dirname(__file__), "static")

def create_app(cfg=None, drive=None, calendar=None, start_background=True, weather_fn=None, screen_runner=None, config_path=None, company_clock=None):
    """drive/calendar: inject any objects implementing list_images/download and list_events."""
    cfg = cfg or load_config()
    if drive is None or calendar is None:
        d, c = make_clients(cfg); drive = drive or d; calendar = calendar or c
    tz = ZoneInfo(cfg["timezone"])
    sl = cfg["slideshow"]
    photos = PhotoSync(drive, cfg["drive"]["cache_dir"], sl.get("max_width", 1920), sl.get("max_height", 1080),
                       sl.get("jpeg_quality", 85), cfg["drive"].get("max_cache_mb", 500))
    prefs = PhotoPrefs(os.path.join(cfg["drive"]["cache_dir"], ".prefs.json"))
    company = CompanyMode(os.path.join(cfg["drive"]["cache_dir"], ".company.json"), tz, company_clock)
    feeds = ical_feeds(cfg)
    ics = IcsFeeds(feeds, cfg["drive"]["cache_dir"], cfg["timezone"],
                   cfg["calendar"].get("ical_refresh_hours", 3)) if feeds else None
    cal = CalendarService(calendar, calendars(cfg), cfg["timezone"], ics_feeds=ics)
    weather = {"data": None, "ts": 0}
    w_cfg = cfg["weather"]
    def fetch_weather():
        if weather_fn: return weather_fn()
        if cfg["mock"]:
            t = dt.date.today()
            return {"temp": 48, "code": 2, "high": 54, "low": 39, "location": w_cfg.get("location_name"),
                    "forecast": [{"date": (t + dt.timedelta(days=i)).isoformat(), "high": 54 - i * 3, "low": 39 - i * 2,
                                  "code": [2, 61, 3][i % 3]} for i in range(w_cfg.get("forecast_days", 3))]}
        import requests
        w = cfg["weather"]
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=10, params={
            "latitude": w["latitude"], "longitude": w["longitude"], "current_weather": "true",
            "daily": "temperature_2m_max,temperature_2m_min,weathercode", "forecast_days": w.get("forecast_days", 3), "temperature_unit": w["units"],
            "timezone": cfg["timezone"]}).json()
        return {"temp": r["current_weather"]["temperature"], "code": r["current_weather"]["weathercode"],
                "high": r["daily"]["temperature_2m_max"][0], "low": r["daily"]["temperature_2m_min"][0],
                "location": w.get("location_name"),
                "forecast": [{"date": d, "high": hi, "low": lo, "code": c} for d, hi, lo, c in zip(
                    r["daily"]["time"], r["daily"]["temperature_2m_max"], r["daily"]["temperature_2m_min"], r["daily"]["weathercode"])]}
    cfg_file = config_path or local_path()
    mt = {"m": os.path.getmtime(cfg_file) if os.path.exists(cfg_file) else None}
    def reload_cfg():
        """Pick up external edits (e.g. ./pitv set-hours) to live-tunable sections without restart."""
        m = os.path.getmtime(cfg_file) if os.path.exists(cfg_file) else None
        if m == mt["m"]: return
        mt["m"] = m
        try:
            new = load_config(cfg_file)
            validate_hours(new["night"]["on_at"], new["night"]["off_at"])
        except Exception as e:
            logging.warning("config reload ignored: %s", e); return
        for k in ("night", "settings", "slideshow", "briefing"): cfg[k] = new[k]
        logging.info("config reloaded")
    def tick():
        reload_cfg(); return screen.tick()
    screen = ScreenController(lambda: cfg, tz, screen_runner)
    control = {"seq": 0, "action": None, "paused": False}
    showing = {"names": [], "ts": None}           # what the TV reports it is showing (for hide/favorite)
    brief = {"manual_at": None, "dismissed_until": None}
    app = Flask(__name__, static_folder=None)
    app.config.update(PITV=cfg, company=company, photos=photos, cal=cal, screen=screen, tick=tick)
    if start_background:
        bg = Background()
        bg.every(cfg["drive"]["sync_interval_sec"], photos.sync)
        bg.every(cfg["calendar"]["refresh_interval_sec"], cal.refresh)
        bg.every(30, tick)
    else:
        photos.sync(); cal.refresh()

    @app.get("/")
    def index(): return send_from_directory(STATIC, "index.html")
    @app.get("/static/<path:p>")
    def static_(p): return send_from_directory(STATIC, p)
    @app.get("/photos/<name>")
    def photo(name):
        if name not in photos.photos(): abort(404)
        return send_from_directory(os.path.abspath(photos.cache), name, max_age=86400)
    @app.get("/photos/fill/<name>")
    def photo_fill(name):   # pre-blurred backdrop made at sync time (portrait/square/4:3 photos only)
        if name not in photos.photos() or not photos.has_fill(name): abort(404)
        return send_from_directory(os.path.abspath(photos.fill_dir), name, max_age=86400)
    def _int(v, lo, hi, default):
        try: return max(lo, min(hi, int(v)))
        except (TypeError, ValueError): return default
    @app.get("/api/photos")
    def api_photos():
        all_names = photos.photos(); sl = cfg["slideshow"]
        names = [n for n in all_names if not prefs.is_hidden(n)]   # hidden: kept on Drive and in the cache, just not shown
        today = dt.datetime.now(tz).date()
        return jsonify(photos=names, versions={n: photos.version(n) for n in names}, skipped=len(photos.skipped), interval=sl["seconds_per_photo"],
                       last_sync=photos.last_sync, offline=photos.offline, error=photos.last_error, warnings=photos.warnings,
                       meta={n: photos.meta(n) for n in names}, favorites=[n for n in names if prefs.is_favorite(n)],
                       on_this_day=photos.on_this_day(today, names), today=today.isoformat(), hidden_count=len(prefs.hidden),
                       options={"shuffle": bool(sl.get("shuffle", True)), "favorite_weight": _int(sl.get("favorite_weight"), 1, 10, 3),
                                "pair_portraits": bool(sl.get("pair_portraits", True)), "blur_fill": bool(sl.get("blur_fill", True)),
                                "on_this_day_every": _int(sl.get("on_this_day_every"), 0, 1000, 8),
                                "cards": slideshow_cards(cfg)})
    @app.get("/api/events")
    def api_events():
        return jsonify(events=cal.events, by_day={k: [e["id"] for e in v] for k, v in cal.by_day().items()},
                       today=dt.datetime.now(tz).date().isoformat(), agenda=cal.agenda(),
                       calendars=cal.cals, legend=cal.legend(), last_fetch=cal.last_fetch, offline=cal.offline, error=cal.last_error, warnings=cal.warnings)
    @app.get("/api/status")
    def api_status():
        reload_cfg(); now = dt.datetime.now(tz); n = cfg["night"]
        night = bool(n["enabled"] and in_night(now, n["off_at"], n["on_at"]))
        w = None
        if cfg["weather"]["enabled"]:
            if time.time() - weather["ts"] > 900:
                try: weather["data"] = fetch_weather()
                except Exception as e: logging.warning("weather: %s", e)
                weather["ts"] = time.time()
            w = weather["data"]
        active, until = briefing_window(now, cfg, screen.woke_at, brief["manual_at"], brief["dismissed_until"])
        co = company.state()
        if co["active"]: active, until = False, None   # company mode: the briefing (today's calendar) never shows
        return jsonify(now=now.isoformat(), timezone=cfg["timezone"], night=night, weather=w, mock=cfg["mock"],
                       control=control, hours={"on_at": n["on_at"], "off_at": n["off_at"], "enabled": n["enabled"]},
                       briefing={"active": active, "until": until.isoformat() if until else None}, prefs_rev=prefs.rev, company=co)

    def body():
        b = request.get_json(silent=True)
        if b is None: b = {}
        if not isinstance(b, dict): abort(400, description="JSON body must be an object")
        return b
    def lan_only(pin_check=True):
        try:
            ip = ipaddress.ip_address(request.remote_addr or "")
        except ValueError:
            abort(403)
        if not (ip.is_private or ip.is_loopback or ip.is_link_local):
            abort(403)
        pin = str(cfg.get("settings", {}).get("pin") or "")
        if pin and pin_check and request.method == "POST":
            given = body().get("pin") or request.headers.get("X-PIN", "")
            if str(given) != pin:
                abort(401)
    @app.get("/settings")
    def settings_page():
        lan_only(); return send_from_directory(STATIC, "settings.html")
    @app.get("/api/settings")
    def get_settings():
        lan_only(); n = cfg["night"]
        return jsonify(on_at=n["on_at"], off_at=n["off_at"], enabled=n["enabled"],
                       pin_required=bool(cfg.get("settings", {}).get("pin")), control=control)
    @app.post("/api/settings")
    def post_settings():
        lan_only(); b = body()
        on_at, off_at = b.get("on_at", cfg["night"]["on_at"]), b.get("off_at", cfg["night"]["off_at"])
        enabled = b.get("enabled", cfg["night"]["enabled"])
        try:
            validate_hours(on_at, off_at)
            if not isinstance(enabled, bool): raise ValueError("enabled must be true/false")
        except ValueError as e:
            return jsonify(error=str(e)), 400
        upd = {"night": {"on_at": on_at, "off_at": off_at, "enabled": enabled}}
        save_local(upd, cfg_file); mt["m"] = os.path.getmtime(cfg_file)
        cfg["night"].update(upd["night"]); screen.tick()   # live, no restart
        return jsonify(ok=True, **upd["night"])
    ACTIONS = {"next", "prev", "pause", "resume", "photos", "week", "month", "briefing"}
    COMPANY_BLOCKED = {"week", "month", "briefing"}   # calendar content: refused while Company mode is on
    def send_control(a):
        if a in ("pause", "resume"): control["paused"] = a == "pause"
        now = dt.datetime.now(tz)
        if a in COMPANY_BLOCKED and company.active():
            abort(409, description="Company mode is on, so the TV shows only photos. Turn Company mode off first.")
        if a == "briefing":
            brief["manual_at"], brief["dismissed_until"] = now, None
        else:   # any other phone control ends a running briefing early
            active, until = briefing_window(now, cfg, screen.woke_at, brief["manual_at"], brief["dismissed_until"])
            if active: brief["dismissed_until"] = until
            brief["manual_at"] = None
        control["seq"] += 1; control["action"] = a
    @app.post("/api/control")
    def post_control():
        lan_only(); a = body().get("action")
        if a not in ACTIONS: return jsonify(error=f"action must be one of {sorted(ACTIONS)}"), 400
        send_control(a)
        return jsonify(ok=True, control=control)
    @app.get("/api/company")
    def get_company():
        lan_only(); return jsonify(**company.state())
    @app.post("/api/company")
    def post_company():
        """Company mode on/off (LAN-only, PIN if set; same as the other settings writes). It lasts until local midnight."""
        lan_only(); on = body().get("on")
        if not isinstance(on, bool): return jsonify(error="on must be true or false"), 400
        company.set(on)
        if on:   # an active briefing would show today's calendar: end it now (it also stays hidden while company mode is on)
            now = dt.datetime.now(tz)
            active, until = briefing_window(now, cfg, screen.woke_at, brief["manual_at"], brief["dismissed_until"])
            if active: brief["dismissed_until"] = until
            brief["manual_at"] = None
        return jsonify(ok=True, **company.state())
    @app.post("/api/showing")
    def post_showing():
        """The TV reports the photo(s) on screen so the phone can hide/favorite "this photo". LAN-only; no PIN
        (the kiosk doesn't know it, and this only records what is displayed)."""
        lan_only(pin_check=False); b = body(); names = b.get("names")
        if not isinstance(names, list) or len(names) > 2 or not all(isinstance(x, str) for x in names):
            return jsonify(error="names must be a list of up to 2 photo names"), 400
        known = set(photos.photos())
        showing["names"] = [x for x in names if x in known]; showing["ts"] = time.time()
        return jsonify(ok=True)
    def _photo_info(n):
        m = photos.meta(n)
        return {"name": n, "version": photos.version(n), "taken": m["taken"], "favorite": prefs.is_favorite(n),
                "hidden": prefs.is_hidden(n), "available": n in photos.manifest and photos.manifest[n].get("state") == "ok"}
    def prefs_state():
        cur = [n for n in showing["names"] if n in photos.manifest]
        return {"showing": [_photo_info(n) for n in cur], "showing_age": (time.time() - showing["ts"]) if showing["ts"] else None,
                "hidden": [_photo_info(n) for n in sorted(prefs.hidden, key=lambda k: -prefs.hidden[k])],
                "favorites": [_photo_info(n) for n in sorted(prefs.favorite, key=lambda k: -prefs.favorite[k])]}
    @app.get("/api/photo-prefs")
    def get_photo_prefs():
        lan_only(); return jsonify(prefs_state())
    @app.post("/api/photo-prefs")
    def post_photo_prefs():
        lan_only(); b = body(); a, name = b.get("action"), b.get("name")
        if a not in ("hide", "unhide", "favorite", "unfavorite"):
            return jsonify(error="action must be hide, unhide, favorite or unfavorite"), 400
        if not isinstance(name, str) or not name:
            return jsonify(error="name is required"), 400
        if a in ("hide", "favorite") and name not in photos.manifest:
            return jsonify(error="no such photo"), 404
        if a == "unhide" and not prefs.is_hidden(name) or a == "unfavorite" and not prefs.is_favorite(name):
            return jsonify(error="photo is not " + ("hidden" if a == "unhide" else "a favorite")), 404
        prefs.apply(a, name)
        if a == "hide" and name in showing["names"]:
            showing["names"] = [x for x in showing["names"] if x != name]   # the TV notices prefs_rev changed, drops it and moves on if it is on screen
        return jsonify(ok=True, **prefs_state())
    @app.errorhandler(400)
    def bad_request(e): return jsonify(error=getattr(e, "description", "bad request")), 400
    @app.errorhandler(409)
    def conflict(e): return jsonify(error=getattr(e, "description", "conflict")), 409
    @app.get("/favicon.ico")
    def favicon(): return "", 204   # keeps the kiosk console free of a 404
    @app.get("/healthz")
    def health(): return "ok"
    return app

def main():
    logging.basicConfig(level=logging.INFO)
    cfg = load_config()
    create_app(cfg).run(host=cfg["server"]["host"], port=cfg["server"]["port"], threaded=True)

if __name__ == "__main__":
    main()
