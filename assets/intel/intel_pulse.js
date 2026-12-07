/* Broker Pulse: desk-adjusted consensus waves (-5..+5), sector tone, desk x segment
 * heatmap, leaderboard vs house norms, drivers, emerging themes, voice cards. */
(function () {
  'use strict';
  var I = window.Intel, f = I.fmt;
  var data = null, el = null, seg = null, ma = 8, range = 156, overlay = false, compare = false, showOl = true, showBand = true, voiceFilter = null, desk = null, dRange = 0;
  var waveCache = {};

  function wave(s) {
    if (!waveCache[s]) waveCache[s] = I.load('pulse_waves/' + s + '.json');
    return waveCache[s];
  }

  function divBar(v, pin, n) {
    if (v == null) return '<div class="ix-div-bar" title="No statements"></div>';
    var x = Math.max(-5, Math.min(5, v)), pos = 50 + x * 10;
    var left = Math.min(50, pos), w = Math.abs(pos - 50);
    var h = '<div class="ix-div-bar"><div class="mid"></div><div class="fill" style="left:' + left + '%;width:' + Math.max(w, 0.8) + '%;background:' + f.toneColor(v) + '"></div>';
    if (pin != null) h += '<div class="pin" style="left:' + (50 + Math.max(-5, Math.min(5, pin)) * 10) + '%" title="4 weeks ago: ' + f.tone(pin) + '"></div>';
    return h + '</div>';
  }

  function sectorsBlock() {
    var order = ['all_shipping', 'dry_bulk', 'tanker', 'gas', 'container'];
    return order.filter(function (k) { return data.sectors[k]; }).map(function (k) {
      var s = data.sectors[k];
      return '<div class="ix-bar-row" title="' + f.esc(s.label + ': ' + f.plural(s.n_stmts, 'statement') + ' this week; raw mean ' + f.tone(s.mean_raw) + ', shrunk toward the 3-year norm (' + f.tone(s.prior_3y) + ') when thin') + '">' +
        '<span>' + (k === 'all_shipping' ? '<b>' + f.esc(s.label) + '</b>' : f.esc(s.label)) + ' <span class="ix-muted ix-small">' + (s.n_stmts ? s.n_stmts : 'no') + ' statement' + (s.n_stmts === 1 ? '' : 's') + '</span></span>' +
        divBar(s.shrunk, s.four_weeks_ago) + '<span class="v" style="color:' + f.toneColor(s.shrunk) + '">' + f.tone(s.shrunk) + '</span></div>';
    }).join('') + '<div class="ix-note">Scale −5 (distress) to +5 (owners set terms). Hollow marker: 4 weeks ago. Thin weeks are pulled toward each sector’s 3-year norm.</div>';
  }

  function segPicker() {
    var keys = Object.keys(data.waves);
    return '<div class="ix-segpills" role="group" aria-label="Segment">' + '<div class="grp">' + keys.map(function (k) {
      var w = data.waves[k], l = w.latest || {};
      var empty = l.spot == null && l.spot_ma8 == null;
      return '<button class="ix-seg" style="border-radius:5px' + (empty ? ';opacity:.45' : '') + '" data-seg="' + k + '" aria-pressed="' + (k === seg) + '"' + (empty ? ' title="No scored broker commentary for this segment yet"' : '') + '>' + f.esc(w.label) +
        (l.spot_ma8 != null ? ' <span style="color:' + f.toneColor(l.spot_ma8) + '">' + f.tone(l.spot_ma8) + '</span>' : '') + '</button>';
    }).join('') + '</div></div>';
  }

  function extremesNote(w) {
    var l = w.latest || {}, ex = l.oos_extremes;
    if (!ex || l.spot_ma8 == null) return '';
    var which = null;
    if (l.p10 != null && l.spot_ma8 <= l.p10) which = ['below_p10', 'below its 10th percentile'];
    else if (l.p90 != null && l.spot_ma8 >= l.p90) which = ['above_p90', 'above its 90th percentile'];
    var lines = [];
    ['below_p10', 'above_p90'].forEach(function (k) {
      var e = ex[k]; if (!e || !e.weeks) return;
      lines.push('<li>Brokers ' + (k === 'below_p10' ? 'unusually bearish (their bottom 10%)' : 'unusually bullish (their top 10%)') + ', ' + f.plural(e.weeks, 'week') + ': benchmark ' + (e.avg_12w >= 0 ? 'rose ' : 'fell ') +
        Math.abs(e.avg_12w).toFixed(1) + '%' + ' on average over the next 12 weeks; up ' + Math.round(e.share_up) + '% of the time.</li>');
    });
    if (!lines.length) return '<div class="ix-note">Brokers have not yet been unusually bullish or bearish often enough to test what follows.</div>';
    return '<div class="ix-card" style="margin-top:12px;padding:12px 14px"><span class="ix-lbl">Signal history</span>' +
      (which ? '<p class="ix-small" style="margin:6px 0 0"><b class="ix-c-amber">Now: consensus is ' + which[1] + '.</b></p>' : '') +
      '<ul class="ix-small" style="margin:6px 0 0;padding-left:18px;line-height:1.55">' + lines.join('') + '</ul>' +
      '<div class="ix-note">Baseline: ' + f.pct(ex.base_avg_12w) + ' average 12-week move over ' + f.plural(ex.n_base, 'week') + '. Bands use only data available at the time (no look-ahead). Small samples; treat as context.</div></div>';
  }

  // Lines bridge at most 2 missing weeks; longer gaps (no commentary) stay visible as breaks.
  // y range fitted to what is drawn (whole points, at least ±2, at most ±5)
  function yBound(sets) {
    var m = 0;
    sets.forEach(function (a) { (a || []).forEach(function (v) { if (v != null && isFinite(v)) m = Math.max(m, Math.abs(v)); }); });
    return Math.max(2, Math.min(5, Math.ceil(m + 0.25)));
  }
  var GAP = 2;

  function waveMeta(w) {
    var l = w.latest || {};
    if (l.spot_ma8 == null) return '<div class="ix-wave-meta">Latest statement ' + f.dmy(l.week) + ': ' + f.tone(l.spot) + '. Too few weekly readings for averages and bands (' + f.plural(w.unique_weeks, 'week') + ' with statements since ' + f.dmy(w.first_week) + ').</div>';
    return '<div class="ix-wave-meta">Week ending <b>' + f.dmy(l.week) + '</b>: consensus <b style="color:' + f.toneColor(l.spot_ma8) + '">' + f.tone(l.spot_ma8) + '</b> (8w avg)' +
      (l.outlook_ma8 != null ? ', outlook <b>' + f.tone(l.outlook_ma8) + '</b>' : '') + '. Trend: <b>' + f.esc((l.inflection || {}).state || '—') + '</b>.' +
      '<span class="ix-q"> Normal range ' + f.tone(l.p10) + ' to ' + f.tone(l.p90) + '; seasonal norm ' + f.tone(l.seasonal) + '; hedging ' + (l.hedge_ma8 == null ? '—' : Math.round(l.hedge_ma8 * 100) + '% of statements') + '; ' + f.plural(l.n_desks, 'desk') + ', ' + f.plural(l.n_stmts, 'statement') + ' this week.</span>' +
      ' Lead desk (most consistent coverage): ' + f.esc(w.anchor || '—') + '.</div>';
  }

  function drawWave() {
    var box = el.querySelector('#ixWave');
    var w0 = data.waves[seg];
    el.querySelector('#ixWaveMeta').innerHTML = waveMeta(w0) + extremesNote(w0);
    Intel.skeleton(box, 1);
    return wave(seg).then(function (w) {
      var n = w.weeks.length, from = range ? Math.max(0, n - range) : 0;
      var sl = function (a) { return (a || []).slice(from); };
      var labels = sl(w.weeks);
      var ds = [
        { label: 'p10', data: showBand ? sl(w.p10) : [], borderColor: 'transparent', pointRadius: 0, fill: false, spanGaps: GAP },
        { label: 'Normal range (middle 80%)', data: showBand ? sl(w.p90) : [], borderColor: 'transparent', backgroundColor: 'rgba(77,125,255,0.10)', pointRadius: 0, fill: '-1', spanGaps: GAP },
        { label: 'Consensus (' + ma + 'w)', data: sl(w['spot_ma' + ma]), borderColor: I.COLOR_HEX.cobalt, borderWidth: 2, pointRadius: 0, tension: 0.2, spanGaps: GAP },
        { label: 'Outlook (' + ma + 'w)', data: showOl ? sl(w['outlook_ma' + ma]) : [], borderColor: I.COLOR_HEX.amber, borderWidth: 1.5, borderDash: [5, 4], pointRadius: 0, tension: 0.2, spanGaps: GAP }
      ];
      if (I.state.mode === 'quant') ds.push({ label: 'Weekly reading', data: sl(w.spot), type: 'scatter', borderColor: 'transparent', backgroundColor: 'rgba(230,237,243,0.35)', pointRadius: 2 });
      if (compare && w.anchor_spot) ds.push({ label: (w0.anchor || 'Anchor') + ' alone', data: sl(w.anchor_spot), borderColor: I.COLOR_HEX.teal, borderWidth: 1.2, pointRadius: 0, spanGaps: GAP });
      var scales = {
        x: I.axis({ ticks: { color: '#7a8494', maxTicksLimit: 8, maxRotation: 0, callback: function (v) { return f.my(labels[v]); } } }),
        y: (function () { var b = yBound(ds.map(function (d) { return d.data; })); return I.axis({ min: -b, max: b, ticks: { stepSize: 1, color: '#7a8494', callback: function (v) { return f.signed(v, 0); } } }); })()
      };
      if (overlay && w.rate) {
        ds.push({ label: w.rate_label || 'Benchmark', data: sl(w.rate), borderColor: 'rgba(200,208,220,0.55)', borderWidth: 1, pointRadius: 0, yAxisID: 'y2', spanGaps: GAP });
        scales.y2 = I.axis({ position: 'right', grid: { display: false }, ticks: { color: '#7a8494', maxTicksLimit: 6, callback: function (v) { return f.num(v); } } });
      }
      I.chart(box, 'pulse_wave', { type: 'line', data: { labels: labels, datasets: ds }, options: { ariaLabel: w0.label + ' broker consensus wave', scales: scales } },
        function (pts) {
          var i = pts[0].dataIndex;
          var rows = pts.filter(function (p) { return p.raw != null && p.dataset.label !== 'p10' && !/^Normal/.test(p.dataset.label); }).map(function (p) {
            var isRate = p.dataset.yAxisID === 'y2';
            return { label: p.dataset.label, color: p.dataset.borderColor === 'transparent' ? '#e6edf3' : p.dataset.borderColor, valueText: isRate ? f.num(p.raw) : f.tone(p.raw) };
          });
          var p10 = (w.p10 || [])[from + i], p90 = (w.p90 || [])[from + i];
          var metrics = [];
          if (p10 != null) metrics.push({ label: 'Range', value: f.tone(p10) + ' to ' + f.tone(p90) });
          if (w.n_desks) metrics.push({ label: 'Desks', value: f.num((w.n_desks || [])[from + i]) });
          return { title: 'Week ending ' + f.dmy(labels[i]), rows: rows, metrics: metrics };
        });
    }).catch(function (e) { box.innerHTML = '<div class="ix-err">Wave data unavailable: ' + f.esc(e.message) + '</div>'; });
  }

  /* One desk, week by week: each weekly commentary's score (bars) and its 8-week average (line). */
  function rollMean(a, n) {
    var out = [], buf = [];
    for (var i = 0; i < a.length; i++) {
      buf.push(a[i]); if (buf.length > n) buf.shift();
      var v = buf.filter(function (x) { return x != null; });
      out.push(v.length >= Math.min(3, n) ? v.reduce(function (x, y) { return x + y; }, 0) / v.length : null);
    }
    return out;
  }
  function drawDesk() {
    var box = el.querySelector('#ixDeskChart'), sel = el.querySelector('#ixDeskSel'), meta = el.querySelector('#ixDeskMeta');
    if (!box) return;
    Intel.skeleton(box, 1);
    return wave(seg).then(function (w) {
      var desks = Object.keys(w.per_desk || {});
      if (!desks.length) {
        sel.innerHTML = ''; sel.disabled = true;
        box.innerHTML = '<div class="ix-empty">No desk has 26+ weeks of scored commentary on ' + f.esc(data.waves[seg].label) + ' yet.</div>'; meta.innerHTML = '';
        return;
      }
      // Weeks with a note, all-time and in the last year: label the options and pick a well-covered default.
      var cov = {};
      desks.forEach(function (d) {
        var a = w.per_desk[d], n = a.length;
        cov[d] = { all: a.filter(function (x) { return x != null; }).length,
                   yr: a.slice(Math.max(0, n - 52)).filter(function (x) { return x != null; }).length };
      });
      desks.sort(function (a, b) { return cov[b].yr - cov[a].yr || cov[b].all - cov[a].all; });
      if (desks.indexOf(desk) < 0) desk = cov.Fearnleys && cov.Fearnleys.yr >= 26 ? 'Fearnleys' : desks[0];
      sel.disabled = false;
      sel.innerHTML = desks.map(function (d) { return '<option value="' + f.esc(d) + '"' + (d === desk ? ' selected' : '') + '>' + f.esc(d) + ' · ' + cov[d].yr + ' of last 52 wks</option>'; }).join('');
      var raw = w.per_desk[desk], avg = rollMean(raw, 8);
      var n = w.weeks.length, from = dRange ? Math.max(0, n - dRange) : 0;
      var first = raw.findIndex(function (v) { return v != null; });
      if (!dRange && first > from) from = first;
      var labels = w.weeks.slice(from), bars = raw.slice(from), line = avg.slice(from);
      var ds = [
        { type: 'bar', label: 'Weekly commentary score', data: bars, backgroundColor: bars.map(function (v) { return v == null ? 'transparent' : v >= 0 ? 'rgba(43,183,163,0.75)' : 'rgba(240,119,107,0.75)'; }), borderWidth: 0, barPercentage: 1, categoryPercentage: 0.9 },
        { type: 'line', label: '8-week average', data: line, borderColor: I.COLOR_HEX.amber, borderWidth: 2, pointRadius: 0, tension: 0.25, spanGaps: false }
      ];
      I.chart(box, 'pulse_desk', { type: 'bar', data: { labels: labels, datasets: ds }, options: { ariaLabel: desk + ' weekly sentiment, ' + data.waves[seg].label,
        scales: { x: I.axis({ ticks: { color: '#7a8494', maxTicksLimit: 8, maxRotation: 0, callback: function (v) { return f.my(labels[v]); } } }),
                  y: (function () { var b = yBound([bars, line]); return I.axis({ min: -b, max: b, ticks: { stepSize: 1, color: '#7a8494', callback: function (v) { return f.signed(v, 0); } } }); })() } } },
        function (pts) {
          var rows = pts.filter(function (p) { return p.raw != null; }).map(function (p) { return { label: p.dataset.label, color: p.dataset.type === 'line' ? I.COLOR_HEX.amber : (p.raw >= 0 ? I.COLOR_HEX.teal : I.COLOR_HEX.coral), valueText: f.tone(p.raw) }; });
          // Gap weeks are left blank on purpose; say so instead of an empty box.
          if (!rows.length) rows = [{ label: 'No note from this desk on this segment that week', color: '#7a8494', valueText: '' }];
          return { title: desk + ' · week ending ' + f.dmy(labels[pts[0].dataIndex]), rows: rows };
        });
      var v = raw.filter(function (x) { return x != null; });
      var lastI = -1; for (var i = raw.length - 1; i >= 0; i--) { if (raw[i] != null) { lastI = i; break; } }
      var mean = v.reduce(function (a, b) { return a + b; }, 0) / v.length;
      meta.innerHTML = '<div class="ix-wave-meta"><b>' + f.esc(desk) + '</b> on ' + f.esc(data.waves[seg].label) + ': ' + f.plural(v.length, 'week') + ' of scored commentary since ' + f.my(w.weeks[first]) +
        '. Latest (' + f.dmy(w.weeks[lastI]) + ') <b style="color:' + f.toneColor(raw[lastI]) + '">' + f.tone(raw[lastI]) + '</b>, 8-week average <b>' + f.tone(avg[lastI]) + '</b>' +
        '; long-run average ' + f.tone(mean) + ', positive in ' + Math.round(100 * v.filter(function (x) { return x > 0; }).length / v.length) + '% of weeks. ' +
        'Scores are the raw −5 to +5 rating of each weekly note, before the desk’s house bias is removed.' +
        (w.weeks.length - 1 - lastI >= 8 ? ' <b class="ix-c-amber">No note from this desk on this segment for ' + (w.weeks.length - 1 - lastI) + ' weeks.</b>' : '') +
        (v.length < 0.5 * (w.weeks.length - first) ? ' Coverage is patchy (notes in ' + Math.round(100 * v.length / (w.weeks.length - first)) + '% of weeks); gaps are left blank, not joined.' : '') + '</div>';
    }).catch(function (e) { box.innerHTML = '<div class="ix-err">Desk data unavailable: ' + f.esc(e.message) + '</div>'; });
  }

  function heatmap() {
    var desks = Object.keys(data.heatmap || {});
    var segs = [];
    desks.forEach(function (d) { Object.keys(data.heatmap[d]).forEach(function (s) { if (segs.indexOf(s) < 0) segs.push(s); }); });
    var order = Object.keys(data.waves).concat(['lng', 'vlgc', 'container']);
    segs.sort(function (a, b) { return order.indexOf(a) - order.indexOf(b); });
    if (!desks.length) return '<div class="ix-empty">No statements in the last 4 weeks.</div>';
    var lab = function (s) { return (data.waves[s] || {}).label || s; };
    var h = '<div class="ix-table-wrap"><table class="ix-table ix-heat"><thead><tr><th>Desk</th>' + segs.map(function (s) { return '<th class="r">' + f.esc(lab(s)) + '</th>'; }).join('') + '</tr></thead><tbody>';
    desks.forEach(function (d) {
      h += '<tr><td>' + f.esc(d) + '</td>';
      segs.forEach(function (s) {
        var c = data.heatmap[d][s];
        if (!c) { h += '<td class="c e">·</td>'; return; }
        var col = f.toneColor(c.v);
        h += '<td class="c" style="color:' + col + ';background:' + col + '1a" data-desk="' + f.esc(d) + '" data-s="' + s + '" tabindex="0" title="' + f.esc(d + ' on ' + lab(s) + ': ' + f.tone(c.v) + ' across ' + f.plural(c.n, 'statement') + ' (4 weeks). Click for quotes.') + '">' + f.tone(c.v) + '</td>';
      });
      h += '</tr>';
    });
    return h + '</tbody></table></div>';
  }

  function voiceCards() {
    var vc = (data.voice_cards || []).filter(function (v) {
      if (!voiceFilter) return true;
      return (!voiceFilter.desk || v.desk === voiceFilter.desk) && (!voiceFilter.seg || v.segment === voiceFilter.seg);
    });
    var head = voiceFilter ? '<div class="ix-small" style="margin-bottom:8px">Filtered: ' + f.esc([voiceFilter.desk, voiceFilter.seg && (data.waves[voiceFilter.seg] || {}).label || voiceFilter.seg].filter(Boolean).join(' · ')) + ' <button class="ix-link" data-clear>Clear</button></div>' : '';
    if (!vc.length) return head + '<div class="ix-empty">No recent statements for this filter.</div>';
    return head + '<div class="ix-grid2">' + vc.map(function (v) {
      var diff = v.diff && (v.diff.added.length || v.diff.dropped.length) ? '<div class="ix-diff ix-q" title="Words new or dropped vs this desk’s previous note">' +
        v.diff.added.map(function (w) { return '<span class="add">+ ' + f.esc(w) + '</span>'; }).join('') + v.diff.dropped.map(function (w) { return '<span class="drop">' + f.esc(w) + '</span>'; }).join('') + '</div>' : '';
      var prev = v.prev ? '<span title="Previous note ' + f.dmy(v.prev.published) + '">was ' + f.tone(v.prev.spot) + '</span>' : '';
      return '<article class="ix-card"><div class="ix-card-hd"><span><b style="color:var(--text-bright)">' + f.esc(v.desk) + '</b> <span class="ix-muted ix-small">' + f.esc(v.segment_label) + '</span></span>' +
        '<span><span class="ix-tone" style="color:' + f.toneColor(v.spot) + ';background:' + f.toneColor(v.spot) + '1f" title="Current-market tone">' + f.tone(v.spot) + '</span>' +
        (v.outlook != null ? ' <span class="ix-tone" style="color:' + f.toneColor(v.outlook) + ';border:1px dashed ' + f.toneColor(v.outlook) + '" title="Forward-looking tone">' + f.tone(v.outlook) + '</span>' : '') + '</span></div>' +
        '<blockquote class="ix-quote">' + f.esc(v.quote) + '</blockquote>' + diff +
        '<div class="ix-foot"><span>' + f.dmy(v.published) + '</span>' + prev + '</div></article>';
    }).join('') + '</div>';
  }

  function wireVoice() {
    var box = el.querySelector('#ixVoice');
    box.innerHTML = voiceCards();
    var c = box.querySelector('[data-clear]'); if (c) c.addEventListener('click', function () { voiceFilter = null; wireVoice(); });
  }

  function draw() {
    var t = data.totals || {};
    el.innerHTML =
      '<div class="ix-h"><h3>Broker consensus</h3><span class="ix-meta">' + f.plural(t.statements, 'scored statement') + ' from ' + f.plural(t.desks, 'desk') + ', ' + f.my(t.first) + ' to ' + f.dmy(t.last) + '. Week ending ' + f.dmy(data.as_of_week) + '.</span></div>' +
      '<div class="ix-row" style="margin-top:0"><div class="ix-card">' + segPicker() +
      '<div class="ix-controls"><span>Average <span>' + [4, 8, 12].map(function (m) { return '<button class="ix-seg" data-ma="' + m + '" aria-pressed="' + (ma === m) + '">' + m + 'w</button>'; }).join('') + '</span></span>' +
      '<span>Range <span>' + [[52, '1y'], [156, '3y'], [0, 'All']].map(function (r) { return '<button class="ix-seg" data-range="' + r[0] + '" aria-pressed="' + (range === r[0]) + '">' + r[1] + '</button>'; }).join('') + '</span></span>' +
      '<label><input type="checkbox" data-ov' + (overlay ? ' checked' : '') + '> Overlay benchmark rate</label>' +
      '<label><input type="checkbox" data-cmp' + (compare ? ' checked' : '') + '> Show lead desk alone</label>' +
      '<label title="Where desks give a forward view: average outlook score (dashed amber). Many segments have few outlook statements, so this line has gaps."><input type="checkbox" data-ol' + (showOl ? ' checked' : '') + '> Outlook line</label>' +
      '<label title="Each segment’s normal range of consensus (10th to 90th percentile, trailing)"><input type="checkbox" data-band' + (showBand ? ' checked' : '') + '> Normal range</label>' +
      '<button class="ix-link" data-csv>CSV</button></div>' +
      '<div class="ix-chart ix-chart-md" id="ixWave"></div><div id="ixWaveMeta"></div></div>' +
      '<div class="ix-card"><span class="ix-lbl">Sector tone this week</span><div style="margin-top:12px">' + sectorsBlock() + '</div></div></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>One desk, week by week</h3><span class="ix-meta">Every weekly commentary from a single desk, scored −5 to +5, with its 8-week average.</span></div>' +
      '<div class="ix-card"><div class="ix-controls"><label>Desk <select class="ix-select" id="ixDeskSel" aria-label="Desk"></select></label>' +
      '<span>Range <span>' + [[52, '1y'], [156, '3y'], [0, 'All']].map(function (r) { return '<button class="ix-seg" data-drange="' + r[0] + '" aria-pressed="' + (dRange === r[0]) + '">' + r[1] + '</button>'; }).join('') + '</span></span></div>' +
      '<div class="ix-chart ix-chart-md" id="ixDeskChart"></div><div id="ixDeskMeta"></div></div></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>Who is saying what</h3><span class="ix-meta">Average tone by desk and segment, last 4 weeks. Click a cell for quotes.</span></div>' + heatmap() + '</div>' +
      '<div class="ix-row"><div class="ix-card"><span class="ix-lbl">Desks furthest from their own norm (4 weeks)</span><div id="ixLeader" style="margin-top:10px"></div></div>' +
      '<div class="ix-card"><span class="ix-lbl">What brokers are talking about</span><div id="ixThemes" style="margin-top:10px"></div></div></div>' +
      '<div class="ix-section ix-q"><div class="ix-h"><h3>Market drivers cited</h3><span class="ix-meta">Drivers named in statements over the last 4 weeks and the tone attached to them.</span></div><div id="ixDrivers"></div></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>Latest broker voice</h3><span class="ix-meta">Most recent statement per desk and segment, with tone change vs the desk’s previous note.</span></div><div id="ixVoice"></div></div>' +
      '<div class="ix-section ix-q"><div class="ix-h"><h3>Sources and tiers</h3><span class="ix-meta">Tier 4 sources (reprints, aggregators) are excluded from consensus.</span></div><div id="ixTiers"></div></div>' +
      '<p class="ix-note">' + f.esc(data.scale.note) + ' Each statement is scored by a language model (DeepSeek-V4.1-Flash) on a fixed rubric with dates masked; on 71 hand-labelled statements its mean absolute error is 0.47 points and 99% land within one point.' +
      (t.local_model ? ' ' + f.num(t.local_model) + ' statements (mostly from archives added in December 2026) are scored for now by a local model trained on the language model’s own scores (r = 0.85 weekly, out of sample) until the language model reaches them.' : '') +
      ' Each desk’s long-run house bias is removed before averaging.</p>';

    el.querySelectorAll('[data-seg]').forEach(function (b) { b.addEventListener('click', function () { seg = b.dataset.seg; I.setSeg(seg); el.querySelectorAll('[data-seg]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); drawWave(); drawDesk(); }); });
    el.querySelector('#ixDeskSel').addEventListener('change', function (e) { desk = e.target.value; drawDesk(); });
    el.querySelectorAll('[data-drange]').forEach(function (b) { b.addEventListener('click', function () { dRange = Number(b.dataset.drange); el.querySelectorAll('[data-drange]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); drawDesk(); }); });
    el.querySelectorAll('[data-ma]').forEach(function (b) { b.addEventListener('click', function () { ma = Number(b.dataset.ma); el.querySelectorAll('[data-ma]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); drawWave(); }); });
    el.querySelectorAll('[data-range]').forEach(function (b) { b.addEventListener('click', function () { range = Number(b.dataset.range); el.querySelectorAll('[data-range]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); drawWave(); }); });
    el.querySelector('[data-ov]').addEventListener('change', function (e) { overlay = e.target.checked; drawWave(); });
    el.querySelector('[data-cmp]').addEventListener('change', function (e) { compare = e.target.checked; drawWave(); });
    el.querySelector('[data-ol]').addEventListener('change', function (e) { showOl = e.target.checked; drawWave(); });
    el.querySelector('[data-band]').addEventListener('change', function (e) { showBand = e.target.checked; drawWave(); });
    el.querySelector('[data-csv]').addEventListener('click', function () {
      wave(seg).then(function (w) {
        I.csv('broker_consensus_' + seg + '.csv', ['week', 'consensus_raw', 'consensus_ma8', 'outlook_ma8', 'p10', 'p90', 'desks', 'statements', 'benchmark'],
          w.weeks.map(function (wk, i) { return [wk, w.spot[i], w.spot_ma8[i], w.outlook_ma8[i], w.p10[i], w.p90[i], w.n_desks[i], w.n_stmts[i], (w.rate || [])[i]]; }));
      });
    });
    el.querySelectorAll('td[data-desk]').forEach(function (td) {
      function go() { voiceFilter = { desk: td.dataset.desk, seg: td.dataset.s }; wireVoice(); el.querySelector('#ixVoice').scrollIntoView({ block: 'start', behavior: 'smooth' }); }
      td.addEventListener('click', go); td.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); });
    });

    I.table(el.querySelector('#ixLeader'), [
      { k: 'desk', label: 'Desk', fmt: function (r) { return f.esc(r.desk) + ' <span class="ix-muted ix-small ix-q">T' + r.tier + '</span>'; } },
      { k: 'mean_4w', label: 'Tone', r: true, fmt: function (r) { return '<span style="color:' + f.toneColor(r.mean_4w) + '">' + f.tone(r.mean_4w) + '</span>'; } },
      { k: 'house_mean', label: 'House norm', r: true, tip: 'This desk’s long-run average tone', fmt: function (r) { return f.tone(r.house_mean); } },
      { k: 'z', label: 'vs own norm', r: true, tip: 'How far this desk is from its own usual tone, in standard deviations (beyond ±2 is rare)', fmt: function (r) { return '<b class="' + (r.z > 0 ? 'ix-c-softgreen' : 'ix-c-coral') + '">' + f.signed(r.z, 1) + '</b>'; }, sort: function (r) { return Math.abs(r.z); } },
      { k: 'n', label: 'Statements', r: true, q: true }
    ], data.leaderboard || [], { sortKey: 'z', maxH: 360 });

    var th = data.themes || {};
    var chip = function (t, up) { return '<span class="ix-chip" style="cursor:default" title="' + f.esc(t.recent_share + '% of recent statements vs ' + t.base_share + '% over the prior year') + '">' + (up ? '↑ ' : '↓ ') + f.esc(t.term) + '</span>'; };
    el.querySelector('#ixThemes').innerHTML = '<div class="ix-small ix-muted">Rising (last 4 weeks vs prior 52)</div><div class="ix-chips">' + (th.emerging || []).slice(0, 10).map(function (t) { return chip(t, true); }).join('') + '</div>' +
      '<div class="ix-small ix-muted" style="margin-top:12px">Fading</div><div class="ix-chips">' + (th.receding || []).slice(0, 8).map(function (t) { return chip(t, false); }).join('') + '</div>' +
      '<div class="ix-note">Based on ' + f.plural(th.recent_statements, 'recent statement') + ' vs ' + f.num(th.base_statements) + ' in the base window.</div>';

    I.table(el.querySelector('#ixDrivers'), [
      { k: 'driver', label: 'Driver' },
      { k: 'n', label: 'Mentions', r: true },
      { k: 'mean', label: 'Avg tone', r: true, fmt: function (r) { return '<span style="color:' + f.toneColor(r.mean) + '">' + f.tone(r.mean) + '</span>'; } },
      { k: 'pos', label: 'Bullish', r: true }, { k: 'neg', label: 'Bearish', r: true },
      { k: 'delta_4w', label: 'Tone chg vs prior 4w', r: true, fmt: function (r) { return f.signed(r.delta_4w, 1); } }
    ], data.drivers || [], { sortKey: 'n', limit: 10 });

    wireVoice();
    var pt = data.publisher_tiers || {};
    I.table(el.querySelector('#ixTiers'), [
      { k: 'desk', label: 'Source' }, { k: 'tier_label', label: 'Tier', fmt: function (r) { return 'T' + r.tier + ' · ' + f.esc(r.tier_label); }, sort: function (r) { return r.tier; } },
      { k: 'statements', label: 'Statements', r: true, fmt: function (r) { return f.num(r.statements); } },
      { k: 'first', label: 'First', fmt: function (r) { return f.dmy(r.first); } }, { k: 'last', label: 'Latest', fmt: function (r) { return f.dmy(r.last); } },
      { k: 'in_consensus', label: 'In consensus', fmt: function (r) { return r.in_consensus ? 'Yes' : 'No'; } }
    ], Object.keys(pt).map(function (k) { var o = pt[k]; o.desk = k; return o; }), { sortKey: 'statements' });

    drawWave(); drawDesk();
  }

  I.views.pulse = {
    render: function (root) {
      el = root;
      return I.load('broker_pulse.json').then(function (d) {
        data = d;
        var keys = Object.keys(d.waves);
        seg = keys.indexOf(I.state.seg) >= 0 ? I.state.seg : (keys.indexOf('capesize') >= 0 ? 'capesize' : keys[0]);
        I.setSeg(seg);
        draw();
      });
    },
    onShow: function () { if (data) { if (I.state.seg && data.waves[I.state.seg] && I.state.seg !== seg) { seg = I.state.seg; draw(); } else I.setSeg(seg); } },
    onMode: function () { if (data) drawWave(); }
  };
})();
