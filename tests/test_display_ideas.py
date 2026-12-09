"""Display ideas: portrait fill/pairs, now line, legend, +N more, morning briefing, shuffle, hide/favorite, On this day."""
import datetime as dt, json, os, shutil, subprocess, pytest
from zoneinfo import ZoneInfo
from PIL import Image
from app.config import load_config, calendars
from app.services import (PhotoSync, PhotoPrefs, CalendarService, ScreenController, briefing_window, parse_taken,
                          downscale, needs_fill)
from app.server import create_app

ROOT = os.path.join(os.path.dirname(__file__), "..")
STATIC = os.path.join(ROOT, "app", "static")
TZ = ZoneInfo("America/Chicago")
node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

def img(path, size, taken=None, color=(30, 120, 200)):
    im = Image.new("RGB", size, color); ex = Image.Exif()
    if taken: ex.get_ifd(0x8769)[0x9003] = taken
    im.save(path, "JPEG", exif=ex)

class ImgDrive:
    """files: name -> (size, exif taken, drive time)."""
    def __init__(self, tmp):
        self.tmp, self.files, self.downloads = tmp, {}, []
    def add(self, name, size=(1600, 900), taken=None, drive_time=None, mod="1"):
        self.files[name] = (size, taken, drive_time, mod)
    def list_images(self):
        out = []
        for n, (size, taken, dtime, mod) in self.files.items():
            f = {"id": n.replace(".", "_"), "name": n, "mimeType": "image/jpeg", "modifiedTime": mod}
            if dtime: f["imageMediaMetadata"] = {"time": dtime}
            out.append(f)
        return out
    def download(self, fid, dest):
        n = next(k for k in self.files if k.replace(".", "_") == fid); size, taken, _, _ = self.files[n]
        self.downloads.append(n); img(dest, size, taken)

class FakeCal:
    def __init__(self, events=None, names=None): self.events, self.names = events or [], names or {}
    def list_events(self, *a): return self.events
    def calendar_name(self, cid):
        if cid not in self.names: raise RuntimeError("no access")
        return self.names[cid]

# ---------- 1. portrait fill (pre-blurred at sync) + metadata ----------
@pytest.mark.parametrize("v,exp", [("2019:12:09 14:22:01", "2019-12-09"), ("2019-12-09T14:22:01Z", "2019-12-09"),
    ("0000:00:00 00:00:00", None), ("", None), (None, None), ("garbage", None), ("2019:02:30 10:00:00", None)])
def test_parse_taken(v, exp):
    assert parse_taken(v) == exp

def test_needs_fill_threshold():
    assert needs_fill(1080, 1920) and needs_fill(1440, 1080) and needs_fill(1000, 1000)
    assert not needs_fill(1920, 1080) and not needs_fill(1500, 1000) and not needs_fill(0, 0)

def test_sync_records_size_date_and_makes_small_blurred_fill_for_portrait_only(tmp_path):
    d = ImgDrive(tmp_path); cache = tmp_path / "c"
    d.add("tall.jpg", (900, 1600), taken="2019:12:09 10:00:00"); d.add("wide.jpg", (1600, 900))
    s = PhotoSync(d, str(cache)); s.sync()
    tall, wide = PhotoSync.local_name({"id": "tall_jpg"}), PhotoSync.local_name({"id": "wide_jpg"})
    assert s.meta(tall) == {"w": 607, "h": 1080, "taken": "2019-12-09", "fill": True}
    assert s.meta(wide) == {"w": 1600, "h": 900, "taken": None, "fill": False}
    fill = cache / ".fill" / tall
    with Image.open(fill) as f: assert f.size == (320, 180)      # tiny: the browser stretches it, nothing blurs live
    assert fill.stat().st_size < 20000 and not (cache / ".fill" / wide).exists()
    assert s.photos() == sorted([tall, wide])                   # the fill dir is not a photo
    del d.files["tall.jpg"]; s.sync()
    assert not fill.exists() and s.photos() == [wide]           # removed with its photo

