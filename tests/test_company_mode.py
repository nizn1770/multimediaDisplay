"""Company mode: photos only until local midnight (server state, API, restart, midnight flip, briefing/controls, front-end rules)."""
import datetime as dt, json, os, shutil, subprocess, pytest
from zoneinfo import ZoneInfo
from app.config import load_config
from app.services import CompanyMode
from app.server import create_app
from tests.test_display_ideas import ImgDrive, FakeCal

ROOT = os.path.join(os.path.dirname(__file__), "..")
STATIC = os.path.join(ROOT, "app", "static")
TZ = ZoneInfo("America/Chicago")
node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
PUB = {"REMOTE_ADDR": "8.8.8.8"}

class Clock:
    def __init__(self, y=2026, mo=12, d=9, h=20, mi=0): self.t = dt.datetime(y, mo, d, h, mi, tzinfo=TZ)
    def __call__(self): return self.t
    def set(self, *a, **k): self.t = dt.datetime(*a, tzinfo=TZ, **k)
    def add(self, **k): self.t = (self.t.astimezone(dt.timezone.utc) + dt.timedelta(**k)).astimezone(TZ)

def _app(tmp_path, clock, pin="", cache=None):
    cfgp = tmp_path / "config.local.yaml"; cfgp.write_text("mock: true\n")
    cfg = load_config(str(cfgp)); cfg["mock"] = True; cfg["drive"]["cache_dir"] = str(cache or tmp_path / "c"); cfg["settings"]["pin"] = pin
    cfg["night"]["enabled"] = False
    d = ImgDrive(tmp_path); d.add("a.jpg"); d.add("b.jpg")
    app = create_app(cfg, drive=d, calendar=FakeCal(), start_background=False, screen_runner=lambda m: None, config_path=str(cfgp),
                     weather_fn=lambda: {"temp": 1, "code": 0, "high": 2, "low": 0, "forecast": []}, company_clock=clock)
    return app, app.test_client(), cfg

def company(c): return c.get("/api/status").get_json()["company"]

# ---------- server: on/off, LAN, PIN ----------
def test_off_by_default_then_on_off_via_api(tmp_path):
    ck = Clock(); _, c, _ = _app(tmp_path, ck)
    assert company(c) == {"active": False, "since": None, "ends_at": None}
    r = c.post("/api/company", json={"on": True}); assert r.status_code == 200 and r.get_json()["active"] is True
    s = company(c); assert s["active"] and s["ends_at"].startswith("2026-12-10T00:00:00") and s["since"].startswith("2026-12-09T20:00")
    assert c.get("/api/company").get_json()["active"] is True
    assert c.post("/api/company", json={"on": False}).get_json()["active"] is False
    assert company(c)["active"] is False

def test_on_is_idempotent_and_keeps_since(tmp_path):
    ck = Clock(); _, c, _ = _app(tmp_path, ck)
    c.post("/api/company", json={"on": True}); first = company(c)["since"]; ck.add(minutes=30)
    c.post("/api/company", json={"on": True}); assert company(c)["since"] == first

@pytest.mark.parametrize("bad", [None, "yes", 1, 0, "true", [], {}])
def test_rejects_non_boolean(tmp_path, bad):
    _, c, _ = _app(tmp_path, Clock())
    assert c.post("/api/company", json={"on": bad}).status_code == 400
    assert c.post("/api/company", json={}).status_code == 400
    assert company(c)["active"] is False

def test_lan_only_and_pin(tmp_path):
    _, c, _ = _app(tmp_path, Clock(), pin="4321")
    assert c.post("/api/company", json={"on": True}).status_code == 401                       # PIN required
    assert c.post("/api/company", json={"on": True, "pin": "0000"}).status_code == 401
    assert company(c)["active"] is False
    assert c.post("/api/company", json={"on": True}, headers={"X-PIN": "4321"}).status_code == 200   # header form like other writes
    assert c.post("/api/company", json={"on": False, "pin": "4321"}, environ_base=PUB).status_code == 403   # not from the internet
    assert c.get("/api/company", environ_base=PUB).status_code == 403
    assert company(c)["active"] is True                                                        # blocked request changed nothing
    assert c.post("/api/company", json={"on": False, "pin": "4321"}).status_code == 200
    assert c.get("/api/company").status_code == 200                                            # read needs no PIN

