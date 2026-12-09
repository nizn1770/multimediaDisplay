"""Week-view hour-grid layout (app/static/layout.js). The maths is pure JS, so it is run under node when available."""
import json, os, shutil, subprocess, pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
STATIC = os.path.join(ROOT, "app", "static")
node = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

def run_layout(days, opt=None):
    js = ("const L=require(process.argv[1]+'/layout.js');const a=JSON.parse(process.argv[2]);"
          "console.log(JSON.stringify(L.week(a.days,a.opt)))")
    out = subprocess.run(["node", "-e", js, STATIC, json.dumps({"days": days, "opt": opt or {}})],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)

def ev(id_, start, end=None, all_day=False, title="t"):
    return {"id": id_, "title": title, "all_day": all_day, "start": start, "end": end}

D = "2026-12-09"
def day(*events, key=D): return {"key": key, "events": list(events)}
def items(r, i=0): return {it["ev"]["id"]: it for it in r["days"][i]["items"]}

@node
def test_default_range_and_position():
    r = run_layout([day(ev("a", f"{D}T15:00:00-06:00", f"{D}T16:30:00-06:00"))])
    assert (r["startMin"], r["endMin"]) == (360, 1320)               # 6 AM - 10 PM
    a = items(r)["a"]
    assert a["top"] == pytest.approx((900 - 360) / 960 * 100) and a["height"] == pytest.approx(90 / 960 * 100)

@node
def test_range_extends_only_for_events_outside():
    early = run_layout([day(ev("a", f"{D}T05:15:00-06:00", f"{D}T06:30:00-06:00"))])
    assert early["startMin"] == 300 and early["endMin"] == 1320
    late = run_layout([day(ev("a", f"{D}T21:00:00-06:00", f"{D}T23:15:00-06:00"))])
    assert late["startMin"] == 360 and late["endMin"] == 1440

@node
def test_all_day_separate_and_not_in_range():
    r = run_layout([day(ev("d", "2026-12-09", "2026-12-10", all_day=True))])
    assert [e["id"] for e in r["days"][0]["allDay"]] == ["d"] and r["days"][0]["items"] == [] and r["startMin"] == 360

@node
def test_missing_zero_and_inverted_end_get_readable_minimum():
    r = run_layout([day(ev("n", f"{D}T10:00:00-06:00", None), ev("z", f"{D}T12:00:00-06:00", f"{D}T12:00:00-06:00"),
                        ev("i", f"{D}T14:00:00-06:00", f"{D}T13:00:00-06:00"), ev("s", f"{D}T16:00:00-06:00", f"{D}T16:05:00-06:00"))],
                   {"minMinutes": 30})
    for it in r["days"][0]["items"]: assert it["e"] - it["s"] == 30

@node
def test_overlaps_side_by_side_and_widen():
    r = run_layout([day(ev("a", f"{D}T10:00:00-06:00", f"{D}T11:00:00-06:00"), ev("b", f"{D}T10:30:00-06:00", f"{D}T11:30:00-06:00"),
                        ev("c", f"{D}T11:00:00-06:00", f"{D}T12:00:00-06:00"), ev("solo", f"{D}T15:00:00-06:00", f"{D}T16:00:00-06:00"))])
    it = items(r)
    assert (it["a"]["lane"], it["b"]["lane"], it["a"]["lanes"]) == (0, 1, 2)
    assert it["c"]["lane"] == 0 and it["c"]["span"] == 1          # c overlaps b only; reuses lane 0
    assert it["solo"]["lanes"] == 1 and it["solo"]["span"] == 1
    assert it["a"]["span"] == 1                                    # b blocks widening
    r = run_layout([day(ev("a", f"{D}T10:00:00-06:00", f"{D}T12:00:00-06:00"), ev("b", f"{D}T10:00:00-06:00", f"{D}T10:30:00-06:00"),
                        ev("c", f"{D}T10:00:00-06:00", f"{D}T10:30:00-06:00"))])
    assert items(r)["a"]["lanes"] == 3
    r = run_layout([day(ev("a", f"{D}T10:00:00-06:00", f"{D}T10:30:00-06:00"), ev("b", f"{D}T10:00:00-06:00", f"{D}T12:00:00-06:00"),
                        ev("c", f"{D}T11:00:00-06:00", f"{D}T11:30:00-06:00"))])
    it = items(r); assert it["a"]["lanes"] == 2 and it["b"]["span"] == 1