def test_existing_cache_gets_metadata_without_redownload(tmp_path):
    d = ImgDrive(tmp_path); cache = tmp_path / "c"; d.add("tall.jpg", (900, 1600), drive_time="2018:12:09 08:00:00")
    s = PhotoSync(d, str(cache)); s.sync(); n = s.photos()[0]
    for k in ("w", "h", "taken", "fill"): s.manifest[n].pop(k)    # simulate a cache from before this change
    json.dump(s.manifest, open(s.manifest_path, "w")); shutil.rmtree(cache / ".fill")
    s2 = PhotoSync(d, str(cache)); d.downloads.clear(); s2.sync()
    assert d.downloads == [] and s2.meta(n) == {"w": 607, "h": 1080, "taken": "2018-12-09", "fill": True}
    assert (cache / ".fill" / n).exists()

def test_lost_fill_is_rebuilt(tmp_path):
    d = ImgDrive(tmp_path); d.add("tall.jpg", (900, 1600)); s = PhotoSync(d, str(tmp_path / "c")); s.sync()
    n = s.photos()[0]; os.remove(os.path.join(s.fill_dir, n)); s.sync()
    assert not s.has_fill(n); s.sync(); assert s.has_fill(n)

def test_exif_date_preferred_drive_time_fallback(tmp_path):
    d = ImgDrive(tmp_path); d.add("a.jpg", taken="2017:12:09 10:00:00", drive_time="2016:01:01 00:00:00")
    d.add("b.jpg", drive_time="2016:12:09 09:00:00"); d.add("c.jpg")
    s = PhotoSync(d, str(tmp_path / "c")); s.sync()
    got = {k: s.meta(PhotoSync.local_name({"id": k}))["taken"] for k in ("a_jpg", "b_jpg", "c_jpg")}
    assert got == {"a_jpg": "2017-12-09", "b_jpg": "2016-12-09", "c_jpg": None}

def test_downscale_returns_info(tmp_path):
    src = tmp_path / "x.jpg"; img(src, (4000, 3000), "2015:06:01 12:00:00")
    assert downscale(str(src), str(tmp_path / "o.jpg")) == {"w": 1440, "h": 1080, "taken": "2015-06-01"}

# ---------- 12. on this day ----------
def test_on_this_day_selection(tmp_path):
    d = ImgDrive(tmp_path)
    d.add("y2019.jpg", taken="2019:12:09 10:00:00"); d.add("y2015.jpg", taken="2015:12:09 10:00:00")
    d.add("thisyear.jpg", taken="2026:12:09 10:00:00"); d.add("otherday.jpg", taken="2019:12:10 10:00:00"); d.add("undated.jpg")
    s = PhotoSync(d, str(tmp_path / "c")); s.sync()
    names = s.on_this_day(dt.date(2026, 12, 9))
    assert names == [PhotoSync.local_name({"id": "y2015_jpg"}), PhotoSync.local_name({"id": "y2019_jpg"})]
    assert s.on_this_day(dt.date(2026, 7, 4)) == []

# ---------- app: photos API, hide/favorite ----------
def _app(tmp_path, drive=None, pin="", cal=None, cals=None):
    cfgp = tmp_path / "config.local.yaml"; cfgp.write_text("mock: true\n")
    cfg = load_config(str(cfgp)); cfg["mock"] = True; cfg["drive"]["cache_dir"] = str(tmp_path / "c"); cfg["settings"]["pin"] = pin
    if cals is not None: cfg["calendar"]["calendars"] = cals
    app = create_app(cfg, drive=drive, calendar=cal or FakeCal(), start_background=False, screen_runner=lambda m: None,
                     config_path=str(cfgp), weather_fn=lambda: {"temp": 1, "code": 0, "high": 2, "low": 0, "forecast": []})
    return app, app.test_client(), cfg

def _drive(tmp_path):
    d = ImgDrive(tmp_path); today = dt.datetime.now(TZ).date()
    d.add("old.jpg", (900, 1600), taken=f"{today.year - 7}:{today:%m:%d} 09:00:00")
    d.add("p2.jpg", (900, 1600)); d.add("wide.jpg", (1600, 900))
    return d