# ---------- midnight, restart, corrupt file ----------
def test_turns_itself_off_at_local_midnight(tmp_path):
    ck = Clock(h=23, mi=58); _, c, _ = _app(tmp_path, ck)
    c.post("/api/company", json={"on": True})
    ck.set(2026, 12, 9, 23, 59, 59); assert company(c)["active"] is True
    ck.set(2026, 12, 10, 0, 0, 0); s = company(c); assert s["active"] is False and s["ends_at"] is None
    assert not os.path.exists(tmp_path / "c" / ".company.json")                # expired state is cleaned up
    ck.set(2026, 12, 10, 6, 0); assert company(c)["active"] is False           # still off in the morning

def test_enabled_just_after_midnight_lasts_until_next_midnight(tmp_path):
    ck = Clock(h=0, mi=1); _, c, _ = _app(tmp_path, ck)
    c.post("/api/company", json={"on": True}); assert company(c)["ends_at"].startswith("2026-12-10T00:00:00")
    ck.set(2026, 12, 9, 23, 59); assert company(c)["active"] is True
    ck.set(2026, 12, 10, 0, 0); assert company(c)["active"] is False

def test_midnight_is_local_not_utc(tmp_path):
    ck = Clock(h=17); _, c, _ = _app(tmp_path, ck)            # 17:00 CST = 23:00 UTC
    c.post("/api/company", json={"on": True})
    ck.set(2026, 12, 9, 18, 30); assert company(c)["active"] is True          # past midnight UTC, still the same Chicago day
    ck.set(2026, 12, 10, 0, 5); assert company(c)["active"] is False

def test_dst_days_end_at_local_midnight():
    # spring-forward day 2026-03-08 and fall-back day 2026-11-01
    ck = Clock(2026, 3, 8, 20); cm = CompanyMode("/nonexistent/dir/x.json", TZ, ck); cm.set(True)
    assert cm.active() and cm.ends_at() == dt.datetime(2026, 3, 9, 0, 0, tzinfo=TZ)
    ck.set(2026, 3, 9, 0, 0); assert not cm.active()
    ck = Clock(2026, 11, 1, 20); cm = CompanyMode("/nonexistent/dir/x.json", TZ, ck); cm.set(True)
    assert cm.ends_at() == dt.datetime(2026, 11, 2, 0, 0, tzinfo=TZ)

def test_survives_restart_same_day_not_next_day(tmp_path):
    ck = Clock(); _, c, _ = _app(tmp_path, ck); c.post("/api/company", json={"on": True})
    ck.set(2026, 12, 9, 22, 30)
    _, c2, _ = _app(tmp_path, ck); assert company(c2)["active"] is True               # restarted the same evening
    ck.set(2026, 12, 10, 7, 0)
    _, c3, _ = _app(tmp_path, ck); assert company(c3)["active"] is False              # restarted next morning
    _, c4, _ = _app(tmp_path, ck); assert company(c4)["active"] is False

def test_off_persists_across_restart(tmp_path):
    ck = Clock(); _, c, _ = _app(tmp_path, ck); c.post("/api/company", json={"on": True}); c.post("/api/company", json={"on": False})
    _, c2, _ = _app(tmp_path, ck); assert company(c2)["active"] is False

@pytest.mark.parametrize("raw", ["", "{not json", "[]", "null", "42", '{"date": 5}', '{"date": "yesterday"}', '{"since": "x"}', '{"date": null}',
                                 '{"date": "2026-13-45"}', b"\xff\xfe\x00bad"])
