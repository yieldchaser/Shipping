/* ==========================================================================
   Market Health v2 + Cycle Compass — self-contained renderer module
   --------------------------------------------------------------------------
   Renders into: <div id="kb-health-cycle-v2"></div>
   Loads (relative to the site root):
     data/kb_site/health.json      (scores, regimes, pillar history)
     data/kb_site/cycle.json       (Cycle Compass zones, probs, turning pts)
     data/kb_site/backtest.json    (regime hit rates, tilt, playbook)
   Uses Chart.js (loaded on the page as vendor/chart.umd.min.js) for the
   radar and history chart. Matches site CSS variables. No edits to
   index.html are required: include this script + its css and place a div
   with id="kb-health-cycle-v2".

   Public API:
     window.KBHealthCycle.render(containerId?)  — render (or re-render)
     window.KBHealthCycle.destroy()             — destroy charts/events
   ========================================================================== */
(function () {
  'use strict';

  var REGIME_META = [
    { cut: 80, label: 'Expansion', cls: 'kb-hc-r-exp' },
    { cut: 65, label: 'Firm',      cls: 'kb-hc-r-firm' },
    { cut: 50, label: 'Neutral',   cls: 'kb-hc-r-neu' },
    { cut: 35, label: 'Soft',      cls: 'kb-hc-r-soft' },
    { cut: 0,  label: 'Distress',  cls: 'kb-hc-r-dis' }
  ];
  var PILLAR_LABELS = {
    spot_momentum: 'Spot Mom',
    rate_level: 'Rate Level',
    term_structure: 'Term',
    asset_values: 'Asset Val',
    supply: 'Supply',
    demand_flow: 'Demand',
    broker_sentiment: 'Broker Sent',
    positioning: 'Positioning'
  };
  var ZONE_META = {
    'Accumulate': 'kb-hc-z-acc',
    'Hold': 'kb-hc-z-hold',
    'Distribute': 'kb-hc-z-dis',
    'n/a': 'kb-hc-z-na'
  };
  // Ordered display groups (segment cards order).
  var GROUP_ORDER = ['capesize', 'panamax', 'supramax', 'handysize', 'dry_bulk',
                     'vlcc', 'suezmax', 'aframax', 'mr_clean', 'tanker',
                     'lng', 'vlgc', 'gas', 'container', 'all_shipping'];

  var state = {
    health: null,
    cycle: null,
    backtest: null,
    selected: null,
    containerId: 'kb-health-cycle-v2',
    chartRadar: null,
    chartHist: null
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function regimeMeta(score) {
    if (score === null || score === undefined || isNaN(score)) {
      return { label: 'n/a', cls: 'kb-hc-r-neu' };
    }
    for (var i = 0; i < REGIME_META.length; i++) {
      if (score >= REGIME_META[i].cut) return REGIME_META[i];
    }
    return REGIME_META[REGIME_META.length - 1];
  }

  function zoneCls(zone) {
    return ZONE_META[zone] || ZONE_META['n/a'];
  }

  function chgCls(v) {
    return v > 0 ? 'kb-hc-chg-up' : v < 0 ? 'kb-hc-chg-dn' : '';
  }

  function fmtPct(v, digits) {
    if (v === null || v === undefined || isNaN(v)) return '—';
    var n = Number(v);
    if (n === 0) n = 0; // normalize -0
    return (n > 0 ? '+' : '') + n.toFixed(digits == null ? 0 : digits) + '%';
  }

  function fetchJSON(url) {
    return fetch(url, { cache: 'no-cache' })
      .then(function (r) { if (!r.ok) throw new Error(url + ' -> HTTP ' + r.status); return r.json(); });
  }

  /* ---- core render ---- */

  function render() {
    var root = document.getElementById(state.containerId);
    if (!root) { console.error('[KBHealthCycle] container #' + state.containerId + ' not found'); return; }
    if (!state.health || !state.cycle || !state.backtest) {
      root.innerHTML = '<div class="kb-hc-load">Loading Market Health v2 &amp; Cycle Compass…</div>';
      return;
    }
    var segs = state.health.segments;
    if (!state.selected || !segs[state.selected]) {
      state.selected = (segs.dry_bulk) ? 'dry_bulk' : Object.keys(segs)[0];
    }

    var html = '';
    html += '<div class="kb-hc-root">';
    html += headerHtml();
    html += gridHtml();
    html += detailHtml(state.selected);
    html += footerNoteHtml();
    html += '</div>';
    root.innerHTML = html;

    // attach card click handlers
    var cards = root.querySelectorAll('.kb-hc-card');
    for (var i = 0; i < cards.length; i++) {
      (function (seg) {
        cards[i].addEventListener('click', function () {
          state.selected = seg;
          render();
        });
      })(cards[i].getAttribute('data-seg'));
    }

    drawCharts(state.selected);
  }

  function headerHtml() {
    var gen = state.health.generated_utc || '';
    var asOf = '';
    if (state.health.as_of && state.health.as_of.segments && state.selected) {
      asOf = state.health.as_of.segments[state.selected] || '';
    }
    var title = (state.health && state.health.schema === 'market_health_v2')
      ? 'Market Health v2 + Cycle Compass'
      : 'Market Health + Cycle Compass';
    return '<div class="kb-hc-header">' +
      '<div class="kb-hc-title">' + esc(title) + '</div>' +
      '<div class="kb-hc-meta">as_of ' + esc(asOf) + ' · generated ' + esc(gen.slice(0, 16)) + '</div>' +
      '</div>';
  }

  function gridHtml() {
    var segs = state.health.segments;
    var html = '<div class="kb-hc-grid">';
    var keys = GROUP_ORDER.filter(function (k) { return segs[k]; });
    // any segment not in the explicit order, append
    Object.keys(segs).forEach(function (k) { if (keys.indexOf(k) < 0) keys.push(k); });

    for (var i = 0; i < keys.length; i++) {
      var seg = keys[i];
      var s = segs[seg];
      if (!s) continue;
      var r = regimeMeta(s.score);
      var cyc = state.cycle.segments[seg] || {};
      var zone = cyc.zone || 'n/a';
      var sel = seg === state.selected ? ' kb-hc-selected' : '';
      var mini = miniBarsHtml(s.pillars, s.pillar_weights);
      var chg = (s.score_4w_chg === null || s.score_4w_chg === undefined)
        ? '' : '<div class="kb-hc-4w ' + chgCls(s.score_4w_chg) + '">4w ' +
               fmtPct(s.score_4w_chg, 1) + '</div>';
      html += '<div class="kb-hc-card' + sel + '" data-seg="' + esc(seg) + '">' +
        '<div class="kb-hc-card-top">' +
          '<div class="kb-hc-seg-label">' + esc(s.label || seg) + '</div>' +
          '<div class="kb-hc-score ' + r.cls + '">' + (s.score == null ? '—' : esc(Number(s.score).toFixed(0))) + '</div>' +
        '</div>' +
        '<div class="kb-hc-regime ' + r.cls + '">' + esc(r.label) + '</div>' +
        '<div style="display:inline-block;width:8px;"></div>' +
        '<div class="kb-hc-zone ' + zoneCls(zone) + '">' + esc(zone) + '</div>' +
        '<div style="display:inline-block;width:8px;"></div>' + chg +
        mini +
      '</div>';
    }
    html += '</div>';
    return html;
  }

  function miniBarsHtml(pillars, weights) {
    var html = '<div class="kb-hc-mini-bars">';
    var keys = Object.keys(PILLAR_LABELS);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      var v = pillars ? pillars[k] : null;
      var h = (v === null || v === undefined || isNaN(v)) ? 0 : Math.max(4, Math.round(v / 100 * 22));
      html += '<div class="kb-hc-mini-col' + (v == null ? ' kb-hc-na' : '') +
        '" style="height:' + h + 'px;" data-tooltip="' + esc(PILLAR_LABELS[k] || k) + ': ' +
        (v == null ? 'n/a' : esc(Number(v).toFixed(0))) + '"></div>';
    }
    html += '</div>';
    return html;
  }

  function detailHtml(seg) {
    var s = state.health.segments[seg];
    if (!s) return '';
    var cyc = state.cycle.segments[seg] || {};
    var bt = state.backtest.segments[seg] || {};
    var r = regimeMeta(s.score);
    var zone = cyc.zone || 'n/a';

    var html = '<div class="kb-hc-detail">';
    html += '<div class="kb-hc-detail-left">';

    // title
    html += '<div class="kb-hc-detail-title">' + esc(s.label || seg) +
      ' <span class="kb-hc-regime ' + r.cls + '">' + esc(r.label) + '</span>' +
      ' <span class="kb-hc-zone ' + zoneCls(zone) + '">' + esc(zone) + '</span></div>';
    html += '<div class="kb-hc-detail-sub">score ' + (s.score == null ? '—' : esc(Number(s.score).toFixed(1))) +
      (s.score_4w_chg != null ? ' · 4w ' + fmtPct(s.score_4w_chg, 1) : '') +
      (s.n_missing_pillars ? ' · ' + esc(s.n_missing_pillars) + ' pillars n/a' : '') + '</div>';

    // pillar bars
    html += pillarListHtml(s);

    // Cycle Compass block
    html += cycleBlockHtml(cyc);

    html += '</div>'; // left

    // right: radar + history
    html += '<div class="kb-hc-detail-right">';
    html += '<div class="kb-hc-detail-title">Pillar Radar</div>';
    html += '<div class="kb-hc-radar-wrap"><canvas id="kbHcRadar"></canvas></div>';
    html += '<div class="kb-hc-detail-title">History <span style="font-size:10px;color:var(--text-muted);font-weight:400;">score + cycle zones</span></div>';
    html += '<div class="kb-hc-chart-wrap"><canvas id="kbHcHist"></canvas></div>';

    // backtest + playbook
    html += '<div class="kb-hc-detail-title">Backtest &amp; Playbook</div>';
    html += backtestHtml(bt, cyc);

    html += '</div>'; // right
    html += '</div>'; // detail
    return html;
  }

  function pillarListHtml(s) {
    var html = '';
    var keys = Object.keys(PILLAR_LABELS);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      var v = s.pillars ? s.pillars[k] : null;
      var w = s.pillar_weights ? s.pillar_weights[k] : null;
      var pct = (v === null || v === undefined || isNaN(v)) ? 0 : v;
      html += '<div class="kb-hc-pillar-row">' +
        '<div class="kb-hc-pillar-name">' + esc(PILLAR_LABELS[k] || k) +
        (w ? ' <span style="opacity:.55">' + esc(Number(w).toFixed(2)).replace(/^0\./, '.') + '</span>' : '') +
        '</div>' +
        '<div class="kb-hc-pillar-track"><div class="kb-hc-pillar-fill" style="width:' + pct + '%"></div></div>' +
        '<div class="kb-hc-pillar-val">' + (v == null ? '—' : esc(Number(v).toFixed(0))) + '</div>' +
        '</div>';
    }
    return html;
  }

  function cycleBlockHtml(cyc) {
    if (!cyc || cyc.zone === undefined || cyc.zone === 'n/a') {
      return '<div class="kb-hc-cycle"><div class="kb-hc-cycle-title">Cycle Compass</div>' +
        '<div class="kb-hc-bt">No cycle signal (insufficient history).</div></div>';
    }
    var pt = cyc.P_trough, pp = cyc.P_peak;
    var ptw = (pt == null || isNaN(pt)) ? 0 : Math.round(pt * 100);
    var ppw = (pp == null || isNaN(pp)) ? 0 : Math.round(pp * 100);
    var drivers = (cyc.drivers || []).map(function (d) {
      return '<span class="kb-hc-driver-chip">' + esc(d) + '</span>';
    }).join('');

    var tp = '';
    if (cyc.turning_points) {
      var trs = cyc.turning_points.troughs || [], pks = cyc.turning_points.peaks || [];
      if (trs.length || pks.length) {
        tp = '<div class="kb-hc-turning" style="margin-top:8px;">' +
          '<b>troughs</b> ' + esc(trs.slice(-6).join(', ')) +
          '<br><b>peaks</b> ' + esc(pks.slice(-6).join(', ')) + '</div>';
      }
    }
    return '<div class="kb-hc-cycle">' +
      '<div class="kb-hc-cycle-title">Cycle Compass</div>' +
      '<div class="kb-hc-prob-row">' +
        '<div class="kb-hc-prob"><div class="kb-hc-prob-label">P(trough)</div>' +
          '<div class="kb-hc-prob-val kb-hc-r-exp">' + esc(Number(pt == null ? 0 : pt).toFixed(2)) + '</div>' +
          '<div class="kb-hc-prob-bar"><div class="kb-hc-pb-trough" style="width:' + ptw + '%"></div></div></div>' +
        '<div class="kb-hc-prob"><div class="kb-hc-prob-label">P(peak)</div>' +
          '<div class="kb-hc-prob-val kb-hc-r-dis">' + esc(Number(pp == null ? 0 : pp).toFixed(2)) + '</div>' +
          '<div class="kb-hc-prob-bar"><div class="kb-hc-pb-peak" style="width:' + ppw + '%"></div></div></div>' +
      '</div>' +
      (drivers ? '<div class="kb-hc-drivers"><b>drivers</b> ' + drivers + '</div>' : '') +
      tp +
      '</div>';
  }

  function backtestHtml(bt, cyc) {
    if (!bt || !bt.spearman_fwd) {
      return '<div class="kb-hc-bt">No backtest available for this segment.</div>';
    }
    var sp = bt.spearman_fwd;
    var cycBt = (cyc && cyc.backtest) || {};
    var html = '<div class="kb-hc-bt">' +
      'rho13 <b>' + esc(Number(sp.fwd13).toFixed(2)) + '</b> (' + esc(bt.tilt || 'n/a') + ')' +
      ' · rho4 <b>' + esc(Number(sp.fwd4).toFixed(2)) + '</b>' +
      ' · rho26 <b>' + esc(Number(sp.fwd26).toFixed(2)) + '</b>';
    if (cycBt.fwd_6m_after_accumulate_avg_pct !== undefined) {
      html += '<br>fwd6m after <b>Accumulate</b> ' +
        fmtPct(cycBt.fwd_6m_after_accumulate_avg_pct, 1) +
        ' · after <b>Distribute</b> ' +
        fmtPct(cycBt.fwd_6m_after_distribute_avg_pct, 1);
    }
    html += '</div>';

    // regime buckets
    if (bt.buckets && bt.buckets.length) {
      html += '<div class="kb-hc-bt" style="margin-top:8px;">' +
        bt.buckets.filter(function (b) { return b.n > 0; }).map(function (b) {
          return esc(b.regime) + ' <b>' + fmtPct(b.mean_fwd, 1) + '</b> hit ' +
            esc(Number(b.hit_rate).toFixed(0)) + '% (n=' + esc(b.n) + ')';
        }).join(' · ') + '</div>';
    }
    if (bt.playbook) {
      html += '<div class="kb-hc-playbook" style="margin-top:10px;">' + esc(bt.playbook) + '</div>';
    }
    return html;
  }

  function footerNoteHtml() {
    var cycMeta = state.cycle && state.cycle.method ? state.cycle.method : '';
    var btMeta = state.backtest && state.backtest.method ? state.backtest.method : '';
    return '<div class="kb-hc-note"><i>' +
      'Cycle Compass: ' + esc(cycMeta) +
      '<br>Backtest: ' + esc(btMeta) +
      '</i></div>';
  }

  /* ---- charts ---- */

  function drawCharts(seg) {
    if (typeof Chart === 'undefined') {
      console.warn('[KBHealthCycle] Chart.js not loaded');
      return;
    }
    var s = state.health.segments[seg];
    if (!s) return;
    drawRadar(seg, s);
    drawHistory(seg, s);
  }

  function radarColors() {
    // site accent-ish palette
    return ['#4d9aff', '#3fb950', '#e3b341', '#f85149', '#db6d28',
            '#bc8cff', '#39c5cf', '#f778ba'];
  }

  function drawRadar(seg, s) {
    var el = document.getElementById('kbHcRadar');
    if (!el) return;
    var keys = Object.keys(PILLAR_LABELS);
    var vals = keys.map(function (k) {
      var v = s.pillars ? s.pillars[k] : null;
      return (v === null || v === undefined || isNaN(v)) ? 0 : Number(v);
    });
    var colors = radarColors();
    if (state.chartRadar) { state.chartRadar.destroy(); state.chartRadar = null; }
    state.chartRadar = new Chart(el.getContext('2d'), {
      type: 'radar',
      data: {
        labels: keys.map(function (k) { return PILLAR_LABELS[k] || k; }),
        datasets: [{
          label: seg,
          data: vals,
          backgroundColor: 'rgba(77,154,255,.18)',
          borderColor: '#4d9aff',
          borderWidth: 1.5,
          pointBackgroundColor: colors,
          pointBorderColor: colors,
          pointRadius: 3
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          r: {
            min: 0, max: 100,
            ticks: { stepSize: 25, color: 'rgba(140,155,175,.5)', backdropColor: 'transparent' },
            grid: { color: 'rgba(140,155,175,.15)' },
            angleLines: { color: 'rgba(140,155,175,.15)' },
            pointLabels: { color: '#aeb9c8', font: { size: 10 } }
          }
        },
        plugins: {
          legend: { display: false }
        }
      }
    });
  }

  function drawHistory(seg, s) {
    var el = document.getElementById('kbHcHist');
    if (!el) return;
    var hist = s.history;
    if (!hist || !hist.dates || !hist.dates.length) return;
    var dates = hist.dates.map(function (d) { return d.slice(0, 10); });
    var scores = hist.score;

    var cyc = state.cycle.segments[seg] || {};

    var datasets = [{
      label: 'score',
      data: scores,
      borderColor: '#4d9aff',
      backgroundColor: 'rgba(77,154,255,.08)',
      fill: true,
      tension: .25,
      pointRadius: 0,
      borderWidth: 1.6,
      yAxisID: 'y'
    }];

    // P(trough) / P(peak) lines
    if (cyc.history && cyc.history.P_trough && cyc.history.P_trough.length === dates.length) {
      datasets.push({
        label: 'P(trough)',
        data: cyc.history.P_trough.map(function (v) { return (v == null ? null : v * 100); }),
        borderColor: '#3fb950', backgroundColor: 'transparent', borderDash: [4, 3],
        tension: .25, pointRadius: 0, borderWidth: 1.2, yAxisID: 'y1'
      });
      datasets.push({
        label: 'P(peak)',
        data: cyc.history.P_peak.map(function (v) { return (v == null ? null : v * 100); }),
        borderColor: '#f85149', backgroundColor: 'transparent', borderDash: [4, 3],
        tension: .25, pointRadius: 0, borderWidth: 1.2, yAxisID: 'y1'
      });
    }

    if (state.chartHist) { state.chartHist.destroy(); state.chartHist = null; }
    state.chartHist = new Chart(el.getContext('2d'), {
      type: 'line',
      data: { labels: dates, datasets: datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: {
            grid: { color: 'rgba(140,155,175,.08)' },
            ticks: { color: 'rgba(140,155,175,.7)', maxTicksLimit: 10, font: { size: 9 },
                     maxRotation: 0, autoSkip: true }
          },
          y: {
            min: 0, max: 100, position: 'left',
            grid: { color: 'rgba(140,155,175,.12)' },
            ticks: { color: '#aeb9c8', font: { size: 9 }, stepSize: 25 },
            title: { display: true, text: 'score', color: 'rgba(140,155,175,.7)', font: { size: 9 } }
          },
          y1: {
            min: 0, max: 100, position: 'right',
            grid: { drawOnChartArea: false },
            ticks: { color: 'rgba(140,155,175,.5)', font: { size: 9 }, stepSize: 25, callback: function (v) { return v + '%'; } },
            title: { display: true, text: 'P(turn)', color: 'rgba(140,155,175,.7)', font: { size: 9 } }
          }
        },
        plugins: {
          legend: { labels: { color: '#aeb9c8', font: { size: 10 }, boxWidth: 14 } }
        }
      }
    });
  }

  /* ---- public API ---- */

  function destroy() {
    if (state.chartRadar) { state.chartRadar.destroy(); state.chartRadar = null; }
    if (state.chartHist) { state.chartHist.destroy(); state.chartHist = null; }
    var root = document.getElementById(state.containerId);
    if (root) root.innerHTML = '';
  }

  function renderInto(containerId) {
    if (containerId) state.containerId = containerId;
    var root = document.getElementById(state.containerId);
    if (!root) {
      console.error('[KBHealthCycle] container #' + state.containerId + ' not found');
      return Promise.reject(new Error('container not found'));
    }
    root.innerHTML = '<div class="kb-hc-load">Loading Market Health v2 &amp; Cycle Compass…</div>';

    var p = state.health && state.cycle && state.backtest
      ? Promise.resolve()
      : Promise.all([
          state.health ? Promise.resolve() : fetchJSON('data/kb_site/health.json').then(function (d) { state.health = d; }),
          state.cycle ? Promise.resolve() : fetchJSON('data/kb_site/cycle.json').then(function (d) { state.cycle = d; }),
          state.backtest ? Promise.resolve() : fetchJSON('data/kb_site/backtest.json').then(function (d) { state.backtest = d; })
        ]);

    return p.then(function () {
      render();
    }).catch(function (err) {
      root.innerHTML = '<div class="kb-hc-error">Failed to load kb_site data: ' + esc(err && err.message ? err.message : err) + '</div>';
      console.error('[KBHealthCycle] load error:', err);
    });
  }

  window.KBHealthCycle = {
    render: renderInto,
    destroy: destroy,
    _state: state
  };
})();
