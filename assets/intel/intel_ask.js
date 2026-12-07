/* Ask the Desk.
 * Tier A (default, no key): computed answer cards + local BM25 over report summaries
 *   and broker statements, entirely in the browser.
 * Tier B: optional proxy URL (e.g. a Cloudflare Worker holding the site's key).
 * Tier C: bring-your-own key (Groq / OpenRouter), stored only in this browser.
 * Model answers must cite the numbered excerpts; numbers not found in the
 * excerpts are flagged.
 * Decision log / thesis tracker: notes saved in localStorage with the Cycle Score
 * at the time, compared with today's score. */
(function () {
  'use strict';
  var I = window.Intel, f = I.fmt;
  var data = null, cyc = null, el = null, cat = null, pending = null, pendingQ = null;
  var idx = null, idxYears = [], yearPromises = {};

  /* ---------------- engine config (re-uses the legacy QA localStorage keys) ---------------- */
  var PROVIDERS = {
    local: { label: 'Local search only (no key)' },
    groq: { label: 'Groq', url: 'https://api.groq.com/openai/v1/chat/completions', key: 'qa_key_groq', model: 'qa_model_groq', def: 'openai/gpt-oss-120b' },
    openrouter: { label: 'OpenRouter', url: 'https://openrouter.ai/api/v1/chat/completions', key: 'qa_key_openrouter', model: 'qa_model_openrouter', def: 'openai/gpt-oss-120b:free' },
    proxy: { label: 'Site proxy URL', key: null, model: 'intel_proxy_model', def: '' }
  };
  function ls(k, v) {
    try {
      if (v === undefined) return localStorage.getItem(k) || '';
      if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v);
    } catch (e) { return ''; }
    return '';
  }
  function engine() {
    var p = ls('intel_engine') || 'local';
    if (!PROVIDERS[p]) p = 'local';
    var c = PROVIDERS[p];
    return { id: p, label: c.label, url: p === 'proxy' ? ls('intel_proxy_url') : c.url, key: c.key ? ls(c.key) : '', model: (c.model && ls(c.model)) || c.def };
  }
  function engineReady(e) { return e.id !== 'local' && !!e.url && (e.id === 'proxy' || !!e.key); }

  function engineModal() {
    var e = engine();
    var box = I.drawer('Answer engine',
      '<p class="ix-small" style="line-height:1.5">Local search works with no key. To get a written answer, connect a model. Keys stay in this browser (localStorage) and are sent only to the provider you pick.</p>' +
      '<label for="ixEng">Engine</label><select class="ix-select" id="ixEng" style="width:100%">' +
      Object.keys(PROVIDERS).map(function (k) { return '<option value="' + k + '"' + (k === e.id ? ' selected' : '') + '>' + PROVIDERS[k].label + '</option>'; }).join('') + '</select>' +
      '<div id="ixEngFields"></div>' +
      '<div style="display:flex;gap:8px;margin-top:14px;justify-content:flex-end"><button class="ix-btn" data-clear>Forget key</button><button class="ix-btn ix-btn-primary" data-save>Save</button></div>', 'modal');
    function fields() {
      var id = box.querySelector('#ixEng').value, c = PROVIDERS[id], h = '';
      if (id === 'proxy') h += '<label for="ixEngUrl">Proxy URL</label><input class="ix-input" id="ixEngUrl" style="width:100%" placeholder="https://your-worker.workers.dev/ask" value="' + f.esc(ls('intel_proxy_url')) + '">';
      if (c.key) h += '<label for="ixEngKey">API key</label><input class="ix-input" id="ixEngKey" type="password" style="width:100%" autocomplete="off" placeholder="' + (ls(c.key) ? 'saved — leave blank to keep' : 'paste key') + '">';
      if (c.model) h += '<label for="ixEngModel">Model</label><input class="ix-input" id="ixEngModel" style="width:100%" value="' + f.esc(ls(c.model) || c.def) + '">';
      box.querySelector('#ixEngFields').innerHTML = h;
    }
    fields();
    box.querySelector('#ixEng').addEventListener('change', fields);
    box.querySelector('[data-save]').addEventListener('click', function () {
      var id = box.querySelector('#ixEng').value, c = PROVIDERS[id];
      ls('intel_engine', id);
      var k = box.querySelector('#ixEngKey'); if (k && k.value.trim()) ls(c.key, k.value.trim());
      var m = box.querySelector('#ixEngModel'); if (m && c.model) ls(c.model, m.value.trim());
      var u = box.querySelector('#ixEngUrl'); if (u) ls('intel_proxy_url', u.value.trim());
      I.closeOverlay(); updEngineLabel(); I.toast('Engine saved');
    });
    box.querySelector('[data-clear]').addEventListener('click', function () {
      var c = PROVIDERS[box.querySelector('#ixEng').value];
      if (c.key) ls(c.key, null);
      I.toast('Key removed from this browser'); fields();
    });
  }
  function updEngineLabel() {
    var e = engine(), n = el && el.querySelector('#ixEngLbl');
    if (n) n.textContent = e.id === 'local' ? 'Local search (no key)' : e.label + (e.model ? ' · ' + e.model : '') + (engineReady(e) ? '' : ' (not configured)');
  }

  /* ---------------- local search (BM25) ---------------- */
  var STOP = {};
  ('the a an and or of to in on for with at by from as is are was were be been this that it its into over than then their there these those which who ' +
   'will would can could should may might has have had not no but if so we our you your they them what how when where why vs per about after before more most less very also now good time')
    .split(' ').forEach(function (w) { STOP[w] = 1; });
  function toks(s) {
    return (String(s || '').toLowerCase().match(/[a-z0-9]+(?:[.\-/][a-z0-9]+)*/g) || []).filter(function (w) { return w.length > 1 && !STOP[w]; });
  }
  var SYN = { cape: 'capesize', capes: 'capesize', supra: 'supramax', ultramax: 'supramax', handy: 'handysize', lpg: 'vlgc', box: 'container',
    boxship: 'container', containers: 'container', scrap: 'demolition', recycling: 'demolition', newbuild: 'newbuilding', newbuildings: 'newbuilding', 'order-book': 'orderbook' };
  function norm(t) { return t.map(function (w) { return SYN[w] || w; }); }

  function buildIndex(docs) {
    var df = {}, total = 0;
    docs.forEach(function (d) {
      d._t = norm(toks((d.t || '') + ' ' + (d.s || '') + ' ' + d.x));
      d._tf = {};
      d._t.forEach(function (w) { d._tf[w] = (d._tf[w] || 0) + 1; });
      Object.keys(d._tf).forEach(function (w) { df[w] = (df[w] || 0) + 1; });
      total += d._t.length;
    });
    return { docs: docs, df: df, N: docs.length, avg: total / Math.max(1, docs.length) };
  }
  function bm25(ix, q, k) {
    var qt = norm(toks(q)), k1 = 1.3, b = 0.72, out = [], now = Date.now();
    if (!qt.length) return [];
    ix.docs.forEach(function (d) {
      var s = 0;
      qt.forEach(function (w) {
        var tf = d._tf[w]; if (!tf) return;
        var idf = Math.log(1 + (ix.N - ix.df[w] + 0.5) / (ix.df[w] + 0.5));
        s += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * d._t.length / ix.avg));
      });
      if (s > 0) {
        var age = (now - new Date(d.d).getTime()) / 864e5;
        s *= 1 + 0.35 * Math.exp(-age / 120); // mild recency boost
        out.push({ d: d, s: s });
      }
    });
    out.sort(function (a, c) { return c.s - a.s; });
    return out.slice(0, k || 8);
  }
  function searchScope() {
    var v = (data.search || {}).voice || {}, ys = Object.keys(v).sort(), n = 0;
    ys.forEach(function (y) { n += v[y].docs || 0; });
    return f.num((data.search.library || {}).docs) + ' report summaries and ' + f.num(n) + ' broker statements' + (ys.length ? ' since ' + ys[0] : '') + ' (latest two years first; "Search all years" for the rest)';
  }
  /* One in-flight Promise per source (library, each year): concurrent calls share
   * it, and a source already loaded is never fetched or appended twice. The
   * index is rebuilt from the accumulated docs after every load. */
  var libLoaded = false, idxPending = {};  // idxPending: docs loaded but not yet in idx
  function ensureIndex(allYears, q, onProgress) {
    var years = Object.keys((data.search || {}).voice || {}).sort().reverse();
    var want = allYears ? years : years.slice(0, 2);
    // If the query names an indexed year (1990-2030) not loaded yet, load it too.
    var qy = (String(q || '').match(/\b(19\d{2}|20[0-3]\d)\b/g) || []).filter(function (y) {
      var n = +y; return n >= 1990 && n <= 2030 && years.indexOf(y) >= 0;
    })[0];
    if (qy && want.indexOf(qy) < 0) want = want.concat([qy]);
    var needLib = !libLoaded && data.search && data.search.library;
    var needYears = want.filter(function (y) { return idxYears.indexOf(y) < 0; });
    if (idx && !needLib && !needYears.length) return Promise.resolve(idx);
    // Progress counts years only ("Loading year N of M"); the library is quick.
    var total = needYears.length, loaded = 0;
    if (onProgress && total) onProgress(loaded, total);
    var chain = Promise.resolve();
    if (needLib) chain = chain.then(function () { return loadLib(); });
    needYears.forEach(function (y) {
      chain = chain.then(function () {
        return loadYear(y).then(function () { loaded++; if (onProgress) onProgress(loaded, total); });
      });
    });
    return chain.then(function () { commit(); return idx; });
  }
  /* Rebuild the index from docs in idx plus docs loaded since the last commit. */
  function commit() {
    var docs = idx ? idx.docs.slice() : [];
    Object.keys(idxPending).forEach(function (k) {
      var d = idxPending[k];
      if (docs.indexOf(d) < 0) docs.push(d);
    });
    idxPending = {};
    idx = buildIndex(docs);
  }
  function loadLib() {
    if (!yearPromises.__lib) yearPromises.__lib = I.load(data.search.library.file).then(function (r) {
      libLoaded = true;
      r.docs.forEach(function (d, n) { d.k = 'r'; d._k = 'r' + n; idxPending[d._k] = d; });
      return r.docs;
    });
    return yearPromises.__lib;
  }
  function loadYear(y) {
    if (!yearPromises[y]) yearPromises[y] = I.load(data.search.voice[y].file).then(function (r) {
      if (idxYears.indexOf(y) < 0) idxYears.push(y);
      r.docs.forEach(function (d, n) { d.k = 'v'; d._k = y + ':' + n; idxPending[d._k] = d; });
      return r.docs;
    });
    return yearPromises[y];
  }

  /* Strip YAML front matter and markdown syntax from a snippet before showing it. */
  function cleanSnippet(text) {
    var t = String(text || '');
    t = t.replace(/^\s*---\r?\n[\s\S]*?\r?\n---\r?\n?/, '');
    t = t.replace(/\[([^\]]*)\]\([^)]*\)/g, '$1');
    t = t.replace(/^[ \t]*#{1,6}[ \t]+/gm, '');
    t = t.replace(/(\*\*|__)(.*?)\1/g, '$2');
    t = t.replace(/\*(.*?)\*/g, '$1');
    t = t.replace(/(^|[^\w])_([^_\n]+)_(?!\w)/g, '$1$2');
    return t.replace(/`+/g, '');
  }

  function highlight(text, q) {
    var words = toks(q).concat(norm(toks(q)));
    var t = cleanSnippet(text);
    if (t.length > 420) {
      var lo = t.toLowerCase(), pos = -1;
      words.some(function (w) { pos = lo.indexOf(w); return pos >= 0; });
      var st = Math.max(0, pos - 140);
      t = (st > 0 ? '…' : '') + t.slice(st, st + 420) + (st + 420 < t.length ? '…' : '');
    }
    var h = f.esc(t);
    words.filter(function (w, i) { return w.length > 2 && words.indexOf(w) === i; }).forEach(function (w) {
      h = h.replace(new RegExp('\\b(' + w.replace(/[.*+?^${}()|[\]\\\/]/g, '\\$&') + ')', 'gi'), '<mark>$1</mark>');
    });
    return h;
  }

  /* ---------------- question matching ---------------- */
  var SEG_WORDS = { capesize: ['capesize', 'cape', 'capes'], panamax: ['panamax', 'kamsarmax'], supramax: ['supramax', 'ultramax', 'supra'], handysize: ['handysize', 'handy'],
    vlcc: ['vlcc', 'vlccs'], suezmax: ['suezmax', 'suezmaxes'], aframax: ['aframax', 'aframaxes', 'lr2'], mr_clean: ['mr', 'lr1', 'product', 'clean'], lng: ['lng'], vlgc: ['vlgc', 'lpg'],
    container: ['container', 'containers', 'box', 'boxship'], dry_bulk: ['drybulk', 'bulker', 'bulkers'], tanker: ['tanker', 'tankers'], gas: ['gas'] };
  function segsIn(q) {
    var t = toks(q), out = [];
    Object.keys(SEG_WORDS).forEach(function (s) { if (SEG_WORDS[s].some(function (w) { return t.indexOf(w) >= 0; })) out.push(s); });
    if (/dry\s*bulk/i.test(q) && out.indexOf('dry_bulk') < 0) out.push('dry_bulk');
    return out;
  }
  var DECIDE_RX = /\b(buy|buying|sell|selling|invest|investing|purchase|acquire|enter|exit|get (in|out)|good time|bad time|right time|should (i|we)|what to do|go long|go short|time to)\b/i;
  function matchQuestion(q) {
    var qt = norm(toks(q)), segs = segsIn(q), best = null;
    // "Good time to buy dry bulk?" / "should I sell tankers" -> that segment's buy-or-sell decision card
    if (segs.length && DECIDE_RX.test(q)) {
      var order = ['capesize', 'panamax', 'supramax', 'handysize', 'vlcc', 'suezmax', 'aframax', 'mr_clean', 'lng', 'vlgc', 'container', 'dry_bulk', 'tanker', 'gas'];
      var seg = segs.slice().sort(function (a, b) { return order.indexOf(a) - order.indexOf(b); })[0];
      var dc = (data.questions || []).filter(function (c) { return c.id === 'buy-' + seg; })[0];
      if (dc) return dc;
    }
    (data.questions || []).forEach(function (c) {
      var ct = norm(toks(c.question + ' ' + c.category));
      var ov = qt.filter(function (w) { return ct.indexOf(w) >= 0; }).length / Math.max(1, qt.length);
      var s = ov;
      if (c.segment && segs.indexOf(c.segment) >= 0) s += 0.3;
      if (c.segment && segs.length && segs.indexOf(c.segment) < 0) s -= 0.5;
      if (!best || s > best.s) best = { c: c, s: s };
    });
    return best && best.s >= 0.55 ? best.c : null;
  }

  /* ---------------- rendering ---------------- */
  var CALL_CLS = { 'BUY': 'ix-c-softgreen', 'LEAN BUY': 'ix-c-softgreen', 'HOLD': 'ix-c-slate', 'LEAN AVOID': 'ix-c-amber', 'SELL / AVOID': 'ix-c-coral' };
  var RV_CLS = { 'Supported': 'ix-c-softgreen', 'Contradicted': 'ix-c-coral', 'Not proven': 'ix-c-slate' };
  function pc(v) { return v == null ? '—' : f.signed(v, 1) + '%'; }
  /* Buy-or-sell decision card: the call, what to do / not do, and the evidence behind it. */
  function dcard(c, big) {
    var cls = CALL_CLS[c.action] || 'ix-c-slate';
    var head = '<div class="ix-card-hd"><span class="ix-lbl">Buy or sell? · ' + f.esc((cyc && cyc.segments[c.segment] || {}).label || c.segment) + '</span>' +
      '<span class="ix-badge ' + cls + '" style="font-weight:700">' + f.esc(c.action) + '</span></div>';
    var stats = '<div class="ix-statrow" style="margin:10px 0">' +
      (c.phase ? '<div class="ix-stat"><span title="Buy near the lows, sell near the highs: average of the Cycle Score and where earnings sit in their own history. Buy zone at 35 or below, sell zone at 75 or above.">Cycle phase</span><b class="ix-wrap ' + (c.phase.dir > 0 ? 'ix-c-softgreen' : c.phase.dir < 0 ? 'ix-c-coral' : '') + '">' + f.esc(c.phase.phase) + '</b><span class="ix-small ix-muted">heat ' + f.num(c.phase.heat, 0) + ' · since ' + f.my(c.phase.since) + '</span></div>' : '') +
      '<div class="ix-stat"><span title="Timing only, it does not set the direction. Weighted average of the evidence lines below: benchmark move over the next 6 months in past cases like today, minus the move after an average week">Timing vs normal, 6m</span><b class="' + (c.edge > 0 ? 'ix-c-softgreen' : c.edge < 0 ? 'ix-c-coral' : '') + '">' + f.signed(c.edge, 1) + ' pts</b></div>' +
      '<div class="ix-stat"><span title="Average, across all evidence lines below, of the share of past cases where the benchmark was higher 6 months later">Chance of higher rates, 6m</span><b>' + (c.p_up == null ? '—' : Math.round(c.p_up) + '%') + '</b></div>' +
      '<div class="ix-stat"><span>Confidence</span><b>' + f.esc(c.confidence) + '</b></div>' +
      '<div class="ix-stat"><span>Cycle Score</span><b>' + (cyc && cyc.segments[c.segment] ? Math.round(cyc.segments[c.segment].score) + ' · ' + f.esc(c.zone) : f.esc(c.zone)) + '</b></div></div>';
    var rec = c.record ? '<div class="ix-small" style="margin:8px 0 2px;line-height:1.5"><b class="' + (c.record.reliable ? 'ix-c-softgreen' : 'ix-c-amber') + '">' + (c.record.reliable ? 'Track record holds here' : 'Weak track record here') + ':</b> past ' + f.esc(c.record.call) + ' calls for this segment, replayed week by week, were right ' + Math.round(c.record.right_pct) + '% of the time over 12 months (' + f.num(c.record.weeks) + ' weeks, ' + f.plural(c.record.episodes, 'episode') + ')' + (c.record.call !== c.action ? ', so this card is kept to a lean' : '') + '. <button class="ix-link" data-rp="' + f.esc(c.segment) + '">See the replay →</button></div>' : '';
    var dd = rec + '<div class="ix-dd"><div><div class="ix-lbl ix-c-softgreen">Do</div><ul>' + (c['do'] || []).slice(0, big ? 9 : 2).map(function (x) { return '<li>' + f.esc(x) + '</li>'; }).join('') + '</ul></div>' +
      '<div><div class="ix-lbl ix-c-coral">Don\u2019t</div><ul>' + (c.dont || []).slice(0, big ? 9 : 2).map(function (x) { return '<li>' + f.esc(x) + '</li>'; }).join('') + '</ul></div></div>';
    var out = '<article class="ix-card ix-vc ix-qcard ix-dcard" data-qid="' + f.esc(c.id) + '"' + (big ? ' style="border-color:#2a4f86"' : '') + '>' + head +
      '<h4>' + f.esc(c.question) + '</h4><div class="verdict">' + f.esc(c.verdict) + '</div>' + stats + dd;
    if (big) {
      out += ((c.points || []).length ? '<div class="ix-lbl" style="margin-top:12px">Why</div><ul>' + c.points.map(function (p) { return '<li>' + f.esc(p) + '</li>'; }).join('') + '</ul>' : '') +
        (c.risk ? '<div class="risk"><b>Risk:</b> ' + f.esc(c.risk) + '</div>' : '') +
        '<div class="ix-lbl" style="margin-top:14px">Evidence: what the benchmark did next, 6 months (26 weeks)</div><div id="ixDcEv"></div>' +
        '<div class="ix-small ix-muted" style="margin-top:4px">Edge = median move after weeks like this minus the median after any week (' + pc((c.base_26w || {}).median) + ', up ' + ((c.base_26w || {}).up == null ? '—' : Math.round(c.base_26w.up) + '%') + '). ' +
        'Signals are weighted by reliability and sample size; one signal is capped at ±30 pts. All percentiles are trailing, so every test is out-of-sample.</div>';
      var hz = c.horizons || {};
      if (hz['13w'] && hz['13w'].median != null) {
        out += '<div class="ix-lbl" style="margin-top:14px">Closest historical states, by horizon</div><div class="ix-statrow">' + ['13w', '26w', '52w'].map(function (h) {
          var d = hz[h] || {};
          return '<div class="ix-stat"><span>' + { '13w': '3 months', '26w': '6 months', '52w': '12 months' }[h] + '</span><b>' + pc(d.median) + '</b><span class="ix-small ix-muted">' +
            (d.p25 != null ? pc(d.p25) + ' to ' + pc(d.p75) + ' · ' : '') + (d.up != null ? 'up ' + Math.round(d.up) + '%' : '') + '</span></div>';
        }).join('') + '</div>';
      }
      if ((c.books || []).length) {
        out += '<div class="ix-lbl" style="margin-top:14px">Rules switched on this week</div><ul class="ix-rules">' + c.books.map(function (b) {
          var t = b.test || {};
          return '<li><span class="ix-badge ' + (RV_CLS[b.verdict] || 'ix-c-slate') + '">' + f.esc(b.verdict) + '</span> ' + f.esc(b.headline) +
            ' <span class="ix-small ix-muted">' + (b.kind === 'desk' ? 'desk rule' : f.plural(b.books, 'book')) +
            (t.excess != null ? ' · here: ' + pc(t.median) + ' vs ' + pc(t.base) + ' typical, ' + Math.round(t.hit) + '% hit, ' + f.plural(b.episodes, 'episode') : '') + '</span></li>';
        }).join('') + '</ul>';
      }
      out += '<div class="ix-small" style="margin-top:10px"><button class="ix-link" data-rb>See the full rulebook and how each rule has performed</button></div>';
    } else {
      out += '<div class="ix-small" style="margin-top:6px"><button class="ix-link" data-open="' + f.esc(c.id) + '">Full evidence</button></div>';
    }
    out += '<div class="ix-foot"><span class="ix-small ix-muted" title="Computed from 27 years of benchmark rates, ship values and broker tone. No language model involved.">Computed from data · not investment advice</span>' +
      '<span><button class="ix-link" data-log="' + f.esc(c.id) + '">Log a decision</button>' +
      (c.segment && cyc && cyc.segments[c.segment] ? ' · <button class="ix-link" data-cyc="' + c.segment + '">Cycle detail</button>' : '') + '</span></div></article>';
    return out;
  }
  function drawEvidence(root, c) {
    var box = root.querySelector('#ixDcEv'); if (!box) return;
    I.table(box, [
      { k: 'signal', label: 'Signal', cls: 'ix-wrap', fmt: function (r) { return '<b>' + f.esc(r.signal) + '</b><div class="ix-small ix-muted">' + f.esc(r.detail || '') + '</div>'; } },
      { k: 'n', label: 'Weeks', r: true, fmt: function (r) { return f.num(r.n); } },
      { k: 'median', label: 'Median', r: true, sort: function (r) { return r.median != null ? r.median : r.mean; }, fmt: function (r) { return r.median != null ? pc(r.median) : r.mean != null ? pc(r.mean) + ' <span class="ix-small ix-muted">avg' + (r.horizon ? ', ' + r.horizon : '') + '</span>' : '—'; } },
      { k: 'p25', label: 'Middle half', r: true, fmt: function (r) { return r.p25 != null ? pc(r.p25) + ' to ' + pc(r.p75) : '—'; } },
      { k: 'up', label: 'Rose', r: true, fmt: function (r) { return r.up != null ? Math.round(r.up) + '%' : '—'; } },
      { k: 'excess', label: 'Edge', r: true, fmt: function (r) { return r.excess == null ? '—' : '<b class="' + (r.excess > 0 ? 'ix-c-softgreen' : 'ix-c-coral') + '">' + f.signed(r.excess, 1) + '</b>'; } }
    ], c.evidence || [], {});
  }

  function qcard(c, big) {
    if (c.action) return dcard(c, big);
    var pills = (c.pills || []).map(function (p) { return '<span>' + f.esc(p.label) + ' <b>' + f.esc(p.value) + '</b></span>'; }).join('');
    var cites = (c.citations || []).length ? '<div class="ix-cite"><details><summary>' + f.plural(c.citations.length, 'source') + '</summary>' +
      c.citations.map(function (x, i) {
        var q = x.quote || x.x || '';
        return '<div style="margin-top:6px"><span class="n">[' + (i + 1) + ']</span> ' + f.esc(x.publisher || x.p || '') + ' · ' + f.dmy(x.date || x.d) +
          (q ? ' — “' + f.esc(String(q).slice(0, 240)) + '”' : '') + '</div>';
      }).join('') + '</details></div>' : '';
    var origin = c.computed
      ? '<span class="ix-small ix-muted" title="Built from the Cycle Score, broker pulse and track-record data. No language model involved.">Computed from data</span>'
      : '<span class="ix-small ix-muted" title="Written by a language model from the cited broker excerpts; numbers checked against the excerpts">Summarised from ' +
        f.plural((c.citations || []).length, 'excerpt') + (c.as_of ? ' · ' + f.dmy(c.as_of) : '') + '</span>';
    var badge = c.zone ? I.zoneBadge(c.zone) : (c.stance ? '<span class="ix-badge ix-c-slate">' + f.esc(c.stance) + '</span>' : '');
    return '<article class="ix-card ix-vc ix-qcard" data-qid="' + f.esc(c.id) + '"' + (big ? ' style="border-color:#2a4f86"' : '') + '>' +
      '<div class="ix-card-hd"><span class="ix-lbl">' + f.esc(c.category) + '</span>' + badge + '</div>' +
      '<h4>' + f.esc(c.question) + '</h4><div class="verdict">' + f.esc(c.verdict) + '</div>' +
      ((c.points || []).length ? '<ul>' + c.points.map(function (p) { return '<li>' + f.esc(p) + '</li>'; }).join('') + '</ul>' : '') +
      (c.risk ? '<div class="risk"><b>Risk:</b> ' + f.esc(c.risk) + '</div>' : '') +
      (pills ? '<div class="ix-pills">' + pills + '</div>' : '') + cites +
      '<div class="ix-foot">' + origin + '<span><button class="ix-link" data-log="' + f.esc(c.id) + '">Log a decision</button>' +
      (c.segment && cyc && cyc.segments[c.segment] ? ' · <button class="ix-link" data-cyc="' + c.segment + '">Cycle detail</button>' : '') + '</span></div></article>';
  }

  function wireCards(root) {
    root.querySelectorAll('[data-open]').forEach(function (b) { b.addEventListener('click', function () { openQuestion(b.dataset.open); }); });
    root.querySelectorAll('[data-rb]').forEach(function (b) { b.addEventListener('click', function () {
      I.go('track');
      var n = 0;
      (function seek() { var t = document.getElementById('ixRulebook'); if (t) t.scrollIntoView({ block: 'start', behavior: 'smooth' }); else if (n++ < 60) requestAnimationFrame(seek); })();
    }); });
    root.querySelectorAll('[data-rp]').forEach(function (b) { b.addEventListener('click', function () {
      I.replaySeg = b.dataset.rp; I.go('track');
      var n = 0;
      (function seek() { var t = document.getElementById('ixReplay'); if (t) t.scrollIntoView({ block: 'start', behavior: 'smooth' }); else if (n++ < 60) requestAnimationFrame(seek); })();
    }); });
    root.querySelectorAll('[data-log]').forEach(function (b) { b.addEventListener('click', function () { logDecision(b.dataset.log); }); });
    root.querySelectorAll('[data-cyc]').forEach(function (b) { b.addEventListener('click', function () { I.go('cycle', b.dataset.cyc); }); });
  }
  function renderGrid() {
    var qs = (data.questions || []).filter(function (c) { return !cat || c.category === cat; });
    var grid = el.querySelector('#ixQGrid');
    grid.innerHTML = qs.length ? qs.map(function (c) { return qcard(c); }).join('') : '<div class="ix-empty">No prepared answers in this category this week.</div>';
    wireCards(grid);
  }

  function dedupeHits(hits) {
    // Same document and same snippet shown twice adds nothing.
    var seen = {}, out = [];
    hits.forEach(function (h) {
      var k = (h.d.u || h.d.p || '') + '|' + String(h.d.d || '') + '|' + String(h.d.x || '').slice(0, 200);
      if (seen[k]) return;
      seen[k] = 1; out.push(h);
    });
    return out;
  }

  function evidenceList(hits, q) {
    if (!hits.length) return '<div class="ix-empty">No matching reports or broker statements. Try different words, or search all years.</div>';
    return hits.map(function (h, i) {
      var d = h.d;
      var href = d.u ? (/^https?:/.test(d.u) ? d.u : 'https://github.com/yieldchaser/Shipping/blob/main/' + d.u) : null;
      var link = href ? ' · <a class="ix-link" href="' + f.esc(href) + '" target="_blank" rel="noopener">open report</a>' : '';
      var tone = d.k === 'v' && d.v != null ? ' · tone <span style="color:' + f.toneColor(d.v) + '">' + f.tone(d.v) + '</span>' : '';
      return '<div class="ix-hit" id="ixEv' + (i + 1) + '"><div class="meta"><span class="n">[' + (i + 1) + ']</span>' + f.esc(d.p) + (d.s ? ' · ' + f.esc(d.s) : '') +
        ' · ' + f.dmy(d.d) + (d.k === 'r' ? ' · report summary' : ' · broker statement') + tone + link + '</div>' +
        (d.t ? '<div style="color:var(--text-bright);font-weight:600">' + f.esc(d.t) + '</div>' : '') + highlight(d.x, q) + '</div>';
    }).join('');
  }

  function cycleFacts(segs) {
    if (!cyc) return [];
    return segs.filter(function (s) { return cyc.segments[s]; }).map(function (s) {
      var c = cyc.segments[s];
      return c.label + ' Cycle Score ' + Math.round(c.score) + '/100 (' + c.zone + ', stance: ' + c.bias + ', 4-week change ' + f.signed(c.chg_4w, 1) + ') as of ' + c.week + '. ' + c.attribution;
    });
  }

  function synth(q, hits, out) {
    var e = engine();
    if (!engineReady(e)) { engineModal(); return; }
    var facts = cycleFacts(segsIn(q));
    var ctx = hits.map(function (h, i) { return '[' + (i + 1) + '] ' + h.d.p + ', ' + h.d.d + ': ' + String(h.d.x).slice(0, 900); }).join('\n\n');
    var sys = 'You are a shipping market analyst. Answer ONLY from the numbered excerpts and the computed facts. Never invent numbers, dates or names. ' +
      'Cite excerpts as [n] after each claim. If the excerpts do not answer the question, say so plainly. Plain English, at most 180 words, no headings.';
    var user = 'Question: ' + q + '\n\n' + (facts.length ? 'Computed facts (from the site’s Cycle Score):\n' + facts.join('\n') + '\n\n' : '') + 'Excerpts:\n' + ctx;
    out.innerHTML = '<div class="ix-skel" style="height:90px"></div>';
    var headers = { 'Content-Type': 'application/json' };
    if (e.key) headers.Authorization = 'Bearer ' + e.key;
    if (e.id === 'openrouter') { headers['HTTP-Referer'] = location.origin; headers['X-Title'] = 'Shipping Intelligence'; }
    var body = { temperature: 0.1, max_tokens: 700, messages: [{ role: 'system', content: sys }, { role: 'user', content: user }] };
    if (e.model) body.model = e.model;
    fetch(e.url, { method: 'POST', headers: headers, body: JSON.stringify(body) }).then(function (r) {
      if (!r.ok) return r.text().then(function (t) { throw new Error('HTTP ' + r.status + (t ? ': ' + t.slice(0, 160) : '')); });
      return r.json();
    }).then(function (j) {
      var txt = ((((j.choices || [])[0] || {}).message || {}).content || j.answer || '').replace(/<think>[\s\S]*?<\/think>/g, '').trim();
      if (!txt) throw new Error('empty answer');
      var evText = hits.map(function (h) { return h.d.x; }).join(' ') + ' ' + facts.join(' ') + ' ' + q;
      var grab = function (s) { return (s.match(/\d[\d,]*(?:\.\d+)?/g) || []).map(function (n) { return n.replace(/,/g, ''); }); };
      var evNums = grab(evText);
      var bad = grab(txt.replace(/\[\d+\]/g, '')).filter(function (n, i, a) { return n.length > 1 && evNums.indexOf(n) < 0 && a.indexOf(n) === i; });
      var html = f.esc(txt).replace(/\[(\d+)\]/g, function (m, n) { return '<sup data-ev="' + n + '">[' + n + ']</sup>'; });
      out.innerHTML = '<div class="ix-ans-body">' + html + '</div>' +
        (bad.length ? '<div class="ix-warn">Numbers not found in the excerpts: ' + f.esc(bad.slice(0, 8).join(', ')) + '. Treat them as unverified.</div>' : '') +
        '<div class="ix-note">Written by ' + f.esc(e.label + (e.model ? ' (' + e.model + ')' : '')) + ' from the excerpts below. Check the sources before relying on it.</div>';
      out.querySelectorAll('sup[data-ev]').forEach(function (s) {
        s.addEventListener('click', function () { var t = el.querySelector('#ixEv' + s.dataset.ev); if (t) t.scrollIntoView({ block: 'center', behavior: 'smooth' }); });
      });
    }).catch(function (err) {
      out.innerHTML = '<div class="ix-err">The engine call failed: ' + f.esc(err.message) + '. The search results below still stand. <button class="ix-link" data-eng>Check engine settings</button></div>';
      var b = out.querySelector('[data-eng]'); if (b) b.addEventListener('click', engineModal);
    });
  }

  function ask(q, allYears) {
    var box = el.querySelector('#ixAnswer');
    el.querySelector('#ixQ').value = q;
    var card = matchQuestion(q);
    box.innerHTML = card ? qcard(card, true) : '';
    if (card) { wireCards(box); drawEvidence(box, card); }
    var ev = document.createElement('div');
    ev.className = 'ix-card';
    if (card) ev.style.marginTop = '14px';
    var progTxt = allYears ? '<div class="ix-small ix-muted" id="ixProg">Loading years…</div>' : '';
    ev.innerHTML = progTxt + '<div class="ix-skel" style="height:120px"></div>';
    box.appendChild(ev);
    ensureIndex(allYears, q, function (done, total) {
      var p = ev.querySelector('#ixProg');
      if (p && total) p.textContent = 'Loading year ' + done + ' of ' + total + '…';
    }).then(function (ix) {
      var hits = dedupeHits(bm25(ix, q, 16)).slice(0, 8), e = engine();
      var synthBar = !hits.length ? '' : engineReady(e)
        ? '<button class="ix-btn ix-btn-primary" data-synth>Write an answer with ' + f.esc(e.label) + '</button>'
        : '<span class="ix-small ix-muted">Want a written summary? <button class="ix-link" data-eng>Connect a model</button> (your own key, stored only in this browser).</span>';
      var yearTxt = (allYears ? '' : ' (report summaries + broker notes from ' + idxYears.slice().sort().join(', ') + ')');
      ev.innerHTML = '<div class="ix-card-hd"><span class="ix-lbl">From the reports and broker notes</span><span class="ix-small ix-muted">' + f.plural(ix.N, 'document') +
        ' searched' + yearTxt + '</span></div>' +
        '<div id="ixSynth" style="margin-top:10px">' + synthBar + '</div>' +
        '<div style="margin-top:6px">' + evidenceList(hits, q) + '</div>' +
        (allYears ? '' : '<button class="ix-link" data-all style="margin-top:8px">Search all years</button>');
      var syn = ev.querySelector('[data-synth]'); if (syn) syn.addEventListener('click', function () { synth(q, hits, ev.querySelector('#ixSynth')); });
      var eng = ev.querySelector('[data-eng]'); if (eng) eng.addEventListener('click', engineModal);
      var all = ev.querySelector('[data-all]'); if (all) all.addEventListener('click', function () { ask(q, true); });
    }).catch(function (err) { ev.innerHTML = '<div class="ix-err">Search index failed to load: ' + f.esc(err.message) + '</div>'; });
    var top = box.getBoundingClientRect().top;
    if (top < 0 || top > window.innerHeight - 80) box.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }

  function openQuestion(id) {
    var c = (data.questions || []).filter(function (x) { return x.id === id; })[0];
    if (!c) return;
    var box = el.querySelector('#ixAnswer');
    box.innerHTML = qcard(c, true); wireCards(box); drawEvidence(box, c);
    el.querySelector('#ixQ').value = c.question;
    box.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }

  /* ---------------- decision log / thesis tracker ---------------- */
  function getLog() { try { return JSON.parse(ls('intel_decisions') || '[]'); } catch (e) { return []; } }
  function setLog(l) { ls('intel_decisions', JSON.stringify(l)); }
  function logDecision(qid) {
    var c = (data.questions || []).filter(function (x) { return x.id === qid; })[0] || {};
    var segOpts = Object.keys(cyc.segments).map(function (s) {
      return '<option value="' + s + '"' + (s === c.segment ? ' selected' : '') + '>' + f.esc(cyc.segments[s].label) + '</option>';
    }).join('');
    var box = I.drawer('Log a decision',
      '<p class="ix-small" style="line-height:1.5">Saved in this browser only. The Cycle Score at the time is stored so you can see later how the market moved against your view.</p>' +
      '<label for="ixLgSeg">Segment</label><select class="ix-select" id="ixLgSeg" style="width:100%">' + segOpts + '</select>' +
      '<label for="ixLgView">Your view</label><select class="ix-select" id="ixLgView" style="width:100%"><option>Bullish</option><option>Neutral</option><option>Bearish</option></select>' +
      '<label for="ixLgNote">Note</label><textarea class="ix-input" id="ixLgNote" rows="3" style="width:100%;resize:vertical" placeholder="e.g. Fixed 12-month TC; expect softening into Q2"></textarea>' +
      '<div style="display:flex;justify-content:flex-end;margin-top:12px"><button class="ix-btn ix-btn-primary" data-save>Save</button></div>', 'modal');
    box.querySelector('[data-save]').addEventListener('click', function () {
      var s = box.querySelector('#ixLgSeg').value, sc = cyc.segments[s];
      var l = getLog();
      l.unshift({ id: Date.now(), date: new Date().toISOString().slice(0, 10), seg: s, view: box.querySelector('#ixLgView').value,
        note: box.querySelector('#ixLgNote').value.trim(), q: c.question || null,
        score: sc ? Math.round(sc.score * 10) / 10 : null, zone: sc ? sc.zone : null, week: sc ? sc.week : null });
      setLog(l.slice(0, 200)); I.closeOverlay(); drawLog(); I.toast('Decision logged');
    });
  }
  function drawLog() {
    var l = getLog(), box = el.querySelector('#ixLog');
    if (!l.length) {
      box.innerHTML = '<div class="ix-empty">No decisions logged yet. Use “Log a decision” on any answer to keep a record of your calls against the Cycle Score.</div>';
      return;
    }
    I.table(box, [
      { k: 'date', label: 'Logged', fmt: function (r) { return f.dmy(r.date); } },
      { k: 'seg', label: 'Segment', fmt: function (r) { return f.esc((cyc.segments[r.seg] || {}).label || r.seg); } },
      { k: 'view', label: 'View' },
      { k: 'score', label: 'Score then', r: true, fmt: function (r) { return f.num(r.score) + ' <span class="ix-muted ix-small">' + f.esc(r.zone || '') + '</span>'; } },
      { k: 'now', label: 'Score now', r: true, sort: function (r) { var c = cyc.segments[r.seg]; return c ? c.score - r.score : null; },
        fmt: function (r) {
          var c = cyc.segments[r.seg]; if (!c) return '—';
          return f.num(c.score) + ' <span class="ix-small ' + (c.score > r.score ? 'ix-c-softgreen' : c.score < r.score ? 'ix-c-coral' : 'ix-muted') + '">(' + f.signed(c.score - r.score, 1) + ')</span>';
        } },
      { k: 'note', label: 'Note', cls: 'ix-wrap', fmt: function (r) { return f.esc(r.note || r.q || ''); } },
      { k: 'x', label: '', nosort: true, fmt: function (r) { return '<button class="ix-link" data-del="' + r.id + '" aria-label="Delete entry">Delete</button>'; } }
    ], l, {});
    box.insertAdjacentHTML('beforeend', '<div style="margin-top:8px"><button class="ix-link" data-exp>Export CSV</button></div>');
    box.querySelectorAll('[data-del]').forEach(function (b) {
      b.addEventListener('click', function (e) { e.stopPropagation(); setLog(getLog().filter(function (x) { return String(x.id) !== b.dataset.del; })); drawLog(); });
    });
    box.querySelector('[data-exp]').addEventListener('click', function () {
      I.csv('decision_log.csv', ['date', 'segment', 'view', 'score_then', 'zone_then', 'score_now', 'note'],
        getLog().map(function (r) { var c = cyc.segments[r.seg]; return [r.date, r.seg, r.view, r.score, r.zone, c ? c.score : '', r.note]; }));
    });
  }

  function draw() {
    var cats = data.categories || [], counts = {};
    (data.questions || []).forEach(function (q) { counts[q.category] = (counts[q.category] || 0) + 1; });
    el.innerHTML =
      '<div class="ix-h"><h3>Ask the desk</h3><span class="ix-engine">Engine: <span id="ixEngLbl"></span> <button class="ix-btn" data-eng aria-label="Answer engine settings">⚙ Engine</button></span></div>' +
      '<form class="ix-ask" id="ixAskForm" style="margin-top:0"><input class="ix-input" id="ixQ" placeholder="Ask about a segment, cargo, risk or broker view…" aria-label="Question" autocomplete="off">' +
      '<button class="ix-btn ix-btn-primary" type="submit">Search</button></form>' +
      '<div class="ix-note">Answers come first from computed data (Cycle Score, broker pulse, track record), then from a search of ' + searchScope() +
      '. Nothing leaves your browser unless you connect a model.</div>' +
      '<div id="ixAnswer" style="margin-top:14px"></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>Prepared answers</h3><span class="ix-meta">Refreshed with every weekly build.</span></div>' +
      '<div class="ix-chips" style="margin:0 0 12px"><button class="ix-chip" data-cat="" aria-pressed="' + (!cat) + '">All</button>' +
      cats.filter(function (c) { return counts[c]; }).map(function (c) { return '<button class="ix-chip" data-cat="' + f.esc(c) + '" aria-pressed="' + (cat === c) + '">' + f.esc(c) + ' <span class="ix-muted">' + counts[c] + '</span></button>'; }).join('') + '</div>' +
      '<div class="ix-qgrid" id="ixQGrid"></div></div>' +
      '<div class="ix-section"><div class="ix-h"><h3>Your decision log</h3><span class="ix-meta">Your calls vs the Cycle Score since you made them. Stored in this browser only.</span></div><div id="ixLog"></div></div>';
    updEngineLabel();
    el.querySelector('[data-eng]').addEventListener('click', engineModal);
    el.querySelector('#ixAskForm').addEventListener('submit', function (e) { e.preventDefault(); var q = el.querySelector('#ixQ').value.trim(); if (q) ask(q); });
    el.querySelectorAll('[data-cat]').forEach(function (b) {
      b.addEventListener('click', function () { cat = b.dataset.cat || null; el.querySelectorAll('[data-cat]').forEach(function (x) { x.setAttribute('aria-pressed', x === b); }); renderGrid(); });
    });
    renderGrid(); drawLog();
  }

  I.views.ask = {
    render: function (root) {
      el = root;
      return Promise.all([I.load('ask_playbook.json'), I.load('cycle_score.json')]).then(function (r) {
        data = r[0]; cyc = r[1]; draw();
        if (pending) { var q = pending; pending = null; ask(q); }
        if (pendingQ) { var id = pendingQ; pendingQ = null; openQuestion(id); }
      });
    },
    ask: function (q) { if (!data) { pending = q; return; } ask(q); },
    openQuestion: function (id) { if (!data) { pendingQ = id; return; } openQuestion(id); }
  };
})();
