// Small progressive layer over the server-rendered pages. Every control still works without it
// (plain form posts and links); with it, marks save in place, rows open a side preview, and the filter
// drawer shows a live count. Never talks to anything but this dashboard. The maps are in map.js.
(function () {
  'use strict';
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const wide = () => window.matchMedia('(min-width: 1100px)').matches;

  // ---- saving marks without leaving the page ----
  async function post(form, extra) {
    const body = new URLSearchParams(new FormData(form));
    if (extra) Object.entries(extra).forEach(([k, v]) => body.set(k, v));
    const r = await fetch(form.action, { method: 'POST', body, redirect: 'manual', credentials: 'same-origin' });
    if (!(r.ok || r.type === 'opaqueredirect' || (r.status >= 300 && r.status < 400))) throw new Error(r.status);
  }

  const toast = $('.toast');
  let toastTimer = null;
  function showToast(msg, undo) {
    if (!toast) return;
    $('.msg', toast).textContent = msg;
    const b = $('.undo', toast);
    b.hidden = !undo;
    b.onclick = () => { toast.hidden = true; if (undo) undo(); };
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.hidden = true; }, 6000);
  }

  const CLS = { 'de văzut': 'st-see', 'sunat': 'st-called', 'văzut': 'st-seen', 'interesant': 'st-int', 'respins': 'st-rej' };
  function paint(sel) {
    const wrap = sel.closest('.stsel');
    if (!wrap) return;
    wrap.className = wrap.className.replace(/\bst-[a-z]+\b/g, '').trim() + ' ' +
      (CLS[sel.value] || (sel.value ? 'st-custom' : 'st-none'));
    const ic = $('.sticon', wrap);
    if (ic) ic.remove();       // the icon is server-drawn; after a change the colour carries the meaning
  }

  document.addEventListener('change', async (e) => {
    const sel = e.target;
    if (sel.matches('.statusform select')) {
      const form = sel.form, prev = sel.dataset.prev || '';
      const label = sel.options[sel.selectedIndex].text;
      paint(sel);
      try {
        await post(form);
        sel.dataset.prev = sel.value;
        showToast(sel.value ? `Status schimbat în ${label}` : 'Status șters', async () => {
          sel.value = prev; paint(sel);
          try { await post(form); sel.dataset.prev = prev; } catch (_) { form.submit(); }
          if (document.body.dataset.reloadOnMark) location.reload();
        });
        if (document.body.dataset.reloadOnMark) setTimeout(() => location.reload(), 1200);
      } catch (_) { form.submit(); }    // fall back to the plain post
    }
    if (sel.matches('[data-autosubmit]')) sel.form.submit();
  });

  document.addEventListener('submit', async (e) => {
    const form = e.target;
    if (!form.matches('.starform')) return;
    e.preventDefault();
    const btn = $('button', form), input = $('input[name=favorite]', form);
    const on = input.value === '1';
    try {
      await post(form);
      input.value = on ? '0' : '1';
      btn.classList.toggle('on', on);
      const path = $('svg', btn);
      if (path) path.setAttribute('fill', on ? '#8B4F00' : 'none');
      btn.title = btn.ariaLabel = on ? 'Scoate din favorite' : 'Adaugă la favorite';
      showToast(on ? 'Adăugat la favorite' : 'Scos din favorite', () => form.requestSubmit());
    } catch (_) { form.submit(); }
  });

  // ---- side panels: preview of one row, or the filter drawer ----
  const preview = $('#preview'), drawer = $('#drawer'), ws = $('.workspace');
  function setPanel(which) {
    if (!ws) return;
    if (preview) preview.hidden = which !== 'preview';
    if (drawer) drawer.hidden = which !== 'drawer';
    ws.classList.toggle('with-panel', !!which);
    document.body.classList.toggle('sheet-open', which === 'drawer' && !wide());
    if (which !== 'preview') $$('tr.sel').forEach(t => t.classList.remove('sel'));
  }
  function setParam(k, v) {
    const u = new URL(location.href);
    if (v === null) u.searchParams.delete(k); else u.searchParams.set(k, v);
    history.replaceState(null, '', u);
  }

  async function openPreview(gkey, row) {     // row: the list's table row; none when opened from the map
    const here = new URL(location.href);
    if (!row) here.searchParams.set('sel', gkey);     // on the map there is no row to jump back to
    const back = here.pathname + here.search;
    const r = await fetch(`/g/${gkey}/preview?back=${encodeURIComponent(back)}`, { credentials: 'same-origin' });
    if (!r.ok) return false;
    preview.innerHTML = await r.text();
    $$('tr.sel').forEach(t => t.classList.remove('sel'));
    if (row) row.classList.add('sel');
    setPanel('preview');
    setParam('sel', gkey); setParam('panel', null);
    return true;
  }

  // The preview's photos: the next or previous one, round and round.
  function showPhoto(box, step) {
    const keys = box.dataset.photos.split(' '), n = keys.length;
    const at = (Number(box.dataset.at || 0) + step + n) % n;
    box.dataset.at = at;
    $('img', box).src = '/photo/' + keys[at];
    $('.count .i', box).textContent = at + 1;
    new Image().src = '/photo/' + keys[(at + step + n) % n];     // have the following one ready
  }

  if (preview) window.dash = { openPreview, wide };     // for map.js

  if (preview) {
    document.addEventListener('click', async (e) => {
      const row = e.target.closest('table.list tr[data-gkey]');
      if (!row || !wide()) return;
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
      const a = e.target.closest('a');
      if (e.target.closest('button, select, input, textarea, form') || (a && !a.hasAttribute('data-preview'))) return;
      e.preventDefault();
      if (row.classList.contains('sel')) { location.href = $('a.loc', row).href; return; }   // second click: open
      if (!(await openPreview(row.dataset.gkey, row))) location.href = $('a.loc', row).href;
    });
    preview.addEventListener('click', (e) => {
      if (e.target.closest('[data-preview-close]')) { e.preventDefault(); setPanel(null); setParam('sel', null); }
      const step = e.target.closest('[data-photo-step]');
      if (step) showPhoto(step.closest('.pvphoto'), +step.dataset.photoStep);
    });
    preview.addEventListener('keydown', (e) => {     // ← → while an arrow button has the focus
      const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key], box = e.target.closest('.pvphoto[data-photos]');
      if (step && box) { e.preventDefault(); showPhoto(box, step); }
    });
  }

  if (drawer) {
    document.addEventListener('click', (e) => {
      const t = e.target.closest('[data-panel-toggle], [data-panel-open], [data-panel-close]');
      if (!t) return;
      e.preventDefault();
      if (t.hasAttribute('data-panel-close') || (t.hasAttribute('data-panel-toggle') && !drawer.hidden)) {
        setPanel(null); setParam('panel', null); return;
      }
      setPanel('drawer'); setParam('panel', 'f'); setParam('sel', null);
      const id = t.dataset.panelOpen || t.dataset.panelToggle;
      const sec = id && document.getElementById(id);
      if (sec) {
        if (sec.tagName === 'DETAILS') sec.open = true;
        const inner = $('details', sec); if (inner) inner.open = true;
        const body = $('.drawerbody', drawer);   // scroll inside the drawer only, never the page
        if (body && body.contains(sec)) body.scrollTo({ top: sec.offsetTop - body.offsetTop - 8, behavior: 'smooth' });
        const first = $('input:not([type=hidden])', sec); if (first) first.focus({ preventScroll: true });
      }
    });
    // Live count on the drawer's button
    const form = $('#ff'), label = $('[data-count-label]', drawer);
    let timer = null, seq = 0;
    const plural = n => `Arată ${n.toLocaleString('ro-RO').replace(/\./g, ' ')} ${n === 1 ? 'proprietate' : 'proprietăți'}`;
    const refresh = () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const my = ++seq;
        const q = new URLSearchParams(new FormData(form));
        try {
          const r = await fetch(form.dataset.countUrl + '?' + q, { credentials: 'same-origin' });
          if (r.ok && my === seq) label.textContent = plural((await r.json()).n);
        } catch (_) { /* keep the old number */ }
      }, 300);
    };
    // Shorter, shareable URLs: empty boxes are not sent (the server treats missing and empty alike)
    form.addEventListener('submit', () => {
      $$('input, select', form).concat($$('[form=ff]')).forEach(el => {
        if (el.name && el.value === '' && el.type !== 'checkbox' && el.type !== 'radio') el.disabled = true;
      });
    });
    form.addEventListener('input', refresh);
    form.addEventListener('change', refresh);
    if (location.hash && !drawer.hidden) {
      const sec = document.getElementById(location.hash.slice(1));
      if (sec && sec.tagName === 'DETAILS') sec.open = true;
    }
  }

  // A side panel never reaches below the window: before the page scrolls it starts lower than its sticky top,
  // so cap it to the space left. Its content scrolls inside (CSS), so the drawer's button and the
  // preview's status/note are always reachable.
  const fit = () => {
    if (!wide()) { [preview, drawer].forEach(pn => pn && (pn.style.maxHeight = '')); return; }
    [preview, drawer].forEach(pn => {
      if (!pn || pn.hidden) return;
      const top = Math.max(16, pn.getBoundingClientRect().top);
      pn.style.maxHeight = Math.max(240, window.innerHeight - top - 16) + 'px';
    });
  };
  ['scroll', 'resize'].forEach(ev => window.addEventListener(ev, () => requestAnimationFrame(fit), { passive: true }));
  new MutationObserver(() => requestAnimationFrame(fit)).observe(document.body, { attributes: true, subtree: true, attributeFilter: ['hidden'] });
  fit();

  // Phone: the search icon reveals the search box
  $$('[data-open-search]').forEach(b => b.addEventListener('click', (e) => {
    e.preventDefault();
    document.body.classList.toggle('search-open');
    const inp = $('.searchbox input'); if (inp) inp.focus();
  }));
})();