def test_corrupt_or_odd_state_file_means_off_and_still_works(tmp_path, raw):
    cache = tmp_path / "c"; cache.mkdir()
    (cache / ".company.json").write_bytes(raw if isinstance(raw, bytes) else raw.encode())
    _, c, _ = _app(tmp_path, Clock()); assert company(c)["active"] is False
    assert c.post("/api/company", json={"on": True}).status_code == 200 and company(c)["active"] is True
    assert json.load(open(cache / ".company.json"))["date"] == "2026-12-09"            # file repaired

def test_stored_date_in_the_future_is_inactive_but_kept(tmp_path):      # Pi booted with a stale clock before NTP
    cache = tmp_path / "c"; cache.mkdir(); (cache / ".company.json").write_text('{"date": "2026-12-09", "since": "x"}')
    ck = Clock(2026, 12, 3, 12); cm = CompanyMode(str(cache / ".company.json"), TZ, ck)
    assert not cm.active() and os.path.exists(cache / ".company.json")
    ck.set(2026, 12, 9, 21); assert cm.active()                                         # clock fixed: same day again

def test_state_file_in_cache_dot_file_and_not_in_prefs(tmp_path):
    ck = Clock(); app, c, _ = _app(tmp_path, ck); c.post("/api/company", json={"on": True})
    assert os.path.exists(tmp_path / "c" / ".company.json")
    prefs = tmp_path / "c" / ".prefs.json"
    assert "date" not in (json.load(open(prefs)) if prefs.exists() else {})
    c.post("/api/photo-prefs", json={"action": "favorite", "name": next(iter(app.config["photos"].photos()))})
    assert company(c)["active"] is True                                                # photo prefs writes don't clobber it
    assert c.get("/api/photos").get_json()["photos"]                                   # photos still served (nothing hidden by company mode)

def test_unwritable_state_dir_still_turns_on_in_memory(tmp_path):
    blocker = tmp_path / "blocker"; blocker.write_text("x")
    cm = CompanyMode(str(blocker / "sub" / ".company.json"), TZ, Clock()); cm.set(True)
    assert cm.active()

def test_naive_clock_treated_as_local(tmp_path):
    cm = CompanyMode(str(tmp_path / "s.json"), TZ, lambda: dt.datetime(2026, 12, 9, 20, 0)); cm.set(True)
    assert cm.active() and cm.state()["ends_at"].startswith("2026-12-10T00:00:00")

# ---------- briefing + phone controls ----------
def _briefing_near_now(cfg):   # make the scheduled briefing start a minute ago so it is active for real
    on_at = (dt.datetime.now(TZ) - dt.timedelta(minutes=1)).strftime("%H:%M")
    cfg["night"].update(on_at=on_at, off_at="03:33", enabled=False)

def test_briefing_hidden_while_company_on_and_returns_after(tmp_path):
    ck = Clock(); _, c, cfg = _app(tmp_path, ck); _briefing_near_now(cfg)
    assert c.get("/api/status").get_json()["briefing"]["active"] is True               # normal: scheduled briefing running
    c.post("/api/company", json={"on": True})
    b = c.get("/api/status").get_json()["briefing"]; assert b == {"active": False, "until": None}      # turning on ends it
    c.post("/api/company", json={"on": False})
    assert c.get("/api/status").get_json()["briefing"]["active"] is False               # and it does not pop back up after it was ended

def test_briefing_not_started_by_wake_or_schedule_while_company_on(tmp_path):
    ck = Clock(); _, c, cfg = _app(tmp_path, ck)
    c.post("/api/company", json={"on": True}); _briefing_near_now(cfg)                  # the scheduled time arrives while company mode is on
    assert c.get("/api/status").get_json()["briefing"]["active"] is False
    c.post("/api/company", json={"on": False})                                          # off again inside the window: briefing runs normally
    assert c.get("/api/status").get_json()["briefing"]["active"] is True

