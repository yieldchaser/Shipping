/* Fleet Pulse: Drewry-style fleet indicators from our own daily Signal Ocean AIS read.
   Data: data/views/signal/fleet_pulse.json (scripts/derived/build_fleet_pulse.py, daily 10:00 IST).
   Rendered into #subviewPulse of the Tracking tab (setTrackingSubView('pulse')). */
(function () {
  'use strict';
  var DATA = null, LOADING = null, SECTOR = 'all', OPEN = null;
  var SECTORS = ['Dry bulk', 'Crude tankers', 'Product tankers', 'Gas'];
  var METRICS = [
    { k: 'laden_pct', label: 'Laden', unit: '%', dp: 0, tip: 'Share of the class sailing laden today (Signal operational status). Closest free proxy for Drewry fleet utilisation; not the same method.' },
    { k: 'laden_kn', label: 'Laden speed', unit: ' kn', dp: 1, tip: 'Mean speed of laden ships at sea (faster than 5 kn). Owners speed up when rates pay for the fuel.' },
    { k: 'ballast_kn', label: 'Ballast speed', unit: ' kn', dp: 1, tip: 'Mean speed of empty ships at sea (faster than 5 kn), heading to their next cargo.' },
    { k: 'idle_pct', label: 'Stopped', unit: '%', dp: 0, tip: 'Share of the class stopped (under 1 kn): at anchor, at berth or waiting. Rising = slack or congestion.' }
  ];

  function css() {
    if (document.getElementById('fpCss')) return;
    var s = document.createElement('style');
    s.id = 'fpCss';
    s.textContent = [
      '#subviewPulse .fp-hud{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}',
      '@media(max-width:900px){#subviewPulse .fp-hud{grid-template-columns:repeat(2,minmax(0,1fr))}}',
      '#subviewPulse .fp-bar{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;background:#0e141c;padding:8px 12px;border:1px solid var(--border);border-radius:4px}',
      '#subviewPulse .fp-note{font-size:var(--fs-micro,11px);color:var(--text-muted);line-height:1.5}',
      '#subviewPulse .fp-table{width:100%;table-layout:auto}',
      '#subviewPulse .fp-table td,#subviewPulse .fp-table th{white-space:nowrap;padding-left:8px;padding-right:8px}',
      '#subviewPulse .fp-table td.num,#subviewPulse .fp-table th.num{text-align:right;font-variant-numeric:tabular-nums}',
      '#subviewPulse .fp-sec td{background:#0e141c;color:var(--text-muted);font-weight:600;font-size:11px;letter-spacing:.04em;text-transform:uppercase}',
      '#subviewPulse .fp-row{cursor:pointer}',
      '#subviewPulse .fp-row:hover td{background:rgba(255,255,255,.03)}',
      '#subviewPulse .fp-row.open td{background:rgba(88,166,255,.06)}',
      '#subviewPulse .fp-chg{display:block;font-size:10.5px;line-height:1.2;margin-top:1px}',
      '#subviewPulse .fp-up{color:var(--green)}#subviewPulse .fp-dn{color:var(--red)}#subviewPulse .fp-flat{color:var(--text-muted)}',
      '#subviewPulse .fp-new{font-size:10px;color:var(--text-muted);border:1px solid var(--border);border-radius:3px;padding:0 4px}',
      '#subviewPulse .fp-detail td{padding:10px 12px;background:#0b1118}',
      '#subviewPulse .fp-charts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}',
      '@media(max-width:900px){#subviewPulse .fp-charts{grid-template-columns:repeat(2,minmax(0,1fr))}}',
      '#subviewPulse .fp-chart-t{font-size:11px;color:var(--text-muted);font-weight:600;margin-bottom:4px;display:flex;justify-content:space-between}',
      '#subviewPulse .fp-chart svg{display:block;width:100%;height:70px}'
    ].join('\n');
    document.head.appendChild(s);
  }

  function esc(t) { return String(t == null ? '' : t).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function fmt(v, dp, unit) { return v == null ? '—' : (+v).toFixed(dp) + (unit || ''); }
  function fdate(iso) {
    if (!iso) return '—';
    var d = new Date(iso + 'T00:00:00Z');
    return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
  }
  function col(k) { return DATA.header.columns.indexOf(k); }

  // 4-week change, colour: for laden share and speeds up = firmer market (green); for stopped share up = slacker (red)
  function chg(c, m) {
    var v = c.chg_4w ? c.chg_4w[m.k] : null;
    if (v == null) return '';
    var unit = m.unit === '%' ? ' pp' : ' kn';
    var good = m.k === 'idle_pct' ? v < 0 : v > 0;
    var cls = Math.abs(v) < (m.unit === '%' ? 1 : 0.1) ? 'fp-flat' : (good ? 'fp-up' : 'fp-dn');
    var tip = 'Change since ' + fdate(c.chg_4w.vs) + ', measured on the ' + c.chg_4w.matched_ships + ' ships read on both days (so changes in which ships we track do not count as market moves)';
    return '<span class="fp-chg ' + cls + '" data-tooltip="' + esc(tip) + '">' + (v > 0 ? '+' : '') + v.toFixed(m.dp === 0 ? 1 : 2) + unit + '</span>';
  }

  function spark(points, idx, w, h, opts) {
    opts = opts || {};
    var vals = points.map(function (p) { return p[idx]; }).filter(function (v) { return v != null; });
    if (vals.length < 7) return '<div class="fp-note" style="height:' + h + 'px;display:flex;align-items:center" data-tooltip="Too few daily reads for a trend yet">' + (w < 120 ? vals.length + (vals.length === 1 ? ' read' : ' reads') + ' so far' : 'Building history (' + vals.length + (vals.length === 1 ? ' read' : ' reads') + ')') + '</div>';
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
    var t0 = Date.parse(points[0][0]), t1 = Date.parse(points[points.length - 1][0]);
    var span = Math.max(1, t1 - t0);
    var X = function (d) { return 2 + (Date.parse(d) - t0) / span * (w - 4); };
    var Y = function (v) { return h - 3 - (v - lo) / (hi - lo) * (h - 6); };
    var path = '', pen = false, prevT = null;
    points.forEach(function (p) {
      var tt = Date.parse(p[0]);
      if (prevT !== null && tt - prevT > 4 * 864e5) pen = false;   // no line across missing days
      prevT = tt;
      if (p[idx] == null) { pen = false; return; }
      path += (pen ? 'L' : 'M') + X(p[0]).toFixed(1) + ' ' + Y(p[idx]).toFixed(1) + ' ';
      pen = true;
    });
    var marks = '';
    (DATA.header.panel_changes || []).forEach(function (d) {
      var t = Date.parse(d);
      if (t > t0 && t <= t1) marks += '<line x1="' + X(d) + '" x2="' + X(d) + '" y1="0" y2="' + h + '" stroke="var(--border)" stroke-dasharray="2 2"><title>Tracked ship list widened ' + fdate(d) + '</title></line>';
    });
    var last = points[points.length - 1];
    var dot = last[idx] == null ? '' : '<circle cx="' + X(last[0]) + '" cy="' + Y(last[idx]) + '" r="2.2" fill="' + (opts.color || 'var(--accent, #58a6ff)') + '"/>';
    return '<svg viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="none" aria-hidden="true">' + marks +
      '<path d="' + path + '" fill="none" stroke="' + (opts.color || 'var(--accent, #58a6ff)') + '" stroke-width="1.4" vector-effect="non-scaling-stroke"/>' + dot + '</svg>';
  }

  function hud() {
    var cs = DATA.classes, ships = 0, n = 0;
    Object.keys(cs).forEach(function (k) { ships += cs[k].latest.ships || 0; n++; });
    var cards = [
      ['Ships read today', ships.toLocaleString(), n + ' vessel classes', 'Ships with a position in today\'s 10:00 IST read, across all tracked classes.'],
      ['Latest read', fdate(DATA.header.as_of), 'Daily, 10:00 IST', 'Date of the newest full daily snapshot. A watch job emails the owner if a day is missed.'],
      ['History', DATA.header.days + ' days', 'since ' + fdate(DATA.header.first_day), 'Full daily snapshots on file. Gaps: 18-30 Nov 2026 (laptop away). Signals firm up with months of history.'],
      ['Replaces', 'Drewry AIS', 'free weekly feed, last week 45', 'Drewry\'s free weekly AIS fleet reports stopped after week 45 of 2026; this is our own read of the same indicators. Different method, so the series are not joined.']
    ];
    return '<div class="fp-hud">' + cards.map(function (c) {
      return '<div class="port-stress-card" data-tooltip="' + esc(c[3]) + '"><div style="font-size:11px;color:var(--text-muted);font-weight:600;">' + c[0] +
        '</div><div class="port-stress-card-val">' + c[1] + '</div><div style="font-size:var(--fs-micro);color:var(--text-muted);margin-top:2px;">' + c[2] + '</div></div>';
    }).join('') + '</div>';
  }

  function toolbar() {
    var b = ['all'].concat(SECTORS).map(function (s) {
      return '<button class="cp-toggle-btn' + (s === SECTOR ? ' active' : '') + '" data-fp-sector="' + esc(s) + '">' + (s === 'all' ? 'All' : esc(s)) + '</button>';
    }).join('');
    return '<div class="fp-bar"><div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;"><div style="font-size:11px;color:var(--text-muted);font-weight:600;">Segment:</div>' + b +
      '</div><div class="fp-note">Changes: 4 weeks, same ships · click a class for daily charts</div></div>';
  }

  function table() {
    var cs = DATA.classes;
    var head = '<tr><th>Class</th><th class="num" data-tooltip="Ships with a position today">Ships</th>' +
      METRICS.map(function (m) { return '<th class="num" data-tooltip="' + esc(m.tip) + '">' + m.label + '</th>'; }).join('') +
      '<th class="num" data-tooltip="Stopped ships in the East (Indian Ocean, Pacific) / West (Atlantic, Med), as a share of the class.">Stopped E/W</th>' +
      '<th data-tooltip="Laden share, every daily read since tracking began. Dashed line: tracked ship list widened.">Laden trend</th></tr>';
    var body = '';
    SECTORS.forEach(function (sec) {
      if (SECTOR !== 'all' && SECTOR !== sec) return;
      var names = Object.keys(cs).filter(function (k) { return cs[k].sector === sec; });
      if (!names.length) return;
      body += '<tr class="fp-sec"><td colspan="8">' + esc(sec) + '</td></tr>';
      names.forEach(function (k) {
        var c = cs[k], L = c.latest, young = c.days < 14;
        body += '<tr class="fp-row' + (OPEN === k ? ' open' : '') + '" data-fp-class="' + esc(k) + '">' +
          '<td><b>' + esc(k) + '</b>' + (young ? ' <span class="fp-new" data-tooltip="Tracking for this class began ' + esc(fdate(c.first)) + '; changes appear once there is history.">new ' + esc(fdate(c.first)) + '</span>' : '') + '</td>' +
          '<td class="num">' + (L.ships || 0).toLocaleString() + '</td>' +
          METRICS.map(function (m) { return '<td class="num">' + fmt(L[m.k], m.dp, m.unit) + (young ? '' : chg(c, m)) + '</td>'; }).join('') +
          '<td class="num">' + fmt(L.idle_east_pct, 0, '%') + ' / ' + fmt(L.idle_west_pct, 0, '%') + '</td>' +
          '<td style="width:104px"><div style="width:96px">' + spark(c.daily, col('laden_pct'), 96, 22) + '</div></td></tr>';
        if (OPEN === k) {
          body += '<tr class="fp-detail"><td colspan="8"><div class="fp-charts">' + METRICS.map(function (m) {
            return '<div class="fp-chart"><div class="fp-chart-t"><span>' + m.label + '</span><span>' + fmt(L[m.k], m.dp, m.unit) + '</span></div>' +
              spark(c.daily, col(m.k), 300, 70) + '</div>';
          }).join('') + '</div><div class="fp-note" style="margin-top:6px">' + c.days + ' daily reads from ' + esc(fdate(c.first)) +
            ' to ' + esc(fdate(L.date)) + '. Gaps are days without a read.</div></td></tr>';
        }
      });
    });
    return '<div class="tracking-table-wrap"><table class="tracking-table fp-table"><thead>' + head + '</thead><tbody>' + body + '</tbody></table></div>';
  }

  function render() {
    var el = document.getElementById('subviewPulse');
    if (!el) return;
    if (!DATA) { el.innerHTML = '<div class="fp-note" style="padding:12px">Fleet Pulse data is not available right now.</div>'; return; }
    el.innerHTML = hud() + toolbar() + table() +
      '<div class="fp-note">' + esc(DATA.header.method) + ' Source: Signal Ocean positions for our tracked ship list (one read a day, 10:00 IST). ' +
      'Built by scripts/derived/build_fleet_pulse.py; history in data/derived/fleet_pulse_daily.csv.</div>';
  }

  function onClick(e) {
    var b = e.target.closest('[data-fp-sector]');
    if (b) { SECTOR = b.getAttribute('data-fp-sector'); render(); return; }
    var r = e.target.closest('[data-fp-class]');
    if (r) { var k = r.getAttribute('data-fp-class'); OPEN = OPEN === k ? null : k; render(); }
  }

  window.renderFleetPulse = function () {
    css();
    var el = document.getElementById('subviewPulse');
    if (el && !el.__fpBound) { el.addEventListener('click', onClick); el.__fpBound = true; }
    if (DATA) { render(); return; }
    if (el) el.innerHTML = '<div class="fp-note" style="padding:12px">Loading Fleet Pulse…</div>';
    LOADING = LOADING || fetch('data/views/signal/fleet_pulse.json', { cache: 'no-cache' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .catch(function () { return null; });
    LOADING.then(function (d) { DATA = d && d.classes ? d : null; render(); });
  };
})();