@node
def test_many_overlaps_do_not_crash_and_stay_in_bounds():
    evs = [ev(f"e{i}", f"{D}T10:00:00-06:00", f"{D}T11:00:00-06:00") for i in range(12)]
    r = run_layout([day(*evs)])
    assert {it["lane"] for it in r["days"][0]["items"]} == set(range(12))
    assert all(it["lanes"] == 12 and 0 <= it["top"] and it["top"] + it["height"] <= 100.0001 for it in r["days"][0]["items"])

@node
def test_overnight_event_splits_without_stretching_range():
    d1, d2 = "2026-12-09", "2026-12-10"
    e = ev("f", f"{d1}T22:00:00-06:00", f"{d2}T06:00:00-06:00")
    r = run_layout([day(e, key=d1), day(e, key=d2)])
    assert r["startMin"] == 360 and r["endMin"] == 1440            # not 0-24: midnight cut-off doesn't widen the start
    a, b = items(r, 0)["f"], items(r, 1)["f"]
    assert not a["contin"] and a["top"] > 0 and a["top"] + a["height"] == pytest.approx(100)
    assert b["contin"] and b["top"] == 0 and b["height"] > 0       # continuation chip kept at the top of day 2

@node
def test_multi_day_timed_event_fills_middle_day():
    e = ev("m", "2026-12-09T14:00:00-06:00", "2026-12-11T10:00:00-06:00")
    r = run_layout([day(e, key="2026-12-09"), day(e, key="2026-12-10"), day(e, key="2026-12-11")])
    mid = items(r, 1)["m"]
    assert mid["top"] == 0 and mid["height"] == pytest.approx(100) and mid["contin"]
    last = items(r, 2)["m"]; assert last["contin"] and last["e"] == 600

@node
def test_unparseable_event_is_skipped():
    r = run_layout([day({"id": "x", "all_day": False, "title": "x"}, ev("ok", f"{D}T10:00:00-06:00", f"{D}T11:00:00-06:00"))])
    assert list(items(r)) == ["ok"]

def test_week_wiring_and_hud_hidden_on_calendar_views():
    html = open(os.path.join(STATIC, "index.html")).read()
    assert html.index("layout.js") < html.index("app.js")
    css = open(os.path.join(STATIC, "style.css")).read()
    assert "#calendar:not(.hidden)~#hud{display:none}" in css      # HUD hidden on week AND month, back on photos
    js = open(os.path.join(STATIC, "app.js")).read()
    assert "Layout.week(" in js

@node
@pytest.mark.parametrize("start,end", [("21:45", "22:00"), ("21:30", "22:00"), ("22:00", "22:00"), ("21:50", None)])
def test_short_event_ending_at_10pm_does_not_widen_range(start, end):
    e = ev("a", f"{D}T{start}:00-06:00", f"{D}T{end}:00-06:00" if end else None)
    r = run_layout([day(e)], {"minMinutes": 33})
    assert (r["startMin"], r["endMin"]) == (360, 1320)              # stays 6 AM - 10 PM
    it = items(r)["a"]
    assert it["top"] + it["height"] == pytest.approx(100)            # padded box ends on the 10 PM line, not past it
    assert it["height"] == pytest.approx(33 / 960 * 100)

@node
def test_short_event_starting_at_6am_does_not_widen_range_upward():
    r = run_layout([day(ev("a", f"{D}T06:00:00-06:00", f"{D}T06:10:00-06:00"))], {"minMinutes": 33})
    assert (r["startMin"], r["endMin"]) == (360, 1320) and items(r)["a"]["top"] == 0

@node
def test_event_really_ending_after_10pm_still_widens_range():
    r = run_layout([day(ev("a", f"{D}T21:45:00-06:00", f"{D}T22:30:00-06:00"))])
    assert r["endMin"] == 1380                                       # 11 PM
