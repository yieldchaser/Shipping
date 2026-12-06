/* =============================================================================
 * Research tab loader + section renderers.
 * Loaded lazily (single <script> after the intelligence tab block). Exposes:
 *   window.loadResearchData()   — TAB_LOADERS entry; resolves when kb_site data
 *                                 is fetched (or 404, in which case sections
 *                                 render their "Not built yet" empty state).
 *   window.renderResearchTab()  — switchTab dispatch target.
 * Every number rendered comes from a file actually read; a missing file never
 * fabricates data — it shows the not-built state instead.
 *
 * Renderers target the PRODUCTION schema under data/kb_site/ (built by the
 * knowledge-base ingest, commit 93e5563520). Sample files under
 * assets/research/samples/ exist only for the sections the ingest does not
 * publish yet (sentiment, desk, health); they are shown when ?samples=1 is set.
 * ============================================================================= */
(function () {
  'use strict';

  // Relative to index.html: the site is served from a sub-path on GitHub Pages (/Shipping/).
  var KB = 'data/kb_site/';
  var S = 'assets/research/samples/';

  var researchLoadPromise = null;
  var KB_DATA = {};          // loaded payloads keyed by section
  var KB_LOADED = {};

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  function num(v) {
    if (v == null || v === '') return null;
    var n = Number(v);
    return isNaN(n) ? null : n;
  }

  function fmtNum(v, digits) {
    if (v == null || v === '') return '—';
    var n = Number(v);
    if (isNaN(n)) return '—';
    return n.toLocaleString('en-US', {
      minimumFractionDigits: 0,
      maximumFractionDigits: digits == null ? 0 : digits
    });
  }

  function fmtDate(d) {
    if (!d) return '';
    var s = String(d);
    if (s.length >= 10) return s.slice(0, 10);
    return s;
  }

  function pct(v, digits) {
    if (v == null) return '—';
    var n = Number(v);
    if (isNaN(n)) return '—';
    return (n * 100).toFixed(digits == null ? 1 : digits) + '%';
  }

  function notBuilt(container, file, reason) {
    if (!container) return;
    container.innerHTML =
      '<div class="research-not-built">Not built yet — <code>' + esc(file) + '</code> is missing' +
      (reason ? ' (' + esc(reason) + ')' : '') +
      '. This section will render automatically once the knowledge base ingest publishes the file.</div>';
  }

  function emptyState(container, msg) {
    if (!container) return;
    container.innerHTML = '<div class="intel-empty">' + esc(msg || 'No data') + '</div>';
  }

  function grab(id) {
    return document.getElementById(id);
  }

  // ---------------------------------------------------------------------------
  // Data loader
  // ---------------------------------------------------------------------------
  var SAMPLES_ON = (typeof window !== 'undefined' && window.location && window.location.search && window.location.search.indexOf('samples=1') !== -1);

  function fetchJSON(path, samplePath) {
    return fetch(path, { cache: 'no-cache' })
      .then(function (r) {
        if (r.ok) return r.json();
        if (SAMPLES_ON && samplePath) return fetch(samplePath, { cache: 'no-cache' }).then(function (r2) { return r2.ok ? r2.json() : null; });
        return null;
      })
      .catch(function () {
        if (SAMPLES_ON && samplePath) return fetch(samplePath, { cache: 'no-cache' }).then(function (r2) { return r2.ok ? r2.json() : null; }).catch(function () { return null; });
        return null;
      });
  }

  function loadResearchData() {
    if (researchLoadPromise) return researchLoadPromise;
    var files = {
      sentiment: 'sentiment.json',
      timeline: 'timeline.json',
      scorecard: 'scorecard.json',
      desk: 'desk.json',
      links: 'links.json',
      deals: 'deals.json',
      brokerIndex: 'broker_series.json',
      kbStats: 'kb_stats.json'
    };
    var samples = {
      sentiment: S + 'sentiment.json',
      timeline: S + 'timeline.json',
      scorecard: S + 'scorecard.json',
      desk: S + 'desk.json',
      links: S + 'links.json',
      deals: S + 'deals.json',
      brokerIndex: S + 'broker_series.json',
      kbStats: null
    };
    researchLoadPromise = Promise.all(
      Object.keys(files).map(function (key) {
        return fetchJSON(KB + files[key], samples[key]).then(function (data) {
          KB_DATA[key] = data;
          KB_LOADED[key] = !!data;
        });
      })
    ).then(function () {
      // Pipeline health lives outside kb_site (site-level audit).
      return fetchJSON('data/audit/e2e_freshness.json', S + 'e2e_freshness.json').then(function (data) {
        KB_DATA.health = data;
        KB_LOADED.health = !!data;
      });
    }).then(function () {
      return true;
    });
    return researchLoadPromise;
  }

  function loadTimelineShard(segId, segFile, cb) {
    if (KB_DATA['timeline_' + segId]) { cb(KB_DATA['timeline_' + segId]); return; }
    fetchJSON(KB + segFile, S + 'timeline_capesize.json').then(function (data) {
      KB_DATA['timeline_' + segId] = data;
      cb(data);
    });
  }

  // ---------------------------------------------------------------------------
  // 1. Broker Sentiment (file not published yet by ingest — sample/not-built)
  // ---------------------------------------------------------------------------
  function sentimentDirClass(delta) {
    if (delta == null) return 'flat';
    if (delta > 0.5) return 'up';
    if (delta < -0.5) return 'down';
    return 'flat';
  }
  function sentimentDirArrow(delta) {
    if (delta == null) return '→';
    if (delta > 0.5) return '↑';
    if (delta < -0.5) return '↓';
    return '→';
  }
  function sentimentChipClass(word) {
    var w = String(word || '').toLowerCase();
    if (w.indexOf('bull') !== -1) return 'bull';
    if (w.indexOf('bear') !== -1) return 'bear';
    return 'mid';
  }
  function gaugeFillColor(pctV) {
    if (pctV == null) return 'var(--text-muted)';
    return pctV >= 60 ? 'var(--green)' : pctV >= 40 ? 'var(--yellow)' : 'var(--red)';
  }

  function renderSentimentGauges(container, s) {
    if (!container) return;
    var parts = [];
    ['dry_bulk', 'tanker'].forEach(function (k) {
      var o = s[k];
      if (!o || o.gauge == null) return;
      var p = num(o.pct != null ? o.pct : o.gauge);
      var dirCls = sentimentDirClass(o.change_4wk);
      var dirArrow = sentimentDirArrow(o.change_4wk);
      var chgTxt = o.change_4wk != null ? ((o.change_4wk >= 0 ? '+' : '') + o.change_4wk) : '';
      parts.push(
        '<div class="rs-gauge-card">' +
          '<div class="rs-gauge-label"><span>' + esc(o.label || k) + '</span>' +
            '<span class="rs-gauge-arrow ' + dirCls + '">' + dirArrow + ' ' + esc(chgTxt) + '</span></div>' +
          '<div class="rs-gauge-sub">' + (o.prev_4wk != null ? '4wk prior: ' + o.prev_4wk : '') + '</div>' +
          '<div class="rs-gauge-track"><div class="rs-gauge-fill" style="width:' + p + '%;background:' + gaugeFillColor(p) + ';"></div></div>' +
          '<div class="rs-gauge-val" style="color:' + gaugeFillColor(p) + ';">' + esc(String(p)) + '</div>' +
        '</div>'
      );
    });
    container.innerHTML = parts.length
      ? '<div class="rs-sentiment-grid">' + parts.join('') + '</div>'
      : '<div class="intel-empty">No broker sentiment gauges.</div>';
  }

  function renderSentimentRankings(container, s) {
    if (!container) return;
    var rows = (s.segment_rankings || []).slice();
    if (!rows.length) { notBuilt(container, 'sentiment.json', 'segment_rankings empty'); return; }
    var asc = !!container._asc;
    if (asc) rows.sort(function (a, b) { return (a.score == null ? 0 : a.score) - (b.score == null ? 0 : b.score); });
    else rows.sort(function (a, b) { return (b.score == null ? 0 : b.score) - (a.score == null ? 0 : a.score); });
    container.innerHTML =
      '<table class="rs-table rs-sentiment-table">' +
        '<thead><tr>' +
          '<th data-sort="segment">Segment</th>' +
          '<th data-sort="score">Score</th>' +
          '<th data-sort="sentiment">Sentiment</th>' +
          '<th>Brokers</th>' +
          '<th>As of</th>' +
        '</tr></thead><tbody>' +
        rows.map(function (r) {
          return '<tr>' +
            '<td>' + esc(r.segment) + '</td>' +
            '<td>' + fmtNum(r.score, 0) + '</td>' +
            '<td><span class="rs-sentiment-chip ' + sentimentChipClass(r.sentiment) + '">' + esc(r.sentiment || '—') + '</span></td>' +
            '<td>' + (r.brokers != null ? r.brokers : '—') + '</td>' +
            '<td>' + esc(fmtDate(r.as_of)) + '</td>' +
          '</tr>';
        }).join('') +
      '</tbody></table>';
    var ths = container.querySelectorAll('th[data-sort]');
    ths.forEach(function (th) {
      th.onclick = function () {
        container._asc = !container._asc;
        renderSentimentRankings(container, s);
      };
    });
  }

  function renderSentimentHeatmap(container, s) {
    if (!container) return;
    var rows = s.broker_matrix || [];
    if (!rows.length) { container.innerHTML = ''; return; }
    var brokers = [], segments = [];
    rows.forEach(function (r) {
      if (brokers.indexOf(r.broker) === -1) brokers.push(r.broker);
      if (segments.indexOf(r.segment) === -1) segments.push(r.segment);
    });
    var KEY_SEP = '␟';
    var map = {};
    rows.forEach(function (r) { map[r.broker + KEY_SEP + r.segment] = r.gauge; });
    function cellColor(v) {
      if (v == null) return 'rgba(28,35,51,0.4)';
      var p = Number(v) / 100;
      if (p >= 0.6) return 'rgba(63,185,80,' + (0.15 + p * 0.5) + ')';
      if (p >= 0.4) return 'rgba(227,179,65,' + (0.15 + p * 0.5) + ')';
      return 'rgba(248,81,73,' + (0.15 + p * 0.5) + ')';
    }
    container.innerHTML =
      '<div class="rs-heatmap-wrap"><table class="rs-heatmap">' +
        '<thead><tr><th>Broker</th>' + segments.map(function (sg) { return '<th>' + esc(sg) + '</th>'; }).join('') + '</tr></thead>' +
        '<tbody>' +
          brokers.map(function (b) {
            return '<tr><th>' + esc(b) + '</th>' +
              segments.map(function (sg) {
                var v = map[b + KEY_SEP + sg];
                return '<td style="background:' + cellColor(v) + ';">' + (v != null ? v : '—') + '</td>';
              }).join('') +
            '</tr>';
          }).join('') +
        '</tbody></table></div>';
  }

  function renderSentimentDivergences(container, s) {
    if (!container) return;
    var rows = s.divergences || [];
    if (!rows.length) { container.innerHTML = '<div class="rs-sub-title">Cross-source divergences</div><div class="intel-empty rs-empty-compact">No cross-source divergences this week.</div>'; return; }
    container.innerHTML =
      '<div class="rs-divergence-list">' +
        rows.map(function (d) {
          return '<div class="rs-divergence"><span class="rs-div-icon">▲</span>' +
            '<span><strong>' + esc(d.broker) + '</strong> · ' + esc(d.segment) +
            ' — gauge ' + fmtNum(d.gauge, 0) + ' vs market ' + fmtNum(d.market_pctile, 0) + 'th pctile' +
            (d.note ? '<br><span style="color:var(--text-muted);font-size:12px;">' + esc(d.note) + '</span>' : '') +
            '</span></div>';
        }).join('') +
      '</div>';
  }

  function renderSentimentHistoryChart(container, s) {
    if (!container) return;
    var rows = s.composite_history || [];
    if (!rows.length) { notBuilt(container, 'sentiment.json', 'composite_history empty'); return; }
    var canvas = document.createElement('canvas');
    canvas.id = 'researchSentimentHistoryChart';
    container.innerHTML = '';
    container.appendChild(canvas);
    if (typeof window.updateOrCreateChart !== 'function' || typeof Chart === 'undefined') {
      container.innerHTML = '<div class="intel-empty">Chart unavailable (no Chart.js).</div>';
      return;
    }
    var labels = rows.map(function (r) { return fmtDate(r.date); });
    var ds = [];
    if (rows.some(function (r) { return r.dry_bulk != null; }))
      ds.push({ label: 'Broker Sentiment (Dry)', data: rows.map(function (r) { return r.dry_bulk; }), borderColor: '#58a6ff', borderWidth: 2, pointRadius: 0, tension: 0.15 });
    if (rows.some(function (r) { return r.tanker != null; }))
      ds.push({ label: 'Broker Sentiment (Tanker)', data: rows.map(function (r) { return r.tanker; }), borderColor: '#f0883e', borderWidth: 2, pointRadius: 0, tension: 0.15 });
    if (rows.some(function (r) { return r.bdi != null; }))
      ds.push({ label: 'BDI (rhs)', data: rows.map(function (r) { return r.bdi; }), borderColor: '#3fb950', borderWidth: 1.5, borderDash: [4, 2], yAxisID: 'y1', pointRadius: 0, tension: 0.15 });
    window.updateOrCreateChart('researchSentimentHistoryChart', canvas, {
      type: 'line',
      data: { labels: labels, datasets: ds },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: { legend: { position: 'top', labels: { usePointStyle: true, font: { size: 11 } } } },
        scales: {
          x: { grid: { color: '#151a22' }, ticks: { color: '#8b949e', font: { size: 11 }, maxTicksLimit: 12 } },
          y: { grid: { color: '#151a22' }, ticks: { color: '#8b949e', font: { size: 11 }, min: 0, max: 100 } },
          y1: { position: 'right', grid: { display: false }, ticks: { color: '#8b949e', font: { size: 11 } } }
        }
      }
    });
  }

  function renderSentimentTrackRecord(container, s) {
    if (!container) return;
    var rows = s.track_record || [];
    if (!rows.length) { container.innerHTML = ''; return; }
    var hits = rows.filter(function (r) { return r.hit; }).length;
    container.innerHTML =
      '<table class="rs-table">' +
        '<thead><tr><th>Published</th><th>Segment</th><th>Gauge</th><th>1M Realized</th><th>Direction</th><th>Hit</th></tr></thead>' +
        '<tbody>' +
        rows.map(function (r) {
          var dirCls = r.direction === 'UP' ? 'rs-dir-up' : r.direction === 'DOWN' ? 'rs-dir-down' : 'rs-dir-flat';
          return '<tr>' +
            '<td>' + esc(fmtDate(r.published)) + '</td>' +
            '<td>' + esc(r.segment) + '</td>' +
            '<td>' + fmtNum(r.gauge, 0) + '</td>' +
            '<td>' + (r.realized_1m_return_pct != null ? r.realized_1m_return_pct + '%' : '—') + '</td>' +
            '<td class="' + dirCls + '">' + esc(r.direction || '—') + '</td>' +
            '<td>' + (r.hit ? '<span style="color:var(--green);">✓</span>' : '<span style="color:var(--red);">✗</span>') + '</td>' +
          '</tr>';
        }).join('') +
        '</tbody></table>' +
        '<div style="font-size:var(--fs-micro);color:var(--text-muted);margin-top:6px;">Hit rate: ' + hits + '/' + rows.length + '</div>';
  }


  // ---- sentiment_v1 (W1 production schema) --------------------------------
  // tone_now is the mean broker-unit tone on a native -2..+2 scale (bearish..bullish).
  // We show tone values as published; bar widths map -2..+2 onto 0..100% for display only.
  function isoWeekMonday(wk) {
    var m = /^(\d{4})-W(\d{2})$/.exec(String(wk || ''));
    if (!m) return null;
    var y = +m[1], w = +m[2];
    var jan4 = new Date(Date.UTC(y, 0, 4));
    var dow = jan4.getUTCDay() || 7;
    var mon = new Date(jan4.getTime() + ((w - 1) * 7 - (dow - 1)) * 86400000);
    return mon.toISOString().slice(0, 10);
  }
  function toneTxt(t) { return t == null ? '—' : (t > 0 ? '+' : '') + Number(t).toFixed(2); }
  function toneWord(t) { return t == null ? '—' : t >= 0.25 ? 'Bullish' : t <= -0.25 ? 'Bearish' : 'Neutral'; }
  function tonePct(t) { return t == null ? null : Math.max(0, Math.min(100, (Number(t) + 2) * 25)); }
  function toneColor(t) { return t == null ? 'var(--text-muted)' : t >= 0.25 ? 'var(--green)' : t <= -0.25 ? 'var(--red)' : 'var(--yellow)'; }
  function segLabel(k) { return ({ mr_clean: 'MR (clean)', sp: 'S&P', vlgc: 'VLGC', vlcc: 'VLCC', lng: 'LNG' })[k] || k.replace(/_/g, ' ').replace(/\b\w/g, function (c) { return c.toUpperCase(); }); }
  function toneAgo(rows, n) {
    // tone of the latest week that is at least n calendar weeks before the newest row
    if (!rows || !rows.length) return null;
    var last = isoWeekMonday(rows[rows.length - 1].week);
    if (!last) return null;
    var cut = new Date(Date.parse(last) - n * 7 * 86400000).toISOString().slice(0, 10);
    for (var i = rows.length - 2; i >= 0; i--) {
      var d = isoWeekMonday(rows[i].week);
      if (d && d <= cut) return (Date.parse(cut) - Date.parse(d) <= 14 * 86400000) ? rows[i].tone_now : null;
    }
    return null;
  }

  var MEGA_SEGS = {
    dry_bulk: ['capesize', 'panamax', 'supramax'],
    tanker: ['vlcc', 'suezmax', 'aframax', 'mr_clean'],
    gas: ['lng', 'vlgc'],
    all_shipping: ['capesize', 'panamax', 'supramax', 'vlcc', 'suezmax', 'aframax', 'mr_clean', 'lng', 'vlgc']
  };

  function renderSentimentV1(s, meta) {
    var lm = s.latest_mega || {}, ls = s.latest_segments || {};
    var wk = (lm.all_shipping && lm.all_shipping.week) || (lm.dry_bulk && lm.dry_bulk.week);
    if (meta) meta.textContent = 'Week ' + (wk || '—') + ' (from ' + fmtDate(isoWeekMonday(wk)) + ') · ' +
      ((s.meta && s.meta.n_units) || 0).toLocaleString() + ' broker statements' + (s.meta && s.meta.min_date ? ' since ' + String(s.meta.min_date).slice(0, 4) : '') + ' · ' + ((s.meta && s.meta.sources) || []).length + ' sources · built ' + fmtDate(String(s.generated_utc || '').slice(0, 10));
    // Gauges: sector tone now vs 4 weeks earlier
    var g = grab('researchSentimentGauges');
    if (g) {
      g.innerHTML = '<div class="rs-sentiment-grid">' + ['dry_bulk', 'tanker', 'gas', 'all_shipping'].filter(function (k) { return lm[k]; }).map(function (k) {
        var t = lm[k].tone_now, prev = toneAgo((s.mega || {})[k], 4);
        var d = (t != null && prev != null) ? t - prev : null;
        var p = tonePct(t);
        // statements behind this week's sector tone (sum of its segments for the same week)
        var fam = MEGA_SEGS[k], nWeek = 0;
        Object.keys(ls).forEach(function (sk) {
          if ((!fam || fam.indexOf(sk) !== -1) && ls[sk] && ls[sk].week === lm[k].week) nWeek += (ls[sk].n_units || 0);
        });
        var thin = nWeek > 0 && nWeek < 6;
        return '<div class="rs-gauge-card">' +
          '<div class="rs-gauge-label"><span>' + esc(segLabel(k)) + '</span>' +
          '<span class="rs-gauge-arrow ' + (d == null ? 'flat' : d > 0.25 ? 'up' : d < -0.25 ? 'down' : 'flat') + '">' + (d == null ? '' : (d > 0 ? '↑ +' : d < 0 ? '↓ ' : '→ ') + d.toFixed(2) + ' vs 4w') + '</span></div>' +
          '<div class="rs-gauge-sub">' + esc(toneWord(t)) + ' · ' + esc(lm[k].week) +
            (nWeek ? ' · ' + nWeek + ' statement' + (nWeek === 1 ? '' : 's') : '') +
            (thin ? ' <span style="color:var(--text-muted);">(thin — read with care)</span>' : '') + '</div>' +
          '<div class="rs-gauge-track"><div class="rs-gauge-fill" style="width:' + p + '%;background:' + toneColor(t) + ';"></div></div>' +
          '<div class="rs-gauge-val" style="color:' + toneColor(t) + ';">' + toneTxt(t) + '</div>' +
          '</div>';
      }).join('') + '</div>' +
        '<div style="font-size:var(--fs-micro);color:var(--text-muted);margin-top:4px;">Tone = mean of broker statements scored −2 (very bearish) … +2 (very bullish) for the latest week. Thin weeks (few statements) swing hard — see counts below.</div>';
    }
    // Segment table
    var r = grab('researchSentimentRankings');
    if (r) {
      var rows = Object.keys(ls).map(function (k) {
        var o = ls[k];
        return { k: k, t: o.tone_now, prev: toneAgo((s.segments || {})[k], 4), nb: o.n_brokers, nu: o.n_units, wk: o.week, drv: Object.keys((s.drivers || {})[k] || {}).slice(0, 3) };
      });
      rows.sort(function (a, b) { return (b.t == null ? -9 : b.t) - (a.t == null ? -9 : a.t); });
      r.innerHTML = '<table class="rs-table rs-sentiment-table"><thead><tr><th>Segment</th><th>Tone</th><th>Read</th><th>4w ago</th><th>Brokers / statements</th><th>Week</th><th>Top drivers (wording)</th></tr></thead><tbody>' +
        rows.map(function (x) {
          return '<tr><td>' + esc(segLabel(x.k)) + '</td>' +
            '<td style="color:' + toneColor(x.t) + ';">' + toneTxt(x.t) + '</td>' +
            '<td><span class="rs-sentiment-chip ' + sentimentChipClass(toneWord(x.t)) + '">' + esc(toneWord(x.t)) + '</span></td>' +
            '<td>' + toneTxt(x.prev) + '</td>' +
            '<td>' + (x.nb != null ? x.nb : '—') + ' / ' + (x.nu != null ? x.nu : '—') + (x.nu != null && x.nu < 3 ? ' <span style="color:var(--text-muted);">(thin)</span>' : '') + '</td>' +
            '<td>' + esc(x.wk || '—') + '</td>' +
            '<td style="color:var(--text-muted);">' + esc(x.drv.join(', ')) + '</td></tr>';
        }).join('') + '</tbody></table>';
    }
    // Heatmap: broker x segment, current month
    var h = grab('researchSentimentHeatmap');
    if (h) {
      var bs = (s.heatmap && s.heatmap.by_source) || {};
      var brokers = Object.keys(bs), segs = [];
      brokers.forEach(function (b) { Object.keys(bs[b]).forEach(function (k) { if (segs.indexOf(k) === -1) segs.push(k); }); });
      h.innerHTML = !brokers.length ? '' :
        '<div style="font-size:var(--fs-micro);color:var(--text-muted);margin:8px 0 4px;">Broker × segment tone, ' + esc(s.heatmap.month || '') + ' (blank = no statement)</div>' +
        '<div class="rs-heatmap-wrap"><table class="rs-heatmap"><thead><tr><th>Broker</th>' + segs.map(function (k) { return '<th>' + esc(segLabel(k)) + '</th>'; }).join('') + '</tr></thead><tbody>' +
        brokers.map(function (b) {
          return '<tr><th>' + esc(b) + '</th>' + segs.map(function (k) {
            var v = bs[b][k];
            var bg = v == null ? 'rgba(28,35,51,0.4)' : v >= 0.25 ? 'rgba(63,185,80,0.45)' : v <= -0.25 ? 'rgba(248,81,73,0.45)' : 'rgba(227,179,65,0.35)';
            return '<td style="background:' + bg + ';">' + (v == null ? '—' : toneTxt(v)) + '</td>';
          }).join('') + '</tr>';
        }).join('') + '</tbody></table></div>';
    }
    // Divergences (published only when the builder finds them)
    var dv = grab('researchSentimentDivergences');
    if (dv) {
      var dd = s.divergence || {};
      var dk = Object.keys(dd);
      dv.innerHTML = dk.length ? '<div class="rs-divergence-list">' + dk.map(function (k) {
        return '<div class="rs-divergence"><span class="rs-div-icon">▲</span><span><strong>' + esc(segLabel(k)) + '</strong> — ' + esc(typeof dd[k] === 'string' ? dd[k] : JSON.stringify(dd[k])) + '</span></div>';
      }).join('') + '</div>' : '<div class="rs-sub-title">Cross-source divergences</div><div class="intel-empty rs-empty-compact">No cross-source divergences this week.</div>';
    }
    // History chart: weekly tone, 4-week rolling mean, last 3 years
    var hc = grab('researchSentimentHistory');
    if (hc) {
      var hasHistory = ['dry_bulk', 'tanker', 'gas'].some(function (k) { return ((s.mega || {})[k] || []).length > 0; });
      if (!hasHistory) {
        hc.style.height = 'auto';
        hc.innerHTML = '<div class="rs-sub-title">Tone history</div><div class="intel-empty rs-empty-compact">No weekly tone history in this build (sentiment.json has no mega series).</div>';
      } else if (typeof window.updateOrCreateChart !== 'function' || typeof Chart === 'undefined') {
        hc.innerHTML = '<div class="intel-empty">Chart unavailable (no Chart.js).</div>';
      } else {
        var series = { dry_bulk: '#58a6ff', tanker: '#f0883e', gas: '#a371f7' };
        var weeks = [];
        Object.keys(series).forEach(function (k) { ((s.mega || {})[k] || []).forEach(function (x) { if (weeks.indexOf(x.week) === -1) weeks.push(x.week); }); });
        weeks.sort(); weeks = weeks.slice(-156);
        var ds = Object.keys(series).filter(function (k) { return (s.mega || {})[k]; }).map(function (k) {
          var byW = {}; s.mega[k].forEach(function (x) { byW[x.week] = x.tone_now; });
          var data = weeks.map(function (w, i) {
            var vals = weeks.slice(Math.max(0, i - 3), i + 1).map(function (x) { return byW[x]; }).filter(function (v) { return v != null; });
            return vals.length ? +(vals.reduce(function (a, b) { return a + b; }, 0) / vals.length).toFixed(3) : null;
          });
          return { label: segLabel(k) + ' tone (4w avg)', data: data, borderColor: series[k], borderWidth: 2, pointRadius: 0, tension: 0.15, spanGaps: true };
        });
        var canvas = document.createElement('canvas');
        canvas.id = 'researchSentimentHistoryChart';
        hc.innerHTML = '';
        hc.appendChild(canvas);
        window.updateOrCreateChart('researchSentimentHistoryChart', canvas, {
          type: 'line',
          data: { labels: weeks.map(function (w) { return isoWeekMonday(w); }), datasets: ds },
          options: {
            responsive: true, maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
            plugins: { legend: { position: 'top', labels: { usePointStyle: true, font: { size: 11 } } } },
            scales: {
              x: { grid: { color: '#151a22' }, ticks: { color: '#8b949e', font: { size: 11 }, maxTicksLimit: 12 } },
              y: { min: -2, max: 2, grid: { color: '#151a22' }, ticks: { color: '#8b949e', font: { size: 11 } } }
            }
          }
        });
      }
    }
    // Track record: does a broker's tone call the next move? (hit rate vs 50% coin flip)
    var tr = grab('researchSentimentTrackRecord');
    if (tr) {
      var T = s.track_record || {};
      var names = Object.keys(T);
      names.sort(function (a, b) { return ((T[b]['t+4w'] || {}).hit_rate || 0) - ((T[a]['t+4w'] || {}).hit_rate || 0); });
      var cell = function (o) {
        if (!o || o.hit_rate == null) return '<td>—</td>';
        var pc = o.hit_rate * 100;
        return '<td style="color:' + (pc >= 55 ? 'var(--green)' : pc < 45 ? 'var(--red)' : 'var(--text-muted)') + ';">' + pc.toFixed(1) + '% <span style="color:var(--text-muted);font-size:11px;">n=' + o.n_weeks + '</span></td>';
      };
      tr.innerHTML = names.length ? '<table class="rs-table"><thead><tr><th>Broker</th><th>Hit rate +1w</th><th>+4w</th><th>+8w</th></tr></thead><tbody>' +
        names.map(function (b) { return '<tr><td>' + esc(b) + '</td>' + cell(T[b]['t+1w']) + cell(T[b]['t+4w']) + cell(T[b]['t+8w']) + '</tr>'; }).join('') +
        '</tbody></table><div style="font-size:var(--fs-micro);color:var(--text-muted);margin-top:6px;">Hit = sign of the broker’s outlook statements for a week matched the sign of that segment’s rate change over the horizon (averaged across segments; n = broker-segment-weeks). Neutral outlooks count as misses. No broker is above 50% at any horizon, so treat tone as context, not a forecast.</div>' : '';
    }
  }

  function renderSentiment(root) {
    var s = KB_DATA.sentiment;
    var meta = grab('researchSentimentMeta');
    if (meta) meta.textContent = s && s.as_of ? 'As of ' + fmtDate(s.as_of) : (KB_LOADED.sentiment ? '' : 'Not published yet');
    var body = grab('researchSentimentBody');
    if (!body) return;
    if (!s) { notBuilt(body, 'sentiment.json'); return; }
    if (s.schema === 'sentiment_v1') { renderSentimentV1(s, meta); return; }
    renderSentimentGauges(grab('researchSentimentGauges'), s);
    renderSentimentRankings(grab('researchSentimentRankings'), s);
    renderSentimentHeatmap(grab('researchSentimentHeatmap'), s);
    renderSentimentDivergences(grab('researchSentimentDivergences'), s);
    renderSentimentHistoryChart(grab('researchSentimentHistory'), s);
    renderSentimentTrackRecord(grab('researchSentimentTrackRecord'), s);
  }

  // ---------------------------------------------------------------------------
  // 2. Market Timeline  (PRODUCTION schema: meta + segments{id:{file,nodes}};
  //    shard = {meta, nodes:[{node, grain, period, sentences:[{sentence,cites}]}]})
  // ---------------------------------------------------------------------------
  var timelineState = { seg: null, grain: null, period: null };

  function renderTimeline(root) {
    var idx = KB_DATA.timeline;
    var ctl = grab('researchTimelineControls');
    var body = grab('researchTimelineBody');
    if (!body) return;
    if (!idx) { notBuilt(body, 'timeline.json'); return; }
    var segs = idx.segments;
    if (!segs || typeof segs !== 'object') { notBuilt(body, 'timeline.json', 'segments empty'); return; }
    var segIds = Object.keys(segs);
    if (!segIds.length) { notBuilt(body, 'timeline.json', 'segments empty'); return; }
    if (!timelineState.seg || segIds.indexOf(timelineState.seg) === -1) {
      timelineState.seg = segIds[0];
      timelineState.grain = null;
      timelineState.period = null;
    }
    if (ctl) {
      ctl.innerHTML = '<div class="rs-timeline-controls"><span class="rs-timeline-nav">' +
        segIds.map(function (id) {
          var seg = segs[id];
          var label = (seg && seg.label) || id.replace(/_/g, ' ').replace(/\b\w/g, function (c) { return c.toUpperCase(); });
          return '<button class="rs-tl-btn' + (timelineState.seg === id ? ' active' : '') + '" data-seg="' + esc(id) + '">' + esc(label) + '</button>';
        }).join('') +
        '</span></div>';
      ctl.querySelectorAll('button[data-seg]').forEach(function (b) {
        b.onclick = function () {
          timelineState.seg = b.getAttribute('data-seg');
          timelineState.grain = null;
          timelineState.period = null;
          renderTimeline(root);
        };
      });
    }
    var segId = timelineState.seg;
    var segMeta = segs[segId];
    var segFile = segMeta.file || ('timeline/' + segId + '.json');
    body.innerHTML = '<div class="intel-empty">Loading timeline…</div>';
    loadTimelineShard(segId, segFile, function (data) {
      if (timelineState.seg !== segId) return; // user switched segment while loading
      renderTimelineEntries(body, data, idx);
    });
  }

  function grainLabel(g) {
    return g === 'year' ? 'Year' : g === 'quarter' ? 'Quarter' : g === 'month' ? 'Month' : g || 'Period';
  }

  function renderTimelineEntries(body, segData, idx) {
    if (!body) return;
    if (!segData || !segData.nodes || !segData.nodes.length) { notBuilt(body, 'timeline/' + timelineState.seg + '.json', 'no nodes'); return; }
    var nodes = segData.nodes;
    // Group by year (newest first); inside a year keep year > quarter > month order.
    var years = [];
    var byYear = {};
    nodes.forEach(function (n) {
      var m = /^(\d{4})/.exec(String(n.period || ''));
      var y = m ? m[1] : 'Other';
      if (!byYear[y]) { byYear[y] = []; years.push(y); }
      byYear[y].push(n);
    });
    years.sort(function (a, b) { return a < b ? 1 : a > b ? -1 : 0; });
    var GRAIN_ORDER = ['month', 'quarter', 'year'];
    function entryHtml(n) {
      var sentenceHtml = (n.sentences || []).map(function (sn) {
        // Several cites often resolve to the same publisher + date: show each label once.
        var seenCite = {};
        var citeHtml = (sn.cites || []).map(function (cid) {
          var c = (idx && idx.citations) ? idx.citations[cid] : null;
          if (!c || !(c.publisher || c.title)) return '';   // never show raw internal ids (obs:123...)
          var txt = c.publisher ? c.publisher : c.title;
          if (c.date) txt += ' · ' + fmtDate(c.date);
          if (seenCite[txt]) return '';
          seenCite[txt] = 1;
          return '<span class="rs-cite">' + esc(txt) + '</span>';
        }).filter(Boolean).join(' ');
        return '<div class="rs-tl-sentence">' + esc(sn.sentence) + ' <span class="rs-tl-cites">' + citeHtml + '</span></div>';
      }).join('');
      return '<div class="rs-tl-entry">' +
        '<div class="rs-tl-entry-date">' + esc(n.period) + '</div>' +
        '<div class="rs-tl-entry-headline">' + sentenceHtml + '</div>' +
      '</div>';
    }
    var html = '';
    years.forEach(function (y, yi) {
      var open = yi === 0;
      var list = byYear[y];
      var grains = [];
      var byGrain = {};
      list.forEach(function (n) {
        var g = n.grain || 'year';
        if (grains.indexOf(g) === -1) grains.push(g);
        if (!byGrain[g]) byGrain[g] = [];
        byGrain[g].push(n);
      });
      grains.sort(function (a, b) { return GRAIN_ORDER.indexOf(b) - GRAIN_ORDER.indexOf(a); });
      var inner = '';
      grains.forEach(function (g) {
        var gl = byGrain[g].slice();
        gl.sort(function (a, b) { return String(a.period) < String(b.period) ? 1 : String(a.period) > String(b.period) ? -1 : 0; });
        inner += '<div class="rs-tl-month-title">' + esc(grainLabel(g)) + ' — ' + gl.length + (gl.length === 1 ? ' entry' : ' entries') + '</div>';
        inner += gl.map(entryHtml).join('');
      });
      var pid = 'rsTlYear_' + esc(timelineState.seg) + '_' + esc(y);
      html += '<div class="rs-tl-year' + (open ? ' open' : '') + '">' +
        '<button type="button" class="rs-tl-year-head" aria-expanded="' + (open ? 'true' : 'false') + '" aria-controls="' + pid + '">' +
          '<span class="rs-tl-year-caret" aria-hidden="true"></span>' +
          '<span class="rs-tl-year-label">' + esc(y) + '</span>' +
          '<span class="rs-tl-year-count">' + list.length + (list.length === 1 ? ' entry' : ' entries') + '</span>' +
        '</button>' +
        '<div class="rs-tl-year-body" id="' + pid + '"' + (open ? '' : ' hidden') + '>' + inner + '</div>' +
      '</div>';
    });
    body.innerHTML = html || '<div class="intel-empty">No entries.</div>';
    body.querySelectorAll('.rs-tl-year-head').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var expanded = btn.getAttribute('aria-expanded') === 'true';
        btn.setAttribute('aria-expanded', expanded ? 'false' : 'true');
        var panel = document.getElementById(btn.getAttribute('aria-controls'));
        if (panel) panel.hidden = expanded;
        btn.parentNode.classList.toggle('open', !expanded);
      });
    });
  }

  // ---------------------------------------------------------------------------
  // 3. Forecast Scorecard (PRODUCTION: by_publisher_segment, ranked_publishers,
  //    open_calls, benchmarks)
  // ---------------------------------------------------------------------------
  function renderScorecard(root) {
    var sc = KB_DATA.scorecard;
    var body = grab('researchScorecardBody');
    if (!body) return;
    var meta = grab('researchScorecardMeta');
    if (meta) {
      var sm = sc && sc.meta;
      meta.textContent = sm && sm.built_at
        ? 'Built ' + fmtDate(sm.built_at) + (sm.kb_through ? ' · claims resolved through ' + fmtDate(sm.kb_through) : '') +
          (sm.source_counts && sm.source_counts.matched != null ? ' · ' + fmtNum(sm.source_counts.matched) + ' scored' : '') +
          (sm.source_counts && sm.source_counts.unresolved ? ' · ' + fmtNum(sm.source_counts.unresolved) + ' unresolved' : '')
        : (KB_LOADED.scorecard ? '' : 'Not published yet');
    }
    if (!sc) { notBuilt(body, 'scorecard.json'); return; }
    var html = '';
    // ranked publishers table
    var rp = sc.ranked_publishers || [];
    if (rp.length) {
      html += '<div class="rs-tl-month-title">Publisher hit-rate (per segment)</div>' +
        '<table class="rs-table rs-scorecard-table">' +
        '<thead><tr><th>Publisher</th><th>Segment</th><th>n</th><th>Hits</th><th>Hit rate</th><th>95% CI</th></tr></thead><tbody>' +
        rp.slice(0, 40).map(function (r) {
          return '<tr>' +
            '<td>' + esc(r.publisher) + '</td>' +
            '<td>' + esc(r.segment) + '</td>' +
            '<td>' + fmtNum(r.n) + '</td>' +
            '<td>' + fmtNum(r.hits) + '</td>' +
            '<td>' + pct(r.hit_rate, 1) + '</td>' +
            '<td style="color:var(--text-muted);font-size:12px;">' + (r.wilson_95_ci && r.wilson_95_ci.length === 2 ? fmtNum(r.wilson_95_ci[0], 2) + '–' + fmtNum(r.wilson_95_ci[1], 2) : '—') + '</td>' +
          '</tr>';
        }).join('') +
        '</tbody></table>';
    }
    // open calls
    var oc = sc.open_calls || [];
    if (oc.length) {
      html += '<div class="rs-tl-month-title">Open and unresolved forecast calls (latest ' + oc.length + ')</div>' +
        '<div class="rs-open-calls">' +
        oc.slice(0, 25).map(function (c) {
          return '<div class="rs-open-call">' +
            '<div class="rs-open-call-head"><span class="rs-dir-' + (c.direction === 'up' ? 'up' : c.direction === 'down' ? 'down' : 'flat') + '">' + esc(c.direction || '—') + '</span> ' +
            '<strong>' + esc(c.publisher) + '</strong> · ' + esc(c.segment) +
            ' · <span style="color:var(--text-muted);font-size:12px;">' + esc(fmtDate(c.published)) + '</span>' +
            (c.status ? ' <span class="rs-bs-stale" style="color:' + (c.status === 'unresolved' ? 'var(--yellow)' : 'var(--text-muted)') + ';" title="' + esc(c.reason || '') + '">' + esc(c.status) + '</span>' : '') +
            (c.reason ? ' <span style="color:var(--text-muted);font-size:11px;">' + esc(c.reason) + '</span>' : '') + '</div>' +
            '<div class="rs-open-call-quote">"' + esc(c.quote || '') + '"</div>' +
          '</div>';
        }).join('') +
        '</div>';
    }
    // benchmarks
    var bm = sc.benchmarks || {};
    var bmKeys = Object.keys(bm);
    if (bmKeys.length) {
      html += '<div class="rs-tl-month-title">Benchmark segments</div>' +
        '<div class="rs-benchmarks">' +
        bmKeys.map(function (k) {
          var arr = bm[k];
          var names = (Array.isArray(arr) ? arr : []).map(function (x) {
            if (typeof x === 'string') return x;
            return x && (x.name || x.series_id) || '';
          }).filter(Boolean).slice(0, 4);
          return '<div class="rs-benchmark"><strong>' + esc(k) + '</strong><span style="color:var(--text-muted);font-size:12px;">' + esc(names.join(' · ')) + '</span></div>';
        }).join('') +
        '</div>';
    }
    if (!html) { notBuilt(body, 'scorecard.json', 'empty payload'); return; }
    body.innerHTML = html;
  }

  // ---------------------------------------------------------------------------
  // 4. Desk Questions (file not published yet — sample/not-built)
  // ---------------------------------------------------------------------------
  function renderDesk(root) {
    var d = KB_DATA.desk;
    var body = grab('researchDeskBody');
    if (!body) return;
    var meta = grab('researchDeskMeta');
    if (meta) meta.textContent = d && d.as_of ? 'As of ' + fmtDate(d.as_of) : (KB_LOADED.desk ? '' : 'Not published yet');
    if (!d || !d.questions || !d.questions.length) { notBuilt(body, 'desk.json'); return; }
    body.innerHTML = '<div class="rs-accordion">' +
      d.questions.map(function (q) {
        return '<div class="rs-acc-item" data-qid="' + esc(q.id || '') + '">' +
          '<button class="rs-acc-q"><span>' + esc(q.question) + '</span><span class="rs-acc-chev">▶</span></button>' +
          '<div class="rs-acc-a">' +
            '<div>' + esc(q.answer || '') + '</div>' +
            (q.sources && q.sources.length ? '<div class="rs-tl-sources rs-acc-sources">' + q.sources.map(function (src) {
              return '<span class="rs-cite">' + (src.url ? '<a href="' + esc(src.url) + '" target="_blank" rel="noopener noreferrer">' : '') + esc(src.publisher || src.title || 'src') + (src.title && src.title !== src.publisher ? ' — ' + esc(src.title) : '') + (src.url ? '</a>' : '') + '</span>';
            }).join('') + '</div>' : '') +
          '</div>' +
        '</div>';
      }).join('') +
      '</div>';
    body.querySelectorAll('.rs-acc-q').forEach(function (btn) {
      btn.onclick = function () {
        var item = btn.closest('.rs-acc-item');
        if (item) item.classList.toggle('open');
      };
    });
  }

  // ---------------------------------------------------------------------------
  // 5. Hidden Links (PRODUCTION: links[{link_id, kind, a, b, stat, p_value,
  //    q_value, lag_months, n, window_from, window_to, label, why_it_might_matter}])
  // ---------------------------------------------------------------------------
  function renderLinks(root) {
    var l = KB_DATA.links;
    var body = grab('researchLinksBody');
    if (!body) return;
    if (!l || !l.links || !l.links.length) { notBuilt(body, 'links.json'); return; }
    var rows = l.links.slice().sort(function (a, b) { return (a.q_value != null ? a.q_value : 1) - (b.q_value != null ? b.q_value : 1); });
    var html = '<div class="rs-links-wrap">' + rows.map(function (ln) {
      var a = ln.a || {}, b = ln.b || {};
      var statTxt = ln.stat != null ? fmtNum(ln.stat, 3) : '';
      var lagTxt = ln.kind === 'lead_lag' && ln.lag_months != null ? ' · lag ' + ln.lag_months + 'm' : '';
      var sig = ln.q_value != null ? (ln.q_value <= 0.05 ? '<span style="color:var(--green);">q=' + fmtNum(ln.q_value, 3) + '</span>' : '<span style="color:var(--yellow);">q=' + fmtNum(ln.q_value, 3) + '</span>') : '';
      return '<div class="rs-link-card">' +
        '<div class="rs-link-card-head">' +
          '<span class="rs-link-kind">' + esc(ln.kind || '') + '</span> ' +
          '<strong>' + esc(a.name || a.ref || 'A') + '</strong>' +
          ' <span style="color:var(--text-muted);">↔</span> ' +
          '<strong>' + esc(b.name || b.ref || 'B') + '</strong>' +
        '</div>' +
        '<div class="rs-link-card-body">' +
          '<div style="color:var(--text-muted);font-size:12px;">' + esc(a.family || '') + ' ↔ ' + esc(b.family || '') + ' · ' +
            (ln.n != null ? 'n=' + ln.n : '') + (statTxt ? ' · r=' + statTxt : '') + lagTxt + ' · ' +
            (ln.window_from ? fmtDate(ln.window_from) + '→' + fmtDate(ln.window_to) : '') + ' · ' + sig + '</div>' +
          (ln.why_it_might_matter ? '<div class="rs-link-why">' + esc(ln.why_it_might_matter) + '</div>' : '') +
        '</div>' +
      '</div>';
    }).join('') + '</div>';
    body.innerHTML = html;
  }

  // ---------------------------------------------------------------------------
  // 6. Deals (PRODUCTION: latest_12_weeks.sales[{week,date,total,segments}] +
  //    monthly_5y.{sales,newbuildings,demolitions})
  // ---------------------------------------------------------------------------
  function renderDeals(root) {
    var d = KB_DATA.deals;
    var body = grab('researchDealsBody');
    if (!body) return;
    if (!d || !d.latest_12_weeks || !d.latest_12_weeks.sales) { notBuilt(body, 'deals.json'); return; }
    var weeks = d.latest_12_weeks.sales;
    var html = '<div class="rs-tl-month-title">Latest 12 weeks</div>' +
      '<table class="rs-table rs-deals-table">' +
      '<thead><tr><th>Week</th><th>Date</th><th>Count</th><th>Median price ($m)</th><th>With price</th><th>Per-age fit</th></tr></thead><tbody>' +
      weeks.map(function (w) {
        var t = w.total || {};
        var ppa = t.price_per_age;
        var ppaTxt = ppa ? (ppa.reason ? esc(ppa.reason) : (ppa.slope_usd_m_per_year != null ? fmtNum(ppa.slope_usd_m_per_year, 1) + ' $m/yr' : '—')) : '—';
        return '<tr>' +
          '<td>' + esc(w.week || '') + '</td>' +
          '<td>' + esc(fmtDate(w.date)) + '</td>' +
          '<td>' + fmtNum(t.count) + '</td>' +
          '<td>' + fmtNum(t.median_price_usd_m, 1) + '</td>' +
          '<td>' + fmtNum(t.with_price) + '</td>' +
          '<td style="color:var(--text-muted);font-size:12px;">' + ppaTxt + '</td>' +
        '</tr>';
      }).join('') +
      '</tbody></table>';
    // monthly_5y
    var m5 = d.monthly_5y || {};
    ['sales', 'newbuildings', 'demolitions'].forEach(function (kind) {
      var arr = m5[kind] || [];
      if (!arr.length) return;
      var series = arr.map(function (r) { return { month: r.month, count: (r.total || {}).count, med: (r.total || {}).median_price_usd_m }; });
      html += '<div class="rs-tl-month-title">' + kind[0].toUpperCase() + kind.slice(1) + ' — monthly (5y)</div>' +
        '<table class="rs-table rs-deals-table rs-deals-m5">' +
        '<thead><tr><th>Month</th><th>Count</th><th>Median price ($m)</th></tr></thead><tbody>' +
        series.slice(-24).reverse().map(function (r) {
          return '<tr><td>' + esc(r.month) + '</td><td>' + fmtNum(r.count) + '</td><td>' + fmtNum(r.med, 1) + '</td></tr>';
        }).join('') +
        '</tbody></table>';
    });
    body.innerHTML = html;
  }

  // ---------------------------------------------------------------------------
  // 7. Broker Data (PRODUCTION: publishers[25] + series{pub:[{file,name,label,
  //    unit,frequency,last_value,last_date,history,staleness_days,status}]})
  // ---------------------------------------------------------------------------
  // Freshness states emitted by the builder (kb/site_export_broker_series.py):
  // fresh / lagging / stale / discontinued (legacy files used ok/unknown).
  var BS_BADGE = {
    lagging: { txt: 'lagging', color: 'var(--yellow)', border: 'rgba(227,179,65,0.3)', bg: 'rgba(227,179,65,0.08)' },
    stale: { txt: 'stale', color: 'var(--red)', border: 'rgba(248,81,73,0.3)', bg: 'rgba(248,81,73,0.08)' },
    discontinued: { txt: 'discontinued', color: 'var(--text-muted)', border: 'rgba(139,148,158,0.3)', bg: 'rgba(139,148,158,0.08)' },
    unknown: { txt: 'age unknown', color: 'var(--text-muted)', border: 'rgba(139,148,158,0.3)', bg: 'rgba(139,148,158,0.08)' }
  };

  function bsStatus(s) {
    var st = s.status;
    if (st === 'ok') st = 'fresh';
    if (st === 'fresh' || BS_BADGE[st]) return st;
    return 'unknown';
  }

  function bsBadge(s) {
    var status = bsStatus(s);
    var age = num(s.staleness_days);
    var date = esc(fmtDate(s.last_date));
    if (status === 'fresh') return '<span class="rs-bs-fresh">' + date + '</span>';
    var b = BS_BADGE[status];
    return '<span class="rs-bs-stale" title="' + esc(status) + (age != null ? ' · ' + age + ' days since last observation' : '') + '" style="color:' + b.color + ';border-color:' + b.border + ';background:' + b.bg + ';">' +
      b.txt + (date ? ' · ' + date : '') + (age != null ? ' (' + fmtNum(age) + 'd)' : '') + '</span>';
  }

  function bsRow(s) {
    var unit = s.unit ? ' <span style="color:var(--text-muted);font-size:var(--fs-micro);">' + esc(s.unit) + '</span>' : '';
    var detail = s.label || s.frequency || '';
    return '<div class="rs-broker-series">' +
      '<span class="rs-bs-label">' + esc(s.name || '') + ' <span style="color:var(--text-muted);font-size:var(--fs-micro);">' + esc(detail) + '</span></span>' +
      '<span><span class="rs-bs-val">' + fmtNum(s.last_value, 1) + '</span>' + unit + ' ' + bsBadge(s) + '</span>' +
    '</div>';
  }

  function renderBrokerSeries(root) {
    var idx = KB_DATA.brokerIndex;
    var body = grab('researchBrokerBody');
    if (!body) return;
    var meta = grab('researchBrokerMeta');
    if (!idx || !idx.series || !idx.publishers) {
      if (meta) meta.textContent = KB_LOADED.brokerIndex ? '' : 'Not published yet';
      notBuilt(body, 'broker_series.json');
      return;
    }
    var pubs = idx.publishers;
    var seriesMap = idx.series;
    var counts = { fresh: 0, lagging: 0, stale: 0, discontinued: 0, unknown: 0 };
    pubs.forEach(function (pub) { (seriesMap[pub] || []).forEach(function (s) { counts[bsStatus(s)]++; }); });
    if (meta) {
      var m = idx.meta || {};
      meta.textContent = (m.built_at ? 'Built ' + fmtDate(m.built_at) : '') +
        ' · ' + counts.fresh + ' fresh' +
        (counts.lagging ? ' · ' + counts.lagging + ' lagging' : '') +
        (counts.stale ? ' · ' + counts.stale + ' stale' : '') +
        (counts.discontinued ? ' · ' + counts.discontinued + ' discontinued' : '') +
        (counts.unknown ? ' · ' + counts.unknown + ' age unknown' : '');
    }
    var order = { fresh: 0, lagging: 1, stale: 2, unknown: 3 };
    var html = '<div class="rs-broker-grid">' + pubs.map(function (pub) {
      var arr = seriesMap[pub] || [];
      var live = arr.filter(function (s) { return bsStatus(s) !== 'discontinued'; })
        .sort(function (a, b) { return order[bsStatus(a)] - order[bsStatus(b)]; });
      var disc = arr.filter(function (s) { return bsStatus(s) === 'discontinued'; });
      var card = '<div class="rs-broker-card" data-pub="' + esc(pub) + '">' +
        '<div class="rs-broker-card-title"><span>' + esc(pub) + '</span>' +
        '<span class="rs-broker-card-asof">' + arr.length + ' series</span></div>';
      card += live.slice(0, 6).map(bsRow).join('');
      if (live.length > 6) {
        card += '<details class="rs-broker-more" style="margin-top:4px;">' +
          '<summary style="cursor:pointer;font-size:var(--fs-micro);color:var(--text-muted);">+' + (live.length - 6) + ' more' +
          (live.slice(6).some(function (s) { return bsStatus(s) !== 'fresh'; }) ? ' (includes non-fresh)' : '') + '</summary>' +
          live.slice(6).map(bsRow).join('') + '</details>';
      }
      if (disc.length) {
        card += '<details class="rs-bs-discontinued" style="margin-top:6px;">' +
          '<summary style="cursor:pointer;font-size:var(--fs-micro);color:var(--text-muted);">Discontinued (' + disc.length + ')</summary>' +
          disc.map(bsRow).join('') + '</details>';
      }
      card += '</div>';
      return card;
    }).join('') + '</div>';
    body.innerHTML = html;
  }

  // ---------------------------------------------------------------------------
  // 8. Pipeline Health (site-level audit; file not published — sample/not-built)
  // ---------------------------------------------------------------------------
  function renderHealth(root) {
    var h = KB_DATA.health;
    var body = grab('researchHealthBody');
    if (!body) return;
    var meta = grab('researchHealthMeta');
    if (h && !h.pipelines && Array.isArray(h.publishers)) {
      h = {
        as_of: h.generated,
        pipelines: h.publishers.map(function (p) {
          var st = p.stages || {};
          var bad = Object.keys(st).filter(function (k) { return st[k] && st[k].state && st[k].state !== 'GREEN'; });
          return {
            label: p.publisher, status: p.overall, latest: p.latest_raw_date,
            detail: (p.status || '') + (bad.length ? ' · ' + bad.map(function (k) { return k + ': ' + st[k].state; }).join(', ') : ' · fetched→parsed→tables→series all green')
          };
        }).sort(function (a, b) { var o = { RED: 0, AMBER: 1, GREEN: 2 }; return (o[a.status] - o[b.status]) || String(a.label).localeCompare(b.label); })
      };
    }
    if (meta) meta.textContent = h && h.as_of ? 'As of ' + fmtDate(h.as_of) + (h.pipelines ? ' · ' + h.pipelines.filter(function (p) { return p.status === 'GREEN'; }).length + '/' + h.pipelines.length + ' publishers green' : '') : 'No file';
    if (!h || !h.pipelines || !h.pipelines.length) { notBuilt(body, 'data/audit/e2e_freshness.json'); return; }
    body.innerHTML = '<div class="rs-health-grid">' + h.pipelines.map(function (p) {
      var st = (p.status || 'AMBER').toLowerCase();
      return '<div class="rs-health-card ' + st + '">' +
        '<div class="rs-health-label">' + esc(p.label || p.id) + '</div>' +
        '<div class="rs-health-val">' + esc(p.status || '—') + '</div>' +
        '<div style="color:var(--text-muted);margin-top:2px;">' + esc(fmtDate(p.latest)) +
          (p.lag_hours != null ? ' · ' + p.lag_hours + 'h lag' : '') + '</div>' +
        (p.detail ? '<div style="color:var(--text-muted);margin-top:2px;">' + esc(p.detail) + '</div>' : '') +
      '</div>';
    }).join('') + '</div>';
  }

  // ---------------------------------------------------------------------------
  // Freshness line under the Research header: KB cut-off vs market-data cut-off
  // ---------------------------------------------------------------------------
  function renderFreshnessBanner() {
    var tab = document.getElementById('tab-research');
    if (!tab) return;
    var el = document.getElementById('researchFreshness');
    if (!el) {
      el = document.createElement('div');
      el.id = 'researchFreshness';
      el.style.cssText = 'font-size:12px;color:var(--text-muted);margin:0 0 10px 2px;';
      tab.insertBefore(el, tab.firstChild);
    }
    var kbThrough = null;
    Object.keys(KB_DATA).forEach(function (k) {
      var d = KB_DATA[k];
      if (!kbThrough && d && d.meta && d.meta.kb_through) kbThrough = d.meta.kb_through;
    });
    var latest = null;
    var bi = KB_DATA.brokerIndex;
    if (bi && bi.series) {
      Object.keys(bi.series).forEach(function (pub) {
        (bi.series[pub] || []).forEach(function (s) {
          if (s.last_date && (!latest || s.last_date > latest)) latest = s.last_date;
        });
      });
    }
    var parts = [];
    parts.push('Knowledge base through ' + (kbThrough ? esc(fmtDate(kbThrough)) : 'unknown'));
    if (latest) parts.push('market data through ' + esc(fmtDate(latest)));
    el.innerHTML = parts.join(' · ');
    el.title = 'The knowledge base (timeline, scorecard, deals) is built from documents up to its cut-off; broker series files can be newer.';
  }

  // ---------------------------------------------------------------------------
  // KB stats strip under the Research header (kb_stats.json: counts, kb_through, built_at)
  // ---------------------------------------------------------------------------
  function renderKbStats() {
    var tab = document.getElementById('tab-research');
    if (!tab) return;
    var el = document.getElementById('researchKbStats');
    if (!el) {
      el = document.createElement('div');
      el.id = 'researchKbStats';
      el.className = 'rs-kbstats';
      var fresh = document.getElementById('researchFreshness');
      tab.insertBefore(el, fresh ? fresh.nextSibling : tab.firstChild);
    }
    var k = KB_DATA.kbStats;
    if (!k || !k.counts) {
      el.innerHTML = '<span class="rs-kbstats-empty">Knowledge base statistics unavailable (kb_stats.json not loaded).</span>';
      return;
    }
    var c = k.counts, m = k.meta || {};
    var items = [
      ['Documents', c.documents],
      ['Chunks', c.chunks],
      ['Claims', c.claims],
      ['Events', c.events]
    ].filter(function (x) { return x[1] != null; });
    var html = items.map(function (x) {
      return '<span class="rs-kbstats-item"><span class="rs-kbstats-val">' + esc(fmtNum(x[1])) + '</span><span class="rs-kbstats-label">' + esc(x[0]) + '</span></span>';
    }).join('');
    if (k.years_covered && k.years_covered.length === 2) {
      html += '<span class="rs-kbstats-item"><span class="rs-kbstats-val">' + esc(k.years_covered[0]) + '–' + esc(k.years_covered[1]) + '</span><span class="rs-kbstats-label">Years covered</span></span>';
    }
    if (m.kb_through) html += '<span class="rs-kbstats-item"><span class="rs-kbstats-val">' + esc(fmtDate(m.kb_through)) + '</span><span class="rs-kbstats-label">KB through</span></span>';
    if (m.built_at) html += '<span class="rs-kbstats-item"><span class="rs-kbstats-val">' + esc(fmtDate(m.built_at)) + '</span><span class="rs-kbstats-label">As of (built)</span></span>';
    el.innerHTML = html;
  }

  // ---------------------------------------------------------------------------
  // Master render dispatch
  // ---------------------------------------------------------------------------
  function renderResearchTab() {
    if (!document.getElementById('tab-research')) return;
    renderFreshnessBanner();
    renderKbStats();
    renderSentiment(document.getElementById('researchSentiment'));
    renderTimeline();
    renderScorecard(document.getElementById('researchScorecard'));
    renderDesk(document.getElementById('researchDesk'));
    renderLinks(document.getElementById('researchLinks'));
    renderDeals(document.getElementById('researchDeals'));
    renderBrokerSeries(document.getElementById('researchBroker'));
    renderHealth(document.getElementById('researchHealth'));
    try {
      if (typeof window._initQAPanel === 'function') window._initQAPanel();
    } catch (e) { console.warn('[Research] QA Panel init error:', e); }
  }

  window.loadResearchData = loadResearchData;
  window.renderResearchTab = renderResearchTab;
  window.researchTimelineState = timelineState;
})();
