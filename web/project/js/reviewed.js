// The changes a reader has ticked as reviewed, kept in this browser per pull request. A tick hangs on the change's id,
// which is made from the change as it is (kipr/project/fingerprint.py): what a later push alters has another id and
// starts unticked, everything else stays ticked.
import { obj, arr } from './util.js';

const KEY = 'kipr.reviewed';
const REVIEWS = 60; // so many pull requests are remembered, the longest unused go first

/** What a review's ticks are kept under: its pull request, else the branch it is about. */
export function reviewKey(review) {
  const r = obj(review) || {};
  const url = typeof obj(r.repo)?.url === 'string' ? r.repo.url : '';
  const ref = obj(r.head)?.ref;
  return `${url}|${Number.isInteger(r.pr) ? `#${r.pr}` : typeof ref === 'string' ? ref : ''}`;
}

function browserStorage() {
  try { return window.localStorage; } catch { return null; } // a sandboxed page has none
}

/** The ticks of one review: has(id), set(ids, on), on(fn), kept: whether the browser keeps them. */
export function createReviewed(key, storage = browserStorage()) {
  const listeners = new Set();
  const read = () => { try { return obj(JSON.parse(storage.getItem(KEY))) || {}; } catch { return {}; } };
  let ids = new Set(arr(obj(read()[key])?.ids).filter((x) => typeof x === 'string'));
  let kept = true;
  const tell = () => { for (const fn of [...listeners]) fn(); };
  function write() {
    try {
      const all = Object.entries(read()).filter(([k, v]) => k !== key && obj(v)).sort((a, b) => (Number(b[1].at) || 0) - (Number(a[1].at) || 0)).slice(0, REVIEWS - 1);
      if (ids.size) all.unshift([key, { at: Date.now(), ids: [...ids] }]);
      storage.setItem(KEY, JSON.stringify(Object.fromEntries(all)));
      kept = true;
    } catch { kept = false; }
  }
  // ticked in another tab of the browser
  const elsewhere = (e) => { if (e.key === KEY) { ids = new Set(arr(obj(read()[key])?.ids)); tell(); } };
  if (typeof window !== 'undefined') window.addEventListener?.('storage', elsewhere);
  return {
    has: (id) => ids.has(id),
    set(list, on) {
      for (const id of list) { if (on) ids.add(id); else ids.delete(id); }
      write();
      tell();
    },
    get kept() { return kept; },
    on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
}