def test_photos_api_meta_options_and_on_this_day(tmp_path):
    _, c, _ = _app(tmp_path, _drive(tmp_path)); p = c.get("/api/photos").get_json()
    old = PhotoSync.local_name({"id": "old_jpg"}); wide = PhotoSync.local_name({"id": "wide_jpg"})
    assert len(p["photos"]) == 3 and p["on_this_day"] == [old]
    assert p["meta"][old]["fill"] is True and p["meta"][wide]["fill"] is False
    assert p["options"] == {"shuffle": True, "favorite_weight": 3, "pair_portraits": True, "blur_fill": True, "on_this_day_every": 8}
    assert c.get("/photos/fill/" + old).status_code == 200 and c.get("/photos/fill/" + wide).status_code == 404
    assert c.get("/photos/fill/..%2f.prefs.json").status_code == 404

def test_hide_favorite_persist_across_restart_and_sync(tmp_path):
    d = _drive(tmp_path); _, c, _ = _app(tmp_path, d)
    names = c.get("/api/photos").get_json()["photos"]; a, b = names[0], names[1]
    rev0 = c.get("/api/status").get_json()["prefs_rev"]
    assert c.post("/api/showing", json={"names": [a]}).status_code == 200
    st = c.get("/api/photo-prefs").get_json(); assert [x["name"] for x in st["showing"]] == [a]
    seq0 = c.get("/api/status").get_json()["control"]["seq"]
    r = c.post("/api/photo-prefs", json={"action": "hide", "name": a}).get_json()
    assert [x["name"] for x in r["hidden"]] == [a] and r["showing"] == []
    s = c.get("/api/status").get_json()
    assert s["control"]["seq"] == seq0 + 1 and s["control"]["action"] == "next" and s["prefs_rev"] != rev0   # skipped now
    c.post("/api/photo-prefs", json={"action": "favorite", "name": b})
    p = c.get("/api/photos").get_json(); assert a not in p["photos"] and p["favorites"] == [b] and p["hidden_count"] == 1
    assert c.get("/photos/" + a).status_code == 200                # still served for the restore list
    assert os.path.exists(tmp_path / "c" / ".prefs.json")
    # restart: a new app over the same cache keeps both; a sync doesn't drop them
    app2, c2, _ = _app(tmp_path, d); app2.config["photos"].sync()
    p = c2.get("/api/photos").get_json(); assert a not in p["photos"] and p["favorites"] == [b]
    assert c2.post("/api/photo-prefs", json={"action": "unhide", "name": a}).status_code == 200
    assert a in c2.get("/api/photos").get_json()["photos"]
    assert c2.post("/api/photo-prefs", json={"action": "unhide", "name": a}).status_code == 404
    assert c2.post("/api/photo-prefs", json={"action": "unfavorite", "name": b}).status_code == 200
    assert c2.get("/api/photos").get_json()["favorites"] == []

def test_photo_prefs_validation_lan_and_pin(tmp_path):
    _, c, _ = _app(tmp_path, _drive(tmp_path), pin="4321")
    n = c.get("/api/photos").get_json()["photos"][0]
    assert c.post("/api/photo-prefs", json={"action": "hide", "name": n}).status_code == 401
    assert c.post("/api/photo-prefs", json={"action": "hide", "name": n, "pin": "4321"}).status_code == 200
    assert c.post("/api/photo-prefs", json={"action": "delete", "name": n, "pin": "4321"}).status_code == 400
    assert c.post("/api/photo-prefs", json={"action": "hide", "name": "nope.jpg", "pin": "4321"}).status_code == 404
    assert c.post("/api/photo-prefs", json={"action": "hide", "pin": "4321"}).status_code == 400
    assert c.post("/api/showing", json={"names": [n]}).status_code == 200          # the kiosk has no PIN
    assert c.post("/api/showing", json={"names": "x"}).status_code == 400
    assert c.post("/api/showing", json={"names": ["bogus.jpg"]}).status_code == 200
    assert c.get("/api/photo-prefs").get_json()["showing"] == []                  # unknown names ignored
    pub = {"REMOTE_ADDR": "8.8.8.8"}
    assert c.get("/api/photo-prefs", environ_base=pub).status_code == 403
    assert c.post("/api/photo-prefs", json={"action": "unhide", "name": n, "pin": "4321"}, environ_base=pub).status_code == 403
    assert c.post("/api/showing", json={"names": [n]}, environ_base=pub).status_code == 403

