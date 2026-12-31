// A list of changes that each may carry a bbox; click (or n/p) selects one, and the owner zooms to it.
// Generic: schematic sheet changes, PCB changes and pixel-diff regions all come through here.
import { el, clear, badge } from './util.js';
import { sayOf, sayLine, sayMore, sayText } from './say.js';

/**
 * items: [{title, detail, kind, status, box: {x,y,w,h} | null, say}]; with a say (say.js) the row is its line,
 *   and what does not fit in a line opens under it
 * onSelect(index, item) is called on click and on next()/prev().
 * setMinor(groups) adds collapsed groups after the list ([{label, badge, items}], e.g. routing
 * "214 vias added" or minor "105 parts: 3D model format .wrl -> .step"); n/p skip them, a click
 * selects with index -1.
 */
export function createChangeList(container, { title = 'Changes', empty = 'No changes listed.', onSelect }) {
  let items = [];
  let minor = [];
  let current = -1;
  const opened = new WeakSet(); // items whose fields or lines are open: they stay so while the list is made again
  const count = el('span', { class: 'muted' });
  const prevBtn = el('button', { class: 'btn small', title: 'Previous change (p)', onclick: () => prev() }, '‹ prev');
  const nextBtn = el('button', { class: 'btn small', title: 'Next change (n)', onclick: () => next() }, 'next ›');
  const list = el('ol', { class: 'change-list' });
  const minorBox = el('div', { class: 'minor-groups' });
  container.append(el('div', { class: 'change-head' }, el('h3', {}, title, ' ', count), el('span', { class: 'spacer' }), prevBtn, nextBtn), list, minorBox);

  function renderMinor() {
    clear(minorBox);
    for (const g of minor) {
      const ul = el('ul', { class: 'change-list' });
      for (const it of g.items) {
        ul.append(el('li', {}, el('button', {
          class: `change small${it.box ? '' : ' nobox'}`, title: it.box ? 'Zoom to this part' : 'No location for this part',
          onclick: () => { current = -1; render(); onSelect?.(-1, it); },
        }, el('span', { class: 'change-title' }, it.title || ''))));
      }
      minorBox.append(el('details', { class: 'minor-group' },
        el('summary', {}, badge('kind', g.badge || 'minor'), ' ', g.label), ul));
    }
  }

  function render() {
    clear(list);
    count.textContent = `(${items.length})`;
    prevBtn.disabled = nextBtn.disabled = !items.length;
    if (!items.length) list.append(el('li', { class: 'muted empty-li' }, minor.length ? 'Only grouped changes (below).' : empty));
    items.forEach((it, i) => {
      const more = sayMore(it.say, opened, it);
      list.append(el('li', { class: more ? 'has-more' : null }, el('button', {
        class: `change${i === current ? ' active' : ''}${it.box ? '' : ' nobox'}`,
        'aria-current': i === current ? 'true' : null,
        title: it.box ? 'Zoom to this change' : 'No location for this change',
        onclick: () => select(i),
      },
      it.say ? sayLine(it.say, it.where) : [
        el('span', { class: 'change-top' }, badge('kind', it.kind), badge('status', it.status), el('span', { class: 'change-title' }, it.title || '')),
        it.detail ? el('span', { class: 'change-detail' }, it.detail) : null]), more));
    });
  }

  function select(i, notify = true) {
    if (!items.length) return;
    current = ((i % items.length) + items.length) % items.length;
    render();
    list.querySelector('.change.active')?.scrollIntoView({ block: 'nearest' });
    if (notify) onSelect?.(current, items[current]);
  }
  const next = () => select(current + 1);
  const prev = () => select(current < 0 ? items.length - 1 : current - 1);

  return {
    set(list2, sel = -1) { items = list2 || []; current = sel < items.length ? sel : -1; render(); },
    setMinor(groups) { minor = Array.isArray(groups) ? groups : []; renderMinor(); render(); },
    select, next, prev,
    get current() { return current; },
    get items() { return items; },
  };
}

/**
 * Human text for a contract change entry: {title, detail}, and its `say` (say.js) with `where`, the layer it is on.
 * An entry without a say (a review made by an older kipr) is told by its other fields.
 */
export function describeChange(c) {
  const say = sayOf(c);
  if (say) return { title: say.title, detail: sayText(say, false), say, where: typeof c.layer === 'string' ? c.layer : '' };
  const ref = typeof c.ref === 'string' ? c.ref : typeof c.feature === 'string' ? c.feature : ''; // feature: a panel outline's tabs | frame
  const what = typeof c.what === 'string' ? c.what : '';
  let title = [ref, what].filter(Boolean).join(' ');
  if (!title) title = typeof c.kind === 'string' ? c.kind : 'change';
  const parts = [];
  if (c.base !== undefined || c.head !== undefined) parts.push(`${fmt(c.base)} → ${fmt(c.head)}`);
  if (typeof c.layer === 'string') parts.push(c.layer);
  if (typeof c.detail === 'string' && c.detail) parts.push(c.detail);
  return { title, detail: parts.join(' · ') };
}

function fmt(v) {
  if (v === null || v === undefined || v === '') return '∅';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}
