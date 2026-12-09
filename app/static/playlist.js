// Slideshow order (pure functions, no DOM): shuffled loops with favorites weighted, no back-to-back repeats,
// portrait pairing and "On this day" labels. Runs in the browser and under node for the tests.
(function (root) {
  'use strict';
  // Weighted shuffle. names: visible photos; favorites appear `weight` times per loop. avoidFirst: the last
  // photo of the previous loop, so a reshuffle never repeats it straight away. No photo appears twice in a row
  // unless that is unavoidable (e.g. one favorite and nothing else). rand: () => [0,1) (tests seed it).
  function build(names, opt) {
    opt = opt || {};
    if (!opt.shuffle) return names.slice();
    const rand = opt.rand || Math.random, fav = new Set(opt.favorites || []);
    const weight = Math.max(1, Math.min(10, Math.floor(opt.weight || 1)));
    const cnt = new Map();
    for (const n of names) cnt.set(n, (cnt.get(n) || 0) + (fav.has(n) ? weight : 1));
    let left = 0; for (const c of cnt.values()) left += c;
    const out = []; let prev = opt.avoidFirst;
    while (left > 0) {
      let cands = []; for (const [n, c] of cnt) if (c > 0 && n !== prev) cands.push([n, c]);
      if (!cands.length) for (const [n, c] of cnt) if (c > 0) cands.push([n, c]);   // unavoidable repeat
      // an item that needs every other slot from here on must go now, or it would end up back to back
      let pick = null;
      for (const [n, c] of cands) if (2 * c > left) { pick = n; break; }
      if (pick === null) {   // pick proportionally to remaining copies: a uniform shuffle of the multiset
        let tot = 0; for (const [, c] of cands) tot += c;
        let r = rand() * tot;
        for (const [n, c] of cands) { pick = n; if ((r -= c) < 0) break; }
      }
      out.push(pick); cnt.set(pick, cnt.get(pick) - 1); left--; prev = pick;
    }
    return out;
  }
  // Keep the running loop in step with the photo list (sync, hide/restore, favorite change) WITHOUT forgetting what
  // this loop already showed. st = {queue, qpos, known, favKey} (the page's S; plain object in tests).
  //  - known: the photo list the queue was built from; only names not in it are "new" (added at random spots in the
  //    rest of the loop). Hidden photos leave `known`, so a restored photo counts as new again.
  //  - a change in the set of visible favorites empties the queue, so the next pick rebuilds the weighted loop.
  function resync(st, photos, favorites, shuffle, rand) {
    rand = rand || Math.random;
    const ok = new Set(photos), favKey = photos.filter((n) => (favorites || []).includes(n)).sort().join('|');
    if (st.known == null) { st.known = photos.slice(); st.favKey = favKey; return st; }   // first load: pickSlide builds the loop
    if (favKey !== st.favKey) { st.queue = []; st.qpos = 0; st.favKey = favKey; st.known = photos.slice(); return st; }
    const had = new Set(st.known), rest = st.queue.slice(st.qpos).filter((n) => ok.has(n));
    for (const n of photos) if (!had.has(n)) rest.splice(shuffle ? Math.floor(rand() * (rest.length + 1)) : rest.length, 0, n);
    st.queue = rest; st.qpos = 0; st.known = photos.slice();
    return st;
  }
  const portrait = (m) => !!(m && m.w && m.h && m.h > m.w * 1.05);
  // "On this day in 2019" when taken (YYYY-MM-DD) matches today's month/day in an earlier year, else ''.
  function onThisDay(taken, today) {
    if (!taken || !today || taken.slice(5, 10) !== today.slice(5, 10)) return '';
    const y = +taken.slice(0, 4), ty = +today.slice(0, 4);
    return y < ty ? 'On this day in ' + y : '';
  }
  // Index of a portrait partner for queue[pos-1] among the next `look` entries (or -1). The partner must be a
  // different photo, and skip(n) must be falsy ("On this day" photos are shown alone with their label, and
  // the previous slide's photos aren't repeated straight away).
  function partner(queue, pos, first, meta, look, skip) {
    for (let i = pos; i < Math.min(queue.length, pos + (look || 3)); i++) {
      const n = queue[i];
      if (n !== first && portrait(meta[n]) && !(skip && skip(n))) return i;
    }
    return -1;
  }
  const api = { build, resync, portrait, onThisDay, partner };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.Playlist = api;
})(typeof window !== 'undefined' ? window : this);