def test_prefs_file_corrupt_starts_empty(tmp_path):
    p = tmp_path / ".prefs.json"; p.write_text("{not json")
    pr = PhotoPrefs(str(p)); assert pr.hidden == {} and pr.favorite == {}
    pr.apply("hide", "x.jpg"); assert PhotoPrefs(str(p)).is_hidden("x.jpg")
    with pytest.raises(ValueError): pr.apply("nuke", "x.jpg")

def test_prefs_file_is_not_committed():
    out = subprocess.run(["git", "check-ignore", "cache/photos/.prefs.json", "cache/photos/.fill/x.jpg"], cwd=ROOT,
                         capture_output=True, text=True)
    assert out.returncode == 0 and len(out.stdout.split()) == 2

# ---------- 5. morning briefing ----------
def _cfg(enabled_night, on_at="06:00", off_at="00:00", minutes=15, briefing=True):
    return {"night": {"enabled": enabled_night, "on_at": on_at, "off_at": off_at}, "briefing": {"enabled": briefing, "minutes": minutes}}
def at(h, m, day=9): return dt.datetime(2026, 12, day, h, m, tzinfo=TZ)

@pytest.mark.parametrize("night", [False, True])
def test_briefing_at_on_at_with_or_without_night(night):
    c = _cfg(night)
    assert briefing_window(at(5, 59), c) == (False, None)
    assert briefing_window(at(6, 0), c) == (True, at(6, 15))
    assert briefing_window(at(6, 14), c)[0] is True and briefing_window(at(6, 15), c)[0] is False
    assert briefing_window(at(12, 0), c)[0] is False

def test_briefing_restart_mid_window_shows_the_rest():
    # the window is time-based, so an app restart at 06:05 shows it until 06:15; at 06:20 it doesn't come back
    assert briefing_window(at(6, 5), _cfg(False)) == (True, at(6, 15))
    assert briefing_window(at(6, 20), _cfg(False))[0] is False

def test_briefing_follows_a_late_wake_and_not_during_night():
    c = _cfg(True)
    assert briefing_window(at(6, 30), c, woke_at=at(6, 27)) == (True, at(6, 42))
    assert briefing_window(at(6, 30), c, woke_at=at(6, 27, day=8))[0] is False     # yesterday's wake doesn't count
    assert briefing_window(at(3, 0), c, manual_at=at(2, 59))[0] is False          # screen is off for the night
    assert briefing_window(at(3, 0), _cfg(False), manual_at=at(2, 59))[0] is True

def test_briefing_manual_dismissed_disabled_and_minutes():
    assert briefing_window(at(14, 1), _cfg(False), manual_at=at(14, 0)) == (True, at(14, 15))
    assert briefing_window(at(6, 5), _cfg(False), dismissed_until=at(6, 15))[0] is False
    assert briefing_window(at(6, 5), _cfg(False, briefing=False))[0] is False
    assert briefing_window(at(6, 5), _cfg(False, briefing=False), manual_at=at(6, 4))[0] is True
    assert briefing_window(at(6, 25), _cfg(False, minutes=30)) == (True, at(6, 30))
    assert briefing_window(at(6, 2), _cfg(False, minutes="junk")) == (True, at(6, 15))
    assert briefing_window(at(6, 0), _cfg(False, minutes=0)) == (True, at(6, 1))

