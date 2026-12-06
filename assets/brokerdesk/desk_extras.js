/* Broker Desk extras (self-contained, no dependency on assets/research/*).
 *   Section 13  Deal Flow      data/kb_site/deals.json         S&P, newbuilding, demolition combo charts
 *   Section 14  Broker Series  data/kb_site/broker_series.json 111 published series with human labels and units
 *   Section 4   SSY Capesize routes (appended under Dry Route Benchmarks)  data/kb_site/ssy_routes.json
 * All data paths are relative so the site works under the /Shipping/ sub-path. */
(function () {
  'use strict';

  var DEALS_URL = 'data/kb_site/deals.json';
  var SERIES_URL = 'data/kb_site/broker_series.json';
  var SSY_URL = 'data/kb_site/ssy_routes.json';
  var MINUS = '−';
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var MONTHS_LONG = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  var COLLAPSE_AT = 12;   // tables longer than this show COLLAPSE_SHOW rows plus a "Show all" toggle
  var COLLAPSE_SHOW = 10;

  var charts = {};
  var jsonCache = {};

  /* ------------------------------------------------------------------ helpers */
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function el(id) { return document.getElementById(id); }
  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function fetchJson(url, force) {
    if (!force && jsonCache[url]) return jsonCache[url];
    var p = fetch(url, { cache: 'no-cache' }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    });
    jsonCache[url] = p;
    p.catch(function () { delete jsonCache[url]; });
    return p;
  }
  // Number with thousands separators; true minus; never "-0".
  function fmtNum(v, dMin, dMax) {
    if (!isNum(v)) return '—';
    var min = dMin == null ? 0 : dMin;
    var max = dMax == null ? min : dMax;
    var s = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: min, maximumFractionDigits: max });
    var zero = Number(s.replace(/,/g, '')) === 0;
    return (v < 0 && !zero ? MINUS : '') + s;
  }
  function signedNum(v, d) {
    if (!isNum(v)) return '<span class="dx-flat">—</span>';
    var s = fmtNum(Math.abs(v), d, d);
    var zero = Number(s.replace(/,/g, '')) === 0;
    if (zero) return '<span class="dx-flat">' + s + '</span>';
    return v > 0 ? '<span class="dx-up">+' + s + '</span>' : '<span class="dx-down">' + MINUS + s + '</span>';
  }
  function plural(n, one, many) { return fmtNum(n, 0, 0) + ' ' + (n === 1 ? one : (many || (one === 'series' ? 'series' : one + 's'))); }
  function parseIso(s) {
    var m = /^(\d{4})-(\d{2})(?:-(\d{2}))?/.exec(String(s || ''));
    if (!m) return null;
    return { y: +m[1], m: +m[2], d: m[3] ? +m[3] : null };
  }
  function fmtDate(s) {
    var p = parseIso(s);
    if (!p || !p.d) return '—';
    return p.d + ' ' + MONTHS[p.m - 1] + ' ' + p.y;
  }
  function fmtDayMon(s) {
    var p = parseIso(s);
    if (!p || !p.d) return '—';
    return p.d + ' ' + MONTHS[p.m - 1];
  }
  function fmtMonth(s) {
    var p = parseIso(s);
    return p ? MONTHS[p.m - 1] + ' ' + p.y : '—';
  }
  function dayNum(s) { var p = parseIso(s); return p && p.d ? Date.UTC(p.y, p.m - 1, p.d) / 86400000 : NaN; }
  function isoFromDayNum(n) {
    var d = new Date(n * 86400000);
    return d.getUTCFullYear() + '-' + ('0' + (d.getUTCMonth() + 1)).slice(-2) + '-' + ('0' + d.getUTCDate()).slice(-2);
  }
  function debounce(fn, ms) {
    var t = null;
    return function () {
      var a = arguments, self = this;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(self, a); }, ms);
    };
  }
  function makeChart(key, canvas, cfg) {
    if (!window.Chart || !canvas) return null;
    if (charts[key]) { try { charts[key].destroy(); } catch (e) {} delete charts[key]; }
    var prev = window.Chart.getChart ? window.Chart.getChart(canvas) : null;
    if (prev) { try { prev.destroy(); } catch (e2) {} }
    charts[key] = new window.Chart(canvas.getContext('2d'), cfg);
    return charts[key];
  }
  function destroyChartsWithPrefix(prefix) {
    Object.keys(charts).forEach(function (k) {
      if (k.indexOf(prefix) === 0) { try { charts[k].destroy(); } catch (e) {} delete charts[k]; }
    });
  }
  function errorBox(root, msg, retry) {
    root.innerHTML = '<div class="dx-error"><span>' + esc(msg) + '</span><button type="button" class="dx-more" style="margin:0" data-dx-retry="1">Retry</button></div>';
    var b = root.querySelector('[data-dx-retry]');
    if (b) b.addEventListener('click', retry);
  }
  var GRID = 'rgba(255,255,255,0.05)';
  var TICK = '#8b949e';

  /* =================================================================== DEAL FLOW */

  var DEAL_KINDS = [
    { key: 'sales', title: 'Second-hand sales (S&P)', noun: 'sale', unit: 'M', head: 'Median Price ($M)', axis: 'Median price ($M)', countHead: 'Sales', hasFit: true, color: '#4d9aff' },
    { key: 'newbuildings', title: 'Newbuilding orders', noun: 'order', unit: 'M', head: 'Median Price ($M)', axis: 'Median price ($M)', countHead: 'Orders', hasFit: false, color: '#2dd4bf' },
    { key: 'demolitions', title: 'Demolition sales', noun: 'sale', unit: 'LDT', head: 'Median Price ($/LDT)', axis: 'Median price ($/LDT)', countHead: 'Sales', hasFit: false, color: '#f0883e' }
  ];
  var deals = { data: null, mode: 'weekly', open: {}, rows: {}, loading: false };

  function priceText(kind, v) {
    if (!isNum(v)) return '—';
    return kind.unit === 'M' ? '$' + fmtNum(v, 1, 1) + 'M' : '$' + fmtNum(v, 0, 0) + '/LDT';
  }

  // Age-price fit gate. A fit is shown only when it is economically meaningful:
  // at least 10 priced sales, price FALLS with age, the correlation is not ~0 and the
  // implied price of a new vessel (intercept) is plausible. Everything else is "—".
  function fitOf(t) {
    var p = t && t.price_per_age;
    if (!p || !isNum(p.slope_usd_m_per_year)) return { state: 'none', reason: 'Fewer than 3 priced sales with a known built year.' };
    var bad = [];
    if (!(p.n >= 10)) bad.push('fewer than 10 priced sales');
    if (!(p.slope_usd_m_per_year < 0)) bad.push('price rises with age');
    if (isNum(p.r) && Math.abs(p.r) < 0.1) bad.push('correlation below 0.1');
    if (!(isNum(p.intercept_usd_m) && p.intercept_usd_m > 0 && p.intercept_usd_m <= 200)) bad.push('implausible new-vessel price');
    if (bad.length) return { state: 'hidden', reason: 'Hidden: ' + bad.join(', ') + '.', slope: p.slope_usd_m_per_year, intercept: p.intercept_usd_m, n: p.n };
    return { state: 'ok', slope: p.slope_usd_m_per_year, n: p.n };
  }

  function buildDealRows(kind, mode) {
    var d = deals.data;
    var lastTx = (d.meta && d.meta.source_counts && d.meta.source_counts.latest_transaction_date) || '';
    var out = [];
    if (mode === 'weekly') {
      var src = (d.latest_12_weeks && d.latest_12_weeks[kind.key]) || [];
      src.forEach(function (w) {
        var t = w.total || {};
        var m = /^(\d{4})-W(\d{1,2})$/.exec(String(w.week || ''));
        var wk = m ? +m[2] : null;
        var end = isoFromDayNum(dayNum(w.date) + 6);
        out.push({
          sortKey: w.date, label: fmtDayMon(w.date),
          cell: fmtDate(w.date), cellNote: wk != null ? 'Wk ' + wk : '',
          tip: (wk != null ? 'Week ' + wk + ', ' + (m ? m[1] : '') + ' ' : '') + '(w/c ' + fmtDate(w.date) + ')',
          count: t.count, priced: t.with_price, med: t.median_price_usd_m,
          fit: kind.hasFit ? fitOf(t) : null, partial: !!lastTx && lastTx < end
        });
      });
    } else {
      var msrc = (d.monthly_5y && d.monthly_5y[kind.key]) || [];
      msrc.forEach(function (r) {
        var t = r.total || {};
        var p = parseIso(r.month);
        var mEnd = p ? isoFromDayNum(Date.UTC(p.y, p.m, 0) / 86400000) : '';
        out.push({
          sortKey: r.month, label: fmtMonth(r.month), cell: fmtMonth(r.month), cellNote: '',
          tip: p ? MONTHS_LONG[p.m - 1] + ' ' + p.y : String(r.month),
          count: t.count, priced: t.with_price, med: t.median_price_usd_m,
          fit: kind.hasFit ? fitOf(t) : null, partial: !!lastTx && !!mEnd && lastTx < mEnd
        });
      });
    }
    out.sort(function (a, b) { return a.sortKey < b.sortKey ? -1 : (a.sortKey > b.sortKey ? 1 : 0); });
    return out;
  }

  function dealTableHtml(kind, rows) {
    var key = kind.key + '|' + deals.mode;
    var newest = rows.slice().reverse();
    var open = !!deals.open[key];
    var collapsible = newest.length > COLLAPSE_AT;
    var shown = collapsible && !open ? newest.slice(0, COLLAPSE_SHOW) : newest;
    var periodHead = deals.mode === 'weekly' ? 'Week Commencing' : 'Month';
    var html = '<div class="dx-table-wrap"><table class="dx-table"><thead><tr><th>' + periodHead + '</th><th class="dx-num">' + kind.countHead +
      '</th><th class="dx-num">With Price</th><th class="dx-num">' + esc(kind.head) + '</th>' +
      (kind.hasFit ? '<th class="dx-num" title="Linear fit of sale price against vessel age, $M per year of age">Age–Price Slope ($M/yr)</th>' : '') +
      '</tr></thead><tbody>';
    shown.forEach(function (r) {
      var fit = '';
      if (kind.hasFit) {
        var f = r.fit || { state: 'none' };
        fit = '<td class="dx-num"' + (f.state !== 'ok' ? ' title="' + esc(f.reason || '') + '"' : '') + '>' +
          (f.state === 'ok' ? fmtNum(f.slope, 2, 2) : '<span class="dx-flat">—</span>') + '</td>';
      }
      html += '<tr><td>' + esc(r.cell) + (r.cellNote ? ' <span class="dx-flat">' + esc(r.cellNote) + '</span>' : '') +
        (r.partial ? '<span class="dx-tag dx-tag-slate" title="Transactions are recorded only up to the latest transaction date">Partial</span>' : '') + '</td>' +
        '<td class="dx-num">' + fmtNum(r.count, 0, 0) + '</td><td class="dx-num">' + fmtNum(r.priced, 0, 0) + '</td>' +
        '<td class="dx-num">' + (isNum(r.med) ? fmtNum(r.med, kind.unit === 'M' ? 1 : 0, kind.unit === 'M' ? 1 : 0) : '—') + '</td>' + fit + '</tr>';
    });
    html += '</tbody></table></div>';
    if (collapsible) {
      html += '<button type="button" class="dx-more" data-dx-more="' + esc(key) + '" aria-expanded="' + open + '">' +
        (open ? 'Show fewer' : 'Show all (+' + (newest.length - COLLAPSE_SHOW) + ')') + '</button>';
    }
    return html;
  }

  function drawDealChart(kind, rows) {
    var canvas = el('dxDealChart_' + kind.key);
    if (!canvas || !window.Chart) return;
    var monthly = deals.mode === 'monthly';
    var last = rows.length - 1;
    var partialLast = last >= 0 && rows[last].partial;
    var barBase = kind.color;
    var cfg = {
      type: 'bar',
      data: {
        labels: rows.map(function (r) { return r.label; }),
        datasets: [
          {
            type: 'bar', label: kind.countHead, yAxisID: 'y', order: 2,
            data: rows.map(function (r) { return isNum(r.count) ? r.count : null; }),
            backgroundColor: rows.map(function (r) { return r.partial ? hexA(barBase, 0.28) : hexA(barBase, 0.62); }),
            borderColor: barBase, borderWidth: rows.map(function (r) { return r.partial ? 1 : 0; }), borderRadius: 2,
            categoryPercentage: 0.85, barPercentage: 0.9
          },
          {
            type: 'line', label: kind.axis, yAxisID: 'y1', order: 1,
            data: rows.map(function (r) { return isNum(r.med) ? r.med : null; }),
            borderColor: '#e3b341', backgroundColor: '#e3b341', borderWidth: 2, tension: 0.15,
            pointRadius: monthly ? 0 : 3, pointHoverRadius: 4, spanGaps: true,
            segment: { borderDash: function (ctx) { return partialLast && ctx.p1DataIndex === last ? [4, 3] : undefined; } }
          }
        ]
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { position: 'top', align: 'end', labels: { boxWidth: 10, boxHeight: 10, color: TICK, font: { size: 11 } } },
          tooltip: {
            callbacks: {
              title: function (items) {
                var r = rows[items[0].dataIndex];
                return r ? r.tip + (r.partial ? ' · partial' : '') : '';
              },
              label: function (ctx) {
                var v = ctx.parsed.y;
                if (ctx.dataset.yAxisID === 'y') return kind.countHead + ': ' + fmtNum(v, 0, 0);
                return 'Median price: ' + priceText(kind, v);
              }
            }
          }
        },
        scales: {
          x: { grid: { display: false }, ticks: { color: TICK, maxRotation: 0, autoSkip: true, maxTicksLimit: monthly ? 10 : 12, font: { size: 11 } } },
          y: {
            position: 'left', beginAtZero: true, grid: { color: GRID },
            title: { display: true, text: kind.countHead, color: TICK, font: { size: 11 } },
            ticks: { color: TICK, precision: 0, font: { size: 11 }, callback: function (v) { return fmtNum(v, 0, 0); } }
          },
          y1: {
            position: 'right', grid: { drawOnChartArea: false }, grace: '10%',
            title: { display: true, text: kind.axis, color: TICK, font: { size: 11 } },
            ticks: { color: TICK, font: { size: 11 }, callback: function (v) { return kind.unit === 'M' ? '$' + fmtNum(v, 0, 1) : '$' + fmtNum(v, 0, 0); } }
          }
        }
      }
    };
    makeChart('deal_' + kind.key, canvas, cfg);
  }
  function hexA(hex, a) {
    var m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex);
    if (!m) return hex;
    return 'rgba(' + parseInt(m[1], 16) + ',' + parseInt(m[2], 16) + ',' + parseInt(m[3], 16) + ',' + a + ')';
  }

  function renderDealsView() {
    var root = el('dxDealsRoot');
    var d = deals.data;
    if (!root || !d) return;
    destroyChartsWithPrefix('deal_');
    var meta = d.meta || {};
    var lastTx = (meta.source_counts && meta.source_counts.latest_transaction_date) || '';
    var weekly = deals.mode === 'weekly';
    var html = '<div class="chart-container mb-20"><div class="chart-header" style="flex-wrap:wrap;gap:10px;">' +
      '<div class="chart-title">Deal Flow <span class="dx-sub">· secondhand, newbuilding and demolition transactions: deal count and median price</span></div>' +
      '<div class="dx-seg" role="group" aria-label="Period">' +
      '<button type="button" class="dx-seg-btn' + (weekly ? ' active' : '') + '" data-dx-mode="weekly" aria-pressed="' + weekly + '">Weekly · last 12 weeks</button>' +
      '<button type="button" class="dx-seg-btn' + (!weekly ? ' active' : '') + '" data-dx-mode="monthly" aria-pressed="' + !weekly + '">Monthly · 5 years</button></div></div>' +
      '<div class="dx-meta">Latest recorded transaction ' + esc(fmtDate(lastTx)) + ' · knowledge base through ' + esc(fmtDate(meta.kb_through)) +
      ' · built ' + esc(fmtDate(String(meta.built_at || '').slice(0, 10))) + '</div></div>';
    var anyPartial = false, hiddenSummary = null;
    DEAL_KINDS.forEach(function (kind) {
      var rows = buildDealRows(kind, deals.mode);
      deals.rows[kind.key] = rows;
      if (rows.length && rows[rows.length - 1].partial) anyPartial = true;
      var totalCount = rows.reduce(function (a, r) { return a + (isNum(r.count) ? r.count : 0); }, 0);
      var win = weekly ? 'in the last 12 weeks' : 'in the last 5 years';
      html += '<div class="chart-container mb-20" id="dxCard_' + kind.key + '">' +
        '<div class="chart-header"><div class="chart-title">' + esc(kind.title) + '</div></div>' +
        '<div class="dx-kpis"><span><b>' + plural(totalCount, kind.noun) + '</b> ' + win + '</span></div>';
      if (!rows.length) {
        html += '<div class="dx-empty">No transactions recorded for this period.</div></div>';
        return;
      }
      html += '<div class="dx-chart"><canvas id="dxDealChart_' + kind.key + '" aria-label="' + esc(kind.title) + ': ' + esc(kind.countHead.toLowerCase()) + ' and median price"></canvas></div>' +
        '<div id="dxDealTbl_' + kind.key + '">' + dealTableHtml(kind, rows) + '</div>';
      if (kind.hasFit) {
        var hidden = rows.filter(function (r) { return r.fit && r.fit.state === 'hidden'; });
        if (hidden.length) {
          var worst = hidden.slice().sort(function (a, b) { return Math.abs(b.fit.slope) - Math.abs(a.fit.slope); })[0];
          hiddenSummary = { n: hidden.length, of: rows.length, unit: weekly ? 'weeks' : 'months', worst: worst };
        }
        html += '<div class="dx-foot"><p>Age–price slope is the change in median sale price for each extra year of vessel age (one linear fit across all vessel sizes). ' +
          'A fit is shown only when it has at least 10 priced sales, price falls with age, correlation is at least 0.1 in absolute terms and the implied new-vessel price is plausible; otherwise it is shown as —.' +
          (hiddenSummary ? ' ' + hiddenSummary.n + ' of ' + hiddenSummary.of + ' ' + hiddenSummary.unit + ' are hidden' +
            (isNum(hiddenSummary.worst.fit.slope) && Math.abs(hiddenSummary.worst.fit.slope) > 20
              ? '; for example the ' + (weekly ? 'week commencing ' : 'month of ') + esc(hiddenSummary.worst.cell) + ' produced a slope of +$' + fmtNum(hiddenSummary.worst.fit.slope, 1, 1) + 'M per year with an implied new-vessel price of ' +
                MINUS + '$' + fmtNum(Math.abs(hiddenSummary.worst.fit.intercept), 0, 0) + 'M, which is not a valid price relationship.' : '.') : '') +
          '</p></div>';
      }
      html += '</div>';
    });
    html += '<div class="dx-foot"><p>Deal counts are transactions deduplicated by mention count; unconfirmed rows are dropped. Demolition prices are $ per light displacement tonne (LDT); secondhand and newbuilding prices are $ million per vessel.' +
      (anyPartial ? ' The most recent period is partial (transactions are recorded to ' + esc(fmtDate(lastTx)) + ') and is drawn in a lighter shade with a dashed price line.' : '') + '</p></div>';
    root.innerHTML = html;

    DEAL_KINDS.forEach(function (kind) {
      var rows = deals.rows[kind.key];
      if (rows && rows.length) drawDealChart(kind, rows);
    });
  }

  function renderDeals() {
    var root = el('dxDealsRoot');
    if (!root) return;
    if (deals.data) { renderDealsView(); return; }
    root.innerHTML = '<div class="dx-loading">Loading deal flow…</div>';
    fetchJson(DEALS_URL).then(function (j) { deals.data = j; renderDealsView(); })
      .catch(function (e) { errorBox(root, 'Deal flow could not be loaded (' + e.message + ').', renderDeals); });
  }

  /* =============================================================== BROKER SERIES */

  var PUB_NAMES = {
    'Advanced Shipping': 'Advanced Shipping & Trading', 'Baltic': 'Baltic Exchange', 'Carriers': 'Carriers Chartering',
    'Hellenic': 'Hellenic Shipping News', 'ISM': 'ISM Coasters & Mini-Bulkers', 'Signal': 'Signal Ocean',
    'SSY': 'SSY (Simpson Spence Young)', 'Fearnleys': 'Fearnleys', 'Poten': 'Poten & Partners'
  };
  // stem (file without _series.csv) -> [measure title, unit key, dimensions (keys array | literal string | undefined = all dimensions)]
  var SERIES_SPEC = {
    advanced_shipping_demolition: ['Demolition Price', 'ldt'],
    advanced_shipping_secondhand_matrix: ['Secondhand Value', 'usdm'],
    affinity_bda: ['Demolition Price (BDA)', 'ldt'],
    affinity_indices: ['Tanker Index', 'pts'],
    affinity_tce: ['Tanker TCE', 'day'],
    athenian_historical_demolition_prices: ['Demolition Price (Historical)', 'ldt'],
    athenian_indicative_demolition: ['Demolition Price (Indicative)', 'ldt'],
    baltic_ncfi: ['Container Freight Index (NCFI)', 'pts'],
    bancosta_commodities: ['Commodity Price', 'usc'],
    bancosta_demolition: ['Demolition Price', 'ldt', ['segment_location']],
    bancosta_ffa: ['FFA Rate', 'day'],
    bancosta_freight_rates: ['Tanker Freight Rate', 'ws'],
    bancosta_fx: ['FX Rate', 'fx'],
    bancosta_newbuilding: ['Newbuilding Price (Indicative)', 'usdm', ['vessel_type']],
    bancosta_secondhand_matrix: ['Secondhand Value', 'usdm'],
    bancosta_vhss: ['Container Charter Index', 'pts'],
    best_oasis_demolition: ['Demolition Price', 'ldt'],
    best_oasis_exchange_rates: ['Brent Crude Oil', 'bbl', ''],
    breakwave_fundamentals: ['Tanker Freight Rate, Year to Date', 'usdt', ['metric']],
    carriers_bda: ['Demolition Price (BDA)', 'ldt'],
    carriers_bspa: ['Secondhand Price (BSPA)', 'usdm'],
    carriers_dry_tc_period: ['Dry Bulk Period T/C Rate', 'day'],
    carriers_dry_weighted_routes: ['Dry Bulk Weighted Route Rate', 'day'],
    carriers_indices: ['Index', 'pts'],
    carriers_tanker_tce: ['VLCC TCE', 'day', ''],
    clarksons_macro: ['Baltic Dry Index', 'pts', ''],
    drewry_ais_crude_aframax: ['AIS Fleet Utilisation', 'pct', 'Crude · Aframax'],
    drewry_ais_crude_suezmax: ['AIS Fleet Utilisation', 'pct', 'Crude · Suezmax'],
    drewry_ais_crude_vlcc: ['AIS Fleet Utilisation', 'pct', 'Crude · VLCC'],
    drewry_ais_drybulk_capesize: ['AIS Fleet Utilisation', 'pct', 'Dry bulk · Capesize'],
    drewry_ais_drybulk_handysize: ['AIS Fleet Utilisation', 'pct', 'Dry bulk · Handysize'],
    drewry_ais_drybulk_panamax: ['AIS Fleet Utilisation', 'pct', 'Dry bulk · Panamax'],
    drewry_ais_drybulk_supramax: ['AIS Fleet Utilisation', 'pct', 'Dry bulk · Supramax'],
    drewry_ais_product_lr1: ['AIS Fleet Utilisation', 'pct', 'Products · LR1'],
    drewry_ais_product_lr2: ['AIS Fleet Utilisation', 'pct', 'Products · LR2'],
    drewry_wci: ['World Container Index (WCI)', 'feu', 'Composite'],
    fearnleys_drybulk_growth: ['Dry Bulk Volume Growth, Year to Date', 'pct', ['segment']],
    gibson_bunker_prices: ['Bunker Price', 'usdt'],
    gibson_tanker_spot: ['Tanker Spot Rate', 'ws', 'TD3C · VLCC AG–China'],
    gms_demolition_rankings: ['Demolition Price', 'ldt'],
    hellenic_alibra_dry_tc: ['Dry Bulk Period T/C Rate (Alibra)', 'day'],
    hellenic_alibra_tanker_tc: ['Tanker Period T/C Rate (Alibra)', 'day'],
    hellenic_best_oasis_demolition: ['Demolition Price (Best Oasis)', 'ldt'],
    hellenic_capesize_c3_c5: ['Capesize C3 Freight Rate', 'usdt', 'Tubarao–Qingdao'],
    hellenic_gms_demolition: ['Demolition Price (GMS)', 'ldt'],
    hellenic_iron_ore_daily: ['Iron Ore Index (IOSI)', 'usdt', 'Benchmark'],
    hellenic_iron_ore_pdf_averages: ['Iron Ore Month-to-Date Average', 'usdt', ['index_name']],
    hellenic_iron_ore_pdf_brands: ['Iron Ore Brand Price (Port Stock)', 'rmbwmt', ['brand']],
    hellenic_iron_ore_pdf_dashboard: ['SMM Domestic Ore Composite Index', 'rmbt', ''],
    hellenic_iron_ore_pdf_domestic_concentrate: ['Domestic Iron Ore Concentrate', 'usdt', ['province', 'region', 'product']],
    hellenic_iron_ore_pdf_freight_rates: ['Capesize C5 Freight Rate', 'usdt', 'West Australia–Qingdao'],
    hellenic_iron_ore_pdf_futures: ['Iron Ore Futures', 'rmbt', ['contract']],
    hellenic_iron_ore_pdf_index_comparisons: ['Iron Ore Index (IOSI 62% Fe)', 'usdt', ''],
    hellenic_iron_ore_pdf_indices: ['SMM Domestic Ore Composite Index (66% Fe)', 'rmbt', ''],
    hellenic_iron_ore_pdf_normalisations: ['Iron Ore Quality Adjustment (Port Stock)', 'rmbwmt', ['element', 'applicable_range']],
    hellenic_iron_ore_pdf_port_differentials: ['Iron Ore Port Differential', 'rmbwmt', ['port']],
    hellenic_iron_ore_pdf_port_inventories: ['Iron Ore Port Inventory', 'mt', ['terminal']],
    hellenic_iron_ore_pdf_spreads: ['Iron Ore Spread to IOSI62', 'usdt', ['index_name', 'fe_content']],
    hellenic_iron_ore_pdf_steel_mill_pnl: ['Steel Mill Price or Margin', 'rmbt', ['category']],
    hellenic_iron_ore_pdf_steel: ['Steel Price', 'rmbt', ['product']],
    hellenic_iron_ore_table: ['Iron Ore Index (CFR)', 'usdt', ['index_code', 'fe_grade']],
    hellenic_smm_market_drivers: ['Iron Ore Port Inventory (35 Ports)', 'mt', ''],
    intermodal_baltic_indices: ['Baltic Index', 'pts'],
    intermodal_bunkers: ['Bunker Price', 'usdt', ['fuel_grade', 'port']],
    intermodal_currencies: ['FX Rate', 'fx'],
    intermodal_demolition_prices: ['Demolition Price', 'ldt'],
    intermodal_demolition: ['Demolition Price (Indicative)', 'ldt', ['sector', 'country']],
    intermodal_indicative_values: ['Secondhand Value (Indicative)', 'usdm'],
    intermodal_macro_daily: ['Stock Index (Daily)', 'num', ['indicator']],
    intermodal_macro: ['Stock Index (Weekly)', 'num', ['indicator']],
    intermodal_maritime_stocks: ['Share Price', 'num'],
    intermodal_newbuilding_prices: ['Newbuilding Price', 'usdm'],
    intermodal_newbuilding: ['Newbuilding Price (Indicative)', 'usdm', ['sector', 'vessel_type', 'size']],
    intermodal_tanker_spot: ['Tanker Spot TCE', 'day'],
    intermodal_tc_rates: ['Tanker Period T/C Rate', 'day'],
    ism_coaster_freight: ['Coaster Round-Voyage TCE', 'day', ['series_name']],
    ism_handy_freight: ['Handysize/Supramax T/C Trip Rate', 'day', ['series_name']],
    lion_demolition: ['Demolition Price', 'ldt'],
    lion_demometer: ['Demolition Price (Demometer)', 'ldt'],
    poten_fixtures: ['Fixtures Count', 'cnt'],
    poten_fleet_statistics: ['Fleet Size (Vessels)', 'cnt'],
    poten_tanker_orderbook_age: ['Orderbook as % of Fleet', 'pct'],
    seabrokers_osv_monthly_history: ['PSV Spot Day Rate, Monthly Average', 'gbpday', ['vessel_class']],
    seabrokers_osv_spot_rates: ['PSV Spot Rate, Year-on-Year Change', 'pct', ['vessel_class']],
    seabrokers_osv_utilisation: ['PSV Spot Utilisation', 'pct', ['vessel_class']],
    seabrokers_renewables_and_ets: ['Offshore Renewables Lease Settlement Value', 'usdm', ''],
    seabrokers_rig_utilisation_monthly: ['Rig Utilisation', 'pct', ['region']],
    seabrokers_rigs_market: ['Inactive Rigs', 'cnt', ['region']],
    seabrokers_snp_auctions: ['Offshore S&P Auction Winning Bid', 'usdm', ['vessel_class']],
    signal_vessel_counts: ['Regional Ballast Vessel Count', 'cnt', ['sector', 'vessel_class', 'region']],
    ssy_capesize_index: ['Capesize Index', 'pts', ['route']],
    ssy_capesize_index_time: ['Capesize Index (Calculated)', 'pts', ['basin']],
    ssy_route_rates: ['Capesize Voyage Rate', 'usdt', ['route', 'cargo_size']],
    star_asia_bunker: ['Bunker Price', 'usdt'],
    star_asia_demolition: ['Demolition Price', 'ldt', ['destination', 'segment']],
    star_asia_ferrous_scrap: ['Ferrous Scrap Price (High)', 'usdt', ['country', 'grade']],
    star_asia_fx: ['FX Rate', 'fx'],
    star_asia_iron_ore: ['Iron Ore Price', 'usdt'],
    star_asia_ldt_comparison: ['Recycled Tonnage', 'ldtn'],
    star_asia_metals_energy: ['Metals Price (LME)', 'usdt', ['index_name']],
    star_asia_tc_rates: ['Tanker Period T/C Rate', 'day'],
    star_asia_valuation_matrix: ['Secondhand Value (5-Year-Old)', 'usdm'],
    xclusiv_baltic_indices: ['Baltic Index', 'pts', ['index_name']],
    xclusiv_demolition: ['Demolition Price', 'ldt'],
    xclusiv_freight_benchmarks: ['Tanker T/C Equivalent', 'day', ['vessel_class', 'metric']],
    xclusiv_macro_bunkers: ['Bunker Price', 'usdt', 'VLSFO · Singapore'],
    xclusiv_newbuilding_prices: ['Newbuilding Price', 'usdm'],
    xclusiv_secondhand: ['Secondhand Value', 'usdm']
  };
  // Series that do not carry one defensible measure; listed in the footnote, never shown as numbers.
  var SERIES_EXCLUDED = {
    xclusiv_newbuilding_orders: 'Xclusiv newbuilding order tape (price strings of mixed units, not a single series)',
    seabrokers_feature_vessels: 'Seabrokers feature-vessel dimensions (a ship length, not a market series)',
    hellenic_iron_ore_pdf_import_volumes: 'Hellenic iron ore import volumes (period-keyed estimates)'
  };
  var SKIP_KEYS = { record_type: 1, market_type: 1, contract: 1, market: 1, basis: 1, origin: 1 };
  var ACRONYM_KEEP = { FEAST: 1, NOPAC: 1, NCFI: 1, CONTEX: 1 };
  var STATUS_ORDER = { fresh: 0, lagging: 1, stale: 2, discontinued: 3 };
  var STATUS_LABEL = { fresh: 'Fresh', lagging: 'Lagging', stale: 'Stale', discontinued: 'Discontinued' };
  var STATUS_TAG = { lagging: 'dx-tag-amber', stale: 'dx-tag-coral', discontinued: 'dx-tag-slate' };

  function cleanDim(v) {
    var s = String(v == null ? '' : v).replace(/_/g, ' ').replace(/\s+/g, ' ').trim();
    if (!s || /^n\/a$/i.test(s)) return '';
    s = s.replace(/,?\s*USD\/ton$/i, '').replace(/ - /g, ' – ').replace(/m2\b/g, 'm²');
    s = s.replace(/\b[A-Z]{5,}\b/g, function (w) { return ACRONYM_KEEP[w] ? w : w.charAt(0) + w.slice(1).toLowerCase(); });
    return s;
  }
  function describeSeries(s) {
    var stem = String(s.file || '').replace(/_series\.csv$/, '');
    var spec = SERIES_SPEC[stem];
    if (!spec) return null;
    var dims;
    if (typeof spec[2] === 'string') dims = spec[2];
    else {
      var key = s.series_key || {};
      var keys = Array.isArray(spec[2]) ? spec[2] : Object.keys(key).filter(function (k) { return !SKIP_KEYS[k]; });
      var parts = [];
      keys.forEach(function (k) {
        var v = cleanDim(key[k]);
        if (v && parts.indexOf(v) < 0) parts.push(v);
      });
      dims = parts.join(' · ');
    }
    return { stem: stem, title: spec[0], unitKey: spec[1], dims: dims };
  }
  // Returns [main, suffix]. Currency-prefixed units read "$510/LDT"; others read "93.7 %".
  function money(v, dMin, dMax) { return (v < 0 ? MINUS : '') + '$' + fmtNum(Math.abs(v), dMin, dMax); }
  function fmtSeriesValue(v, unitKey) {
    if (!isNum(v)) return ['—', ''];
    switch (unitKey) {
      case 'ldt': return [money(v, 0, 0), '/LDT'];
      case 'day': return [money(v, 0, 0), '/day'];
      case 'usdm': return [money(v, 0, 1), 'M'];
      case 'usdt': return [money(v, 2, 2), '/t'];
      case 'feu': return [money(v, 0, 0), '/FEU'];
      case 'bbl': return [money(v, 2, 2), '/bbl'];
      case 'gbpday': return [(v < 0 ? MINUS : '') + '£' + fmtNum(Math.abs(v), 0, 0), '/day'];
      case 'pct': return [fmtNum(v, 1, 1), '%'];
      case 'pts': return [Math.abs(v) >= 100 ? fmtNum(v, 0, 0) : fmtNum(v, 2, 2), ' pts'];
      case 'ws': return ['WS ' + fmtNum(v, 0, 1), ''];
      case 'mt': return [fmtNum(v, 2, 2), ' Mt'];
      case 'rmbt': return [fmtNum(v, 0, 2), ' RMB/t'];
      case 'rmbwmt': return [fmtNum(v, 0, 2), ' RMB/wmt'];
      case 'usc': return [fmtNum(v, 0, 1), ' ¢/bu'];
      case 'ldtn': return [fmtNum(v, 0, 0), ' LDT'];
      case 'fx': return [fmtNum(v, 2, 4), ''];
      case 'cnt': return [fmtNum(v, 0, 0), ''];
      default: return [fmtNum(v, 0, 2), ''];
    }
  }

  var ser = { data: null, items: [], q: '', status: 'all', expanded: {}, loading: false };
  var EXTREME_DAY = 1000000;

  function buildSeriesItems(idx) {
    var items = [], excluded = [];
    var byStem = {};
    (idx.publishers || []).forEach(function (pub) {
      (idx.series[pub] || []).forEach(function (s) {
        var stem = String(s.file || '').replace(/_series\.csv$/, '');
        byStem[stem] = s;
      });
    });
    (idx.publishers || []).forEach(function (pub) {
      (idx.series[pub] || []).forEach(function (s) {
        var stem = String(s.file || '').replace(/_series\.csv$/, '');
        if (SERIES_EXCLUDED[stem]) { excluded.push(SERIES_EXCLUDED[stem]); return; }
        var d = describeSeries(s);
        if (!d) { excluded.push(pub + ' series ' + stem.replace(/_/g, ' ') + ' (no display definition)'); return; }
        var status = STATUS_ORDER.hasOwnProperty(s.status) ? s.status : (s.status === 'ok' ? 'fresh' : 'stale');
        var item = {
          pub: pub, pubName: PUB_NAMES[pub] || pub, stem: stem, title: d.title, dims: d.dims, unitKey: d.unitKey,
          value: s.last_value, date: s.last_date, status: status, age: s.staleness_days, extreme: null, hide: false
        };
        // Extreme-print guard: a $/day tanker print of $1M or more is shown only if an independent
        // desk (Gibson TD3C, $/day TCE) corroborates it within 10%; otherwise it is withheld.
        if (d.unitKey === 'day' && isNum(item.value) && item.value >= EXTREME_DAY) {
          var g = byStem.gibson_tanker_spot;
          var gh = g && g.history && g.history[0];
          if (gh && isNum(gh.value) && Math.abs(gh.value - item.value) / item.value <= 0.1) {
            var since = null;
            (s.history || []).some(function (h) { if (isNum(h.value) && h.value >= EXTREME_DAY) { since = h.date; return false; } return true; });
            item.extreme = { ok: true, ref: gh.value, refDate: gh.date, since: since };
          } else {
            item.extreme = { ok: false };
            item.hide = true;
          }
        }
        item.hay = (item.pubName + ' ' + item.title + ' ' + item.dims).toLowerCase();
        items.push(item);
      });
    });
    return { items: items, excluded: excluded };
  }

  function seriesRowHtml(it, asOf) {
    var v = fmtSeriesValue(it.value, it.unitKey);
    var tags = '';
    if (it.status !== 'fresh') {
      var ageTxt = isNum(it.age) ? plural(it.age, 'day') + ' before ' + fmtDate(asOf) : 'age unknown';
      tags += '<span class="dx-tag ' + STATUS_TAG[it.status] + '" title="Last observation ' + esc(ageTxt) + '">' + STATUS_LABEL[it.status] + '</span>';
    }
    if (it.extreme) {
      tags += it.extreme.ok
        ? '<span class="dx-tag dx-tag-amber" title="' + esc('Extreme print, corroborated: Gibson TD3C VLCC AG–China is $' + fmtNum(it.extreme.ref, 0, 0) + '/day on ' + fmtDate(it.extreme.refDate)) + '">Extreme</span>'
        : '';
    }
    var value = it.hide
      ? '<div class="dx-kv-val dx-flat">—</div>'
      : '<div class="dx-kv-val">' + esc(v[0]) + '<span class="dx-kv-unit">' + esc(v[1]) + '</span></div>';
    return '<div class="dx-kv"><div class="dx-kv-l"><div class="dx-kv-title">' + esc(it.title) + '</div>' +
      (it.dims ? '<div class="dx-kv-sub">' + esc(it.dims) + '</div>' : '') + '</div>' +
      '<div class="dx-kv-r">' + value + '<div class="dx-kv-date">' + esc(fmtDate(it.date)) + tags + '</div></div></div>';
  }

  function seriesFilter() {
    var q = ser.q.trim().toLowerCase();
    return ser.items.filter(function (it) {
      if (ser.status !== 'all' && it.status !== ser.status) return false;
      if (q && it.hay.indexOf(q) < 0) return false;
      return true;
    });
  }

  function renderSeriesGrid() {
    var grid = el('dxSeriesGrid');
    var count = el('dxSeriesCount');
    if (!grid) return;
    var asOf = (ser.data.meta && ser.data.meta.as_of) || '';
    var list = seriesFilter();
    var pubs = [], by = {};
    list.forEach(function (it) {
      if (!by[it.pub]) { by[it.pub] = []; pubs.push(it.pub); }
      by[it.pub].push(it);
    });
    if (count) count.textContent = plural(list.length, 'series') + ' from ' + plural(pubs.length, 'publisher');
    if (!list.length) {
      var f = [];
      if (ser.q.trim()) f.push('“' + ser.q.trim() + '”');
      if (ser.status !== 'all') f.push(STATUS_LABEL[ser.status].toLowerCase());
      grid.innerHTML = '<div class="dx-empty">No series match ' + esc(f.join(' and ') || 'the current filters') + '. <button type="button" class="dx-more" style="margin:0 0 0 6px" data-dx-clear="1">Clear filters</button></div>';
      return;
    }
    var onlyDisc = ser.status === 'discontinued';
    grid.innerHTML = pubs.map(function (pub) {
      var arr = by[pub].slice().sort(function (a, b) {
        return (STATUS_ORDER[a.status] - STATUS_ORDER[b.status]) || a.title.localeCompare(b.title) || a.dims.localeCompare(b.dims);
      });
      var live = onlyDisc ? arr : arr.filter(function (x) { return x.status !== 'discontinued'; });
      var disc = onlyDisc ? [] : arr.filter(function (x) { return x.status === 'discontinued'; });
      var open = !!ser.expanded[pub];
      var collapsible = live.length > COLLAPSE_AT;
      var shown = collapsible && !open ? live.slice(0, COLLAPSE_SHOW) : live;
      var h = '<section class="dx-pub"><div class="dx-pub-head"><div class="dx-pub-name">' + esc(arr[0].pubName) + '</div><div class="dx-pub-count">' + plural(arr.length, 'series') + '</div></div>';
      h += shown.map(function (it) { return seriesRowHtml(it, asOf); }).join('');
      if (collapsible) {
        h += '<button type="button" class="dx-more" data-dx-pub="' + esc(pub) + '" aria-expanded="' + open + '">' + (open ? 'Show fewer' : 'Show all (+' + (live.length - COLLAPSE_SHOW) + ')') + '</button>';
      }
      if (disc.length) {
        h += '<details><summary>Discontinued (' + disc.length + ')</summary>' + disc.map(function (it) { return seriesRowHtml(it, asOf); }).join('') + '</details>';
      }
      return h + '</section>';
    }).join('');
  }

  function seriesNotesHtml(excluded) {
    var notes = [];
    var g = ser.items.filter(function (x) { return x.stem === 'gibson_tanker_spot'; })[0];
    ser.items.forEach(function (it) {
      if (it.extreme && it.extreme.ok) {
        notes.push('<p><b>' + esc(it.pubName + ' ' + it.title) + '</b> (' + esc(it.dims) + ') prints $' + fmtNum(it.value, 0, 0) + '/day. This is a genuine market print, not a unit or summation error: Gibson independently assesses the same route (TD3C, VLCC Arabian Gulf to China) at $' +
          fmtNum(it.extreme.ref, 0, 0) + '/day on ' + esc(fmtDate(it.extreme.refDate)) + (it.extreme.since ? ', and this series has printed above $1 million per day every week since ' + esc(fmtDate(it.extreme.since)) : '') + '.</p>');
      } else if (it.extreme && !it.extreme.ok) {
        notes.push('<p><b>' + esc(it.pubName + ' ' + it.title) + '</b>: the latest print of $' + fmtNum(it.value, 0, 0) + '/day is withheld because no second desk corroborates a value above $1 million per day.</p>');
      }
    });
    if (g && isNum(g.value)) {
      notes.push('<p><b>Gibson Tanker Spot Rate</b> is quoted in Worldscale points (WS ' + fmtNum(g.value, 0, 1) + '). Gibson also publishes the same route in $/day, so its history contains both units; only the Worldscale print is shown here.</p>');
    }
    if (excluded.length) {
      notes.push('<p>Not shown (' + excluded.length + '): ' + esc(excluded.join('; ')) + '.</p>');
    }
    return notes.length ? '<div class="dx-foot"><details><summary>Data notes (' + notes.length + ')</summary>' + notes.join('') + '</details></div>' : '';
  }

  function renderSeriesView() {
    var root = el('dxSeriesRoot');
    var idx = ser.data;
    if (!root || !idx) return;
    var built = buildSeriesItems(idx);
    ser.items = built.items;
    var meta = idx.meta || {};
    var counts = { all: ser.items.length, fresh: 0, lagging: 0, stale: 0, discontinued: 0 };
    ser.items.forEach(function (it) { counts[it.status]++; });
    var pills = ['all', 'fresh', 'lagging', 'stale', 'discontinued'].map(function (k) {
      if (k !== 'all' && !counts[k]) return '';
      return '<button type="button" class="dx-pill' + (ser.status === k ? ' active' : '') + '" data-dx-status="' + k + '" aria-pressed="' + (ser.status === k) + '">' +
        (k === 'all' ? 'All' : STATUS_LABEL[k]) + ' (' + counts[k] + ')</button>';
    }).join('');
    root.innerHTML = '<div class="chart-container mb-20"><div class="chart-header"><div class="chart-title">Broker Series <span class="dx-sub">· latest published values from ' +
      plural((idx.publishers || []).length, 'publisher') + '</span></div></div>' +
      '<div class="dx-meta">As of ' + esc(fmtDate(meta.as_of)) + ' · knowledge base through ' + esc(fmtDate(meta.kb_through)) + '. Rates, prices and indices exactly as published by each desk, with the unit shown beside every value.</div>' +
      '<div class="dx-toolbar" style="margin-top:12px;"><div class="dx-search"><input type="text" id="dxSeriesSearch" placeholder="Search series or publisher" aria-label="Search series or publisher" autocomplete="off" value="' + esc(ser.q) + '">' +
      '<button type="button" id="dxSeriesClear" aria-label="Clear search" style="' + (ser.q ? '' : 'display:none') + '">×</button></div>' +
      '<div class="dx-pills" role="group" aria-label="Freshness filter">' + pills + '</div>' +
      '<span class="dx-meta" style="margin:0" id="dxSeriesCount"></span></div>' +
      '<div class="dx-grid" id="dxSeriesGrid"></div>' + seriesNotesHtml(built.excluded) + '</div>';
    renderSeriesGrid();
  }

  function renderSeries() {
    var root = el('dxSeriesRoot');
    if (!root) return;
    if (ser.data) { renderSeriesView(); return; }
    root.innerHTML = '<div class="dx-loading">Loading broker series…</div>';
    fetchJson(SERIES_URL).then(function (j) { ser.data = j; renderSeriesView(); })
      .catch(function (e) { errorBox(root, 'Broker series could not be loaded (' + e.message + ').', renderSeries); });
  }

  /* ============================================================= SSY CAPESIZE ROUTES */

  var ssy = { data: null, sel: null };
  var SSY_STALE_DAYS = 21;

  function routeName(n) {
    var t = String(n || '').toLowerCase().replace(/t\/c/g, 't\u0001c').replace(/\//g, '–').replace(/t\u0001c/g, 't/c');
    t = t.replace(/(^|[\s–])([a-z])/g, function (m, a, b) { return a + b.toUpperCase(); });
    return t.replace(/\bNsw\b/, 'NSW').replace(/\bT\/c\b/, 'T/C');
  }
  function isTcRoute(r) { return /^T\/C\b/i.test(r.route || ''); }
  function cargoText(c) {
    var s = String(c || '');
    var m = /^([\d,]+)\/(\d+)%$/.exec(s);
    if (m) return m[1] + ' t ±' + m[2] + '%';
    return s.replace(/\bDWT\b/, 'dwt');
  }
  function routeKey(r) { return r.basin + '|' + r.route; }

  function ssyHtml() {
    var d = ssy.data;
    var routes = d.routes || [];
    var newest = routes.reduce(function (m, r) { return r.latest_date > m ? r.latest_date : m; }, '');
    var stale = function (r) { return dayNum(newest) - dayNum(r.latest_date) > SSY_STALE_DAYS; };
    var active = routes.filter(function (r) { return !stale(r); });
    var disc = routes.filter(stale);
    var basins = [];
    active.forEach(function (r) { if (basins.indexOf(r.basin) < 0) basins.push(r.basin); });
    var head = '<thead><tr><th>Route</th><th>Cargo</th><th class="dx-num">Latest ($/t)</th><th class="dx-num">Week on Week</th><th class="dx-num">4 Weeks</th><th class="dx-num">Date</th></tr></thead>';
    function row(r) {
      var sel = ssy.sel === routeKey(r);
      var tc = isTcRoute(r);
      return '<tr class="dx-tr-click' + (sel ? ' active' : '') + '" tabindex="0" role="button" aria-expanded="' + sel + '" data-dx-route="' + esc(routeKey(r)) + '">' +
        '<td>' + esc(routeName(r.route)) + (tc ? '<span class="dx-tag" title="Time-charter route quoted as a $/t equivalent of the T/C day rate">$/t equiv.</span>' : '') + '</td>' +
        '<td>' + esc(cargoText(r.cargo_size)) + '</td><td class="dx-num">' + fmtNum(r.latest_value, 2, 2) + '</td>' +
        '<td class="dx-num">' + signedNum(r.change_ww, 2) + '</td><td class="dx-num">' + signedNum(r.change_4w, 2) + '</td>' +
        '<td class="dx-num">' + esc(fmtDate(r.latest_date)) + '</td></tr>' +
        (sel ? '<tr class="dx-detail-row"><td colspan="6"><div class="dx-chart dx-chart-sm"><canvas id="dxSsyChart"></canvas></div></td></tr>' : '');
    }
    var html = '<div class="chart-header"><div class="chart-title">SSY Capesize Routes <span class="dx-sub">· weekly voyage and time-charter route assessments</span></div></div>' +
      '<div class="dx-meta">Latest assessment ' + esc(fmtDate(newest)) + '. Select a route to plot its history.</div>';
    basins.forEach(function (b) {
      html += '<div class="dx-basin">' + esc(b) + '</div><div class="dx-table-wrap" style="margin-top:4px"><table class="dx-table">' + head + '<tbody>' +
        active.filter(function (r) { return r.basin === b; }).map(row).join('') + '</tbody></table></div>';
    });
    if (disc.length) {
      var openDisc = disc.some(function (r) { return ssy.sel === routeKey(r); });
      html += '<details class="dx-foot"' + (openDisc ? ' open' : '') + '><summary>Discontinued routes (' + disc.length + '): no assessment within ' + SSY_STALE_DAYS + ' days of ' + esc(fmtDate(newest)) + '</summary>' +
        '<div class="dx-table-wrap"><table class="dx-table">' + head + '<tbody>' + disc.map(row).join('') + '</tbody></table></div></details>';
    }
    if (d.indices && d.indices.length) {
      html += '<div class="dx-basin">Capesize indices</div><div class="dx-table-wrap" style="margin-top:4px"><table class="dx-table"><thead><tr><th>Basin</th><th class="dx-num">Index</th><th class="dx-num">Week on Week</th><th class="dx-num">4 Weeks</th><th class="dx-num">1 Year</th><th class="dx-num">Date</th></tr></thead><tbody>' +
        d.indices.map(function (x) {
          return '<tr><td>' + esc(x.basin) + '</td><td class="dx-num">' + fmtNum(x.latest_index, 0, 0) + '</td><td class="dx-num">' + signedNum(x.change_prev, 0) +
            '</td><td class="dx-num">' + signedNum(x.change_4w, 0) + '</td><td class="dx-num">' + signedNum(x.change_1y, 0) + '</td><td class="dx-num">' + esc(fmtDate(x.latest_date)) + '</td></tr>';
        }).join('') + '</tbody></table></div>';
    }
    html += '<div class="dx-foot"><p>Source: SSY Capesize Weekly Report. Voyage routes are quoted in $/t. The three T/C routes are SSY’s $/t equivalents of the time-charter day rate (SSY publishes the $/day figure separately), so they are not $/day and not $000/day.</p></div>';
    return html;
  }

  function drawSsyChart() {
    var r = (ssy.data.routes || []).filter(function (x) { return routeKey(x) === ssy.sel; })[0];
    var canvas = el('dxSsyChart');
    if (!r || !canvas || !window.Chart) return;
    var h = (r.history || []).filter(function (p) { return isNum(p.rate_curr); }).sort(function (a, b) { return a.date < b.date ? -1 : 1; });
    var suffix = isTcRoute(r) ? ' $/t equiv.' : '/t';
    makeChart('ssy_route', canvas, {
      type: 'line',
      data: {
        labels: h.map(function (p) { return p.date; }),
        datasets: [{ label: routeName(r.route), data: h.map(function (p) { return p.rate_curr; }), borderColor: '#58a6ff', backgroundColor: 'rgba(88,166,255,0.08)', borderWidth: 1.5, pointRadius: 0, pointHoverRadius: 3, tension: 0.1, fill: false }]
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              title: function (items) { return fmtDate(items[0].label); },
              label: function (ctx) { return 'Rate: ' + (isTcRoute(r) ? fmtNum(ctx.parsed.y, 2, 2) + suffix : '$' + fmtNum(ctx.parsed.y, 2, 2) + suffix); }
            }
          }
        },
        scales: {
          x: { grid: { display: false }, ticks: { color: TICK, maxRotation: 0, autoSkip: true, maxTicksLimit: 8, font: { size: 11 }, callback: function (v) { var l = this.getLabelForValue(v); var p = parseIso(l); return p ? MONTHS[p.m - 1] + ' ' + p.y : l; } } },
          y: { grid: { color: GRID }, ticks: { color: TICK, font: { size: 11 }, callback: function (v) { return fmtNum(v, 0, 0); } }, title: { display: true, text: '$/t', color: TICK, font: { size: 11 } } }
        }
      }
    });
  }

  function renderSsy() {
    var sec = el('fearnSec4');
    if (!sec) return;
    var wrap = el('dxSsyWrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.id = 'dxSsyWrap';
      wrap.className = 'chart-container mb-20 dx-root';
      sec.appendChild(wrap);
    }
    if (ssy.data) { wrap.innerHTML = ssyHtml(); if (ssy.sel) drawSsyChart(); return; }
    wrap.innerHTML = '<div class="dx-loading">Loading SSY Capesize routes…</div>';
    fetchJson(SSY_URL).then(function (j) { ssy.data = j; wrap.innerHTML = ssyHtml(); if (ssy.sel) drawSsyChart(); })
      .catch(function (e) { errorBox(wrap, 'SSY Capesize routes could not be loaded (' + e.message + ').', renderSsy); });
  }

  /* ======================================================================== wiring */

  function ensureSections() {
    var anchor = el('fearnSec12') || el('fearnSec11');
    if (!anchor || !anchor.parentNode) return;
    var prev = anchor;
    [[13, 'dxDealsRoot'], [14, 'dxSeriesRoot']].forEach(function (p) {
      var sec = el('fearnSec' + p[0]);
      if (!sec) {
        sec = document.createElement('div');
        sec.className = 'fearn-sec dx-root';
        sec.id = 'fearnSec' + p[0];
        sec.style.display = 'none';
        sec.innerHTML = '<div id="' + p[1] + '"></div>';
        prev.parentNode.insertBefore(sec, prev.nextSibling);
      }
      prev = sec;
    });
  }

  document.addEventListener('click', function (e) {
    var t = e.target;
    if (!t || !t.closest) return;
    var b;
    if ((b = t.closest('[data-dx-mode]')) && el('dxDealsRoot') && el('dxDealsRoot').contains(b)) {
      deals.mode = b.getAttribute('data-dx-mode');
      renderDealsView();
      return;
    }
    if ((b = t.closest('[data-dx-more]'))) {
      var key = b.getAttribute('data-dx-more');
      deals.open[key] = !deals.open[key];
      var kindKey = key.split('|')[0];
      var kind = DEAL_KINDS.filter(function (k) { return k.key === kindKey; })[0];
      var box = el('dxDealTbl_' + kindKey);
      if (kind && box) box.innerHTML = dealTableHtml(kind, deals.rows[kindKey] || []);
      return;
    }
    if ((b = t.closest('[data-dx-status]'))) {
      ser.status = b.getAttribute('data-dx-status');
      renderSeriesView();
      return;
    }
    if ((b = t.closest('[data-dx-pub]'))) {
      var pub = b.getAttribute('data-dx-pub');
      ser.expanded[pub] = !ser.expanded[pub];
      renderSeriesGrid();
      return;
    }
    if (t.closest('[data-dx-clear]')) {
      ser.q = ''; ser.status = 'all';
      renderSeriesView();
      return;
    }
    if (t.closest('#dxSeriesClear')) {
      ser.q = '';
      var inp = el('dxSeriesSearch');
      if (inp) { inp.value = ''; inp.focus(); }
      var cb = el('dxSeriesClear');
      if (cb) cb.style.display = 'none';
      renderSeriesGrid();
      return;
    }
    if ((b = t.closest('[data-dx-route]'))) { toggleRoute(b.getAttribute('data-dx-route')); }
  });
  function toggleRoute(k) {
    ssy.sel = ssy.sel === k ? null : k;
    var wrap = el('dxSsyWrap');
    if (!wrap || !ssy.data) return;
    wrap.innerHTML = ssyHtml();
    if (ssy.sel) drawSsyChart();
    var row = wrap.querySelector('[data-dx-route="' + k.replace(/"/g, '\\"') + '"]');
    if (row) row.focus({ preventScroll: true });
  }
  document.addEventListener('keydown', function (e) {
    if ((e.key === 'Enter' || e.key === ' ') && e.target && e.target.getAttribute && e.target.getAttribute('data-dx-route')) {
      e.preventDefault();
      toggleRoute(e.target.getAttribute('data-dx-route'));
    }
  });
  document.addEventListener('input', debounce(function (e) {
    if (e.target && e.target.id === 'dxSeriesSearch') {
      ser.q = e.target.value;
      var cb = el('dxSeriesClear');
      if (cb) cb.style.display = ser.q ? '' : 'none';
      renderSeriesGrid();
    }
  }, 160));

  window.DeskExtras = {
    render: function (id) {
      ensureSections();
      if (id === 13) renderDeals();
      else if (id === 14) renderSeries();
    },
    renderSsy: function () { try { renderSsy(); } catch (e) { console.warn('[desk extras] ssy', e); } },
    ensureSections: ensureSections
  };
  ensureSections();
})();