def test_manual_briefing_week_month_refused_while_on_others_allowed(tmp_path):
    _, c, _ = _app(tmp_path, Clock()); c.post("/api/company", json={"on": True})
    seq0 = c.get("/api/status").get_json()["control"]["seq"]
    for a in ("briefing", "week", "month"):
        r = c.post("/api/control", json={"action": a}); assert r.status_code == 409 and "Company mode" in r.get_json()["error"]
    st = c.get("/api/status").get_json(); assert st["control"]["seq"] == seq0 and st["briefing"]["active"] is False
    for a in ("next", "prev", "pause", "resume", "photos"): assert c.post("/api/control", json={"action": a}).status_code == 200
    c.post("/api/company", json={"on": False})
    for a in ("week", "month", "briefing"): assert c.post("/api/control", json={"action": a}).status_code == 200
    assert c.get("/api/status").get_json()["briefing"]["active"] is True

def test_controls_work_again_after_midnight(tmp_path):
    ck = Clock(); _, c, _ = _app(tmp_path, ck); c.post("/api/company", json={"on": True})
    assert c.post("/api/control", json={"action": "week"}).status_code == 409
    ck.set(2026, 12, 10, 0, 1)
    assert c.post("/api/control", json={"action": "week"}).status_code == 200

def test_night_settings_untouched(tmp_path):
    _, c, cfg = _app(tmp_path, Clock()); before = json.dumps(cfg["night"], sort_keys=True); text = open(tmp_path / "config.local.yaml").read()
    c.post("/api/company", json={"on": True}); c.post("/api/company", json={"on": False})
    assert json.dumps(cfg["night"], sort_keys=True) == before and open(tmp_path / "config.local.yaml").read() == text
    assert c.get("/api/status").get_json()["night"] is False

def test_cli_company_command_and_usage(tmp_path, monkeypatch):
    from app import cli
    calls = []
    monkeypatch.setattr(cli, "api", lambda path, body=None: calls.append((path, body)) or {"ok": True, "active": body["on"]})
    monkeypatch.setenv("PITV_PIN", "7")
    assert cli.main(["control", "company", "on"]) == 0 and calls[-1] == ("/api/company", {"on": True, "pin": "7"})
    assert cli.main(["control", "company", "off"]) == 0 and calls[-1][1]["on"] is False
    n = len(calls); assert cli.main(["control", "company", "maybe"]) == 2 and len(calls) == n   # bad arg: usage, no request
    assert "control company on|off" in cli.USAGE

# ---------- front-end ----------
def test_frontend_wiring():
    html = open(os.path.join(STATIC, "index.html")).read()
    assert html.index("company.js") < html.index("app.js")
    js = open(os.path.join(STATIC, "app.js")).read()
    for s in ("setCompany(d.company)", "Company.nextKind(photoCount,S.company)", "Company.expired(S.companyEnd", "Company.blocksControl("):
        assert s in js
    assert "body.company #agenda" in open(os.path.join(STATIC, "style.css")).read()
    st = open(os.path.join(STATIC, "settings.html")).read()
    assert "/api/company" in st and "turns off automatically at midnight tonight" in st
    assert st.index("Company mode") > st.index("ctl('briefing')") and st.index("id=\"company\"") < st.index("Photo on the TV now")   # right after the display controls
    assert st.count("<button data-cal") == 3

def cjs(expr):
    code = f"const C=require(process.argv[1]+'/company.js');console.log(JSON.stringify(({expr})))"
    return json.loads(subprocess.run(["node", "-e", code, STATIC], capture_output=True, text=True, check=True).stdout)

@node
def test_rotation_never_picks_calendar_in_company_mode():
    assert cjs("[0,3,7,8,9,50,1000].map(n=>C.nextKind(n,true))") == ["photo"] * 7
    assert cjs("[0,7,8,9].map(n=>C.nextKind(n,false))") == ["photo", "photo", "calendar", "calendar"]      # normal rotation unchanged
    # simulate 500 steps of the real loop: calendar views appear only when company mode is off
    r = cjs("""(()=>{let pc=0,cal=0,calCo=0;for(let i=0;i<500;i++){const co=i>=100&&i<300;if(C.nextKind(pc,co)==='photo')pc++;else{pc=0;co?calCo++:cal++}}return {cal,calCo}})()""")
    assert r["calCo"] == 0 and r["cal"] > 10

