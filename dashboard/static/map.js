// The two maps: every property the filters match (#map, on /map) and one property (#propmap, on its page).
// Data comes from this dashboard; only the backgrounds come from outside: OpenStreetMap
// and, when switched on, the cadastre agency's satellite images.
// Titles and village names are 999 text, so they only ever go in through textContent.
(function () {
  'use strict';
  const START = { lat: 47.0245, lon: 28.8323, zoom: 11 };   // Chișinău centre, the 25 km radius in view
  const MAX_ZOOM = 19;            // deepest level OpenStreetMap serves
  const PIN_ZOOM = 16;            // street level: opening the map on one property
  const PROP_ZOOM = 17;           // house numbers show from here (property page)
  const FIT_MAX_ZOOM = 14;        // "fit everything" never goes closer than this, even for one pin
  const NAMES_ZOOM = 12;          // village names appear next to the ≈ counts from this zoom
  const CLUSTER_PX = 55, CLUSTER_NEAR_PX = 30, NEAR_ZOOM = 16;   // pins closer than this many px merge
  const VIEW_KEY = 'dash-map-view', BACKGROUND_KEY = 'dash-map-background';
  const SAT_TILE_PX = 512;        // side of one satellite image

  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const num = n => Math.round(n).toLocaleString('ro-RO').replace(/\./g, ' ');
  const icon = child => L.divIcon({ className: 'mk', html: child, iconSize: [0, 0] });
  // 72 000 -> 72k, 1 250 000 -> 1,25M. No price -> "?".
  const short = p => p === null || p === undefined ? '?'
    : p >= 999500 ? (p / 1e6).toFixed(2).replace(/\.?0+$/, '').replace('.', ',') + 'M'
    : p >= 10000 ? Math.round(p / 1000) + 'k'
    : p >= 1000 ? (p / 1000).toFixed(1).replace(/\.0$/, '').replace('.', ',') + 'k'
    : String(Math.round(p));

  // The street map, the satellite view, and the button that switches between them. The choice is remembered in this
  // browser, for both maps.
  function backgrounds(map, box) {
    const d = box.dataset;
    const layer = {
      street: d.tiles && L.tileLayer(d.tiles, {
        maxZoom: MAX_ZOOM, attribution: d.attribution,
        // The dashboard's pages send no Referer to other sites; OpenStreetMap refuses tiles without one.
        // This sends the site's address only (http://localhost:8999/), never the page or its filters.
        referrerPolicy: 'strict-origin-when-cross-origin',
      }),
      // The server draws every WMS image on request: fewer, larger ones, and none while the map is still moving.
      satellite: d.sat && L.tileLayer.wms(d.sat, {
        layers: d.satLayer, format: 'image/jpeg', maxZoom: MAX_ZOOM, tileSize: SAT_TILE_PX, updateWhenIdle: true,
        updateWhenZooming: false, attribution: d.satAttribution,
      }),
    };
    let note = null;
    const clearNote = () => { if (note) note.remove(); note = null; };
    Object.values(layer).filter(Boolean).forEach(l => l.on('tileerror', () => {
      if (note || !map.hasLayer(l)) return;
      note = el('p', 'mapnote', l === layer.satellite ? 'Imaginile din satelit nu se încarcă acum. Pozițiile rămân corecte.'
        : 'Fundalul hărții nu se încarcă. Pozițiile rămân corecte.');
      box.parentElement.append(note);
    }));
    const button = el('button', 'satbtn');
    button.type = 'button';
    function use(name) {
      clearNote();
      Object.values(layer).filter(Boolean).forEach(l => l.remove());
      if (layer[name]) layer[name].addTo(map);
      button.textContent = name === 'satellite' ? 'Hartă' : 'Satelit';
      button.title = name === 'satellite' ? 'Arată harta cu străzi' : 'Arată imaginile din satelit';
      button.dataset.now = name;
    }
    let choice = null;
    try { choice = localStorage.getItem(BACKGROUND_KEY); } catch (_) { /* storage off */ }
    use(choice === 'satellite' && layer.satellite ? 'satellite' : 'street');
    if (!layer.satellite) return;
    const Switch = L.Control.extend({ options: { position: 'topright' }, onAdd() {
      const bar = L.DomUtil.create('div', 'leaflet-bar');
      L.DomEvent.disableClickPropagation(bar);
      button.onclick = () => {
        use(button.dataset.now === 'satellite' ? 'street' : 'satellite');
        try { localStorage.setItem(BACKGROUND_KEY, button.dataset.now); } catch (_) { /* storage off */ }
      };
      bar.append(button);
      return bar;
    } });
    map.addControl(new Switch());
  }

  function makeMap(box, opts) {
    const map = L.map(box, { maxZoom: MAX_ZOOM, ...opts });
    backgrounds(map, box);
    new ResizeObserver(() => map.invalidateSize({ pan: false })).observe(box);   // side panel opened or closed
    return map;
  }

  // One property: a pin where the seller put it, or a circle around the village centre.
  function place(lat, lon, radius) {
    return radius
      ? L.circle([lat, lon], { radius, color: '#8B4F00', weight: 2, dashArray: '6 6', fillOpacity: 0.12, interactive: false })
      : L.marker([lat, lon], { icon: icon(el('span', 'spin')), interactive: false, keyboard: false, zIndexOffset: 2000 });
  }
  function show(map, shape, zoom) {
    if (shape.getRadius) map.fitBounds(shape.getLatLng().toBounds(shape.getRadius() * 2), { animate: false });
    else map.setView(shape.getLatLng(), zoom, { animate: false });
  }

  function propertyMap(box) {
    const d = box.dataset;
    // no wheel zoom until you click the map, or scrolling the page would get stuck on it
    const map = makeMap(box, { scrollWheelZoom: false });
    const shape = place(+d.lat, +d.lon, +d.radius);
    show(map, shape, PROP_ZOOM);
    shape.addTo(map);
    map.once('click', () => map.scrollWheelZoom.enable());
  }

  function listMap(box) {
    const map = makeMap(box, { center: [START.lat, START.lon], zoom: START.zoom });
    const stat = document.querySelector('.mapstat');
    const filters = new URLSearchParams(location.search);
    const near = filters.has('near');         // from a property's page: go to it, whatever was open here before
    if (near) {
      const u = new URL(location.href); u.searchParams.delete('near');
      history.replaceState(null, '', u);
    }
    ['sel', 'panel', 'page', 'nopin', 'near'].forEach(k => filters.delete(k));
    filters.set('cat', box.dataset.cat);      // the server may have picked it (busiest category)

    // ---- selected property ----
    let selKey = null, selShape = null;
    function select(key, lat, lon, radius) {
      if (selShape) selShape.remove();
      selKey = key;
      selShape = key === null ? null : place(lat, lon, radius).addTo(map);
      remember();
    }
    document.addEventListener('click', e => { if (e.target.closest('[data-preview-close]')) select(null); });

    // ---- the view survives a filter change, saving a note and "back" (this tab only) ----
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(VIEW_KEY)); } catch (_) { /* storage off or damaged */ }
    if (!saved || ![saved.lat, saved.lon, saved.zoom].every(Number.isFinite)) saved = null;
    let ready = false;
    function remember() {
      if (!ready) return;
      const c = map.getCenter();
      try {
        sessionStorage.setItem(VIEW_KEY, JSON.stringify({ lat: c.lat, lon: c.lng, zoom: map.getZoom(), sel: selKey }));
      } catch (_) { /* storage off */ }
    }
    const names = () => box.classList.toggle('near', map.getZoom() >= NAMES_ZOOM);
    map.on('moveend', remember); map.on('zoomend', names);

    const d = box.dataset;
    let fitted = false;
    if (saved) { map.setView([saved.lat, saved.lon], saved.zoom, { animate: false }); }
    if (d.sel) {
      select(d.sel, +d.selLat, +d.selLon, +d.selRadius);
      if (near || !saved || saved.sel !== d.sel) show(map, selShape, PIN_ZOOM);
      fitted = true;
    }
    names();

    // ---- pins ----
    const pins = L.markerClusterGroup({
      maxClusterRadius: z => z >= NEAR_ZOOM ? CLUSTER_NEAR_PX : CLUSTER_PX,
      showCoverageOnHover: false, chunkedLoading: true,
      iconCreateFunction: c => icon(el('span', 'cpin', num(c.getChildCount()))),
    });
    const url = p => p.k > 0 ? `/p/${p.k}` : `/a/${p.id}`;
    function popup(p) {
      const box = el('div', 'mappop');
      box.append(el('b', '', p.price === null ? 'Fără preț' : num(p.price) + ' €'), el('span', '', p.title),
        el('span', 'muted', p.place));
      const a = el('a', '', 'Deschide proprietatea'); a.href = url(p); a.target = '_blank'; a.rel = 'noopener';
      box.append(a);
      return box;
    }
    async function open(p) {
      select(String(p.k), p.lat, p.lon, 0);
      if (window.dash && window.dash.wide()) {
        try {
          if (await window.dash.openPreview(p.k)) {      // the panel took map width: keep the pin in sight
            map.invalidateSize({ pan: false });
            map.panInside([p.lat, p.lon], { padding: [60, 60] });
            return;
          }
        } catch (_) { /* fall through to the popup */ }
      }
      L.popup({ offset: [0, -14] }).setLatLng([p.lat, p.lon]).setContent(popup(p)).openOn(map);
    }
    function pin(p) {
      const cls = 'ppin' + (p.rejected || p.gone ? ' dim' : p.fav ? ' fav' : '');
      const m = L.marker([p.lat, p.lon], { icon: icon(el('span', cls, short(p.price))), title: p.title, riseOnHover: true });
      m.on('click', () => open(p));
      return m;
    }

    // ---- villages: what has no pin of its own ----
    const villages = L.layerGroup();
    function village(v) {
      const label = el('span', 'vpin');
      label.append(el('span', '', `≈ ${num(v.n)}`), el('span', 'vname', ` ${v.name}`));
      label.lastChild.style.marginLeft = '4px';
      const m = L.marker([v.lat, v.lon], { icon: icon(label), title: `${v.name}: ${v.n} fără pin exact`, zIndexOffset: -1000 });
      m.on('click', () => {
        const box = el('div', 'mappop'), q = new URLSearchParams(filters), a = el('a', '', 'Vezi lista');
        q.set('nopin', v.key); a.href = '/?' + q;
        box.append(el('b', '', v.name), el('span', '',
          `${num(v.n)} ${v.n === 1 ? 'proprietate nu are' : 'proprietăți nu au'} pin exact: vânzătorul nu l-a pus sau detaliile nu sunt descărcate încă.`), a);
        L.popup().setLatLng(m.getLatLng()).setContent(box).openOn(map);
      });
      return m;
    }
    const toggle = document.getElementById('map-approx');
    const showVillages = () => toggle.checked ? villages.addTo(map) : villages.remove();
    toggle.addEventListener('change', showVillages);

    fetch('/map/points?' + filters, { credentials: 'same-origin' }).then(r => {
      if (!r.ok || r.redirected) throw new Error(r.status);     // redirected = the login expired
      return r.json();
    }).then(data => {
      pins.addLayers(data.pins.map(pin)); map.addLayer(pins);
      data.villages.forEach(v => villages.addLayer(village(v))); showVillages();
      const all = data.pins.concat(data.villages).map(p => [p.lat, p.lon]);
      const inView = all.some(p => map.getBounds().contains(p));
      if (!fitted && all.length && !(saved && inView)) map.fitBounds(all, { maxZoom: FIT_MAX_ZOOM, padding: [30, 30], animate: false });
      const approx = data.villages.reduce((n, v) => n + v.n, 0);
      stat.textContent = [
        data.pins.length < data.n_pins ? `cele mai noi ${num(data.pins.length)} din ${num(data.n_pins)} cu pin exact` : `${num(data.n_pins)} cu pin exact`,
        approx && `${num(approx)} aproximativ, pe sat`, data.unplaced && `${num(data.unplaced)} fără loc pe hartă`,
      ].filter(Boolean).join(' · ');
      ready = true; remember();
    }).catch(() => { stat.textContent = 'Harta nu s-a putut încărca. Reîncarcă pagina.'; });

    // ---- "where am I" ----
    const Locate = L.Control.extend({ options: { position: 'topleft' }, onAdd() {
      const bar = L.DomUtil.create('div', 'leaflet-bar'), b = el('button');
      b.type = 'button'; b.title = b.ariaLabel = 'Unde sunt eu';
      b.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="M20 4L4 11l7 2 2 7z"/></svg>';
      L.DomEvent.disableClickPropagation(bar);
      b.onclick = () => map.locate({ setView: true, maxZoom: PIN_ZOOM });
      bar.append(b);
      return bar;
    } });
    map.addControl(new Locate());
    let me = null;
    map.on('locationfound', e => { if (me) me.remove(); me = L.circleMarker(e.latlng, { radius: 7, color: '#fff', weight: 2, fillColor: '#B3261E', fillOpacity: 1 }).addTo(map); });
    map.on('locationerror', () => { stat.textContent = 'Browserul nu a dat locația ta.'; });
  }

  const big = document.getElementById('map');
  if (big) listMap(big);
  const small = document.getElementById('propmap');
  if (small) {     // build it (and request tiles) only when it is about to be seen
    const io = new IntersectionObserver(es => {
      if (es.some(e => e.isIntersecting)) { io.disconnect(); propertyMap(small); }
    }, { rootMargin: '200px' });
    io.observe(small);
  }
})();
