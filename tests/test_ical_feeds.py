"""Extra iCal/ICS feeds (TeamSnap): parsing, webcal rewrite, cache fallback, refresh interval, merging."""
import datetime as dt, logging, os
from zoneinfo import ZoneInfo
from app.config import load_config, calendars, ical_feeds
from app.ical import IcsFeeds, normalize_url, parse_ics
from app.services import CalendarService
from tests.test_display_ideas import FakeCal

ROOT = os.path.join(os.path.dirname(__file__), "..")
ICS = open(os.path.join(ROOT, "fixtures", "sample_feed.ics"), "rb").read()
TZ = ZoneInfo("America/Chicago")
URL = "https://ical.example/secret-team-link"
START = dt.datetime(2026, 12, 1, tzinfo=TZ)
END = dt.datetime(2027, 1, 20, tzinfo=TZ)

class Clock:
    def __init__(self): self.t = 1_000_000.0
    def __call__(self): return self.t

class Net:
    def __init__(self, data=ICS): self.data, self.calls, self.fail = data, 0, False
    def __call__(self, url):
        self.calls += 1
        if self.fail: raise OSError("connection refused to " + url)
        return self.data

def feed(url=URL): return {"id": "ical-test", "url": url, "name": "TeamSnap", "color": "#f5a623"}

def parsed():
    return parse_ics(ICS, START, END, "America/Chicago")

def test_weekly_rrule_expanded_with_exdate_and_window():
    skates = [e["start"]["dateTime"][:10] for e in parsed() if e["summary"] == "Monday skate"]
    assert skates == ["2026-12-07", "2026-12-14", "2026-12-28", "2027-01-04"]   # 12-21 removed by EXDATE
    narrow = parse_ics(ICS, dt.datetime(2026, 12, 13, tzinfo=TZ), dt.datetime(2026, 12, 15, tzinfo=TZ), "America/Chicago")
    assert sorted(e["summary"] for e in narrow) == ["Away game", "Monday skate", "Practice"]   # Mon 12-14 9 AM skate overlaps the window

def test_all_day_vs_timed_shapes():
    evs = {e["summary"]: e for e in parsed() if e["summary"] != "Monday skate"}
    assert evs["Team banquet"]["start"] == {"date": "2026-12-12"}
    assert evs["Team banquet"]["end"] == {"date": "2026-12-13"}
    assert evs["Practice"]["start"] == {"dateTime": "2026-12-13T18:00:00-06:00"}   # TZID
    assert evs["Practice"]["location"] == "Rink 2"
    assert evs["Away game"]["start"]["dateTime"] == "2026-12-13T19:00:00-06:00"    # 01:00Z -> Chicago
    floating = ICS.replace(b"DTSTART:20261214T010000Z", b"DTSTART:20261214T010000").replace(b"DTEND:20261214T020000Z", b"DTEND:20261214T020000")
    away = [e for e in parse_ics(floating, START, END, "America/Chicago") if e["summary"] == "Away game"][0]
    assert away["start"]["dateTime"] == "2026-12-14T01:00:00-06:00"                # floating = cfg tz

def test_webcal_rewrite_and_config(tmp_path):
    assert normalize_url(" webcal://ical.example/x ") == "https://ical.example/x"
    p = tmp_path / "c.yaml"
    p.write_text('calendar:\n  ical_feeds:\n    - url: "webcal://ical.example/x"\n      name: TeamSnap\n')
    feeds = ical_feeds(load_config(str(p)))
    assert feeds[0]["url"] == "https://ical.example/x" and feeds[0]["name"] == "TeamSnap"
    assert feeds[0]["id"].startswith("ical-") and "ical.example" not in feeds[0]["id"]
    p.write_text("mock: true\n")
    assert ical_feeds(load_config(str(p))) == []

def test_cache_fallback_on_fetch_failure_and_no_url_in_logs(tmp_path, caplog):
    clock, net = Clock(), Net()
    f = IcsFeeds([feed()], str(tmp_path), "America/Chicago", refresh_hours=3, clock=clock, getter=net)
    assert len(f.events(START, END)) == 7
    files = os.listdir(tmp_path / ".ical")
    assert len(files) == 1 and "secret" not in files[0]
    # restart, cache older than the interval, network down -> cached copy used
    clock.t += 4 * 3600; net.fail = True
    for n in os.listdir(tmp_path / ".ical"):   # age the cache file like the fake clock
        os.utime(tmp_path / ".ical" / n, (clock.t - 4 * 3600, clock.t - 4 * 3600))
    f2 = IcsFeeds([feed()], str(tmp_path), "America/Chicago", refresh_hours=3, clock=clock, getter=net)
    with caplog.at_level(logging.WARNING):
        assert len(f2.events(START, END)) == 7
    assert net.calls == 2 and "using cached copy" in caplog.text
    assert "secret-team-link" not in caplog.text

