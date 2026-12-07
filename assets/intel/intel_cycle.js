/* Cycle & Turning Points: score hero, pillar attribution, what-if simulator,
 * score history with zone bands, cycle compass, historical analogues, playbook. */
(function () {
  'use strict';
  var I = window.Intel, f = I.fmt;
  var PILLARS = [
    { k: 'rate_level', label: 'Rate level', w: 0.15, tip: 'Benchmark earnings vs their own history' },
    { k: 'spot_momentum', label: 'Spot momentum', w: 0.125, tip: '4- and 12-week rate change, percentile-ranked' },
    { k: 'term_structure', label: 'Term structure & basis', w: 0.125, tip: 'Period rates and FFA curve vs spot' },
    { k: 'asset_values', label: 'Asset values', w: 0.15, tip: 'Secondhand and newbuild prices' },
    { k: 'supply', label: 'Fleet supply', w: 0.15, tip: 'Orderbook and deliveries. No fleet history in the data yet, so it is not scored' },
    { k: 'demand_flow', label: 'Demand & restocking', w: 0.125, tip: 'Cargo flows and port inventories' },
    { k: 'positioning', label: 'Positioning', w: 0.075, tip: 'FFA open interest and ETF flows' }
  ];
  var GROUPS = [
    { label: 'Sectors', segs: ['dry_bulk', 'tanker', 'gas'] },
    { label: 'Dry bulk', segs: ['capesize', 'panamax', 'supramax', 'handysize'] },
    { label: 'Tankers', segs: ['vlcc', 'suezmax', 'aframax', 'mr_clean'] },
    { label: 'Gas & box', segs: ['lng', 'vlgc', 'container'] }
  ];
  var BANDS = [[0, 20, 'teal'], [20, 40, 'softgreen'], [40, 60, 'slate'], [60, 80, 'amber'], [80, 100, 'coral']];
  var data = null, seg = null, el = null, range = 260, sim = {}, showTone = true;

  var zoneBands = {
    id: 'ixZoneBands',
    beforeDatasetsDraw: function (chart) {
      var y = chart.scales.y, a = chart.chartArea, ctx = chart.ctx;
      if (!y || !a) return;
      ctx.save();
      BANDS.forEach(function (b) {
        var top = y.getPixelForValue(b[1]), bot = y.getPixelForValue(b[0]);
        ctx.fillStyle = I.COLOR_HEX[b[2]] + '12';
        ctx.fillRect(a.left, top, a.right - a.left, bot - top);
      });
      ctx.restore();
    }
  };

  function hardFrom(p) {
    var s = 0, w = 0;
    PILLARS.forEach(function (x) { if (p[x.k] != null) { s += p[x.k] * x.w; w += x.w; } });
    return w ? s / w : null;
  }
  function scoreFrom(p) {
    var h = hardFrom(p);
    if (h == null) return null;
    return p.broker_sentiment != null ? 0.9 * h + 0.1 * p.broker_sentiment : h;
  }
  function zoneOf(s) { return s >= 80 ? 'Overheated' : s >= 61 ? 'Firm' : s >= 40 ? 'Neutral' : s >= 21 ? 'Soft' : 'Distress'; }

  function picker() {
    var h = '<div class="ix-segpills" role="group" aria-label="Segment">';
    GROUPS.forEach(function (g) {
      h += '<div class="grp"><span>' + g.label + '</span>';
      g.segs.forEach(function (k) {
        var s = data.segments[k]; if (!s) return;
        h += '<button class="ix-seg" style="border-radius:5px" data-seg="' + k + '" aria-pressed="' + (k === seg) + '">' + f.esc(s.label) +
          ' <span class="ix-c-' + (I.ZONE_COLOR[s.zone] || 'slate') + '">' + f.num(s.score) + '</span></button>';
      });
      h += '</div>';
    });
    return h + '</div>';
  }

  function pillarRows(s) {
    var active = PILLARS.filter(function (p) { return s.pillars[p.k] != null; });
    var wsum = active.reduce(function (a, p) { return a + p.w; }, 0);
    var h = PILLARS.map(function (p) {
      var v = s.pillars[p.k];
      var eff = v == null ? 0 : p.w / wsum * (s.pillars.broker_sentiment != null ? 0.9 : 1);
      return '<div class="ix-bar-row" title="' + f.esc(p.tip) + '"><span>' + p.label + ' <span class="ix-muted ix-q">' + Math.round(eff * 100) + '%</span></span>' +
        (v == null ? '<span class="ix-small ix-muted">No data — weight redistributed</span><span class="v ix-muted">—</span>'
          : '<div class="ix-pct-bar"><div class="fill" style="width:' + v + '%;background:' + I.COLOR_HEX[I.ZONE_COLOR[zoneOf(v)]] + '"></div><div class="half"></div></div><span class="v">' + f.ordinal(Math.max(1, Math.min(99, v))) + '</span>') + '</div>';
    }).join('');
    var b = s.pillars.broker_sentiment;
    h += '<div class="ix-bar-row" title="Desk-adjusted broker tone (8-week average) as a percentile of its own 5-year history"><span>Broker tone <span class="ix-muted ix-q">' + (b == null ? '0' : '10') + '%</span></span>' +
      (b == null ? '<span class="ix-small ix-muted">Too few statements in the last 4 weeks</span><span class="v ix-muted">—</span>'
        : '<div class="ix-pct-bar"><div class="fill" style="width:' + b + '%;background:' + I.COLOR_HEX.cobalt + '"></div><div class="half"></div></div><span class="v">' + f.ordinal(Math.max(1, Math.min(99, b))) + '</span>') + '</div>';
    return h;
  }

  function simulator(s) {
    var base = scoreFrom(s.pillars);
    var rows = PILLARS.concat([{ k: 'broker_sentiment', label: 'Broker tone' }]).filter(function (p) { return s.pillars[p.k] != null; });
    return '<div class="ix-card ix-q" id="ixSim"><div class="ix-card-hd"><span class="ix-lbl">What-if simulator</span><button class="ix-link" data-reset>Reset</button></div>' +
      '<p class="ix-note" style="margin-top:6px">Move a pillar to see how far the score would shift. Starts from this week’s values.</p>' +
      rows.map(function (p) {
        return '<div class="ix-bar-row"><label for="ixSim_' + p.k + '">' + p.label + '</label><input type="range" min="1" max="99" step="1" id="ixSim_' + p.k + '" data-k="' + p.k + '" value="' + Math.round(s.pillars[p.k]) + '"><span class="v" data-v="' + p.k + '">' + Math.round(s.pillars[p.k]) + '</span></div>';
      }).join('') +
      '<div class="ix-kv" style="margin-top:8px;font-size:14px"><span>Simulated score</span><b id="ixSimOut" style="color:var(--text-bright)">' + f.num(s.score) + '</b></div>' +
      '<div class="ix-small ix-muted" id="ixSimZone">Zone: ' + f.esc(s.zone) + '</div><div class="ix-note">Shows the Cycle Score and its zone only. The buy/sell call also uses where earnings sit in their own history, so a zone change alone does not change the call.</div></div>';
    // (base is captured in wireSim)
  }
  function wireSim(s) {
    var box = el.querySelector('#ixSim'); if (!box) return;
    var base = scoreFrom(s.pillars);
    function upd() {
      var p = {}; for (var k in s.pillars) p[k] = s.pillars[k];
      box.querySelectorAll('input[type=range]').forEach(function (r) { p[r.dataset.k] = Number(r.value); box.querySelector('[data-v="' + r.dataset.k + '"]').textContent = r.value; });
      var out = s.score + (scoreFrom(p) - base);
      out = Math.max(0, Math.min(100, out));
      var z = zoneOf(out);
      box.querySelector('#ixSimOut').innerHTML = f.num(out) + ' <span class="ix-small ix-muted">(' + f.signed(out - s.score, 1) + ')</span>';
      box.querySelector('#ixSimZone').innerHTML = 'Zone: <span class="ix-c-' + I.ZONE_COLOR[z] + '">' + z + '</span>';
    }
    box.querySelectorAll('input[type=range]').forEach(function (r) { r.addEventListener('input', upd); });
    box.querySelector('[data-reset]').addEventListener('click', function () {
      box.querySelectorAll('input[type=range]').forEach(function (r) { r.value = Math.round(s.pillars[r.dataset.k]); }); upd();
    });
  }

  function heroFlags(s) {
    var out = [];
    if (s.peak_risk) out.push('<span class="ix-badge ix-c-coral" title="Levels high while momentum fades">Peak risk</span>');
    if (s.trough_watch) out.push('<span class="ix-badge ix-c-teal" title="Levels low while momentum turns up">Trough watch</span>');
    if (s.divergence_weeks >= 3) out.push('<span class="ix-badge ix-c-amber" title="Broker tone has disagreed with hard data for several weeks">Divergence ' + s.divergence_weeks + 'w</span>');
    return out.join(' ');
  }

  function regimeLine(s) {
    var r = (s.regimes || [])[s.regimes.length - 1];
    if (!r) return '';
    var txt = 'Cycle Score zone: <b class="ix-c-' + I.ZONE_COLOR[r.zone] + '">' + r.zone + '</b> since ' + f.dmy(r.start) + ' (' + f.plural(r.weeks, 'week') + ')';
    if (r.zone !== s.zone) txt += '. This week reads <b>' + s.zone + '</b>; a zone change is confirmed after 3 weeks.';
    var ph = s.phase, PW = { 'Accumulate': 'ix-c-softgreen', 'Hold': '', 'Sell into strength': 'ix-c-coral' };
    var pl = '';
    if (ph) {
      pl = '<div class="ix-small" style="margin-top:4px" title="Buy near the lows, sell near the highs: cycle heat = average of the Cycle Score and where earnings sit in their own history. Buy zone at 35 or below (until 50), sell zone at 75 or above (until 65). Also sell when earnings are in the top 5% of the last 10 years. A phase lasts at least 13 weeks.">Cycle phase (sets the buy/sell call): <b class="' + (PW[ph.phase] || '') + '">' + f.esc(ph.phase) + '</b> since ' + f.dmy(ph.since) + (ph.reason ? ' (' + f.esc(ph.reason) + ')' : '') + ' · heat now ' + f.num(ph.heat, 0) +
        ((ph.changes || []).length > 1 ? '<br><span class="ix-muted">Recent phase changes: ' + ph.changes.slice(-6).reverse().map(function (c) { return f.my(c.week) + ' ' + f.esc(c.phase); }).join(' · ') + '</span>' : '') + '</div>';
    }
    return '<div class="ix-small" style="margin-top:8px">' + txt + '</div>' + pl + I.momentumLine(s.momentum);
  }

  function analogueTable(s, rateLabel) {
    if (!s.analogues || !s.analogues.length) {
      if (['dry_bulk', 'tanker', 'gas'].indexOf(seg) >= 0) return '<div class="ix-empty">Analogues need a single benchmark rate, so they are shown per segment. Pick a segment above (e.g. ' + ({ dry_bulk: 'Capesize', tanker: 'VLCC', gas: 'VLGC' })[seg] + ').</div>';
      return '<div class="ix-empty">No close historical match with at least five years of history on the same pillars.</div>';
    }
    var h = '<div class="ix-table-wrap"><table class="ix-table"><thead><tr><th>Week</th><th class="r">Score then</th><th class="r ix-q" title="Distance across the pillars compared; lower is closer">Distance</th><th class="r">+4w</th><th class="r">+12w</th><th class="r">+26w</th></tr></thead><tbody>';
    s.analogues.forEach(function (a) {
      var c = function (v) { return '<span class="' + (v > 0 ? 'ix-c-softgreen' : v < 0 ? 'ix-c-coral' : '') + '">' + f.pct(v) + '</span>'; };
      h += '<tr><td>' + f.dmy(a.week) + '</td><td class="r">' + f.num(a.score_then) + '</td><td class="r ix-q">' + f.num(a.distance, 1) + '</td><td class="r">' + c(a.fwd_rate_pct['4w']) + '</td><td class="r">' + c(a.fwd_rate_pct['12w']) + '</td><td class="r">' + c(a.fwd_rate_pct['26w']) + '</td></tr>';
    });
    h += '</tbody></table></div>';
    s.analogues.filter(function (a) { return a.quote; }).slice(0, 2).forEach(function (a) {
      h += '<blockquote class="ix-quote">' + f.esc(a.quote.text) + '<cite>' + f.esc(a.quote.desk) + ', ' + f.dmy(a.quote.date) + ' (analogue week ' + f.dmy(a.week) + ')</cite></blockquote>';
    });
    var avg12 = s.analogues.map(function (a) { return a.fwd_rate_pct['12w']; }).filter(function (v) { return v != null; });
    var m = avg12.length ? avg12.reduce(function (a, b) { return a + b; }, 0) / avg12.length : null;
    h += '<div class="ix-note">Benchmark move after each matching week' + (rateLabel ? ' (' + f.esc(rateLabel) + ')' : '') + '. ' +
      (m != null ? 'Average 12-week move across matches: <b>' + f.pct(m) + '</b>. ' : '') + 'Compared on: ' + f.esc((s.analogues[0].pillars_compared || []).join(', ')) + '. Matches are at least 26 weeks apart.</div>';
    return h;
  }

  function historyChart(s) {
    var H = s.history, n = H.weeks.length, from = range ? Math.max(0, n - range) : 0;
    var labels = H.weeks.slice(from);
    var ds = [{ label: 'Cycle Score', data: H.score.slice(from), borderColor: '#e6edf3', borderWidth: 2, pointRadius: 0, tension: 0.15, spanGaps: 2 }];
    if (I.state.mode === 'quant') {
      ds.push({ label: 'Hard data', data: H.hard.slice(from), borderColor: I.COLOR_HEX.cobalt, borderWidth: 1.2, pointRadius: 0, borderDash: [4, 3], spanGaps: 2 });
      if (H.qual.some(function (v) { return v != null; })) ds.push({ label: 'Broker tone (pct)', data: showTone ? H.qual.slice(from) : [], borderColor: 'rgba(227,179,65,0.55)', borderWidth: 1, pointRadius: 0, spanGaps: false });
    }
    I.chart(el.querySelector('#ixHist'), 'cyc_hist', {
      type: 'line', data: { labels: labels, datasets: ds }, plugins: [zoneBands],
      options: {
        ariaLabel: s.label + ' Cycle Score history',
        scales: {
          x: I.axis({ ticks: { color: '#7a8494', maxTicksLimit: 8, maxRotation: 0, callback: function (v) { return f.my(labels[v]); }, font: { size: 11 } } }),
          y: I.axis({ min: 0, max: 100, ticks: { stepSize: 20, color: '#7a8494', font: { size: 11 } } })
        }
      }
    }, function (pts) {
      var w = labels[pts[0].dataIndex];
      var sc = pts.filter(function (p) { return p.datasetIndex === 0; })[0];
      return {
        title: 'Week ending ' + f.dmy(w), subtitle: sc && sc.raw != null ? zoneOf(sc.raw) : '',
        rows: pts.filter(function (p) { return p.raw != null; }).map(function (p) { return { label: p.dataset.label, color: p.dataset.borderColor, valueText: f.num(p.raw, 1) }; })
      };
    });
  }

  function compassChart(s) {
    var tr = s.compass_trail || [];
    var box = el.querySelector('#ixCompass');
    if (!box) return;
    if (!tr.length) { box.innerHTML = '<div class="ix-empty">Not enough data.</div>'; return; }
    var quad = {
      id: 'ixQuad', beforeDatasetsDraw: function (c) {
        var x = c.scales.x, y = c.scales.y, ctx = c.ctx, a = c.chartArea;
        ctx.save(); ctx.strokeStyle = '#33415a'; ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(x.getPixelForValue(50), a.top); ctx.lineTo(x.getPixelForValue(50), a.bottom);
        ctx.moveTo(a.left, y.getPixelForValue(50)); ctx.lineTo(a.right, y.getPixelForValue(50)); ctx.stroke();
        ctx.setLineDash([]); ctx.fillStyle = '#5b6678'; ctx.font = '11px IBM Plex Sans';
        ctx.textAlign = 'left'; ctx.fillText('Recovery', a.left + 6, a.top + 14); ctx.fillText('Contraction', a.left + 6, a.bottom - 6);
        ctx.textAlign = 'right'; ctx.fillText('Expansion', a.right - 6, a.top + 14); ctx.fillText('Late cycle', a.right - 6, a.bottom - 6);
        ctx.restore();
      }
    };
    I.chart(box, 'cyc_compass', {
      type: 'scatter',
      data: { datasets: [{ label: 'Trail', data: tr.map(function (p) { return { x: p.level, y: p.momentum, w: p.week, s: p.score }; }), showLine: true, borderColor: '#4a5a78', borderWidth: 1,
        pointRadius: tr.map(function (_, i) { return i === tr.length - 1 ? 6 : 3; }),
        pointBackgroundColor: tr.map(function (_, i) { return i === tr.length - 1 ? '#e6edf3' : '#4a5a78'; }), pointBorderWidth: 0 }] },
      plugins: [quad],
      options: { ariaLabel: 'Cycle compass', interaction: { mode: 'nearest', intersect: true },
        scales: { x: I.axis({ min: 0, max: 100, title: { display: true, text: 'Rate level (percentile)', color: '#7a8494', font: { size: 11 } } }),
          y: I.axis({ min: 0, max: 100, title: { display: true, text: 'Spot momentum (percentile)', color: '#7a8494', font: { size: 11 } } }) } }
    }, function (pts) {
      var r = pts[0].raw;
      return { title: 'Week ending ' + f.dmy(r.w), rows: [{ label: 'Level', color: '#4a5a78', valueText: f.num(r.x, 1) }, { label: 'Momentum', color: '#4a5a78', valueText: f.num(r.y, 1) }, { label: 'Score', color: '#e6edf3', valueText: f.num(r.s, 1) }] };
    });
  }

  var CALL_CLS = { 'BUY': 'ix-c-softgreen', 'LEAN BUY': 'ix-c-softgreen', 'HOLD': 'ix-c-slate', 'LEAN AVOID': 'ix-c-amber', 'SELL / AVOID': 'ix-c-coral' };
  var calls = {};
  function playCard(s) {
    var d = calls['buy-' + seg];
    if (!d) {
      return '<div class="ix-card"><span class="ix-lbl">Playbook for this zone</span>' +
        (s.playbook || []).map(function (p) { return '<div style="margin-top:10px"><b style="color:var(--text-bright);font-size:12.5px">' + f.esc(p.area) + '</b><div class="ix-small" style="line-height:1.5">' + f.esc(p.text) + '</div></div>'; }).join('') +
        '<div class="ix-note">Generic guidance for the zone, not a recommendation for any specific position.</div></div>';
    }
    var li = function (xs) { return '<ul style="margin:4px 0 0;padding-left:18px">' + (xs || []).map(function (x) { return '<li class="ix-small" style="line-height:1.5;margin:3px 0">' + f.esc(x) + '</li>'; }).join('') + '</ul>'; };
    return '<div class="ix-card"><div class="ix-card-hd"><span class="ix-lbl">What to do now</span><b class="' + (CALL_CLS[d.action] || '') + '">' + f.esc(d.action) + '</b></div>' +
      '<p class="ix-small" style="line-height:1.5;margin-top:8px">' + f.esc(d.verdict) + '</p>' +
      '<div style="margin-top:8px"><b class="ix-c-softgreen" style="font-size:12.5px">Do</b>' + li(d['do']) + '</div>' +
      '<div style="margin-top:8px"><b class="ix-c-coral" style="font-size:12.5px">Don’t</b>' + li(d.dont) + '</div>' +
      (d.record ? '<p class="ix-small" style="line-height:1.5;margin-top:8px"><b class="' + (d.record.reliable ? 'ix-c-softgreen' : 'ix-c-amber') + '">' + (d.record.reliable ? 'Track record holds here' : 'Weak track record here') + ':</b> past ' + f.esc(d.record.call) + ' calls, replayed week by week, were right ' + Math.round(d.record.right_pct) + '% of the time over 12 months (' + f.num(d.record.weeks) + ' weeks).</p>' : '') +
      '<div class="ix-note">' + (d.phase ? 'Cycle phase: ' + f.esc(d.phase.phase) + ' since ' + f.my(d.phase.since) + ' · ' : '') + 'look-alike weeks ' + f.signed(d.edge, 1) + ' pts vs an average week over 6 months · ' + f.esc(d.confidence).toLowerCase() + ' confidence. <button class="ix-link" data-call="' + f.esc(d.id) + '">Full evidence →</button></div></div>';
  }
  function callBias(s) {
    var d = calls['buy-' + seg];
    if (!d) return '<div class="ix-bias" style="margin-top:10px">Stance: <b class="ix-c-' + (I.ZONE_COLOR[s.zone] || 'slate') + '">' + f.esc(s.bias) + '</b></div>';
    return '<button class="ix-call" data-call="' + f.esc(d.id) + '" title="Open the buy-or-sell evidence">Buy or sell: <b class="' + (CALL_CLS[d.action] || '') + '">' + f.esc(d.action) + '</b> <span class="ix-small ix-muted" title="The cycle phase sets the call. Look-alikes: benchmark move over the next 6 months after past weeks like this one, vs an average week (context only).">' + (s.phase ? f.esc(s.phase.phase) + ' since ' + f.my(s.phase.since) + (s.phase.reason ? ' (' + f.esc(s.phase.reason) + ')' : '') + ' · ' : '') + 'look-alikes ' + f.signed(d.edge, 0) + ' pts vs normal · ' + f.esc(d.confidence).toLowerCase() + ' confidence</span></button>';
  }

  function draw() {
    var s = data.segments[seg];
    var rateLabel = (data.rate_labels || {})[seg];
    var qualTxt = s.qual == null ? '—' : f.num(s.qual);
    el.innerHTML = picker() +
      '<div class="ix-card"><div class="ix-hero"><div>' +
      '<div class="ix-lbl">' + f.esc(s.label) + ' Cycle Score</div>' +
      '<div class="big" style="margin-top:6px">' + f.num(s.score) + '<small>/100</small></div>' +
      '<div style="margin-top:10px;display:flex;gap:6px;flex-wrap:wrap">' + I.zoneBadge(s.zone) + heroFlags(s) + '</div>' +
      callBias(s) +
      '<div class="ix-kv" style="margin-top:12px"><span>4-week change</span><b>' + f.signed(s.chg_4w, 1) + '</b></div>' +
      '<div class="ix-kv"><span title="90% of the score">Hard data</span><b>' + f.num(s.hard) + '</b></div>' +
      '<div class="ix-kv"><span title="10% of the score">Broker tone</span><b>' + qualTxt + '</b></div>' +
      '<div class="ix-kv ix-q"><span title="Broker tone percentile minus hard-data score">Tone minus data</span><b>' + f.signed(s.divergence, 1) + '</b></div>' +
      '<div class="ix-kv ix-q"><span title="Share of past weeks with this pillar mix that preceded a peak rather than a trough">Peak vs trough odds</span><b>' + f.rate(s.p_peak) + ' / ' + f.rate(s.p_trough) + '</b></div>' +
      '<div class="ix-kv ix-q"><span>Pillars scored</span><b>' + s.pillars_active + ' of ' + s.pillars_total + '</b></div>' +
      '</div><div><p class="ix-attr">' + f.esc(s.attribution) + '</p>' + regimeLine(s) +
      '<div style="margin-top:14px">' + pillarRows(s) + '</div></div></div></div>' +
      '<div class="ix-row"><div class="ix-card"><div class="ix-card-hd"><span class="ix-lbl">Score history</span><div>' +
      [[104, '2y'], [260, '5y'], [0, '10y']].map(function (r) { return '<button class="ix-seg" data-range="' + r[0] + '" aria-pressed="' + (range === r[0]) + '">' + r[1] + '</button>'; }).join('') +
      '<label class="ix-small ix-q" style="margin-left:10px"><input type="checkbox" data-tone' + (showTone ? ' checked' : '') + '> Broker tone line</label>' +
      '</div></div><div class="ix-chart ix-chart-md" id="ixHist" style="margin-top:10px"></div>' +
      '<div class="ix-note">Shaded bands: Distress 0–20, Soft 21–39, Neutral 40–60, Firm 61–79, Overheated 80–100.<span class="ix-q"> White: Cycle Score. Dashed blue: hard market data only. Amber: broker tone as a percentile of its own history.</span></div></div>' +
      playCard(s) + '</div>' +
      '<div class="ix-row"><div class="ix-card"><span class="ix-lbl">Historical analogues</span><div style="margin-top:10px">' + analogueTable(s, rateLabel) + '</div></div>' +
      '<div class="ix-card ix-q"><span class="ix-lbl">Cycle compass (last 10 weeks)</span><div class="ix-chart ix-chart-sm" id="ixCompass" style="margin-top:10px"></div></div>' +
      '</div>' +
      '<div class="ix-row">' + simulator(s) + '<div class="ix-card ix-q"><span class="ix-lbl">Method</span><p class="ix-note">' + f.esc(data.method.note) +
      ' Weights: ' + Object.keys(data.method.hard_weights).map(function (k) { return f.esc(k) + ' ' + Math.round(data.method.hard_weights[k] * 1000) / 10 + '%'; }).join(', ') +
      '. The hard-data score carries 90% and broker tone 10% when at least three statements were filed in the last 4 weeks.</p>' +
      '<button class="ix-link" data-go-regimes>See all zone runs for ' + f.esc(s.label) + ' →</button></div></div>';

    el.querySelectorAll('[data-seg]').forEach(function (b) { b.addEventListener('click', function () { seg = b.dataset.seg; I.setSeg(seg); draw(); }); });
    var tb = el.querySelector('[data-tone]'); if (tb) tb.addEventListener('change', function () { showTone = tb.checked; historyChart(s); });
    el.querySelectorAll('[data-range]').forEach(function (b) { b.addEventListener('click', function () { range = Number(b.dataset.range); el.querySelectorAll('[data-range]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); historyChart(s); }); });
    el.querySelectorAll('[data-call]').forEach(function (b) { b.addEventListener('click', function () { var id = b.dataset.call; I.go('ask'); setTimeout(function () { I.views.ask.openQuestion(id); }, 0); }); });
    var gr = el.querySelector('[data-go-regimes]'); if (gr) gr.addEventListener('click', function () { I.go('library', seg); });
    historyChart(s);
    if (I.state.mode === 'quant') compassChart(s);
    wireSim(s);
  }

  I.views.cycle = {
    render: function (root) {
      el = root;
      return Promise.all([I.load('cycle_score.json'), I.load('ask_playbook.json').catch(function () { return null; })]).then(function (r) {
        var d = r[0];
        calls = {};
        ((r[1] || {}).questions || []).forEach(function (q) { if (q.action) calls[q.id] = q; });
        data = d;
        seg = data.segments[I.state.seg] ? I.state.seg : 'dry_bulk';
        I.setSeg(seg);
        draw();
      });
    },
    focus: function (s) { if (data && data.segments[s]) { seg = s; draw(); } },
    onShow: function () { if (data && I.state.seg && I.state.seg !== seg && data.segments[I.state.seg]) { seg = I.state.seg; draw(); } else if (data) I.setSeg(seg); },
    onMode: function () { if (data) draw(); }
  };
})();