@node
def test_status_parsing_and_expiry():
    f = lambda c, now: cjs(f"C.fromStatus({json.dumps(c)},{now})")
    end = int(dt.datetime(2026, 12, 10, 0, 0, tzinfo=TZ).timestamp() * 1000)
    c = {"active": True, "ends_at": "2026-12-10T00:00:00-06:00"}
    assert f(c, end - 1000) == {"on": True, "endsMs": end}
    assert f(c, end) == {"on": False, "endsMs": 0} and f(c, end + 5000)["on"] is False       # stale "active" after midnight = off
    for bad in (None, {}, {"active": False}, {"active": True}, {"active": True, "ends_at": "nope"}, {"active": True, "ends_at": None}):
        assert f(bad, 0) == {"on": False, "endsMs": 0}
    assert cjs(f"[C.expired({end},{end - 1}),C.expired({end},{end}),C.expired(0,{end}),C.expired(null,5)]") == [False, True, False, False]

@node
def test_controls_that_show_calendar_are_blocked_only_in_company_mode():
    assert cjs("['week','month','briefing','next','photos','prev','pause','resume'].map(a=>C.blocksControl(a,true))") == [True] * 3 + [False] * 5
    assert cjs("['week','month','briefing'].map(a=>C.blocksControl(a,false))") == [False] * 3

# ---------- QA should-fix follow-ups ----------
import tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def test_tmp_file_removed_when_write_fails(tmp_path, monkeypatch):
    cm = CompanyMode(str(tmp_path / ".company.json"), TZ, Clock())
    def boom(*a, **k): raise OSError("disk full")
    monkeypatch.setattr(os, "replace", boom)
    cm.set(True)                                                   # logged, not raised; on in memory
    assert cm.active() and not os.path.exists(str(tmp_path / ".company.json.tmp"))
    monkeypatch.undo()
    cm.set(True); assert os.path.exists(str(tmp_path / ".company.json")) and not os.path.exists(str(tmp_path / ".company.json.tmp"))

def test_state_file_opened_with_context_manager():
    src = open(os.path.join(ROOT, "app", "services.py")).read()
    body = src[src.index("class CompanyMode"):src.index("def briefing_window")]
    assert "json.load(open(path))" not in body and "with open(path) as fh" in body

def test_display_pending_class_and_setcompany_hides_calendar_even_during_briefing():
    html = open(os.path.join(STATIC, "index.html")).read()
    assert '<body class="status-pending">' in html
    assert "body.status-pending #agenda" in open(os.path.join(STATIC, "style.css")).read()
    js = open(os.path.join(STATIC, "app.js")).read()
    assert "if(!first&&r.on){$('calendar').classList.add('hidden')" in js          # no !S.briefOn guard any more
    assert "r.on&&!S.briefOn){$('calendar')" not in js

def test_settings_company_error_and_retry_wiring():
    st = open(os.path.join(STATIC, "settings.html")).read()
    assert "companyError()" in st and "Tap Retry" in st and "if(companyRetry)" in st

# ---- headless browser checks (Playwright + Chrome). Skipped when either is missing. ----
def _browser_ok():
    try:
        import playwright.sync_api  # noqa
    except ImportError: return False
    return os.path.exists("/opt/google/chrome/chrome")
browser = pytest.mark.skipif(not _browser_ok(), reason="playwright/chrome not installed")

class _Proxy(BaseHTTPRequestHandler):
    """Forwards to the Flask test app; can hold back /api/status (delay) to reproduce a slow first status reply, or fail GET /api/company."""
    delay = 0; fail_company = False; app = None
    def log_message(self, *a): pass
    def _do(self):
        n = int(self.headers.get("Content-Length") or 0); data = self.rfile.read(n) if n else None
        if self.path.startswith("/api/status") and _Proxy.delay: time.sleep(_Proxy.delay)
        if self.path.startswith("/api/company") and self.command == "GET" and _Proxy.fail_company:
            self.send_response(500); self.end_headers(); self.wfile.write(b"{}"); return
        r = _Proxy.app.test_client().open(self.path, method=self.command, data=data, headers={"Content-Type": self.headers.get("Content-Type", "")})
        self.send_response(r.status_code); self.send_header("Content-Type", r.content_type); self.end_headers(); self.wfile.write(r.data)
    do_GET = do_POST = _do

