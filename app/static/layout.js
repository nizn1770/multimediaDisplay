// Week-view layout maths (pure functions, no DOM): hour grid range, event positions, overlap lanes.
// Event times are the server's local-time ISO strings ("2026-12-09T15:00:00-06:00"), so wall-clock
// hours/minutes are read straight from the text; no Date or Intl work is needed per event.
(function (root) {
  'use strict';
  const DAY = 1440;
  const dayNum = (key) => { const p = key.split('-').map(Number); return Date.UTC(p[0], p[1] - 1, p[2]) / 86400000; };
  // "2026-12-09T15:30:00-06:00" -> minutes since local epoch day 0 (wall clock, DST-agnostic)
  const absMin = (iso) => dayNum(iso.slice(0, 10)) * DAY + (+iso.slice(11, 13)) * 60 + (+iso.slice(14, 16));

  // Timed event -> {s, e, realE} absolute minutes (wall clock). s/e are the *real* times, used for the visible range;
  // e === s when the end is missing/invalid/not after the start. realE (the end padded to start + minMin for short
  // events) is only used for the drawn box height, never for the range.
  function span(ev, minMin) {
    if (typeof ev.start !== 'string') return { s: NaN, e: NaN, realE: NaN };
    const s = absMin(ev.start);
    const e0 = ev.end ? absMin(ev.end) : NaN;
    const e = e0 > s ? e0 : s;
    return { s, e, realE: Math.max(e, s + minMin) };
  }

  // Lanes for overlapping items [{s,e}] (mutates: lane, lanes, span). Side by side, widened to the right when free.
  function lanes(items) {
    items.sort((a, b) => a.s - b.s || b.e - a.e);
    let cluster = [], end = -Infinity;
    const flush = () => {
      const ends = [];
      for (const it of cluster) {
        let l = ends.findIndex((x) => x <= it.s);
        if (l < 0) { l = ends.length; ends.push(0); }
        ends[l] = it.e; it.lane = l;
      }
      for (const it of cluster) {
        it.lanes = ends.length; it.span = 1;
        for (let l = it.lane + 1; l < ends.length; l++) {
          if (cluster.some((o) => o.lane === l && o.s < it.e && o.e > it.s)) break;
          it.span++;
        }
      }
      cluster = []; end = -Infinity;
    };
    for (const it of items) { if (cluster.length && it.s >= end) flush(); cluster.push(it); end = Math.max(end, it.e); }
    if (cluster.length) flush();
    return items;
  }

  // days: [{key:'YYYY-MM-DD', events:[...]}]. Returns {startMin, endMin, days:[{key, allDay, items}]}
  // startMin/endMin are minutes since midnight (a whole number of hours, default 6:00-22:00, widened
  // only as far as real events need; the same range is used for every column so they line up).
  function week(days, opt) {
    opt = opt || {};
    const defS = (opt.startHour == null ? 6 : opt.startHour) * 60, defE = (opt.endHour == null ? 22 : opt.endHour) * 60;
    const minMin = opt.minMinutes || 30;
    let lo = defS, hi = defE;
    const per = days.map((d) => {
      const base = dayNum(d.key) * DAY, allDay = [], segs = [];
      for (const ev of d.events) {
        if (ev.all_day) { allDay.push(ev); continue; }
        const sp = span(ev, minMin), s = Math.max(sp.s, base), e = Math.min(sp.e, base + DAY);
        if (!(sp.s === sp.s) || sp.e < base || sp.s >= base + DAY) continue;   // NaN (unparseable) or not on this day
        segs.push({ ev, s: s - base, e: e - base, pad: sp.realE - base, contin: sp.s < base });
        // Only a real start / real end widens the range. Midnight cut-offs of overnight events do not
        // (a 10 PM-6 AM event would otherwise stretch every column to 0-24).
        if (sp.s >= base) lo = Math.min(lo, s - base);
        hi = Math.max(hi, Math.min(sp.e - base, DAY));   // spilling past midnight = DAY (24:00)
      }
      return { key: d.key, allDay, segs };
    });
    const startMin = Math.max(0, Math.floor(lo / 60) * 60), endMin = Math.min(DAY, Math.ceil(hi / 60) * 60);
    const total = endMin - startMin;
    const out = per.map((d) => {
      const items = [];
      for (const g of d.segs) {
        let s = Math.max(g.s, startMin), e = Math.min(Math.max(g.pad, g.e), endMin);
        if (e - s < minMin) { e = Math.min(endMin, s + minMin); s = Math.max(startMin, e - minMin); }  // readable minimum, shifted up at the bottom
        items.push({ ev: g.ev, s, e, contin: g.contin, top: (s - startMin) / total * 100, height: (e - s) / total * 100 });
      }
      lanes(items);
      return { key: d.key, allDay: d.allDay, items };
    });
    return { startMin, endMin, days: out };
  }

  // "Now" line: % from the top of the visible hour range, or null when the time is outside it (the line is
  // then hidden rather than pinned to an edge, which would suggest a wrong time).
  function nowTop(nowMin, startMin, endMin) {
    if (!(endMin > startMin) || !(nowMin >= startMin && nowMin <= endMin)) return null;
    return (nowMin - startMin) / (endMin - startMin) * 100;
  }

  const api = { week, lanes, span, absMin, nowTop };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.Layout = api;
})(typeof window !== 'undefined' ? window : this);
