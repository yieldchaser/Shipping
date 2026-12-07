/* Today's Call: four sector verdicts, regime alerts, weekly brief, segment matrix. */
(function () {
  'use strict';
  var I = window.Intel, f = I.fmt;

  var CALL_CLS = { 'BUY': 'ix-c-softgreen', 'LEAN BUY': 'ix-c-softgreen', 'HOLD': 'ix-c-slate', 'LEAN AVOID': 'ix-c-amber', 'SELL / AVOID': 'ix-c-coral' };
  var QMAP = {};
  var PHASE_WORD = { 'Accumulate': 'Buy zone', 'Hold': 'Mid-cycle', 'Sell into strength': 'Sell zone' };
  var CALL_DIR = { 'BUY': 1, 'LEAN BUY': 1, 'HOLD': 0, 'LEAN AVOID': -1, 'SELL / AVOID': -1 };
  // A sector call can come from one member alone (Gas BUY = LNG while VLGC is avoid):
  // name the members that point the other way.
  function splitNote(seg, members) {
    var d = QMAP['buy-' + seg];
    if (!d || !members || !members.length) return '';
    var dir = CALL_DIR[d.action] || 0;
    if (dir === 0) {
      var pick = function (k) { return members.filter(function (m) { var md = QMAP['buy-' + m.segment]; return md && (CALL_DIR[md.action] || 0) === k; }).map(function (m) { return m.label; }); };
      var b = pick(1), sl = pick(-1);
      if (!b.length && !sl.length) return '';
      return '<div class="ix-small ix-muted" style="margin-top:4px">Split: ' + [b.length ? f.esc(b.join(', ')) + ' buy' : '', sl.length ? f.esc(sl.join(', ')) + ' sell' : ''].filter(Boolean).join('; ') + '</div>';
    }
    var other = members.filter(function (m) {
      var md = QMAP['buy-' + m.segment];
      return md && dir !== 0 && (CALL_DIR[md.action] || 0) === -dir;
    });
    if (!other.length) return '';
    var same = members.filter(function (m) { var md = QMAP['buy-' + m.segment]; return md && (CALL_DIR[md.action] || 0) === dir; });
    return '<div class="ix-small ix-muted" style="margin-top:4px">Split: ' +
      (same.length ? f.esc(same.map(function (m) { return m.label; }).join(', ')) + ' ' + (dir > 0 ? 'buy' : 'sell') + '; ' : '') +
      f.esc(other.map(function (m) { return m.label; }).join(', ')) + ' ' + (dir > 0 ? 'sell' : 'buy') + '</div>';
  }
  function callLine(seg) {
    var d = QMAP['buy-' + seg];
    if (!d) return '';
    return '<button class="ix-call" data-q="' + f.esc(d.id) + '" title="Open the buy-or-sell evidence">Buy or sell: <b class="' + (CALL_CLS[d.action] || '') + '">' + f.esc(d.action) + '</b>' +
      ' <span class="ix-small ix-muted" title="The cycle phase sets buy / hold / sell (buy near lows, sell near highs). Look-alikes: how the benchmark moved over the next 6 months after past weeks that looked like this one, compared with an average week (percentage points). Context only; the phase sets the call.">' +
      (d.phase ? f.esc(PHASE_WORD[d.phase.phase] || d.phase.phase) + ' since ' + f.esc(f.my ? f.my(d.phase.since) : d.phase.since.slice(0, 7)) + ' · ' : '') +
      'look-alikes ' + f.signed(d.edge, 0) + ' pts vs normal (6m)' + (d.action === 'HOLD' ? '' : ' · ' + f.esc(d.confidence).toLowerCase() + ' confidence') + '</span></button>';
  }
  function verdictCard(v) {
    var c = I.ZONE_COLOR[v.zone] || 'slate';
    var members = (v.members || []).map(function (m) {
      return '<span><b>' + f.esc(m.label) + '</b> ' + f.num(m.score) + '</span>';
    }).join('');
    return '<article class="ix-card ix-click' + (v.thin ? '' : '') + '" tabindex="0" data-sector="' + v.sector + '" aria-label="' + f.esc(v.label) + ' cycle detail">' +
      '<div class="ix-card-hd"><span class="ix-lbl">' + f.esc(v.label) + '</span>' + I.zoneBadge(v.zone) + '</div>' +
      '<div style="display:flex;align-items:baseline;gap:10px;margin-top:10px"><span class="ix-score">' + f.num(v.score) + '<small>/100</small></span>' +
      '<span class="ix-small ' + (v.chg_4w > 0 ? 'ix-c-softgreen' : v.chg_4w < 0 ? 'ix-c-coral' : 'ix-muted') + '" title="Change over 4 weeks">' + f.signed(v.chg_4w, 1) + ' in 4w</span></div>' +
      (callLine(v.sector) || '<div class="ix-bias">Stance: <b class="ix-c-' + c + '">' + f.esc(v.bias) + '</b></div>') + splitNote(v.sector, v.members) + I.momentumLine(v.momentum) +
      '<p class="ix-body">' + f.esc(v.text) + '</p>' +
      '<div class="ix-pills" style="margin-top:10px">' + members + '</div>' +
      '<div class="ix-foot"><span>' + f.esc(v.evidence || '') + '</span>' + (v.thin ? '<span title="Fewer than 5 broker statements this week; tone carries little weight">thin week</span>' : '') + '</div>' +
      '</article>';
  }

  function alerts(list) {
    if (!list || !list.length) return '<div class="ix-empty">No phase changes this week. Every segment stayed in its zone.</div>';
    return list.map(function (a) {
      return '<div class="ix-alert"><span class="ix-sev ix-sev-' + f.esc(a.severity) + '">' + f.esc(a.severity) + '</span>' +
        '<div><b>' + f.esc(a.segment) + ' — ' + f.esc(a.title) + '</b><p>' + f.esc(a.detail) + '</p></div></div>';
    }).join('');
  }

  var MATRIX_COLS = [
    { k: 'label', label: 'Segment', fmt: function (r) { return '<span>' + f.esc(r.label) + '</span>'; }, sort: function (r) { return r.label; } },
    { k: 'score_exact', label: 'Score', r: true, fmt: function (r) { return '<b style="color:var(--text-bright)">' + f.num(r.score) + '</b>'; } },
    { k: 'zone', label: 'Zone', fmt: function (r) { return I.zoneBadge(r.zone); }, sort: function (r) { return r.score_exact; } },
    { k: 'chg_4w', label: '4w chg', r: true, fmt: function (r) { return f.signed(r.chg_4w, 1); } },
    { k: 'call', label: 'Buy or sell', tip: 'Data-backed call: what the benchmark did after past weeks like this one', sort: function (r) { var d = QMAP['buy-' + r.segment]; return d ? d.edge : null; },
      fmt: function (r) { var d = QMAP['buy-' + r.segment]; return d ? '<b class="' + (CALL_CLS[d.action] || '') + '">' + f.esc(d.action) + '</b>' : '<span class="ix-muted">—</span>'; } },
    { k: 'momentum', label: 'Momentum (8w)', tip: '8-week average rate vs 8 weeks earlier, and whether that runs with or against the buy/sell call. Hover a badge for the explanation.', sort: function (r) { return r.momentum ? r.momentum.rate_8w_pct : null; }, fmt: function (r) { return I.momentumBadge(r.momentum) || '<span class="ix-muted">—</span>'; } },
    { k: 'status', label: 'Flags', tip: 'Peak risk, brokers out of step with rates for 3+ weeks, or an extreme zone. "Aligned" when none apply.', fmt: function (r) { return f.esc(r.status || '—'); } },
    { k: 'inflection', label: 'Tone trend', q: true, fmt: function (r) { return f.esc(r.inflection || '—'); } },
    { k: 'tone_ma8', label: 'Tone (8w)', r: true, q: true, tip: 'Desk-adjusted broker tone, −5..+5, 8-week average', fmt: function (r) { return r.tone_ma8 == null ? '—' : '<span style="color:' + f.toneColor(r.tone_ma8) + '">' + f.tone(r.tone_ma8) + '</span>'; } },
    { k: 'outlook_spread', label: 'Brokers expect', r: true, q: true, tip: 'Brokers’ forward view minus their view of the market today: positive = they expect it to improve', fmt: function (r) { return f.signed(r.outlook_spread, 1); } },
    { k: 'n_desks', label: 'Desks', r: true, q: true, fmt: function (r) { return f.num(r.n_desks); } }
  ];

  function briefBlock(el, briefs) {
    var i = 0;
    function draw() {
      var b = briefs[i];
      el.innerHTML = '<div class="ix-card-hd"><span class="ix-lbl">Weekly brief</span><div class="ix-brief-nav">' +
        '<button class="ix-btn" data-d="1" aria-label="Previous week"' + (i >= briefs.length - 1 ? ' disabled' : '') + '>←</button>' +
        '<span class="ix-small ix-muted" style="min-width:150px;text-align:center">' + f.esc(b.label) + '</span>' +
        '<button class="ix-btn" data-d="-1" aria-label="Next week"' + (i === 0 ? ' disabled' : '') + '>→</button></div></div>' +
        '<div class="ix-brief"><h4>' + f.esc(b.headline) + '</h4><ul>' + (b.lines || []).map(function (l) { return '<li>' + f.esc(l) + '</li>'; }).join('') + '</ul></div>' +
        (i > 0 ? '<div class="ix-note">Archived brief. Scores shown are as computed for that week.</div>' : '');
      el.querySelectorAll('[data-d]').forEach(function (btn) {
        btn.addEventListener('click', function () { i = Math.max(0, Math.min(briefs.length - 1, i + Number(btn.dataset.d))); draw(); });
      });
    }
    if (briefs && briefs.length) draw(); else el.innerHTML = '<div class="ix-empty">No brief available.</div>';
  }

  I.views.today = {
    render: function (el) {
      return Promise.all([I.load('today_call.json'), I.load('ask_playbook.json').catch(function () { return null; })]).then(function (res) {
        var t = res[0], ask = res[1];
        var qmap = {};
        (ask && ask.questions || []).forEach(function (q) { qmap[q.id] = q; });
        QMAP = qmap;
        var chips = (t.top_questions || []).filter(function (id) { return qmap[id]; }).map(function (id) {
          return '<button class="ix-chip" data-q="' + f.esc(id) + '">' + f.esc(qmap[id].question) + '</button>';
        }).join('');
        el.innerHTML =
          '<div class="ix-h"><h3>Sector verdicts</h3><span class="ix-meta">Cycle Score 0–100: 90% hard market data, 10% broker tone. Week ending ' + f.dmy(t.market_as_of) + '.</span></div>' +
          '<div class="ix-grid4">' + (t.sector_verdicts || []).map(verdictCard).join('') + '</div>' +
          '<div class="ix-row">' +
          '<div class="ix-card"><div class="ix-card-hd" style="margin-bottom:10px"><span class="ix-lbl">What changed this week</span><span class="ix-small ix-muted">' + f.plural((t.regime_changes || []).length, 'signal') + '</span></div>' + alerts(t.regime_changes) + '</div>' +
          '<div class="ix-card" id="ixBrief"></div></div>' +
          '<div class="ix-section"><div class="ix-h"><h3>All segments</h3><span class="ix-meta">Click a row for the full cycle breakdown.' +
          ' <button class="ix-link" id="ixMatrixCsv">Download CSV</button></span></div><div id="ixMatrix"></div></div>' +
          '<div class="ix-section"><div class="ix-h"><h3>Ask the desk</h3><span class="ix-meta">Answers are computed from the cycle, pulse and track-record data. No key needed.</span></div>' +
          '<form class="ix-ask" id="ixTodayAsk"><input class="ix-input" name="q" placeholder="e.g. Is now a good time to add VLCC exposure?" aria-label="Ask a question" autocomplete="off"><button class="ix-btn ix-btn-primary" type="submit">Ask</button></form>' +
          '<div class="ix-chips">' + chips + '</div></div>' +
          '<div class="ix-section"><div class="ix-h"><h3>Daily FFA &amp; ETF desk note</h3><span class="ix-meta">Daily note on short-term rates, the freight ETF holdings and the FFA curve, built each morning from the holdings file, rate data and broker reports. It does not change the buy/sell call above.</span></div><div id="ixDailySlot"></div></div>';
        el.querySelectorAll('[data-sector]').forEach(function (c) {
          function go() { I.go('cycle', c.dataset.sector); }
          c.addEventListener('click', go);
          c.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); });
        });
        briefBlock(el.querySelector('#ixBrief'), t.briefs || []);
        var legacy = document.getElementById('ixDailyBrief'), slot = el.querySelector('#ixDailySlot');
        if (legacy && slot) {
          slot.appendChild(legacy); legacy.hidden = false;
          try { if (typeof window._renderDailyBrief === 'function') window._renderDailyBrief(); } catch (e) { console.warn('[Intel] daily note', e); }
        } else if (slot) { slot.closest('.ix-section').remove(); }
        var rows = t.segment_matrix || [];
        I.table(el.querySelector('#ixMatrix'), MATRIX_COLS, rows, { sortKey: 'score_exact', onRow: function (r) { I.go('cycle', r.segment); } });
        el.querySelector('#ixMatrixCsv').addEventListener('click', function () {
          I.csv('cycle_scores_' + t.market_as_of + '.csv', ['segment', 'score', 'zone', 'chg_4w', 'status', 'tone_ma8', 'outlook_spread', 'n_desks', 'rate_8w_pct', 'momentum'],
            rows.map(function (r) { return [r.label, r.score_exact, r.zone, r.chg_4w, r.status, r.tone_ma8, r.outlook_spread, r.n_desks, r.momentum ? r.momentum.rate_8w_pct : '', r.momentum ? r.momentum.align : '']; }));
        });
        el.querySelector('#ixTodayAsk').addEventListener('submit', function (e) {
          e.preventDefault(); var q = e.target.q.value.trim(); if (!q) return;
          I.go('ask'); setTimeout(function () { if (I.views.ask.ask) I.views.ask.ask(q); }, 0);
        });
        el.querySelectorAll('[data-q]').forEach(function (b) {
          b.addEventListener('click', function (e) {
            e.stopPropagation(); I.go('ask'); setTimeout(function () { if (I.views.ask.openQuestion) I.views.ask.openQuestion(b.dataset.q); }, 0); });
        });
      });
    }
  };
})();
