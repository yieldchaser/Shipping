/* Library & Regimes: 14-day digest, publisher directory with per-issue drawer,
 * and the cycle regime history (confirmed zone runs, 3-week hysteresis). */
(function () {
  'use strict';
  var I = window.Intel, f = I.fmt;
  var lib = null, cyc = null, el = null, seg = null, tierF = '', qF = '';
  var SEG_ORDER = ['dry_bulk', 'tanker', 'gas', 'capesize', 'panamax', 'supramax', 'handysize', 'vlcc', 'suezmax', 'aframax', 'mr_clean', 'lng', 'vlgc', 'container'];

  function digest() {
    var d = lib.digest || {}, chg = d.prev_reports ? (d.reports - d.prev_reports) : null;
    var shifts = (d.direction_shifts || []).map(function (s) {
      return '<span class="ix-chip" style="cursor:default">' + f.esc(s.segment) + ': ' + f.esc(s.from) + ' → <b style="color:' +
        (s.to === 'up' ? I.COLOR_HEX.softgreen : s.to === 'down' ? I.COLOR_HEX.coral : I.COLOR_HEX.slate) + '">' + f.esc(s.to) + '</b></span>';
    }).join('');
    var items = (d.items || []).map(function (it) {
      return '<div class="ix-hit"><div class="meta">' + f.dmy(it.date) + ' · ' + f.esc(it.publisher) + (it.series ? ' · ' + f.esc(it.series) : '') + '</div>' +
        '<div style="color:var(--text-bright);font-weight:600">' + f.esc(it.headline) + '</div>' + (it.summary ? '<div class="ix-small" style="line-height:1.5">' + f.esc(it.summary) + '</div>' : '') + '</div>';
    }).join('');
    return '<div class="ix-statrow" style="margin-bottom:12px">' +
      '<div class="ix-stat"><b>' + f.num(d.reports) + '</b><span>reports ' + f.dmy(d.window_start) + ' to ' + f.dmy(d.window_end) + (chg != null ? ' (' + f.signed(chg, 0) + ' vs prior 14 days)' : '') + '</span></div>' +
      '<div class="ix-stat"><b>' + f.num(d.summarised) + '</b><span>summarised</span></div></div>' +
      (shifts ? '<div class="ix-small ix-muted">Direction changes in broker summaries</div><div class="ix-chips" style="margin-bottom:10px">' + shifts + '</div>' : '') +
      '<div style="max-height:560px;overflow:auto">' + (items || '<div class="ix-empty">No flagged items in the window.</div>') + '</div>';
  }

  function freshBadge(p) {
    if (p.freshness === 'ended') return '<span class="ix-badge ix-muted" title="' + f.esc(p.ended_note || 'No longer published') + '">Ended</span>';
    if (p.freshness === 'stale') return '<span class="ix-badge ix-c-coral" title="No issue for more than 3x the usual gap">Stale</span>';
    if (p.freshness === 'late') return '<span class="ix-badge ix-c-amber" title="Next issue is overdue">Late</span>';
    return '<span class="ix-small ix-muted">' + f.esc(f.ago(p.latest)) + '</span>';
  }

  function directory() {
    var rows = (lib.publishers || []).filter(function (p) {
      return (!tierF || String(p.tier) === tierF) && (!qF || (p.name + ' ' + (p.series || []).join(' ')).toLowerCase().indexOf(qF) >= 0);
    });
    I.table(el.querySelector('#ixDir'), [
      { k: 'name', label: 'Publisher', fmt: function (p) { return f.esc(p.name); } },
      { k: 'tier', label: 'Type', fmt: function (p) { return f.esc(p.tier_label); } },
      { k: 'issues', label: 'Issues', r: true, fmt: function (p) { return f.num(p.issues); } },
      { k: 'summarised', label: 'Summarised', r: true, q: true, fmt: function (p) { return f.num(p.summarised); } },
      { k: 'tone', label: 'In Pulse', r: true, fmt: function (p) { return p.tone ? f.num(p.tone) : '<span class="ix-muted" title="Not read for broker tone: tables, deal lists, company filings or outside the tracked segments">—</span>'; } },
      { k: 'cadence', label: 'Cadence', fmt: function (p) { return f.esc(p.cadence || '—'); } },
      { k: 'first', label: 'Since', fmt: function (p) { return f.my(p.first); } },
      { k: 'latest', label: 'Latest', fmt: function (p) { return f.dmy(p.latest); } },
      { k: 'freshness', label: 'Status', fmt: freshBadge, sort: function (p) { return { stale: 2, late: 1 }[p.freshness] || 0; } }
    ], rows, { sortKey: 'tier', sortDir: 1, onRow: openPublisher, empty: 'No publisher matches.' });
  }

  function openPublisher(p) {
    var box = I.drawer(p.name, '<div class="ix-skel" style="height:200px"></div>');
    I.load('library_pub/' + p.slug + '.json').then(function (d) {
      var base = lib.link_base || '';
      var shown = 40;
      function draw() {
        var list = d.issues.slice(0, shown).map(function (it) {
          var links = [];
          if (it.md) links.push('<a class="ix-link" target="_blank" rel="noopener" href="' + f.esc(base + it.md) + '">text</a>');
          if (it.pdf) links.push('<a class="ix-link" target="_blank" rel="noopener" href="' + f.esc(base + it.pdf) + '">PDF</a>');
          return '<div class="ix-hit"><div class="meta">' + f.dmy(it.date) + (links.length ? ' · ' + links.join(' · ') : '') + '</div>' +
            '<div style="color:var(--text-bright);font-weight:600">' + f.esc(it.title) + '</div>' +
            (it.flag ? '<div class="ix-small ix-c-amber">' + f.esc(it.flag) + '</div>' : '') +
            (it.summary ? '<div class="ix-small" style="line-height:1.5;margin-top:2px">' + (it.auto ? '<span class="ix-muted" style="text-transform:uppercase;letter-spacing:.04em;font-size:10px" title="Picked automatically from the report text (no AI model): every sentence is quoted verbatim.">Key sentences, auto </span>' : '') + f.esc(it.summary) + '</div>' : '') +
            ((it.points || []).length ? '<ul class="ix-small" style="margin:4px 0 0;padding-left:16px;line-height:1.5">' + it.points.map(function (x) { return '<li>' + f.esc(x) + '</li>'; }).join('') + '</ul>' : '') +
            (!it.summary && !(it.points || []).length && it.lead ? '<div class="ix-small ix-muted" style="line-height:1.5;margin-top:2px" title="No summary yet for this issue: these are its opening lines, quoted from the report.">' + '<span style="text-transform:uppercase;letter-spacing:.04em;font-size:10px">Opening lines</span> ' + f.esc(it.lead) + '</div>' : '') +
            (!it.summary && !(it.points || []).length && !it.lead ? '<div class="ix-small ix-muted" style="margin-top:2px">No summary for this issue' + (it.md ? ': open the text.' : '.') + '</div>' : '') +
            '</div>';
        }).join('');
        box.innerHTML = '<div class="ix-small ix-muted" style="margin-bottom:6px">' + f.esc(p.tier_label) + ' · ' + f.plural(p.issues, 'issue') + ' since ' + f.dmy(p.first) +
          (p.cadence ? ' · ' + f.esc(p.cadence) : '') + '</div>' + list +
          (d.issues.length > shown ? '<button class="ix-btn" data-more style="margin-top:10px">Show ' + Math.min(40, d.issues.length - shown) + ' more</button>' : '');
        var m = box.querySelector('[data-more]');
        if (m) m.addEventListener('click', function () { shown += 40; draw(); });
      }
      draw();
    }).catch(function (e) { box.innerHTML = '<div class="ix-err">Could not load issues: ' + f.esc(e.message) + '</div>'; });
  }

  function regimeStrip(rs) {
    var total = rs.reduce(function (a, r) { return a + r.weeks; }, 0);
    var h = '<div style="display:flex;height:22px;border-radius:4px;overflow:hidden;margin-top:10px" role="img" aria-label="Phase history strip">';
    rs.forEach(function (r) {
      h += '<div style="flex:' + r.weeks + ' 0 0;background:' + I.COLOR_HEX[I.ZONE_COLOR[r.zone]] + ';opacity:.85" title="' +
        f.esc(r.zone + ': ' + f.dmy(r.start) + ' to ' + f.dmy(r.end) + ' (' + r.weeks + 'w)') + '"></div>';
    });
    h += '</div><div style="display:flex;justify-content:space-between" class="ix-small ix-muted"><span>' + f.my(rs[0].start) + '</span><span>' + f.my(rs[rs.length - 1].end) + '</span></div>';
    return total ? h : '';
  }

  function regimeItem(r) {
    var c = I.ZONE_COLOR[r.zone];
    return '<div class="ix-tl-item ix-c-' + c + '"><div style="color:var(--text)"><b class="ix-c-' + c + '">' + f.esc(r.zone) + '</b> <span class="ix-small ix-muted">' +
      f.dmy(r.start) + ' – ' + f.dmy(r.end) + ' · ' + f.plural(r.weeks, 'week') + '</span></div>' +
      '<div class="ix-small" style="color:var(--text)">Score ' + f.num(r.low) + '–' + f.num(r.peak) + ' (avg ' + f.num(r.avg) + ')' +
      (r.rate_move_pct != null ? ' · benchmark ' + f.pct(r.rate_move_pct) + ' over the run' : '') + '</div>' +
      (r.quote ? '<blockquote class="ix-quote" style="margin-top:6px">' + f.esc(r.quote.text || r.quote) + (r.quote.desk ? '<cite>' + f.esc(r.quote.desk) + ', ' + f.dmy(r.quote.date) + '</cite>' : '') + '</blockquote>' : '') + '</div>';
  }

  function drawRegimes() {
    var s = cyc.segments[seg], rs = s.regimes || [];
    var box = el.querySelector('#ixReg');
    if (!rs.length) { box.innerHTML = '<div class="ix-empty">No zone history.</div>'; return; }
    var recent = rs.slice(-6).reverse();
    var major = rs.slice().filter(function (r) { return r.weeks >= 8; }).sort(function (a, b) { return b.importance - a.importance; }).slice(0, 8)
      .sort(function (a, b) { return a.start < b.start ? 1 : -1; });
    var counts = {};
    rs.forEach(function (r) { counts[r.zone] = (counts[r.zone] || 0) + r.weeks; });
    var tot = rs.reduce(function (a, r) { return a + r.weeks; }, 0);
    var share = ['Distress', 'Soft', 'Neutral', 'Firm', 'Overheated'].map(function (z) {
      return '<span><b class="ix-c-' + I.ZONE_COLOR[z] + '">' + z + '</b> ' + Math.round((counts[z] || 0) / tot * 100) + '%</span>';
    }).join('');
    box.innerHTML = regimeStrip(rs) +
      '<div class="ix-pills" style="margin-top:10px">' + share + '</div>' +
      '<div class="ix-grid2" style="margin-top:14px"><div><div class="ix-lbl" style="margin-bottom:10px">Latest zone runs</div><div class="ix-tl">' + recent.map(regimeItem).join('') + '</div></div>' +
      '<div><div class="ix-lbl" style="margin-bottom:10px">Defining zone runs</div><div class="ix-tl">' + major.map(regimeItem).join('') + '</div></div></div>' +
      '<div class="ix-note">A zone run is a stretch of weeks in one Cycle Score zone (not the buy/hold/sell cycle phase, which also uses earnings history; see the Cycle view). A change is confirmed only after 3 consecutive weeks in the new zone, so one-week blips do not count. Share of time in each zone since ' + f.my(rs[0].start) + ' shown above.</div>';
  }

  function draw() {
    var t = lib.totals || {};
    var tiers = {};
    (lib.publishers || []).forEach(function (p) { tiers[p.tier] = p.tier_label; });
    el.innerHTML =
      '<div class="ix-h"><h3>Zone runs</h3><span class="ix-meta">How long each Cycle Score zone lasted and what the benchmark did.</span></div>' +
      '<div class="ix-card"><div class="ix-segpills" role="group" aria-label="Segment"><div class="grp">' +
      SEG_ORDER.filter(function (k) { return cyc.segments[k]; }).map(function (k) { return '<button class="ix-seg" style="border-radius:5px" data-seg="' + k + '" aria-pressed="' + (k === seg) + '">' + f.esc(cyc.segments[k].label) + '</button>'; }).join('') +
      '</div></div><div id="ixReg"></div></div>' +
      '<div class="ix-row"><div class="ix-card"><span class="ix-lbl">Last 14 days in the library</span><div style="margin-top:10px">' + digest() + '</div></div>' +
      '<div class="ix-card"><span class="ix-lbl">Library</span><div class="ix-statrow" style="margin-top:10px">' +
      '<div class="ix-stat"><b>' + f.num(t.reports) + '</b><span>reports</span></div><div class="ix-stat"><b>' + f.num(t.publishers) + '</b><span>publishers</span></div>' +
      '<div class="ix-stat"><b>' + f.num(t.summarised) + '</b><span>summarised</span></div></div>' +
      '<p class="ix-note">' + (t.reference_books_excluded ? f.plural(t.reference_books_excluded, 'reference book') + ' in the private knowledge base are not listed here. ' : '') +
      'Report text is linked where the file is public in the repository. Broker material remains the property of each publisher.</p></div></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>Publisher directory</h3><span class="ix-meta">Click a publisher for its issues.</span></div>' +
      '<div class="ix-controls"><input class="ix-input" id="ixDirQ" placeholder="Filter publishers or series" style="max-width:280px" value="' + f.esc(qF) + '" aria-label="Filter publishers">' +
      '<label>Type <select class="ix-select" id="ixDirT"><option value="">All</option>' + Object.keys(tiers).sort().map(function (k) { return '<option value="' + k + '"' + (tierF === k ? ' selected' : '') + '>' + f.esc(tiers[k]) + '</option>'; }).join('') + '</select></label></div>' +
      '<div id="ixDir"></div></div>';
    el.querySelectorAll('[data-seg]').forEach(function (b) {
      b.addEventListener('click', function () { seg = b.dataset.seg; I.setSeg(seg); el.querySelectorAll('[data-seg]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); drawRegimes(); });
    });
    el.querySelector('#ixDirQ').addEventListener('input', function (e) { qF = e.target.value.trim().toLowerCase(); directory(); });
    el.querySelector('#ixDirT').addEventListener('change', function (e) { tierF = e.target.value; directory(); });
    drawRegimes(); directory();
  }

  I.views.library = {
    render: function (root) {
      el = root;
      return Promise.all([I.load('library_digest.json'), I.load('cycle_score.json')]).then(function (r) {
        lib = r[0]; cyc = r[1];
        seg = cyc.segments[I.state.seg] ? I.state.seg : 'dry_bulk';
        I.setSeg(seg);
        draw();
      });
    },
    onShow: function () {
      if (!cyc) return;
      if (I.state.seg && cyc.segments[I.state.seg] && I.state.seg !== seg) {
        seg = I.state.seg;
        el.querySelectorAll('[data-seg]').forEach(function (x) { x.setAttribute('aria-pressed', x.dataset.seg === seg); });
        drawRegimes();
      } else I.setSeg(seg);
    }
  };
})();
