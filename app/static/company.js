// Company mode rules (pure functions, no DOM): runs in the browser and under node for the tests.
// While on, the TV shows only the photo slideshow; the server decides when it is on (until the next local midnight).
(function (root) {
  'use strict';
  // /api/status "company" block -> {on, endsMs}. A block that says active but whose end time has already passed
  // (or is unparseable) counts as off, so the display never stays in company mode past midnight on a stale reply.
  function fromStatus(c, nowMs) {
    if (!c || !c.active) return { on: false, endsMs: 0 };
    const endsMs = Date.parse(c.ends_at);
    if (!isFinite(endsMs) || endsMs <= nowMs) return { on: false, endsMs: 0 };
    return { on: true, endsMs };
  }
  // true once the end time has passed: the display flips back by itself, without waiting for the next status poll
  function expired(endsMs, nowMs) { return !!endsMs && nowMs >= endsMs; }
  // What the rotation shows next: ~8 photos then a calendar view; company mode never gets the calendar view.
  function nextKind(photoCount, company) { return company || photoCount < 8 ? 'photo' : 'calendar'; }
  // Phone controls that would put calendar content on screen.
  function blocksControl(action, company) { return !!company && (action === 'week' || action === 'month' || action === 'briefing'); }
  const api = { fromStatus, expired, nextKind, blocksControl };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.Company = api;
})(typeof window !== 'undefined' ? window : this);