def test_screen_controller_records_wake_only_from_off():
    cfg = {"night": {"enabled": True, "off_at": "00:00", "on_at": "06:00", "control_display": True}}
    sc = ScreenController(lambda: cfg, TZ, runner=lambda m: None)
    sc.tick(at(9, 0)); assert sc.woke_at is None                 # app start in the day: not a wake
    sc.tick(at(1, 0)); sc.tick(at(6, 0, day=10)); assert sc.woke_at == at(6, 0, day=10)
    def boom(m): raise TimeoutError("hung")
    sc2 = ScreenController(lambda: cfg, TZ, runner=lambda m: None); sc2.tick(at(1, 0)); sc2.runner = boom
    sc2.tick(at(6, 0)); assert sc2.woke_at is None              # failed wake isn't a wake; the retry that works is

def test_briefing_status_manual_and_dismissed_by_control(tmp_path):
    _, c, cfg = _app(tmp_path, _drive(tmp_path))
    now = dt.datetime.now(TZ); cfg["night"].update(enabled=False, on_at=(now + dt.timedelta(hours=3)).strftime("%H:%M"))
    if cfg["night"]["on_at"] == cfg["night"]["off_at"]: cfg["night"]["off_at"] = "00:01"
    assert c.get("/api/status").get_json()["briefing"]["active"] is False
    c.post("/api/control", json={"action": "briefing"})
    b = c.get("/api/status").get_json()["briefing"]; assert b["active"] is True and b["until"]
    c.post("/api/control", json={"action": "next"})
    assert c.get("/api/status").get_json()["briefing"]["active"] is False
    assert cfg["night"]["enabled"] is False                          # never touched by the briefing

def test_briefing_config_defaults_and_coercion(tmp_path):
    cfg = load_config("/nonexistent")
    assert cfg["briefing"] == {"enabled": True, "minutes": 15}
    p = tmp_path / "c.yaml"; p.write_text("briefing:\n  minutes: '20'\nslideshow:\n  favorite_weight: '2'\n")
    c = load_config(str(p)); assert c["briefing"]["minutes"] == 20 and c["slideshow"]["favorite_weight"] == 2

# ---------- 3. legend ----------
def test_calendar_names_configured_from_calendar_or_fallback():
    cals = [{"id": "a@x", "name": "Family", "color": "#111111"}, {"id": "b@x", "name": None, "color": "#222222"},
            {"id": "c@x", "name": None, "color": "#333333"}]
    s = CalendarService(FakeCal(names={"b@x": "Connor"}), cals, "America/Chicago"); s.refresh()
    assert s.legend() == [{"name": "Family", "color": "#111111"}, {"name": "Connor", "color": "#222222"},
                          {"name": "Calendar 3", "color": "#333333"}]
    class NoNames:   # mock/other clients without calendar_name
        def list_events(self, *a): return []
    s2 = CalendarService(NoNames(), ["only-id@x"], "America/Chicago"); s2.refresh()
    assert s2.legend() == [{"name": "Calendar 1", "color": "#4a90e2"}]

def test_config_calendar_name_none_when_missing(tmp_path):
    p = tmp_path / "c.yaml"; p.write_text("calendar:\n  calendars:\n    - id: x\n    - id: y\n      name: Work\n")
    assert [c["name"] for c in calendars(load_config(str(p)))] == [None, "Work"]

def test_events_api_legend_has_no_ids(tmp_path):
    _, c, _ = _app(tmp_path, _drive(tmp_path), cals=[{"id": "secret@x", "name": "Family", "color": "#123456"}])
    e = c.get("/api/events").get_json(); assert e["legend"] == [{"name": "Family", "color": "#123456"}]

# ---------- front-end wiring ----------
def test_frontend_wiring():
    html = open(os.path.join(STATIC, "index.html")).read()
    assert html.index("playlist.js") < html.index("app.js") and 'id="legend"' in html and 'id="brief"' in html
    css = open(os.path.join(STATIC, "style.css")).read()
    assert "#brief:not(.hidden)~#hud{display:none}" in css and ".nowline" in css
    assert "filter:" not in css and "backdrop-filter" not in css      # no live blur on the Pi
    js = open(os.path.join(STATIC, "app.js")).read()
    for s in ("Playlist.build(", "Layout.nowTop(", "fitMonth()", "/api/showing", "renderLegend()", "setBrief("):
        assert s in js
    st = open(os.path.join(STATIC, "settings.html")).read()
    assert "/api/photo-prefs" in st and "unhide" in st and "ctl('briefing')" in st

