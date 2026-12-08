/* Intelligence tab core: data loading, routing, header, shared UI helpers.
 * Views register on window.Intel.views[id] = { title, render(el, ctx) }.
 * All data comes from data/kb_site/*.json (built by scripts/intel/build.py).
 */
(function () {
  'use strict';
  var KB = 'data/kb_site/';
  var VIEWS = [
    { id: 'today', label: "Today's Call" },
    { id: 'pulse', label: 'Broker Pulse' },
    { id: 'cycle', label: 'Cycle & Turning Points' },
    { id: 'track', label: 'Track Record' },
    { id: 'ask', label: 'Ask the Desk' },
    { id: 'library', label: 'Library & Zones' }
  ];
  var ZONE_COLOR = { Distress: 'teal', Soft: 'softgreen', Neutral: 'slate', Firm: 'amber', Overheated: 'coral' };
  var COLOR_HEX = { teal: '#2bb7a3', softgreen: '#6cc788', slate: '#8592a6', amber: '#e3b341', coral: '#f0776b', cobalt: '#4d7dff' };

  var Intel = window.Intel = window.Intel || {};
  Intel.views = Intel.views || {};
  Intel.VIEWS = VIEWS;
  Intel.ZONE_COLOR = ZONE_COLOR;
  Intel.COLOR_HEX = COLOR_HEX;
  Intel.state = { view: 'today', seg: null, mode: 'exec', mounted: false, rendered: {} };
  try { if (localStorage.getItem('intel_mode') === 'quant') Intel.state.mode = 'quant'; } catch (e) {}

  /* ---------- formatting ---------- */
  var MINUS = '−';
  var MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var f = Intel.fmt = {
    esc: function (s) {
      return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
      });
    },
    num: function (v, dp) {
      if (v == null || isNaN(v)) return '—';
      var s = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: dp || 0, maximumFractionDigits: dp || 0 });
      return (v < 0 && Number(s.replace(/,/g, '')) !== 0 ? MINUS : '') + s;
    },
    signed: function (v, dp) {
      if (v == null || isNaN(v)) return '—';
      var r = Number(v).toFixed(dp == null ? 1 : dp);
      if (Number(r) === 0) return Number(0).toFixed(dp == null ? 1 : dp);
      return (v > 0 ? '+' : MINUS) + Math.abs(Number(r)).toFixed(dp == null ? 1 : dp);
    },
    pct: function (v, dp) { return v == null || isNaN(v) ? '—' : f.signed(v, dp == null ? 1 : dp) + '%'; },
    rate: function (v) { return v == null || isNaN(v) ? '—' : Math.round(v * 100) + '%'; },
    ordinal: function (n) {
      n = Math.round(n); var s = ['th', 'st', 'nd', 'rd'], v = n % 100;
      return n + (s[(v - 20) % 10] || s[v] || s[0]);
    },
    dmy: function (iso) {
      if (!iso) return '—';
      var p = String(iso).slice(0, 10).split('-');
      if (p.length < 3) return iso;
      return Number(p[2]) + ' ' + MON[Number(p[1]) - 1] + ' ' + p[0];
    },
    my: function (iso) { if (!iso) return '—'; var p = String(iso).split('-'); return MON[Number(p[1]) - 1] + ' ' + p[0]; },
    plural: function (n, one, many) { return f.num(n) + ' ' + (n === 1 ? one : (many || one + 's')); },
    tone: function (v) { return v == null ? '—' : f.signed(v, 1); },
    toneColor: function (v) {
      if (v == null) return 'var(--text-muted)';
      if (v >= 1.5) return COLOR_HEX.teal; if (v >= 0.5) return COLOR_HEX.softgreen;
      if (v <= -1.5) return COLOR_HEX.coral; if (v <= -0.5) return COLOR_HEX.amber;
      return COLOR_HEX.slate;
    },
    ago: function (iso) {
      if (!iso) return '';
      var d = (Date.now() - new Date(iso).getTime()) / 864e5;
      if (d < 1) return 'today'; if (d < 2) return 'yesterday';
      return Math.floor(d) + ' days ago';
    }
  };

  Intel.zoneBadge = function (zone, extra) {
    var c = ZONE_COLOR[zone] || 'slate';
    return '<span class="ix-badge ix-c-' + c + '">' + f.esc(zone || '—') + (extra ? ' · ' + f.esc(extra) : '') + '</span>';
  };

  /* ---------- momentum (8-week rate trend + broker tone trend vs the call) ---------- */
  var MO_CLS = { 'with': 'teal', 'against': 'amber', 'held': 'cobalt', 'neutral': 'slate' };
  var MO_WORD = { 'with': 'confirms call', 'against': 'against call', 'held': 'call held back', 'neutral': 'no call change' };
  function spark(vals, color, label) {
    var v = (vals || []).filter(function (x) { return x != null && isFinite(x); });
    if (v.length < 3) return '<span></span>';
    var w = 100, h = 20, lo = Math.min.apply(null, v), hi = Math.max.apply(null, v), sp = (hi - lo) || 1;
    var pts = v.map(function (x, i) { return (i * w / (v.length - 1)).toFixed(1) + ',' + (h - 2 - (x - lo) / sp * (h - 4)).toFixed(1); }).join(' ');
    return '<svg class="ix-spark" viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="none" role="img" aria-label="' + f.esc(label) + '"><polyline fill="none" stroke="' + color + '" stroke-width="1.5" vector-effect="non-scaling-stroke" points="' + pts + '"/></svg>';
  }
  function arrow(m) { return m.rate_dir === 'rising' ? '▲' : m.rate_dir === 'falling' ? '▼' : '▶'; }
  // first sentence of the explanation, without the "(+6.5% in 8 weeks)" figure the panel already shows
  function moNote(m) {
    var t = String(m.text || '').split(/\.\s+(?=Broker tone)/)[0];
    return t.replace(/\s*\([^)]*in \d+ weeks\)/, '').replace(/\.?$/, '.');
  }
  // compact chip for tables: "▲ +6.5% · against call"
  Intel.momentumBadge = function (m) {
    if (!m || m.rate_8w_pct == null) return '';
    return '<span class="ix-badge ix-mo ix-c-' + (MO_CLS[m.align] || 'slate') + '" title="' + f.esc(m.text || '') + '">' +
      arrow(m) + ' ' + f.signed(m.rate_8w_pct, 1) + '% · ' + (MO_WORD[m.align] || '') + '</span>';
  };
  // panel for cards: header + chip, two aligned rows (rates, broker tone) with 26-week sparklines, one-line note
  Intel.momentumLine = function (m) {
    if (!m || (m.rate_8w_pct == null && m.tone_8w_chg == null)) return '';
    var cls = MO_CLS[m.align] || 'slate', wk = m.weeks || 8;
    var rows = '';
    if (m.rate_8w_pct != null)
      rows += '<span class="ix-mo-k">Rates</span>' + spark(m.rate_spark, COLOR_HEX[cls], 'rates, last 26 weeks') +
        '<b class="ix-mo-v ix-c-' + cls + '" title="8-week average rate vs ' + wk + ' weeks earlier">' + arrow(m) + ' ' + f.signed(m.rate_8w_pct, 1) + '%</b>';
    if (m.tone_8w_chg != null)
      rows += '<span class="ix-mo-k">Broker tone</span>' + spark(m.tone_spark, f.toneColor(m.tone_ma8), 'broker tone, last 26 weeks') +
        '<b class="ix-mo-v" style="color:' + f.toneColor(m.tone_ma8) + '" title="8-week average tone ' + f.tone(m.tone_ma8) + ' on the −5..+5 scale; change over ' + wk + ' weeks">' + f.signed(m.tone_8w_chg, 1) + '</b>';
    return '<div class="ix-mo-box" title="' + f.esc(m.text || '') + '">' +
      '<div class="ix-mo-hd"><span>Momentum, ' + wk + ' weeks</span><span class="ix-mo-chip ix-c-' + cls + '">' + (MO_WORD[m.align] || '') + '</span></div>' +
      '<div class="ix-mo-grid">' + rows + '</div>' +
      '<div class="ix-mo-note">' + f.esc(moNote(m)) + '</div></div>';
  };

  /* ---------- data ---------- */
  var cache = {};
  var manifestP = null;
  function manifest() {
    if (!manifestP) {
      manifestP = fetch(KB + 'manifest.json', { cache: 'no-cache' }).then(function (r) {
        if (!r.ok) throw new Error('manifest ' + r.status); return r.json();
      }).catch(function () { return { files: {} }; });
    }
    return manifestP;
  }
  Intel.load = function (name) {
    if (cache[name]) return cache[name];
    cache[name] = manifest().then(function (m) {
      var meta = (m.files || {})[name];
      var v = meta && meta.sha256 ? '?v=' + meta.sha256.slice(0, 10) : '';
      return fetch(KB + name + v).then(function (r) {
        if (!r.ok) throw new Error(name + ' HTTP ' + r.status);
        return r.json();
      });
    });
    cache[name].catch(function () { delete cache[name]; });
    return cache[name];
  };
  Intel.preload = function () {
    return Promise.all(['today_call.json', 'cycle_score.json'].map(Intel.load)).then(function () { return true; }, function () { return true; });
  };

  /* ---------- charts ---------- */
  Intel.charts = {};
  Intel.chart = function (wrap, id, config, tip) {
    if (typeof Chart === 'undefined' || !wrap) return null;
    if (Intel.charts[id]) { try { Intel.charts[id].destroy(); } catch (e) {} }
    wrap.innerHTML = '';
    var cv = document.createElement('canvas');
    cv.setAttribute('role', 'img');
    cv.setAttribute('aria-label', (config.options && config.options.ariaLabel) || id);
    wrap.appendChild(cv);
    config.options = config.options || {};
    config.options.responsive = true;
    config.options.maintainAspectRatio = false;
    config.options.plugins = config.options.plugins || {};
    config.options.plugins.legend = config.options.plugins.legend || { display: false };
    config.options.plugins.tooltip = {
      enabled: false,
      mode: config.options.interaction && config.options.interaction.mode || 'index',
      intersect: false,
      external: function (ctx) {
        if (!window.updateChartTooltip) return;
        var t = ctx.tooltip;
        if (!t || t.opacity === 0 || !t.dataPoints || !t.dataPoints.length) { window.updateChartTooltip(wrap, null); return; }
        var cfg = tip ? tip(t.dataPoints, ctx.chart) : null;
        if (!cfg) { window.updateChartTooltip(wrap, null); return; }
        cfg.caretX = t.caretX; cfg.caretY = t.caretY;
        window.updateChartTooltip(wrap, cfg);
      }
    };
    config.options.interaction = config.options.interaction || { mode: 'index', intersect: false };
    var ch = new Chart(cv, config);
    Intel.charts[id] = ch;
    if (window.chartRegistry) window.chartRegistry['ix_' + id] = ch;
    wrap.addEventListener('mouseleave', function () { if (window.updateChartTooltip) window.updateChartTooltip(wrap, null); });
    return ch;
  };
  Intel.axis = function (extra) {
    var o = { grid: { color: 'rgba(28,35,51,.6)', drawTicks: false }, border: { display: false },
      ticks: { color: '#7a8494', font: { family: 'IBM Plex Sans', size: 11 }, padding: 6 } };
    for (var k in extra || {}) o[k] = extra[k];
    return o;
  };

  /* ---------- small UI pieces ---------- */
  Intel.toast = function (msg) {
    var t = document.createElement('div'); t.className = 'ix-toast'; t.textContent = msg;
    document.body.appendChild(t); setTimeout(function () { t.remove(); }, 2200);
  };
  var lastFocus = null;
  Intel.closeOverlay = function () {
    document.querySelectorAll('.ix-drawer,.ix-drawer-back,.ix-modal').forEach(function (n) { n.remove(); });
    document.removeEventListener('keydown', escClose);
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  };
  function escClose(e) { if (e.key === 'Escape') Intel.closeOverlay(); }
  Intel.drawer = function (title, html, kind) {
    Intel.closeOverlay();
    lastFocus = document.activeElement;
    var back = document.createElement('div'); back.className = 'ix-drawer-back';
    back.addEventListener('click', Intel.closeOverlay);
    var d = document.createElement('div');
    d.className = kind === 'modal' ? 'ix-modal' : 'ix-drawer';
    d.setAttribute('role', 'dialog'); d.setAttribute('aria-modal', 'true'); d.setAttribute('aria-label', title);
    d.innerHTML = (kind === 'modal'
      ? '<div class="ix-card-hd" style="margin-bottom:6px"><h3 style="margin:0;font:700 14px IBM Plex Sans,sans-serif;color:var(--text-bright)">' + f.esc(title) + '</h3><button class="ix-btn" data-close aria-label="Close">✕</button></div><div class="content"></div>'
      : '<header><h3>' + f.esc(title) + '</h3><button class="ix-btn" data-close aria-label="Close">✕</button></header><div class="content"></div>');
    d.querySelector('.content').innerHTML = html;
    d.querySelector('[data-close]').addEventListener('click', Intel.closeOverlay);
    document.body.appendChild(back); document.body.appendChild(d);
    document.addEventListener('keydown', escClose);
    var first = d.querySelector('input,select,button:not([data-close])') || d.querySelector('[data-close]');
    if (first) first.focus();
    return d.querySelector('.content');
  };

  /* sortable table: cols = [{k, label, r (right-align), fmt(row) -> html, sort(row) -> value, q (quant only), cls}] */
  Intel.table = function (el, cols, rows, opts) {
    opts = opts || {};
    var st = { k: opts.sortKey || null, dir: opts.sortDir || -1, limit: opts.limit || 0 };
    function draw() {
      var data = rows.slice();
      if (st.k) {
        var col = cols.filter(function (c) { return c.k === st.k; })[0];
        var val = col && col.sort ? col.sort : function (r) { return r[st.k]; };
        data.sort(function (a, b) {
          var x = val(a), y = val(b);
          if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
          return (x > y ? 1 : x < y ? -1 : 0) * st.dir;
        });
      }
      var shown = st.limit && data.length > st.limit ? data.slice(0, st.limit) : data;
      var h = '<div class="ix-table-wrap"' + (opts.maxH ? ' style="max-height:' + opts.maxH + 'px"' : '') + '><table class="ix-table' + (opts.cls ? ' ' + opts.cls : '') + '"><thead><tr>';
      cols.forEach(function (c) {
        var arrow = st.k === c.k ? (st.dir > 0 ? ' ▴' : ' ▾') : '';
        h += '<th class="' + (c.r ? 'r ' : '') + (c.nosort ? '' : 'ix-sort ') + (c.q ? 'ix-q' : '') + '" data-k="' + c.k + '"' +
          (c.tip ? ' title="' + f.esc(c.tip) + '"' : '') + (c.nosort ? '' : ' tabindex="0" aria-sort="' + (st.k === c.k ? (st.dir > 0 ? 'ascending' : 'descending') : 'none') + '"') + '>' + c.label + arrow + '</th>';
      });
      h += '</tr></thead><tbody>';
      shown.forEach(function (r, i) {
        h += '<tr' + (opts.onRow ? ' class="ix-click" data-i="' + data.indexOf(r) + '" tabindex="0"' : '') + '>';
        cols.forEach(function (c) {
          var v = c.fmt ? c.fmt(r) : f.esc(r[c.k] == null ? '—' : r[c.k]);
          h += '<td class="' + (c.r ? 'r ' : '') + (c.q ? 'ix-q ' : '') + (c.cls || '') + '">' + v + '</td>';
        });
        h += '</tr>';
      });
      if (!shown.length) h += '<tr><td colspan="' + cols.length + '" class="ix-muted">' + (opts.empty || 'No rows.') + '</td></tr>';
      h += '</tbody></table></div>';
      if (st.limit && data.length > st.limit) h += '<button class="ix-btn ix-more">Show all ' + data.length + '</button>';
      el.innerHTML = h;
      el.querySelectorAll('th.ix-sort').forEach(function (th) {
        function go() { var k = th.dataset.k; if (st.k === k) st.dir = -st.dir; else { st.k = k; st.dir = -1; } draw(); }
        th.addEventListener('click', go);
        th.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); });
      });
      var more = el.querySelector('.ix-more'); if (more) more.addEventListener('click', function () { st.limit = 0; draw(); });
      if (opts.onRow) el.querySelectorAll('tr.ix-click').forEach(function (tr) {
        function go() { opts.onRow(data[Number(tr.dataset.i)]); }
        tr.addEventListener('click', go);
        tr.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); });
      });
    }
    draw();
  };

  Intel.csv = function (filename, header, rows) {
    var esc = function (v) { v = v == null ? '' : String(v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
    var txt = [header.map(esc).join(',')].concat(rows.map(function (r) { return r.map(esc).join(','); })).join('\n');
    var a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([txt], { type: 'text/csv' }));
    a.download = filename; document.body.appendChild(a); a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 500);
  };

  Intel.skeleton = function (el, rows) {
    var h = '';
    for (var i = 0; i < (rows || 3); i++) h += '<div class="ix-skel" style="height:' + (i ? 120 : 160) + 'px;margin-bottom:14px"></div>';
    el.innerHTML = h;
  };
  Intel.fail = function (el, err) {
    el.innerHTML = '<div class="ix-err"><b>This view could not load.</b> ' + f.esc(err && err.message || err) +
      ' <button class="ix-btn" style="margin-left:8px" data-retry>Retry</button></div>';
    var b = el.querySelector('[data-retry]');
    if (b) b.addEventListener('click', function () { Intel.state.rendered[Intel.state.view] = false; Intel.show(Intel.state.view, Intel.state.seg); });
  };

  /* ---------- routing ---------- */
  function setHash() {
    var segView = ['cycle', 'pulse', 'library'].indexOf(Intel.state.view) >= 0;
    var h = '#intel/' + Intel.state.view + (segView && Intel.state.seg ? '/' + Intel.state.seg : '');
    if (location.hash !== h && history.replaceState) history.replaceState(null, '', h);
  }
  Intel.parseHash = function () {
    var m = /^#intel(?:\/([a-z]+))?(?:\/([a-z_]+))?/.exec(location.hash || '');
    if (!m) return null;
    return { view: VIEWS.some(function (v) { return v.id === m[1]; }) ? m[1] : 'today', seg: m[2] || null };
  };

  Intel.show = function (view, seg) {
    var root = document.getElementById('tab-intelligence');
    if (!root) return;
    if (!Intel.state.mounted) Intel.mount();
    if (!VIEWS.some(function (v) { return v.id === view; })) view = 'today';
    var prevSeg = Intel.state.seg;
    Intel.state.view = view;
    if (seg !== undefined) Intel.state.seg = seg;
    root.querySelectorAll('.ix-tab').forEach(function (b) {
      var on = b.dataset.view === view;
      b.setAttribute('aria-selected', on ? 'true' : 'false'); b.tabIndex = on ? 0 : -1;
    });
    root.querySelectorAll('.ix-view').forEach(function (p) { p.hidden = p.dataset.view !== view; });
    var el = root.querySelector('.ix-view[data-view="' + view + '"]');
    var v = Intel.views[view];
    if (window.currentTab === 'intelligence') setHash();
    if (!v) { el.innerHTML = '<div class="ix-empty">Loading module…</div>'; return; }
    if (!Intel.state.rendered[view]) {
      Intel.state.rendered[view] = true;
      Intel.skeleton(el);
      Promise.resolve().then(function () { return v.render(el); }).catch(function (e) {
        console.error('[Intel]', view, e); Intel.state.rendered[view] = false; Intel.fail(el, e);
      });
    } else if (v.focus && seg !== undefined && seg !== prevSeg) {
      v.focus(Intel.state.seg);
    }
    if (v.onShow) try { v.onShow(); } catch (e) {}
  };
  Intel.go = function (view, seg) {
    if (window.currentTab !== 'intelligence' && typeof window.switchTab === 'function') {
      Intel.state.view = view; if (seg !== undefined) Intel.state.seg = seg;
      window.switchTab('intelligence');
      return;
    }
    Intel.show(view, seg);
    var root = document.getElementById('tab-intelligence');
    if (root && root.getBoundingClientRect().top < 0) root.scrollIntoView({ block: 'start' });
  };
  Intel.setSeg = function (seg) {
    Intel.state.seg = seg;
    if (window.currentTab === 'intelligence') setHash();
  };

  Intel.setMode = function (mode) {
    Intel.state.mode = mode;
    try { localStorage.setItem('intel_mode', mode); } catch (e) {}
    var root = document.getElementById('tab-intelligence');
    root.classList.toggle('ix-quant', mode === 'quant');
    root.querySelectorAll('.ix-toggle button').forEach(function (b) { b.setAttribute('aria-pressed', b.dataset.mode === mode ? 'true' : 'false'); });
    Object.keys(Intel.charts).forEach(function (k) { try { Intel.charts[k].resize(); } catch (e) {} });
    VIEWS.forEach(function (v) { var m = Intel.views[v.id]; if (m && m.onMode && Intel.state.rendered[v.id]) try { m.onMode(mode); } catch (e) {} });
  };

  function pillHtml(sum) {
    if (!sum) return '';
    var bad = (sum.stale || 0) > 0, warn = (sum.warn || 0) > 0;
    var col = bad ? COLOR_HEX.coral : warn ? COLOR_HEX.amber : COLOR_HEX.teal;
    var denom = (sum.total || 0) - (sum.superseded || 0);
    return '<span class="ix-dot" style="background:' + col + '"></span>Pipeline ' + f.num(sum.ok) + '/' + f.num(denom) + ' OK' +
      (sum.warn ? ' · ' + sum.warn + ' warn' : '') + (sum.stale ? ' · ' + sum.stale + ' stale' : '');
  }

  Intel.mount = function () {
    var root = document.getElementById('tab-intelligence');
    if (!root || Intel.state.mounted) return;
    Intel.state.mounted = true;
    root.classList.add('ix-root');
    var host = root.querySelector('#ixRoot') || root;
    var h = '<div class="ix-head"><div class="ix-tabs" role="tablist" aria-label="Intelligence views">';
    VIEWS.forEach(function (v) {
      h += '<button class="ix-tab" role="tab" data-view="' + v.id + '" id="ix-tab-' + v.id + '" aria-controls="ix-view-' + v.id + '" aria-selected="false">' + v.label + '</button>';
    });
    h += '</div><div class="ix-subbar"><div class="ix-fresh" id="ixFresh"><span class="ix-skel" style="width:280px;height:14px"></span></div>' +
      '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">' +
      '<div class="ix-toggle" role="group" aria-label="Detail level"><button data-mode="exec" aria-pressed="true" title="Verdicts and key numbers only">Executive</button><button data-mode="quant" aria-pressed="false" title="Adds percentiles, bands, sample sizes and diagnostics">Quantitative</button></div>' +
      '</div></div></div>';
    VIEWS.forEach(function (v) {
      h += '<section class="ix-view" role="tabpanel" data-view="' + v.id + '" id="ix-view-' + v.id + '" aria-labelledby="ix-tab-' + v.id + '" hidden></section>';
    });
    host.innerHTML = h;
    var tabs = root.querySelectorAll('.ix-tab');
    tabs.forEach(function (b, i) {
      b.addEventListener('click', function () { Intel.show(b.dataset.view); });
      b.addEventListener('keydown', function (e) {
        var j = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : null;
        if (j == null) return;
        j = (j + tabs.length) % tabs.length; tabs[j].focus(); Intel.show(tabs[j].dataset.view);
      });
    });
    root.querySelectorAll('.ix-toggle button').forEach(function (b) {
      b.addEventListener('click', function () { Intel.setMode(b.dataset.mode); });
    });
    Intel.setMode(Intel.state.mode);

    Intel.load('today_call.json').then(function (t) {
      var fr = document.getElementById('ixFresh');
      fr.innerHTML = '<span>Market data to <b>' + f.dmy(t.market_as_of) + '</b></span>' +
        '<span>Broker reports to <b>' + f.dmy(t.kb_through) + '</b></span>' +
        '<span class="ix-q">Built ' + f.esc(String(t.built_utc || '').replace('T', ' ').replace('Z', ' UTC')) + '</span>';
    }).catch(function () { document.getElementById('ixFresh').textContent = ''; });
  };

  /* Re-layout charts (called by the site's stale-canvas guard and product changes). */
  Intel.refresh = function () {
    Object.keys(Intel.charts).forEach(function (k) { try { Intel.charts[k].resize(); Intel.charts[k].update('none'); } catch (e) {} });
  };
  window.IntelRefresh = Intel.refresh;

  /* Called by switchTab('intelligence'). */
  Intel.enter = function () {
    Intel.show(Intel.state.view, Intel.state.seg);
  };

  /* Deep links: #intel/<view>[/<seg>] opens the tab on load and on hash change. */
  function fromHash() {
    var p = Intel.parseHash();
    if (!p) return;
    if (window.currentTab !== 'intelligence' && typeof window.switchTab === 'function') {
      Intel.state.view = p.view; if (p.seg) Intel.state.seg = p.seg;
      window.switchTab('intelligence');
    } else if (window.currentTab === 'intelligence') {
      Intel.show(p.view, p.seg || Intel.state.seg);
    }
  }
  window.addEventListener('hashchange', fromHash);
  Intel.bootHash = fromHash;
  function boot() {
    if (!Intel.parseHash()) return;
    var tries = 0;
    (function wait() {
      if (typeof window.switchTab === 'function' && window.DATA && window.DATA.loaded) fromHash();
      else if (tries++ < 150) setTimeout(wait, 100);
    })();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
})();
