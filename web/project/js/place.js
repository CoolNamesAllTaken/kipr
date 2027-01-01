// A place in the review as text for a colleague. On a web server that is the address. A review file lies somewhere else
// on every computer, so there it is the pull request and a code: pasted into the review, the code goes to the place.
import { obj, safeUrl } from './util.js';
import { parseHash, formatHash } from './route.js';

/** Whether the page's address opens for somebody else, too. */
export function isShared({ protocol = '', hostname = '' } = {}) {
  return /^https?:$/.test(protocol) && !/^(localhost|127\.|\[::1\]|0\.0\.0\.0)/.test(hostname);
}

/** The address of the review's pull request, null when it is not known. */
export function pullUrl(review) {
  const r = obj(review) || {};
  const url = safeUrl(obj(r.repo)?.url);
  return Number.isInteger(r.pr) && r.pr > 0 && url && /^https?:/i.test(url) ? `${url.replace(/\/+$/, '')}/pull/${r.pr}` : null;
}

/** The shortest address that goes to a route: with a change, what the view does by itself is left out. */
export function placeCode({ slug, tab, item, params = {} }) {
  if (params.change) return formatHash({ slug, tab, params: { change: params.change, ver: params.ver } });
  const usual = { mode: 'side', show: 'none' };
  return formatHash({ slug, tab, item, params: Object.fromEntries(Object.entries(params).filter(([k, v]) => usual[k] !== v)) });
}

/** What "Copy link" copies from a review file. `what`: the names of the place, from the project on. */
export function placeText(review, route, what) {
  return [pullUrl(review), what.filter(Boolean).join(', '), `To open this place, paste this line into the review: ${placeCode(route)}`].filter(Boolean).join('\n');
}

/** The route in a pasted text, null when there is none or `known(slug)` says it is of another review. */
export function routeIn(text, known = () => true) {
  const m = /#\/p\/[^\s"'<>]+/.exec(String(text || '').slice(0, 20000));
  const r = m ? parseHash(m[0]) : null;
  return r?.slug && known(r.slug) ? formatHash(r) : null;
}