def test_refresh_interval_respected(tmp_path):
    clock, net = Clock(), Net()
    f = IcsFeeds([feed()], str(tmp_path), "America/Chicago", refresh_hours=3, clock=clock, getter=net)
    f.events(START, END); f.events(START, END)
    clock.t += 2 * 3600; f.events(START, END)
    assert net.calls == 1
    clock.t += 1.1 * 3600; f.events(START, END)
    assert net.calls == 2
    # failed attempt also waits for the interval
    net.fail = True; clock.t += 3.1 * 3600; f.events(START, END); f.events(START, END)
    assert net.calls == 3

def test_feed_events_merged_with_name_and_color_without_google(tmp_path):
    ics = IcsFeeds([feed()], str(tmp_path), "America/Chicago", getter=Net())
    svc = CalendarService(FakeCal(), [], "America/Chicago", ics_feeds=ics)   # zero Google calendars
    assert svc.refresh(today=dt.date(2026, 12, 10))
    games = [e for e in svc.events if e["title"] == "Practice"]
    assert len(games) == 1 and games[0]["calendar"] == "ical-test" and games[0]["color"] == "#f5a623"
    assert games[0]["start"] == "2026-12-13T18:00:00-06:00" and not games[0]["all_day"]
    banquet = [e for e in svc.events if e["title"] == "Team banquet"][0]
    assert banquet["all_day"] and banquet["start"] == "2026-12-12"
    assert svc.legend() == [{"name": "TeamSnap", "color": "#f5a623"}]

def test_feed_events_merged_alongside_google(tmp_path):
    g = [{"id": "g1", "summary": "Dentist", "start": {"dateTime": "2026-12-11T09:00:00-06:00"},
          "end": {"dateTime": "2026-12-11T10:00:00-06:00"}}]
    ics = IcsFeeds([feed()], str(tmp_path), "America/Chicago", getter=Net())
    svc = CalendarService(FakeCal(g), [{"id": "fam", "name": "Family", "color": "#4a90e2"}], "America/Chicago", ics_feeds=ics)
    svc.refresh(today=dt.date(2026, 12, 10))
    titles = {e["title"] for e in svc.events}
    assert "Dentist" in titles and "Practice" in titles
    assert [l["name"] for l in svc.legend()] == ["Family", "TeamSnap"]

def test_truncated_download_keeps_last_good_cache(tmp_path, caplog):
    clock, net = Clock(), Net()
    f = IcsFeeds([feed()], str(tmp_path), "America/Chicago", refresh_hours=3, clock=clock, getter=net)
    assert len(f.events(START, END)) == 7
    clock.t += 3.1 * 3600; net.data = ICS[:len(ICS) // 2]          # truncated download
    with caplog.at_level(logging.WARNING):
        assert len(f.events(START, END)) == 7
    assert (tmp_path / ".ical" / "ical-test.ics").read_bytes() == ICS
    assert "using cached copy" in caplog.text and "secret-team-link" not in caplog.text
    f2 = IcsFeeds([feed()], str(tmp_path), "America/Chicago", refresh_hours=3, clock=clock, getter=net)   # restart
    assert len(f2.events(START, END)) == 7

def test_bad_vevent_keeps_rest_of_feed(tmp_path):
    bad = ICS.replace(b"END:VCALENDAR", b"BEGIN:VEVENT\nUID:bad@example\nDTSTART:notadate\nSUMMARY:Broken\nEND:VEVENT\nEND:VCALENDAR")
    assert len(parse_ics(bad, START, END, "America/Chicago")) == 7
    clock, net = Clock(), Net()
    f = IcsFeeds([feed()], str(tmp_path), "America/Chicago", refresh_hours=3, clock=clock, getter=net)
    f.events(START, END)
    clock.t += 3.1 * 3600; net.data = bad                           # partly broken, but still usable
    assert len(f.events(START, END)) == 7

def test_bad_ical_config_does_not_crash(tmp_path):
    from app.ical import refresh_hours_or_default
    p = tmp_path / "c.yaml"
    p.write_text('calendar:\n  ical_feeds: "https://ical.example/plain"\n')
    assert ical_feeds(load_config(str(p))) == []
    p.write_text('calendar:\n  ical_feeds:\n    - "webcal://ical.example/x"\n    - 42\n    - url: "https://ical.example/y"\n')
    assert [x["url"] for x in ical_feeds(load_config(str(p)))] == ["https://ical.example/x", "https://ical.example/y"]
    for v in (None, "abc", -1, [3]):
        assert refresh_hours_or_default(v) == 3.0
    assert IcsFeeds([], str(tmp_path), "America/Chicago", refresh_hours=None).refresh == 3 * 3600
    from app.server import create_app
    p.write_text('mock: true\ncalendar:\n  ical_feeds: "https://ical.example/plain"\n  ical_refresh_hours: null\n')
    cfg = load_config(str(p)); cfg["drive"]["cache_dir"] = str(tmp_path / "c")
    create_app(cfg, start_background=False, config_path=str(p))   # startup must not raise
