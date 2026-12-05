/* Research tab: Broker Library + SSY Capesize Routes (self-contained). */
(function () {
  'use strict';

  var LIB_BASE = 'data/kb_site/library/';
  var ROUTES_URL = 'data/kb_site/ssy_routes.json';
  var STALE_DAYS = 21;
  var PAGE = 40;
  var SPLIT_BY_YEAR = ['baltic', 'breakwave', 'fearnleys']; // published as <slug>_<year>.json

  var lib = { index: null, now: null, files: {}, open: null, filter: '', loading: false };
  var routes = { data: null, selected: null, loading: false };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function el(id) { return document.getElementById(id); }
  function fetchJson(url) {
    return fetch(url, { cache: 'no-cache' }).then(function (r) {
      if (!r.ok) throw new Error(url + ' HTTP ' + r.status);
      return r.json();
    });
  }
  function fmt(v, d) {
    return (typeof v === 'number' && isFinite(v)) ? v.toFixed(d == null ? 2 : d) : '-';
  }
  function signed(v) {
    if (typeof v !== 'number' || !isFinite(v)) return '<span class="rs-chg-flat">-</span>';
    var cls = v > 0 ? 'rs-dir-up' : (v < 0 ? 'rs-dir-down' : 'rs-chg-flat');
    return '<span class="' + cls + '">' + (v > 0 ? '+' : '') + v.toFixed(2) + '</span>';
  }
  function dayNum(s) { return Date.parse(s + 'T00:00:00Z') / 86400000; }
  function setMeta(id, text) { var m = el(id); if (m) m.textContent = text || ''; }
  function fail(bodyId, err) {
    var b = el(bodyId);
    if (b) b.innerHTML = '<div class="intel-empty">Failed to load: ' + esc(err && err.message) + '</div>';
  }

  /* ---------------- Broker Library ---------------- */

  function cadenceOf(pub) {
    var dates = [];
    Object.keys(pub.series || {}).forEach(function (k) {
      (pub.series[k].issues || []).forEach(function (d) { dates.push(d); });
    });
    dates = dates.filter(function (d) { return d >= (pub.latest ? (Number(pub.latest.slice(0, 4)) - 2) + pub.latest.slice(4) : '0'); });
    dates.sort();
    var uniq = dates.filter(function (d, i) { return i === 0 || d !== dates[i - 1]; });
    if (uniq.length < 4) return '';
    var gaps = [];
    for (var i = 1; i < uniq.length; i++) gaps.push(dayNum(uniq[i]) - dayNum(uniq[i - 1]));
    gaps.sort(function (a, b) { return a - b; });
    var med = gaps[Math.floor(gaps.length / 2)];
    if (med <= 1.5) return 'daily';
    if (med <= 9) return 'weekly';
    if (med <= 20) return 'fortnightly';
    if (med <= 45) return 'monthly';
    if (med <= 120) return 'quarterly';
    return 'annual';
  }

  function renderLibraryList() {
    var body = el('researchLibraryBody');
    if (!body || !lib.index) return;
    var pubs = lib.index.publishers;
    var q = lib.filter.trim().toLowerCase();
    var rows = Object.keys(pubs).map(function (slug) {
      var p = pubs[slug];
      return { slug: slug, name: p.name || slug, count: p.doc_count || 0, latest: p.latest || '', cadence: cadenceOf(p) };
    }).filter(function (r) {
      return !q || r.name.toLowerCase().indexOf(q) >= 0 || r.slug.indexOf(q) >= 0;
    }).sort(function (a, b) { return b.latest.localeCompare(a.latest) || a.name.localeCompare(b.name); });

    var html = '<div class="rs-lib-controls"><input type="search" id="researchLibrarySearch" class="rs-lib-search" ' +
      'placeholder="Search publishers" value="' + esc(lib.filter) + '" autocomplete="off">' +
      '<span class="rs-lib-count">' + rows.length + ' of ' + Object.keys(pubs).length + ' publishers</span></div>';
    html += '<table class="rs-table rs-lib-table"><thead><tr><th>Publisher</th><th>Issues</th><th>Latest issue</th><th>Cadence</th></tr></thead><tbody>';
    rows.forEach(function (r) {
      html += '<tr class="rs-lib-row' + (lib.open === r.slug ? ' active' : '') + '" data-slug="' + esc(r.slug) + '">' +
        '<td>' + esc(r.name) + '</td><td class="rs-num">' + r.count + '</td><td class="rs-num">' + esc(r.latest || '-') +
        '</td><td>' + esc(r.cadence || '-') + '</td></tr>';
      if (lib.open === r.slug) html += '<tr class="rs-lib-detail-row"><td colspan="4"><div id="researchLibraryDetail"></div></td></tr>';
    });
    if (!rows.length) html += '<tr><td colspan="4" class="rs-lib-none">No publisher matches.</td></tr>';
    html += '</tbody></table>';
    body.innerHTML = html;

    var inp = el('researchLibrarySearch');
    inp.addEventListener('input', function () {
      lib.filter = inp.value;
      var pos = inp.selectionStart;
      renderLibraryList();
      var n = el('researchLibrarySearch');
      n.focus();
      try { n.setSelectionRange(pos, pos); } catch (e) { /* ignore */ }
    });
    Array.prototype.forEach.call(body.querySelectorAll('.rs-lib-row'), function (tr) {
      tr.addEventListener('click', function () { openPublisher(tr.getAttribute('data-slug')); });
    });
    if (lib.open) renderDetail(lib.open);
  }

  function openPublisher(slug) {
    lib.open = (lib.open === slug) ? null : slug;
    renderLibraryList();
    if (!lib.open) return;
    var st = lib.files[slug];
    if (!st) {
      st = lib.files[slug] = { issues: [], years: [], nextYear: null, split: false, done: false, shown: PAGE, series: '', err: null };
      var pub = lib.index.publishers[slug];
      var latestYear = pub && pub.latest ? Number(pub.latest.slice(0, 4)) : null;
      var splitFirst = SPLIT_BY_YEAR.indexOf(slug) >= 0 && latestYear;
      if (splitFirst) { st.split = true; st.nextYear = latestYear; }
      (splitFirst ? loadYear(slug).then(function () { renderDetail(slug); }) : loadFile(slug, LIB_BASE + slug + '.json').then(function () {
        renderDetail(slug);
      }, function () {
        if (!latestYear) { st.err = 'no file'; renderDetail(slug); return; }
        st.split = true;
        st.nextYear = latestYear;
        return loadYear(slug).then(function () { renderDetail(slug); });
      }));
    }
    renderDetail(slug);
  }

  function loadFile(slug, url) {
    return fetchJson(url).then(function (j) {
      var st = lib.files[slug];
      st.issues = st.issues.concat(j.issues || []);
      st.issues.sort(function (a, b) { return (b.published_at || '').localeCompare(a.published_at || ''); });
      st.done = !st.split;
    });
  }
  function loadYear(slug) {
    var st = lib.files[slug];
    var pub = lib.index.publishers[slug];
    var firstYear = pub && pub.first ? Number(pub.first.slice(0, 4)) : 0;
    var y = st.nextYear;
    if (y == null || y < firstYear) { st.done = true; return Promise.resolve(); }
    st.nextYear = y - 1;
    if (st.nextYear < firstYear) st.done = true;
    return loadFile(slug, LIB_BASE + slug + '_' + y + '.json').then(function () {
      st.done = st.nextYear < firstYear;
    }).catch(function (e) { st.err = e.message; st.done = true; });
  }

  function renderDetail(slug) {
    var box = el('researchLibraryDetail');
    var st = lib.files[slug];
    if (!box || !st) return;
    var pub = lib.index.publishers[slug] || {};
    if (st.err && !st.issues.length) { box.innerHTML = '<div class="intel-empty">Failed to load: ' + esc(st.err) + '</div>'; return; }
    if (!st.issues.length) { box.innerHTML = '<div class="intel-empty">Loading issues...</div>'; return; }
    var seriesList = {};
    st.issues.forEach(function (i) { if (i.series) seriesList[i.series] = (seriesList[i.series] || 0) + 1; });
    var names = Object.keys(seriesList).sort();
    var list = st.series ? st.issues.filter(function (i) { return i.series === st.series; }) : st.issues;
    var html = '<div class="rs-lib-detail-head">' + esc(pub.name || slug) + ' &middot; ' + esc(pub.doc_count || '') +
      ' issues &middot; ' + esc(pub.first || '') + ' to ' + esc(pub.latest || '') + ' &middot; loaded ' + st.issues.length;
    if (names.length > 1) {
      html += ' &middot; <select id="researchLibrarySeries" class="rs-lib-select"><option value="">All series</option>';
      names.forEach(function (n) {
        html += '<option value="' + esc(n) + '"' + (st.series === n ? ' selected' : '') + '>' + esc(n) + ' (' + seriesList[n] + ')</option>';
      });
      html += '</select>';
    }
    html += '</div><table class="rs-table"><thead><tr><th>Date</th><th>Series</th><th>Title</th><th>Source</th></tr></thead><tbody>';
    list.slice(0, st.shown).forEach(function (i) {
      var link = i.src_link || i.md_link || '';
      html += '<tr><td class="rs-num">' + esc(i.published_at || '-') + '</td><td>' + esc(i.series || '') + '</td><td>' + esc(i.title || '') +
        (i.summary ? '<div class="rs-lib-summary">' + esc(i.summary) + '</div>' : '') + '</td><td>' +
        (link ? '<a href="' + esc(link) + '" target="_blank" rel="noopener">source</a>' : '-') + '</td></tr>';
    });
    html += '</tbody></table>';
    var more = list.length > st.shown, older = st.split && !st.done;
    if (more || older) {
      html += '<div class="rs-lib-more">';
      if (more) html += '<button type="button" class="rs-tl-btn" id="researchLibraryMore">Show more (' + (list.length - st.shown) + ' loaded)</button> ';
      if (older) html += '<button type="button" class="rs-tl-btn" id="researchLibraryOlder">Load earlier year (' + esc(st.nextYear) + ')</button>';
      html += '</div>';
    }
    box.innerHTML = html;
    var sel = el('researchLibrarySeries');
    if (sel) sel.addEventListener('change', function () { st.series = sel.value; st.shown = PAGE; renderDetail(slug); });
    var m = el('researchLibraryMore');
    if (m) m.addEventListener('click', function () { st.shown += PAGE; renderDetail(slug); });
    var o = el('researchLibraryOlder');
    if (o) o.addEventListener('click', function () { o.disabled = true; loadYear(slug).then(function () { st.shown += PAGE; renderDetail(slug); }); });
  }

  function loadLibrary() {
    if (lib.index) { renderLibraryList(); return; }
    if (lib.loading) return;
    lib.loading = true;
    Promise.all([fetchJson(LIB_BASE + 'index.json'), fetchJson(LIB_BASE + 'now.json').catch(function () { return null; })]).then(function (r) {
      lib.index = r[0]; lib.now = r[1]; lib.loading = false;
      var m = lib.index.meta || {};
      var c = lib.index.counts || {};
      setMeta('researchLibraryMeta', (c.publishers || Object.keys(lib.index.publishers).length) + ' publishers, ' + (c.total_docs || '') +
        ' issues | KB through ' + (m.kb_through || '-') + ' | built ' + String(m.built_at || '-').slice(0, 10));
      renderLibraryList();
    }).catch(function (e) { lib.loading = false; fail('researchLibraryBody', e); });
  }

  /* ---------------- SSY Capesize Routes ---------------- */

  function routeKey(r) { return r.basin + '|' + r.route; }

  function renderRoutes() {
    var body = el('researchRoutesBody');
    var d = routes.data;
    if (!body || !d) return;
    var newest = d.routes.reduce(function (m, r) { return r.latest_date > m ? r.latest_date : m; }, '');
    var isStale = function (r) { return dayNum(newest) - dayNum(r.latest_date) > STALE_DAYS; };
    var active = d.routes.filter(function (r) { return !isStale(r); });
    var stale = d.routes.filter(isStale);
    var basins = [];
    active.forEach(function (r) { if (basins.indexOf(r.basin) < 0) basins.push(r.basin); });
    setMeta('researchRoutesMeta', active.length + ' active, ' + stale.length + ' discontinued | latest ' + newest + ' | built ' + String(d.meta.built_utc || '-').slice(0, 10));

    function row(r, flag) {
      return '<tr class="rs-route-row' + (routes.selected === routeKey(r) ? ' active' : '') + '" data-key="' + esc(routeKey(r)) + '">' +
        '<td>' + esc(r.route) + (flag ? ' <span class="rs-stale-badge">STALE</span>' : '') + '</td><td>' + esc(r.unit) +
        '</td><td>' + esc(r.cargo_size || '') + '</td><td class="rs-num">' + fmt(r.latest_value) + '</td><td class="rs-num">' + signed(r.change_ww) +
        '</td><td class="rs-num">' + signed(r.change_4w) + '</td><td class="rs-num">' + esc(r.latest_date) + '</td></tr>' +
        (routes.selected === routeKey(r) ? '<tr class="rs-lib-detail-row"><td colspan="7"><div class="rs-chart-wrap"><canvas id="researchRouteChart"></canvas></div></td></tr>' : '');
    }
    var head = '<thead><tr><th>Route</th><th>Unit</th><th>Cargo</th><th>Latest</th><th>w/w</th><th>4w</th><th>Date</th></tr></thead>';
    var html = '';
    basins.forEach(function (b) {
      html += '<div class="rs-route-basin">' + esc(b) + '</div><table class="rs-table">' + head + '<tbody>' +
        active.filter(function (r) { return r.basin === b; }).map(function (r) { return row(r, false); }).join('') + '</tbody></table>';
    });
    if (stale.length) {
      html += '<details class="rs-route-disc"' + (stale.some(function (r) { return routes.selected === routeKey(r); }) ? ' open' : '') +
        '><summary>Discontinued routes (' + stale.length + '), no print within ' + STALE_DAYS + ' days of ' + esc(newest) + '</summary><table class="rs-table">' + head + '<tbody>' +
        stale.map(function (r) { return row(r, true); }).join('') + '</tbody></table></details>';
    }
    if (d.indices && d.indices.length) {
      html += '<div class="rs-route-basin">Capesize indices</div><table class="rs-table"><thead><tr><th>Basin</th><th>Latest</th><th>w/w</th><th>4w</th><th>1y</th><th>Date</th></tr></thead><tbody>' +
        d.indices.map(function (x) {
          return '<tr><td>' + esc(x.basin) + '</td><td class="rs-num">' + fmt(x.latest_index, 0) + '</td><td class="rs-num">' + signed(x.change_prev) +
            '</td><td class="rs-num">' + signed(x.change_4w) + '</td><td class="rs-num">' + signed(x.change_1y) + '</td><td class="rs-num">' + esc(x.latest_date) + '</td></tr>';
        }).join('') + '</tbody></table>';
    }
    html += '<div class="rs-foot">Source: ' + esc(d.meta.source || '-') + '. ' + esc(d.meta.unit_notes || '') + '</div>';
    body.innerHTML = html;
    Array.prototype.forEach.call(body.querySelectorAll('.rs-route-row'), function (tr) {
      tr.addEventListener('click', function () {
        var k = tr.getAttribute('data-key');
        routes.selected = routes.selected === k ? null : k;
        renderRoutes();
      });
    });
    if (routes.selected) drawRoute();
  }

  function drawRoute() {
    var r = routes.data.routes.filter(function (x) { return routeKey(x) === routes.selected; })[0];
    var canvas = el('researchRouteChart');
    if (!r || !canvas || !window.Chart) return;
    var h = (r.history || []).filter(function (p) { return typeof p.rate_curr === 'number'; });
    var cfg = {
      type: 'line',
      data: {
        labels: h.map(function (p) { return p.date; }),
        datasets: [{
          label: r.route + ' (' + r.unit + ')', data: h.map(function (p) { return p.rate_curr; }),
          borderColor: '#58a6ff', backgroundColor: 'rgba(88,166,255,0.08)', borderWidth: 1.5, pointRadius: 0, tension: 0.1, fill: false
        }]
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: { legend: { labels: { color: '#8b949e' } } },
        scales: {
          x: { ticks: { color: '#8b949e', maxTicksLimit: 10 }, grid: { color: 'rgba(255,255,255,0.04)' } },
          y: { ticks: { color: '#8b949e' }, grid: { color: 'rgba(255,255,255,0.04)' } }
        }
      }
    };
    if (typeof window.updateOrCreateChart === 'function') window.updateOrCreateChart('researchRouteChart', canvas, cfg);
    else new window.Chart(canvas, cfg);
  }

  function loadRoutes() {
    if (routes.data) { renderRoutes(); return; }
    if (routes.loading) return;
    routes.loading = true;
    fetchJson(ROUTES_URL).then(function (j) { routes.data = j; routes.loading = false; renderRoutes(); })
      .catch(function (e) { routes.loading = false; fail('researchRoutesBody', e); });
  }

  window.renderLibraryRoutes = function () {
    if (!el('researchLibrary') && !el('researchRoutes')) return;
    loadLibrary();
    loadRoutes();
  };
})();