@pytest.fixture
def site(tmp_path):
    app, c, cfg = _app(tmp_path, Clock())
    _Proxy.app, _Proxy.delay, _Proxy.fail_company = app, 0, False
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Proxy); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", c
    srv.shutdown()

import time
def _post(base, path, body):
    import urllib.request
    return json.load(urllib.request.urlopen(urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})))

def _page(p):
    b = p.chromium.launch(executable_path="/opt/google/chrome/chrome", args=["--no-sandbox"])
    return b, b.new_page(viewport={"width": 1280, "height": 720})

@browser
def test_headless_company_on_during_briefing_hides_the_week_view(site):
    from playwright.sync_api import sync_playwright
    base, _ = site
    with sync_playwright() as p:
        b, pg = _page(p); pg.goto(base + "/"); pg.wait_for_timeout(2500)
        _post(base, "/api/control", {"action": "week"}); pg.wait_for_timeout(5500)        # week view, 60 s timer
        assert pg.evaluate("!$('calendar').classList.contains('hidden')")
        _post(base, "/api/control", {"action": "briefing"}); pg.wait_for_timeout(5500)     # briefing over it
        assert pg.evaluate("S.briefOn")
        _post(base, "/api/company", {"on": True})
        pg.wait_for_function("$('calendar').classList.contains('hidden')", timeout=8000)   # hidden within one 5 s status poll (+margin)
        pg.wait_for_timeout(6000)                                                          # and it stays hidden afterwards
        assert pg.evaluate("$('calendar').classList.contains('hidden')") and pg.evaluate("S.company")
        b.close()

@browser
@pytest.mark.parametrize("company_on", [True, False])
def test_headless_no_agenda_or_sync_flash_before_first_status(site, company_on):
    from playwright.sync_api import sync_playwright
    base, _ = site
    if company_on: _post(base, "/api/company", {"on": True})
    _Proxy.delay = 8                                               # /api/status answers 8 s after the page asked
    vis = "[getComputedStyle($('agenda')).display,getComputedStyle($('sync')).display,getComputedStyle($('err')).display]"
    with sync_playwright() as p:
        b, pg = _page(p); pg.goto(base + "/", wait_until="domcontentloaded")
        pg.wait_for_function("$('agenda').children.length>0 || $('sync').textContent.length>0", timeout=6000)   # events arrived, status has not
        assert pg.evaluate("!S.companyKnown")
        assert pg.evaluate(vis) == ["none", "none", "none"]        # nothing calendar-ish while unknown
        pg.wait_for_function("S.companyKnown", timeout=15000)
        pg.wait_for_timeout(300)
        want = ["none"] * 3 if company_on else None
        got = pg.evaluate(vis)
        if company_on: assert got == want
        else: assert "none" not in got                              # normal: agenda, sync and err lines are shown again
        assert "status-pending" not in pg.evaluate("document.body.className")
        b.close()

@browser
def test_headless_settings_company_error_and_retry(site):
    from playwright.sync_api import sync_playwright
    base, _ = site
    _Proxy.fail_company = True
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/opt/google/chrome/chrome", args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 390, "height": 844}); pg.goto(base + "/settings"); pg.wait_for_timeout(1500)
        assert "Couldn't check Company mode" in pg.evaluate("$('cstate').textContent")
        assert pg.evaluate("$('cbtn').textContent") == "Retry" and not pg.evaluate("$('cbtn').disabled")
        _Proxy.fail_company = False
        pg.click("#cbtn"); pg.wait_for_timeout(1000)               # retry re-reads the state, doesn't toggle it
        assert pg.evaluate("$('cstate').textContent").startswith("Company mode is off")
        assert pg.evaluate("$('cbtn').textContent") == "Turn on Company mode"
        b.close()
