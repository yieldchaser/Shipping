/* Track Record: did broker tone and explicit forecasts call the next benchmark move? */
(function () {
  'use strict';
  var I = window.Intel, f = I.fmt;
  var data = null, rb = null, el = null, hz = '4w', segFilter = '';

  function ciBar(s) {
    if (!s || s.hit_rate == null) return '<span class="ix-muted">—</span>';
    var col = s.ci_low > 0.5 ? I.COLOR_HEX.teal : s.ci_high < 0.5 ? I.COLOR_HEX.coral : I.COLOR_HEX.slate;
    return '<div class="ix-ci" title="' + f.esc('Hit rate ' + f.rate(s.hit_rate) + ' (' + s.hits + ' of ' + s.n + '); 95% interval ' + f.rate(s.ci_low) + '–' + f.rate(s.ci_high)) + '">' +
      '<div class="base"></div><div class="wh" style="left:' + s.ci_low * 100 + '%;width:' + (s.ci_high - s.ci_low) * 100 + '%"></div>' +
      '<div class="dot" style="left:' + s.hit_rate * 100 + '%;background:' + col + '"></div></div>';
  }
  function cls(c) {
    var k = (c || '').toLowerCase().split(' ')[0];
    return '<span class="ix-cls ix-cls-' + k + '">' + f.esc(c || '—') + '</span>';
  }
  var TIP = {
    Follow: 'Hit rate significantly above 50% and bullish calls beat bearish ones',
    Contrarian: 'Hit rate significantly below 50%: fading this desk would have worked',
    Neutral: 'No reliable edge either way',
    'Low sample': 'Fewer than 30 scored calls'
  };

  function deskCols(withSeg) {
    var cols = [{ k: 'desk', label: 'Desk', fmt: function (r) { return f.esc(r.desk) + (r.tier ? ' <span class="ix-muted ix-small ix-q">T' + r.tier + '</span>' : ''); } }];
    if (withSeg) cols.push({ k: 'segment_label', label: 'Segment' });
    return cols.concat([
      { k: 'hit', label: 'Hit rate ' + hz, r: true, sort: function (r) { return (r[hz] || {}).hit_rate; }, fmt: function (r) { var s = r[hz] || {}; return '<b style="color:var(--text-bright)">' + f.rate(s.hit_rate) + '</b>'; } },
      { k: 'ci', label: '95% interval vs 50%', nosort: true, fmt: function (r) { return ciBar(r[hz]); } },
      { k: 'n', label: 'Calls', r: true, sort: function (r) { return (r[hz] || {}).n; }, fmt: function (r) { return f.num((r[hz] || {}).n); } },
      { k: 'bull_bear_spread', label: 'Bull − bear', r: true, tip: 'Average 4-week benchmark move after bullish calls minus after bearish calls', fmt: function (r) { return f.pct(r.bull_bear_spread); } },
      { k: 'profit_factor', label: 'Profit factor', r: true, q: true, tip: 'Gains on correct calls divided by losses on wrong calls (4 weeks)', fmt: function (r) { return r.profit_factor == null ? '—' : f.num(r.profit_factor, 2); } },
      { k: 'optimism_bias_pct', label: 'Optimism bias', r: true, q: true, tip: 'Share of bullish calls minus share of up moves', fmt: function (r) { return f.pct(r.optimism_bias_pct, 0); } },
      { k: 'classification', label: 'Read', fmt: function (r) { return '<span title="' + f.esc(TIP[r.classification] || '') + '">' + cls(r.classification) + '</span>'; }, sort: function (r) { return { Follow: 3, Neutral: 2, Contrarian: 1 }[r.classification] || 0; } }
    ]);
  }

  function drawTables() {
    I.table(el.querySelector('#ixDesk'), deskCols(false), data.tone.by_desk || [], { sortKey: 'hit' });
    var ds = (data.tone.by_desk_segment || []).filter(function (r) { return !segFilter || r.segment_label === segFilter; });
    I.table(el.querySelector('#ixDeskSeg'), deskCols(true), ds, { sortKey: 'hit', limit: 12 });
    I.table(el.querySelector('#ixExtreme'), deskCols(false).filter(function (c) { return c.k !== 'optimism_bias_pct'; }), data.tone.extreme_statements || [], { sortKey: 'hit' });
  }

  function consensusTable() {
    var ce = data.consensus_extremes || {};
    var rows = Object.keys(ce).map(function (k) { var o = ce[k]; o.seg = k; return o; });
    var cell = function (e) {
      if (!e || !e.weeks) return '<span class="ix-muted">no cases</span>';
      return '<b class="' + (e.avg_12w > 0 ? 'ix-c-softgreen' : 'ix-c-coral') + '">' + f.pct(e.avg_12w) + '</b> <span class="ix-muted ix-small">' + Math.round(e.share_up) + '% up · ' + e.weeks + 'w</span>';
    };
    return I.table(el.querySelector('#ixCons'), [
      { k: 'seg', label: 'Segment', fmt: function (r) { return f.esc(SEGL[r.seg] || r.seg); } },
      { k: 'base_avg_12w', label: 'Any week', r: true, tip: 'Average 12-week benchmark move across all weeks', fmt: function (r) { return f.pct(r.base_avg_12w); } },
      { k: 'below_p10', label: 'After brokers were unusually bearish', tip: 'Broker consensus in the bottom 10% of its own history up to that week', nosort: true, fmt: function (r) { return cell(r.below_p10); } },
      { k: 'above_p90', label: 'After brokers were unusually bullish', tip: 'Broker consensus in the top 10% of its own history up to that week', nosort: true, fmt: function (r) { return cell(r.above_p90); } }
    ], rows, {});
  }
  var SEGL = { capesize: 'Capesize', panamax: 'Panamax', supramax: 'Supramax', handysize: 'Handysize', vlcc: 'VLCC', suezmax: 'Suezmax', aframax: 'Aframax', mr_clean: 'MR/LR', lng: 'LNG', vlgc: 'VLGC', container: 'Container' };

  /* ---------------- replay: the buy/sell call, rebuilt week by week with only the data known then ---------------- */
  var rpl = null, rSeg = 'tanker';
  var RSEGL = { dry_bulk: 'Dry bulk', tanker: 'Tankers', gas: 'Gas' };
  var CALLCOL = { 'BUY': 'rgba(43,183,163,0.30)', 'LEAN BUY': 'rgba(43,183,163,0.14)', 'HOLD': 'rgba(0,0,0,0)', 'LEAN AVOID': 'rgba(240,119,107,0.14)', 'SELL / AVOID': 'rgba(240,119,107,0.30)' };
  var VCOL = { caught: '#2bb7a3', late: '#f2b84b', missed: '#9aa4b2', 'wrong way': '#f0776b' };
  function rLabel(s) { return RSEGL[s] || SEGL[s] || s; }
  // pass mark: right at least 55% of the time; fewer than 4 separate episodes is too small to judge
  function rightCell(x) {
    if (!x || x.right_pct == null) return '<span class="ix-muted">—</span>';
    var small = (x.episodes || 0) < 4;
    var good = x.right_pct >= 55;
    return '<b class="' + (small ? 'ix-muted' : good ? 'ix-c-softgreen' : 'ix-c-coral') + '"' + (small ? ' title="Only ' + (x.episodes || 0) + ' separate episode(s): too few to judge"' : '') + '>' + Math.round(x.right_pct) + '%</b> <span class="ix-muted ix-small">' + f.num(x.weeks) + ' wks' + (small ? ' · small sample' : '') + '</span>';
  }
  // what brokers' 8-week outlook said at the big bottoms and tops
  function brokerRead(b) {
    if (!b || (!b.trough && !b.peak)) return '';
    var part = function (x, kind) {
      if (!x) return '';
      var lean = x.outlook_avg >= 0.5 ? 'upbeat' : x.outlook_avg <= -0.5 ? 'downbeat' : 'flat';
      return 'at ' + f.plural(x.n, kind) + ' their outlook averaged <b>' + f.signed(x.outlook_avg, 1) + '</b> (' + lean + '), pointing the right way ' + x.right_way + ' time' + (x.right_way === 1 ? '' : 's') + ' and the wrong way ' + x.wrong_way;
    };
    var bits = [part(b.trough, 'bottom'), part(b.peak, 'top')].filter(Boolean);
    return '<div class="ix-wave-meta" style="margin-top:4px">What brokers were saying: ' + bits.join('; ') + '. Outlook on the −5 to +5 scale, 8-week average at the turn.</div>';
  }
  function brokerLine() {
    var b = (rpl.summary || {}).broker_read || {}, t = b.trough, p = b.peak;
    if (!t || !p) return '';
    return 'Broker outlook is no guide at turns: at ' + p.n + ' big tops it averaged ' + f.signed(p.outlook_avg, 1) + ' (bearish only ' + p.right_way + ' times), at ' + t.n + ' bottoms ' + f.signed(t.outlook_avg, 1) + ' (bullish ' + t.right_way + ' times). ';
  }
  function caveat() {
    // written from the replayed record so it stays true after every rebuild
    var s = rpl.summary || {}, ph = s.phase || {}, wk = s.weekly || {};
    var pc = function (v) { return v == null ? '—' : f.signed(v, 0) + '%'; };
    var out = 'How the call works: it follows the <b>cycle phase</b>. Buy near the lows (earnings and the Cycle Score near the bottom of their history), sell near the highs, hold in between. ' +
      'Weekly evidence only decides how hard to lean, never the direction. ';
    if (ph.buy_median_fwd52 != null) {
      out += 'Replayed with only the data known each week, buy-zone weeks were followed by a median <b class="ix-c-softgreen">' + pc(ph.buy_median_fwd52) + '</b> over 12 months and sell-zone weeks by <b class="ix-c-coral">' + pc(ph.sell_median_fwd52) + '</b>, with about ' + f.num(ph.changes_per_year, 1) + ' phase changes a year. ';
      if (wk.buy_median_fwd52 != null) out += 'The old week-to-week card (before Dec 2026) managed ' + pc(wk.buy_median_fwd52) + ' after its buys and ' + pc(wk.sell_median_fwd52) + ' after its sells while flipping about ' + f.num(wk.changes_per_year, 0) + ' times a year: it chased momentum, buying near tops and avoiding bottoms' +
        (wk.turns ? ' (it looked "early" at ' + wk.turns.caught + ' big turns only because it flipped so often, and pointed the wrong way at ' + wk.turns['wrong way'] + ')' : '') + '. ';
    }
    return out + brokerLine() + 'Tops are rarely sold exactly: the rule aims for the right side of the cycle, not the peak week.';
  }
  function replaySection() {
    if (!rpl) return '';
    if (I.replaySeg && rpl.segments[I.replaySeg]) { rSeg = I.replaySeg; I.replaySeg = null; }
    var s = rpl.summary || {}, P = s.pooled || {}, T = s.turns || {};
    var stat = function (v, l, cls) { return '<div class="ix-stat"><b class="' + (cls || '') + '">' + v + '</b><span>' + l + '</span></div>'; };
    var segs = Object.keys(rpl.segments);
    return '<div class="ix-section" id="ixReplay" style="margin-top:0"><div class="ix-h"><h3>Would our call have caught it?</h3><span class="ix-meta">The buy/sell call rebuilt for every week since 2001 using only what was known that week, then checked against what rates did over the next 12 months. Buy near the lows, sell near the highs.</span></div>' +
      '<div class="ix-statrow">' +
      (s.phase && s.phase.buy_median_fwd52 != null ? stat(f.signed(s.phase.buy_median_fwd52, 0) + '% vs ' + f.signed(s.phase.sell_median_fwd52, 0) + '%', 'median rate move over the next 12 months after buy-zone weeks vs sell-zone weeks', 'ix-c-softgreen') : '') +
      stat(P.BUY ? Math.round(P.BUY.right_pct) + '%' : '—', 'of BUY weeks were followed by higher rates 12 months on (' + f.num((P.BUY || {}).weeks) + ' weeks)', 'ix-c-softgreen') +
      stat(P['SELL / AVOID'] ? Math.round(P['SELL / AVOID'].right_pct) + '%' : '—', 'of SELL weeks were followed by lower rates 12 months on (' + f.num((P['SELL / AVOID'] || {}).weeks) + ' weeks)', 'ix-c-coral') +
      stat((T.caught || 0) + ' / ' + ((T.caught || 0) + (T.late || 0) + (T.missed || 0) + (T['wrong way'] || 0)), 'big turns caught in advance', '') +
      stat(T['wrong way'] || 0, 'turns where we pointed the wrong way', 'ix-c-coral') + '</div>' +
      '<p class="ix-small ix-muted" style="margin:2px 0 6px">A call "holds" in a segment when it was right at least 55% of the time over 12 months and beat an average week; under 4 separate episodes is marked small sample. Weeks overlap, so episodes matter more than week counts.</p>' +
      '<p class="ix-small" style="line-height:1.55;margin:6px 0 10px">' + caveat() + '</p>' +
      '<div id="ixRpTable"></div>' +
      '<div class="ix-card" style="margin-top:12px"><div class="ix-controls"><label>Segment <select class="ix-select" id="ixRpSeg">' + segs.map(function (k) { return '<option value="' + k + '"' + (k === rSeg ? ' selected' : '') + '>' + f.esc(rLabel(k)) + '</option>'; }).join('') + '</select></label>' +
      '<span class="ix-small"><span style="background:rgba(43,183,163,0.45);padding:0 6px">&nbsp;</span> buy call &nbsp; <span style="background:rgba(240,119,107,0.45);padding:0 6px">&nbsp;</span> sell call &nbsp; line: benchmark vs its 5-year median (log scale) &nbsp; ▲▼ big turns</span></div>' +
      '<div class="ix-chart ix-chart-md" id="ixRpChart"></div><div id="ixRpMeta"></div><div id="ixRpTurns" style="margin-top:10px"></div></div></div>';
  }
  function drawReplay() {
    if (!rpl || !el.querySelector('#ixRpTable')) return;
    var rows = Object.keys(rpl.segments).map(function (k) { var v = rpl.segments[k]; return Object.assign({ seg: k }, v); });
    I.table(el.querySelector('#ixRpTable'), [
      { k: 'seg', label: 'Segment', fmt: function (r) { return '<b>' + f.esc(rLabel(r.seg)) + '</b> <span class="ix-muted ix-small">since ' + f.my(r.first) + '</span>'; } },
      { k: 'buy', label: 'BUY right', r: true, tip: 'Share of BUY weeks followed by a higher benchmark 12 months later', sort: function (r) { return (r.scorecard.BUY || {}).right_pct || 0; }, fmt: function (r) { return rightCell(r.scorecard.BUY); } },
      { k: 'lbuy', label: 'LEAN BUY right', r: true, sort: function (r) { return (r.scorecard['LEAN BUY'] || {}).right_pct || 0; }, fmt: function (r) { return rightCell(r.scorecard['LEAN BUY']); } },
      { k: 'sell', label: 'SELL right', r: true, tip: 'Share of SELL / AVOID weeks followed by a lower benchmark 12 months later', sort: function (r) { return (r.scorecard['SELL / AVOID'] || {}).right_pct || 0; }, fmt: function (r) { return rightCell(r.scorecard['SELL / AVOID']); } },
      { k: 'turns', label: 'Big turns: caught · late · missed · wrong way', r: true, sort: function (r) { return r.turns_summary.caught || 0; }, fmt: function (r) { var t = r.turns_summary; return '<span class="ix-c-softgreen">' + (t.caught || 0) + '</span> · <span class="ix-c-amber">' + (t.late || 0) + '</span> · ' + (t.missed || 0) + ' · <span class="ix-c-coral">' + (t['wrong way'] || 0) + '</span>'; } },
      { k: 'now', label: 'Phase · call now', fmt: function (r) { return (r.now.phase ? f.esc(r.now.phase) + ' · ' : '') + '<b>' + f.esc(r.now.call || '—') + '</b>'; } }
    ], rows, { limit: 20, onRow: function (r) { rSeg = r.seg; el.querySelector('#ixRpSeg').value = rSeg; drawReplayChart(); } });
    el.querySelector('#ixRpSeg').addEventListener('change', function (e) { rSeg = e.target.value; drawReplayChart(); });
    drawReplayChart();
  }
  function drawReplayChart() {
    var box = el.querySelector('#ixRpChart'), seg = rSeg, S = rpl.segments[seg];
    Intel.skeleton(box, 1);
    return I.load('replay/' + seg + '.json').then(function (z) {
      var labels = z.weeks, bench = z.bench || [];
      var bands = z.call.map(function () { return 1; });
      var tIdx = {}; (S.turns || []).forEach(function (t) { tIdx[t.week] = t; });
      var marks = labels.map(function (w, i) { return tIdx[w] && bench[i] != null ? bench[i] : null; });
      var ds = [
        { type: 'bar', label: 'Call', data: bands, yAxisID: 'yb', backgroundColor: z.call.map(function (c) { return CALLCOL[c] || 'rgba(0,0,0,0)'; }), borderWidth: 0, barPercentage: 1, categoryPercentage: 1 },
        { type: 'line', label: 'Benchmark', data: bench, borderColor: '#e6edf3', borderWidth: 1.6, pointRadius: 0, spanGaps: 2, yAxisID: 'y' },
        { type: 'line', label: 'Turn', data: marks, showLine: false, yAxisID: 'y', pointRadius: 6,
          pointStyle: labels.map(function (w) { return tIdx[w] && tIdx[w].kind === 'peak' ? 'triangle' : 'triangle'; }),
          rotation: labels.map(function (w) { return tIdx[w] && tIdx[w].kind === 'peak' ? 180 : 0; }),
          pointBackgroundColor: labels.map(function (w) { var t = tIdx[w]; return t ? VCOL[t.verdict] : 'transparent'; }), pointBorderColor: '#0d1117' }
      ];
      I.chart(box, 'replay', { type: 'bar', data: { labels: labels, datasets: ds }, options: { ariaLabel: rLabel(seg) + ' replayed call vs benchmark',
        scales: { x: I.axis({ ticks: { color: '#7a8494', maxTicksLimit: 8, maxRotation: 0, callback: function (v) { return f.my(labels[v]); } } }),
                  y: I.axis({ type: 'logarithmic', min: Math.max(0.05, 0.85 * Math.min.apply(null, bench.filter(function (v) { return v != null && v > 0; }))), ticks: { color: '#7a8494', maxTicksLimit: 6, callback: function (v) { return f.num(v, 1) + '×'; } } }),
                  yb: { display: false, min: 0, max: 1 } } } },
        function (pts) {
          var i = pts[0].dataIndex, t = tIdx[labels[i]];
          var PHN = { '1': 'Buy zone', '0': 'Mid-cycle', '-1': 'Sell zone' }, fw = z.fwd52 || z.fwd26;
          var rows = [{ label: 'Call that week', color: '#e6edf3', valueText: z.call[i] || '—' }, { label: 'Cycle phase', color: '#e6edf3', valueText: z.phase ? PHN[String(z.phase[i])] : '—' }, { label: 'Timing (6m evidence)', color: '#e6edf3', valueText: f.signed(z.edge[i], 1) + ' pts' },
                      { label: 'Benchmark vs 5y median', color: '#e6edf3', valueText: bench[i] == null ? '—' : f.num(bench[i], 2) + '×' },
                      { label: z.fwd52 ? 'Next 12 months' : 'Next 6 months', color: fw[i] > 0 ? '#2bb7a3' : '#f0776b', valueText: fw[i] == null ? 'not known yet' : f.signed(fw[i], 0) + '%' }];
          if (t) rows.push({ label: (t.kind === 'trough' ? 'Bottom' : 'Top') + ' (' + t.verdict + ')', color: '#f2b84b', valueText: f.signed(t.move_pct, 0) + '% to ' + f.dmy(t.extreme) });
          return { title: 'Week ending ' + f.dmy(labels[i]), rows: rows };
        });
      var sc = S.scorecard || {};
      el.querySelector('#ixRpMeta').innerHTML = '<div class="ix-wave-meta">' + f.esc(rLabel(seg)) + ', replayed ' + f.dmy(S.first) + ' to ' + f.dmy(S.last) + '. How well the cycle phase lined up with the next 12 months (rank correlation): <b>' + f.signed(sc._corr, 2) + '</b> over ' + f.num(sc._weeks) + ' weeks (0 = no better than chance, 1 = perfect).</div>' + brokerRead(S.broker_read);
      I.table(el.querySelector('#ixRpTurns'), [
        { k: 'week', label: 'Turn', fmt: function (r) { return (r.kind === 'trough' ? '▲ Bottom ' : '▼ Top ') + f.dmy(r.week); } },
        { k: 'move_pct', label: 'Move after', tip: 'Move of the benchmark relative to its own 5-year median, from this turn to the next one', r: true, fmt: function (r) { return '<b class="' + (r.move_pct > 0 ? 'ix-c-softgreen' : 'ix-c-coral') + '">' + f.signed(r.move_pct, 0) + '%</b> <span class="ix-muted ix-small">to ' + f.my(r.extreme) + '</span>'; } },
        { k: 'verdict', label: 'Our call', fmt: function (r) { return '<b style="color:' + (VCOL[r.verdict] || 'inherit') + '">' + f.esc(r.verdict) + '</b>' + (r.lead_weeks != null && r.verdict === 'caught' ? ' <span class="ix-muted ix-small">' + f.plural(r.lead_weeks, 'week') + ' ahead</span>' : ''); } },
        { k: 'right_share_8w', label: 'Right-way weeks, 8w before', r: true, fmt: function (r) { return r.right_share_8w == null ? '—' : Math.round(r.right_share_8w) + '%'; } },
        { k: 'brokers', label: 'Brokers then (tone · outlook)', r: true, sort: function (r) { return r.brokers ? r.brokers.outlook_ma8 : -9; }, fmt: function (r) { var b = r.brokers; if (!b) return '<span class="ix-muted">—</span>'; return '<span style="color:' + f.toneColor(b.spot_ma8) + '">' + f.tone(b.spot_ma8) + '</span> · <span style="color:' + f.toneColor(b.outlook_ma8) + '">' + f.tone(b.outlook_ma8) + '</span>'; } }
      ], (S.turns || []).slice().reverse(), { limit: 10 });
    }).catch(function (e) { box.innerHTML = '<div class="ix-err">Replay unavailable: ' + f.esc(e.message) + '</div>'; });
  }

  /* ---------------- rulebook: book + desk rules, each backtested per segment ---------------- */
  var VCLS = { 'Supported': 'ix-c-softgreen', 'Contradicted': 'ix-c-coral', 'Mixed': 'ix-c-amber', 'Not proven': 'ix-c-slate', 'Not testable with site data': 'ix-c-slate' };
  function vbadge(v) { return '<span class="ix-badge ' + (VCLS[v] || 'ix-c-slate') + '">' + f.esc(v === 'Not testable with site data' ? 'No data to test' : v) + '</span>'; }
  function medEx(c) {
    var xs = Object.keys(c.by_segment || {}).map(function (k) { var t = (c.by_segment[k]['26w'] || {}); return t.excess == null ? null : c.direction * t.excess; }).filter(function (x) { return x != null; }).sort(function (a, b) { return a - b; });
    return xs.length ? xs[Math.floor(xs.length / 2)] : null;
  }
  function pc(v) { return v == null ? '—' : f.signed(v, 1) + '%'; }
  function ruleDrawer(c) {
    var rows = Object.keys(c.by_segment || {}).map(function (k) { var t = c.by_segment[k]; return { seg: k, t: t }; });
    var tbl = '<table class="ix-table"><thead><tr><th>Segment</th><th>Verdict</th><th class="r">Weeks · episodes</th><th class="r">6m after</th><th class="r">Typical</th><th class="r">Hit</th><th class="r">12m edge</th>' +
      (c.id === 'desk.dip_buy' ? '<th class="r">Robust</th>' : '') + '<th>On now</th></tr></thead><tbody>' +
      rows.map(function (r) {
        var a = r.t['26w'] || {}, b = r.t['52w'] || {}, rb2 = r.t.robust;
        return '<tr><td>' + f.esc(SEGL[r.seg] || ({ dry_bulk: 'Dry bulk', tanker: 'Tankers' })[r.seg] || r.seg) + '</td><td>' + vbadge(r.t.verdict) + '</td><td class="r">' + f.num(r.t.weeks) + ' · ' + f.num(r.t.episodes) + '</td>' +
          '<td class="r">' + pc(a.median) + '</td><td class="r ix-muted">' + pc(a.base) + '</td><td class="r">' + (a.hit == null ? '—' : Math.round(a.hit) + '%') + '</td><td class="r">' + (b.excess == null ? '—' : f.signed(c.direction * b.excess, 1)) + '</td>' +
          (c.id === 'desk.dip_buy' ? '<td class="r" title="Drawdown 20/30/40% × level cap 50/60/70: variants beating an average week">' + (rb2 && rb2.variants ? rb2.positive + '/' + rb2.variants : '—') + '</td>' : '') +
          '<td>' + (r.t.active_now ? '<b class="ix-c-amber">Yes</b>' : '<span class="ix-muted">no</span>') + '</td></tr>';
      }).join('') + '</tbody></table>';
    var ex = (c.examples || []).map(function (x) { return '<li>' + (x.herd ? '<span class="ix-badge ix-c-amber" title="The book describes what most owners do here; the implied call is the opposite">Crowd behaviour</span> ' : '') + f.esc(x.rule) + ' <span class="ix-small ix-muted">— ' + f.esc(x.book) + '</span>' + (x.why ? '<div class="ix-small ix-muted">' + f.esc(x.why) + '</div>' : '') + '</li>'; }).join('');
    I.drawer(c.headline,
      (c.rationale ? '<p style="line-height:1.5">' + f.esc(c.rationale) + '</p>' : '') +
      (ex ? '<div class="ix-lbl">How the books put it (paraphrased)</div><ul class="ix-rules">' + ex + '</ul>' : '') +
      '<div class="ix-lbl" style="margin-top:12px">Backtest by segment (benchmark move after the rule fired; last 52 weeks excluded)</div><div style="overflow:auto">' + tbl + '</div>' +
      '<p class="ix-small ix-muted" style="margin-top:8px;line-height:1.5">“6m after”: median benchmark move 26 weeks after signal weeks. “Typical”: median after any week. Hit: share of signal weeks that moved the way the rule says. ' +
      'Supported needs ≥3 separate episodes, ≥20 weeks, an edge of 5+ points the right way and a hit rate of 55%+. The 12m edge is signed so that positive means the rule was right.</p>');
  }
  function rulebook() {
    if (!rb || !(rb.rules || []).length) return '';
    var t = rb.totals || {};
    return '<div class="ix-section" id="ixRulebook"><div class="ix-h"><h3>The rulebook: which buy and sell rules actually worked</h3><span class="ix-meta">Rules from ' + f.plural((rb.books || []).length, 'reference book') +
      ' and the desk’s own contrarian playbook, each tested on every segment since 1999. Trailing percentiles only, so no hindsight.</span></div>' +
      '<div class="ix-statrow" style="margin-bottom:12px"><div class="ix-stat"><b>' + f.num(t.desk_rules) + '</b><span>desk rules</span></div>' +
      '<div class="ix-stat"><b>' + f.num(t.statements) + '</b><span>statements from the books</span></div>' +
      '<div class="ix-stat"><b>' + f.num(t.clusters) + '</b><span>distinct book rules</span></div>' +
      '<div class="ix-stat"><b>' + f.num(t.testable) + '</b><span>testable with site data</span></div>' +
      '<div class="ix-stat"><b class="ix-c-softgreen">' + f.num(t.supported) + '</b><span>supported</span></div>' +
      '<div class="ix-stat"><b class="ix-c-coral">' + f.num(t.contradicted) + '</b><span>contradicted</span></div></div>' +
      '<div id="ixRules"></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>Your buying dates, checked</h3><span class="ix-meta">What the Cycle Score said at each low you bought, which rules were switched on, and what the benchmark did next.</span></div><div id="ixCases"></div></div></div>';
  }
  function drawRulebook() {
    if (!rb || !el.querySelector('#ixRules')) return;
    var rules = rb.rules.slice();
    I.table(el.querySelector('#ixRules'), [
      { k: 'headline', label: 'Rule', cls: 'ix-wrap', fmt: function (r) { return f.esc(r.headline); } },
      { k: 'src', label: 'Source', sort: function (r) { return r.kind === 'desk' ? 99 : r.books; }, fmt: function (r) { return r.kind === 'desk' ? '<span class="ix-c-cobalt">Desk rule</span>' : f.plural(r.books, 'book') + ' <span class="ix-muted ix-small">' + f.plural(r.statements, 'statement') + '</span>'; } },
      { k: 'verdict', label: 'Data says', sort: function (r) { return { Supported: 4, Mixed: 3, 'Not proven': 2, Contradicted: 1 }[r.verdict] || 0; }, fmt: function (r) { return vbadge(r.verdict); } },
      { k: 'score', label: 'Segments ✓ / ✗', r: true, sort: function (r) { return (r.summary || {}).supported - (r.summary || {}).contradicted; }, fmt: function (r) { var s = r.summary || {}; return s.segments ? '<span class="ix-c-softgreen">' + s.supported + '</span> / <span class="ix-c-coral">' + s.contradicted + '</span> <span class="ix-muted ix-small">of ' + s.segments + '</span>' : '—'; } },
      { k: 'edge', label: 'Median edge, 6m', r: true, tip: 'Median across segments of the rule-direction excess over an average week', sort: medEx, fmt: function (r) { var m = medEx(r); return m == null ? '—' : '<b class="' + (m > 0 ? 'ix-c-softgreen' : 'ix-c-coral') + '">' + f.signed(m, 1) + '</b>'; } },
      { k: 'on', label: 'On now', cls: 'ix-wrap', sort: function (r) { return (r.active_now || []).length; }, fmt: function (r) { return (r.active_now || []).length ? '<b class="ix-c-amber">' + r.active_now.map(function (s) { return f.esc(SEGL[s] || ({ dry_bulk: 'Dry bulk', tanker: 'Tankers' })[s] || s); }).join(', ') + '</b>' : '<span class="ix-muted">—</span>'; } }
    ], rules, { limit: 12, onRow: ruleDrawer });
    I.table(el.querySelector('#ixCases'), [
      { k: 'week', label: 'Week', fmt: function (r) { var c = String(r.case || '').replace(/^[A-Z][a-z]{2,8} \d{4} /, ''); return f.dmy(r.week) + (c ? ' <span class="ix-muted ix-small">' + f.esc(c) + '</span>' : ''); } },
      { k: 'label', label: 'Segment' },
      { k: 'score', label: 'Score then', r: true, fmt: function (r) { return f.num(r.score, 0); } },
      { k: 'rate_level', label: 'Earnings pctile', r: true, tip: 'Benchmark vs its own last 5 years (0-100)', fmt: function (r) { return r.rate_level == null ? '—' : f.num(r.rate_level, 0); } },
      { k: 'rules_on', label: 'Rules on', cls: 'ix-wrap', sort: function (r) { return (r.rules_on || []).length; }, fmt: function (r) {
        var on = (r.rules_on || []).filter(function (id) { return id.indexOf('desk.') === 0; });
        var names = { 'desk.dip_buy': 'Buy the dip', 'desk.falling_knife': 'Falling knife', 'desk.q1_seasonal': 'Q1 seasonal', 'desk.deep_discount': 'Deep discount' };
        var bk = (r.rules_on || []).length - on.length;
        return (on.map(function (x) { return '<span class="ix-badge ' + (x === 'desk.falling_knife' ? 'ix-c-coral' : 'ix-c-softgreen') + '">' + names[x] + '</span>'; }).join(' ') || '<span class="ix-muted">no desk rule</span>') + (bk ? ' <span class="ix-small ix-muted">+' + f.plural(bk, 'book rule') + '</span>' : '');
      } },
      { k: 'fwd_26w', label: '+6 months', r: true, fmt: function (r) { return r.fwd_26w == null ? '—' : '<b class="' + (r.fwd_26w > 0 ? 'ix-c-softgreen' : 'ix-c-coral') + '">' + pc(r.fwd_26w) + '</b>'; } },
      { k: 'fwd_52w', label: '+12 months', r: true, fmt: function (r) { return r.fwd_52w == null ? '—' : '<b class="' + (r.fwd_52w > 0 ? 'ix-c-softgreen' : 'ix-c-coral') + '">' + pc(r.fwd_52w) + '</b>'; } }
    ], rb.cases || [], { limit: 12 });
  }

  function leadLag() {
    var ll = data.lead_lag || {}, rows = [];
    Object.keys(ll).forEach(function (s) { ll[s].forEach(function (r) { rows.push({ seg: SEGL[s] || s, desk: r.desk, lag: r.best_lag, corr: r.best_corr, read: r.read }); }); });
    I.table(el.querySelector('#ixLead'), [
      { k: 'seg', label: 'Segment' }, { k: 'desk', label: 'Desk' },
      { k: 'lag', label: 'Best lag (weeks)', r: true, tip: 'Negative: desk moves before consensus', fmt: function (r) { return f.signed(r.lag, 0); } },
      { k: 'corr', label: 'Correlation', r: true, fmt: function (r) { return f.num(r.corr, 2); } },
      { k: 'read', label: 'Read' }
    ], rows, { sortKey: 'lag', sortDir: 1, limit: 12 });
  }

  function forecasts() {
    var fc = data.forecasts || {}, c = fc.counts || {};
    var dir = function (d) { return d === 'up' ? '↑ up' : d === 'down' ? '↓ down' : '→ flat'; };
    var recent = (fc.recent_resolved || []).map(function (r) {
      return '<div class="ix-alert"><span class="ix-sev ' + (r.hit ? 'ix-c-teal' : 'ix-c-coral') + '" style="background:' + (r.hit ? 'rgba(43,183,163,.12)' : 'rgba(240,119,107,.12)') + '">' + (r.hit ? 'Hit' : 'Miss') + '</span>' +
        '<div><b>' + f.esc(r.desk) + ' · ' + f.esc(r.segment_label) + '</b> <span class="ix-small ix-muted">' + f.dmy(r.published) + ' · called ' + dir(r.direction) + ', went ' + dir(r.actual) + ' over ' + r.horizon_days + ' days</span>' +
        '<p>' + f.esc(r.quote) + '</p><p class="ix-q">Benchmark: ' + f.esc(r.benchmark) + '</p></div></div>';
    }).join('');
    var open = (fc.open_calls || []).filter(function (r) { return r.status === 'open'; }).map(function (r) {
      return '<div class="ix-alert"><span class="ix-sev ix-sev-info">Open</span><div><b>' + f.esc(r.desk) + ' · ' + f.esc(r.segment_label) + ' ' + dir(r.direction) + '</b> <span class="ix-small ix-muted">' + f.dmy(r.published) + '</span><p>' + f.esc(r.quote) + '</p></div></div>';
    }).join('');
    return '<div class="ix-statrow" style="margin-bottom:14px">' +
      '<div class="ix-stat"><b>' + f.num(c.claims) + '</b><span>forward-looking claims extracted</span></div>' +
      '<div class="ix-stat"><b>' + f.num(c.scored) + '</b><span>scored against a benchmark</span></div>' +
      '<div class="ix-stat"><b>' + f.num(c.open) + '</b><span>still inside their horizon</span></div>' +
      '<div class="ix-stat"><b>' + f.num(c.unresolved) + '</b><span>unscorable (no horizon or benchmark)</span></div></div>' +
      '<div id="ixFcTable"></div>' +
      '<div class="ix-row"><div class="ix-card"><span class="ix-lbl">Recently resolved</span><div style="margin-top:10px;max-height:520px;overflow:auto">' + (recent || '<div class="ix-empty">None yet.</div>') + '</div></div>' +
      '<div class="ix-card"><span class="ix-lbl">Open calls</span><div style="margin-top:10px;max-height:520px;overflow:auto">' + (open || '<div class="ix-empty">No open calls.</div>') + '</div></div></div>';
  }

  function draw() {
    var t = data.tone;
    var segs = [];
    (t.by_desk_segment || []).forEach(function (r) { if (segs.indexOf(r.segment_label) < 0) segs.push(r.segment_label); });
    el.innerHTML = replaySection() + rulebook() +
      '<div class="ix-section"><div class="ix-h"><h3>Does broker tone call the next move?</h3><span class="ix-meta">' + f.plural(t.n_calls, 'directional statement') + ' since ' + f.my(t.first) + '. A call is a hit when the benchmark moves the way the tone pointed. Coin-flip baseline: 50%.</span></div></div>' +
      '<div class="ix-controls"><span>Horizon ' + ['1w', '4w', '8w'].map(function (h) { return '<button class="ix-seg" data-hz="' + h + '" aria-pressed="' + (hz === h) + '">' + h.replace('w', ' week' + (h === '1w' ? '' : 's')) + '</button>'; }).join('') + '</span>' +
      '<span class="ix-small">Dot: hit rate · whisker: 95% interval · dashed: 50%. <span class="ix-c-teal">Green</span> = reliably better than chance.</span></div>' +
      '<div id="ixDesk"></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>By desk and segment</h3><span class="ix-meta"><label>Segment <select class="ix-select" id="ixSegF"><option value="">All</option>' + segs.map(function (s) { return '<option' + (s === segFilter ? ' selected' : '') + '>' + f.esc(s) + '</option>'; }).join('') + '</select></label></span></div><div id="ixDeskSeg"></div></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>When a desk is at its loudest</h3><span class="ix-meta">Statements at ±4 or beyond only. Loud calls are where an edge, or a contrarian signal, should show up first.</span></div><div id="ixExtreme"></div></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>When brokers were unusually bullish or bearish</h3><span class="ix-meta">Average benchmark move over the next 12 weeks after the broker consensus left its normal range (top or bottom 10% of its own history up to then).</span></div><div id="ixCons"></div></div>' +
      '<div class="ix-section ix-q"><div class="ix-h"><h3>Who moves first</h3><span class="ix-meta">Cross-correlation of each desk’s tone with the consensus, −4 to +4 weeks.</span></div><div id="ixLead"></div></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>Explicit forecasts</h3><span class="ix-meta">Calls with a stated direction and horizon, scored against the segment benchmark. Through ' + f.dmy(data.forecasts && data.forecasts.kb_through) + '.</span></div>' + forecasts() + '</div>' +
      '<p class="ix-note">Entry price: ' + f.esc(data.method.entry) + '. Baseline: ' + f.esc(data.method.baseline) + '. Ranges are 95% confidence intervals. Past hit rates do not guarantee future accuracy.</p>';
    el.querySelectorAll('[data-hz]').forEach(function (b) { b.addEventListener('click', function () { hz = b.dataset.hz; el.querySelectorAll('[data-hz]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); drawTables(); }); });
    el.querySelector('#ixSegF').addEventListener('change', function (e) { segFilter = e.target.value; drawTables(); });
    drawTables(); consensusTable(); leadLag(); drawReplay(); drawRulebook();
    I.table(el.querySelector('#ixFcTable'), [
      { k: 'desk', label: 'Desk' }, { k: 'segment_label', label: 'Segment' },
      { k: 'n', label: 'Scored', r: true }, { k: 'hits', label: 'Hits', r: true },
      { k: 'hit_rate', label: 'Hit rate', r: true, fmt: function (r) { return '<b style="color:var(--text-bright)">' + f.rate(r.hit_rate) + '</b>'; } },
      { k: 'ci', label: '95% interval vs 50%', nosort: true, fmt: function (r) { return ciBar(r); } }
    ], (data.forecasts || {}).table || [], { sortKey: 'n', limit: 12 });
  }

  I.views.track = {
    render: function (root) {
      el = root;
      return Promise.all([I.load('track_record.json'), I.load('rulebook.json').catch(function () { return null; }), I.load('replay.json').catch(function () { return null; })]).then(function (r) { data = r[0]; rb = r[1]; rpl = r[2]; draw(); });
    }
  };
})();