# ---------- JS: playlist + now line (node) ----------
def js(expr):
    code = ("const P=require(process.argv[1]+'/playlist.js'),L=require(process.argv[1]+'/layout.js');"
            "let seed=42;const rand=()=>{seed=(seed*16807)%2147483647;return seed/2147483647};"
            f"console.log(JSON.stringify(({expr})))")
    return json.loads(subprocess.run(["node", "-e", code, STATIC], capture_output=True, text=True, check=True).stdout)

@node
def test_shuffle_is_a_permutation_and_reshuffles():
    r = js("[P.build(['a','b','c','d','e'],{shuffle:true,rand}),P.build(['a','b','c','d','e'],{shuffle:true,rand}),"
           "P.build(['a','b','c'],{shuffle:false,favorites:['a'],weight:3})]")
    assert sorted(r[0]) == list("abcde") and sorted(r[1]) == list("abcde") and r[0] != r[1]
    assert r[2] == ["a", "b", "c"]                                   # shuffle off: folder order, unchanged

@node
def test_favorites_weighted_and_no_repeats_across_loops():
    r = js("(()=>{let bad=0,favs=0,tot=0,last;for(let i=0;i<500;i++){const a=P.build(['a','b','c','d'],{shuffle:true,favorites:['a'],weight:3,rand,avoidFirst:last});"
           "if(a[0]===last)bad++;for(let k=1;k<a.length;k++)if(a[k]===a[k-1])bad++;favs+=a.filter(x=>x==='a').length;tot+=a.length;last=a[a.length-1]}"
           "return {bad,favs,tot}})()")
    assert r["bad"] == 0 and r["favs"] == 1500 and r["tot"] == 3000   # 3 of 6 slots per loop, never back to back

@node
def test_unavoidable_repeat_still_returns_everything():
    assert js("P.build(['a'],{shuffle:true,favorites:['a'],weight:3,rand,avoidFirst:'a'})") == ["a", "a", "a"]

@node
def test_on_this_day_label_and_pairing():
    r = js("[P.onThisDay('2019-12-09','2026-12-09'),P.onThisDay('2026-12-09','2026-12-09'),P.onThisDay('2019-12-10','2026-12-09'),"
           "P.onThisDay(null,'2026-12-09'),P.portrait({w:608,h:1080}),P.portrait({w:1920,h:1080}),P.portrait({}),"
           "P.partner(['x','w','p'],1,'x',{x:{w:6,h:10},w:{w:10,h:6},p:{w:6,h:10}},3),"
           "P.partner(['x','w','w','w','p'],1,'x',{x:{w:6,h:10},w:{w:10,h:6},p:{w:6,h:10}},3),"
           "P.partner(['x','m'],1,'x',{x:{w:6,h:10},m:{w:6,h:10}},3,n=>n==='m'?'On this day in 2019':'')]")
    assert r == ["On this day in 2019", "", "", "", True, False, False, 2, -1, -1]

@node
def test_now_line_position_and_hidden_outside_range():
    r = js("[L.nowTop(9*60,360,1320),L.nowTop(360,360,1320),L.nowTop(1320,360,1320),L.nowTop(5*60,360,1320),"
           "L.nowTop(23*60,360,1320),L.nowTop(23*60,360,1440),L.nowTop(300,300,1320),L.nowTop(600,600,600)]")
    assert r[0] == pytest.approx(180 / 960 * 100) and r[1] == 0 and r[2] == 100
    assert r[3] is None and r[4] is None                              # 5 AM / 11 PM outside 6 AM-10 PM: hidden
    assert r[5] == pytest.approx((1380 - 360) / 1080 * 100) and r[6] == 0 and r[7] is None   # range widened by events
