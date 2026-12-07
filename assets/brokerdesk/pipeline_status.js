/* Pipeline status: header pill + right slide-over drawer.
 * Source: data/audit/e2e_freshness.json (relative path, works under the /Shipping/ sub-path).
 * Public API: window.PipelineStatus = { open(), close(), summary, whenReady(cb), refresh() }.
 *
 * Status mapping (a row is OK only when its own status text says it is current):
 *   CURRENT, REFERENCE                      -> ok         (green)
 *   PARSE BEHIND, DUE, LAGGING, unknown     -> warn       (amber)
 *   STALE, or any stage RED                 -> stale      (coral)
 *   SUPERSEDED                              -> superseded (slate; excluded from the OK total)
 */
(function () {
  'use strict';

  var URL = 'data/audit/e2e_freshness.json';
  var MINUS = '−';
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var STAGES = [['fetched', 'Fetched'], ['parsed', 'Parsed'], ['tables', 'Tables'], ['series', 'Series']];
  var LEVEL_RANK = { ok: 0, warn: 1, stale: 2 };
  var LEVEL_LABEL = { ok: 'OK', warn: 'Warning', stale: 'Stale', superseded: 'Superseded' };

  var summary = { ready: false, failed: false, total: 0, active: 0, ok: 0, warn: 0, stale: 0, superseded: 0, asOf: '', level: 'ok', text: 'Loading…' };
  var rows = [];
  var readyCbs = [];
  var pill = null, drawer = null, backdrop = null, opener = null, isOpen = false, loadPromise = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : (many || one + 's')); }
  function fmtDate(s) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
    return m ? (+m[3]) + ' ' + MONTHS[+m[2] - 1] + ' ' + m[1] : '—';
  }
  function fmtMonth(y, mo) { return MONTHS[+mo - 1] + ' ' + y; }
  function cap(s) { return String(s || '').replace(/(^|[\s\-_])([a-z])/g, function (m, a, b) { return (a === '-' || a === '_' ? ' ' : a) + b.toUpperCase(); }); }
  // Remove internal repository paths from any text that reaches the screen.
  function scrub(s) {
    return String(s || '').replace(/\b\d{4}-\d{2}-\d{2}\b/g, fmtDate).replace(/\b(?:corpus|data)\/[\w\-\/.]+/g, '').replace(/\s{2,}/g, ' ').replace(/\s+([,.;)])/g, '$1').replace(/\(\s*\)/g, '').trim();
  }

  function headOf(status) {
    var m = /^[A-Za-z][A-Za-z ]*/.exec(String(status || ''));
    return m ? m[0].trim().toUpperCase() : '';
  }

  function classify(p) {
    var head = headOf(p.status);
    var level;
    if (head === 'SUPERSEDED') return { level: 'superseded', head: head };
    if (head === 'CURRENT' || head === 'REFERENCE') level = 'ok';
    else if (head === 'STALE') level = 'stale';
    else if (head === 'PARSE BEHIND' || head === 'DUE' || head === 'LAGGING' || head === 'BEHIND') level = 'warn';
    else if (!head) level = p.overall === 'RED' ? 'stale' : (p.overall === 'AMBER' ? 'warn' : 'ok');
    else level = 'warn'; // an unrecognised status is never shown green
    var stages = p.stages || {};
    Object.keys(stages).forEach(function (k) {
      var st = String((stages[k] || {}).state || '').toUpperCase();
      var lv = st === 'RED' ? 'stale' : (st === 'AMBER' ? 'warn' : 'ok');
      if (LEVEL_RANK[lv] > LEVEL_RANK[level]) level = lv;
    });
    if (p.overall === 'RED' && level !== 'stale') level = 'stale';
    return { level: level, head: head };
  }

  function humanDetail(p, head) {
    var st = String(p.status || '');
    var m;
    if (head === 'SUPERSEDED') {
      var via = /corpus\/[^\/]+\/([\w\-]+)/.exec(st);
      var since = /since (\d{4})-(\d{2})/.exec(st);
      var last = /last issue on this channel (\d{4}-\d{2}-\d{2})/.exec(st);
      return 'New issues now arrive via ' + (via ? cap(via[1]) : 'another channel') + (since ? ' (since ' + fmtMonth(since[1], since[2]) + ')' : '') +
        '.' + (last ? ' Last issue on this channel: ' + fmtDate(last[1]) + '.' : '');
    }
    if (head === 'PARSE BEHIND') {
      m = /(\d+) recent issue/.exec(st);
      var n = m ? +m[1] : null;
      return n == null ? 'Parsing is behind the latest fetched issues.' : 'Parsing is behind: ' + plural(n, 'recent issue') + ' fetched but not yet parsed.';
    }
    if (head === 'DUE' || head === 'STALE') {
      m = /\((\d+)d(?:, cadence (\w+))?\)/.exec(st);
      var days = m ? +m[1] : p.days_ago;
      var cad = m && m[2] ? m[2] : String(p.frequency || '').toLowerCase();
      var lead = head === 'DUE' ? 'Next issue is due: ' : 'Stale: ';
      return lead + (isNum(days) ? plural(days, 'day') + ' since the last issue' : 'overdue') + (cad ? ' (' + cad + ' cadence).' : '.');
    }
    if (head === 'REFERENCE') return 'Reference library; no scheduled updates.';
    if (head === 'CURRENT') {
      var d = isNum(p.days_ago) ? p.days_ago : (/\((\d+)d\)/.exec(st) || [])[1];
      return d != null && d !== '' ? 'Latest issue ' + plural(+d, 'day') + ' ago.' : 'Current.';
    }
    return scrub(st) || '';
  }

  function stageInfo(p) {
    var out = [];
    var stages = p.stages || {};
    STAGES.forEach(function (s) {
      var x = stages[s[0]];
      if (!x) return;
      var state = String(x.state || '').toUpperCase();
      var lv = state === 'RED' ? 'stale' : (state === 'AMBER' ? 'warn' : 'ok');
      var exempt = /exempt/i.test(String(x.extra || ''));
      out.push({ label: s[1], level: exempt ? 'superseded' : lv, exempt: exempt, note: lv === 'ok' ? '' : scrub(x.detail) });
    });
    return out;
  }

  function compute(data) {
    rows = (data.publishers || []).map(function (p) {
      var c = classify(p);
      return {
        name: String(p.publisher || '').trim(), level: c.level, head: c.head, detail: humanDetail(p, c.head),
        latest: p.latest_raw_date || p.latest_md_date || '', days: isNum(p.days_ago) ? p.days_ago : null,
        frequency: p.frequency || '', stages: stageInfo(p)
      };
    });
    var s = summary;
    s.total = rows.length; s.ok = 0; s.warn = 0; s.stale = 0; s.superseded = 0;
    rows.forEach(function (r) { s[r.level]++; });
    s.active = s.total - s.superseded;
    s.asOf = data.generated || '';
    s.level = s.stale ? 'stale' : (s.warn ? 'warn' : 'ok');
    s.text = s.ok + '/' + s.active + ' OK' + (s.warn ? ' · ' + s.warn + ' warn' : '') + (s.stale ? ' · ' + s.stale + ' stale' : '');
    s.ready = true; s.failed = false;
  }

  /* ------------------------------------------------------------------ pill */
  function renderPill() {
    if (!pill) return;
    var s = summary;
    if (!s.ready) {
      var txt = s.failed ? 'Broker reports unavailable' : 'Broker reports…';
      pill.innerHTML = '<span class="ps-dot" aria-hidden="true"></span><span>' + txt + '</span><span class="ps-caret" aria-hidden="true">▾</span>';
      pill.setAttribute('aria-label', s.failed ? 'Pipeline status unavailable. Open for details.' : 'Pipeline status loading');
      return;
    }
    pill.innerHTML = '<span class="ps-dot ps-' + s.level + '" aria-hidden="true"></span><span>' + s.ok + '/' + s.active + ' OK</span>' +
      (s.warn ? '<span class="ps-long ps-warn-txt"> · ' + s.warn + ' warn</span>' : '') +
      (s.stale ? '<span class="ps-long ps-stale-txt"> · ' + s.stale + ' stale</span>' : '') +
      '<span class="ps-caret" aria-hidden="true">▾</span>';
    pill.title = 'Broker report pipelines as of ' + fmtDate(s.asOf) + (s.superseded ? ' (' + s.superseded + ' superseded channel not counted)' : '');
    pill.setAttribute('aria-label', 'Broker report pipeline status: ' + s.ok + ' of ' + s.active + ' pipelines OK, ' + plural(s.warn, 'warning') + ', ' + s.stale + ' stale. Open details.');
  }

  /* The pill lives in the Intelligence tab's sub-bar, not the global header (owner, 2026-12-07).
     That sub-bar is built lazily when the tab first opens, so wait for it. */
  var waitingForHost = false;
  function intelHost() { return document.querySelector('#tab-intelligence .ix-subbar > div:last-child'); }
  function mountPill() {
    if (pill || !document.body) return;
    var host = intelHost();
    if (!host) {
      if (!waitingForHost && window.MutationObserver) {
        waitingForHost = true;
        var mo = new MutationObserver(function () { if (intelHost()) { mo.disconnect(); waitingForHost = false; mountPill(); } });
        mo.observe(document.body, { childList: true, subtree: true });
      }
      return;
    }
    pill = document.createElement('button');
    pill.type = 'button';
    pill.className = 'ps-pill';
    pill.id = 'pipelineStatusPill';
    pill.setAttribute('aria-haspopup', 'dialog');
    pill.setAttribute('aria-expanded', 'false');
    host.insertBefore(pill, host.firstChild);
    pill.addEventListener('click', function () { if (isOpen) close(); else open(); });
    renderPill();
  }

  /* ---------------------------------------------------------------- drawer */
  function buildDrawer() {
    if (drawer) return;
    backdrop = document.createElement('div');
    backdrop.className = 'ps-backdrop';
    backdrop.addEventListener('click', close);
    drawer = document.createElement('aside');
    drawer.className = 'ps-drawer';
    drawer.id = 'pipelineStatusDrawer';
    drawer.setAttribute('role', 'dialog');
    drawer.setAttribute('aria-modal', 'true');
    drawer.setAttribute('aria-labelledby', 'psTitle');
    drawer.setAttribute('aria-hidden', 'true');
    drawer.innerHTML = '<div class="ps-head"><div class="ps-head-row"><div><h2 class="ps-title" id="psTitle">Broker Report Pipelines</h2><div class="ps-asof" id="psAsOf"></div></div>' +
      '<button type="button" class="ps-close" id="psClose" aria-label="Close pipeline status">×</button></div><div class="ps-summary" id="psSummary"></div></div>' +
      '<div class="ps-body" id="psBody"></div>';
    document.body.appendChild(backdrop);
    document.body.appendChild(drawer);
    drawer.querySelector('#psClose').addEventListener('click', close);
    drawer.addEventListener('keydown', trapTab);
  }

  function chip(level, text) {
    return '<span class="ps-chip"><span class="ps-dot ps-' + level + '" aria-hidden="true"></span>' + esc(text) + '</span>';
  }

  function cardHtml(r) {
    var stages = r.stages.map(function (s) {
      return '<span class="ps-stage" title="' + esc(s.exempt ? 'Not applicable for this channel' : (s.note || 'On schedule')) + '"><span class="ps-dot ps-' + s.level + '" aria-hidden="true"></span>' + esc(s.label) + '</span>';
    }).join('');
    var notes = r.stages.filter(function (s) { return s.note && !s.exempt; }).map(function (s) {
      return '<span class="ps-stage-note">' + esc(s.label) + ': ' + esc(s.note) + '</span>';
    }).join('');
    return '<div class="ps-card ps-' + r.level + '"><div class="ps-card-top"><div class="ps-name">' + esc(r.name) + '</div>' +
      '<span class="ps-chip ps-state"><span class="ps-dot ps-' + r.level + '" aria-hidden="true"></span>' + LEVEL_LABEL[r.level] + '</span></div>' +
      (r.detail ? '<div class="ps-detail">' + esc(r.detail) + '</div>' : '') +
      '<div class="ps-detail">Latest issue ' + esc(fmtDate(r.latest)) + (r.frequency ? ' · ' + esc(r.frequency.toLowerCase()) : '') + '</div>' +
      '<div class="ps-stages">' + stages + notes + '</div></div>';
  }

  function renderDrawer() {
    if (!drawer) return;
    var s = summary, sum = drawer.querySelector('#psSummary'), body = drawer.querySelector('#psBody'), asOf = drawer.querySelector('#psAsOf');
    if (!s.ready) {
      asOf.textContent = '';
      sum.innerHTML = '';
      body.innerHTML = s.failed
        ? '<div class="ps-error">Pipeline status could not be loaded.</div><button type="button" class="dx-more" id="psRetry">Retry</button>'
        : '<div class="ps-foot">Loading pipeline status…</div>';
      var rt = body.querySelector('#psRetry');
      if (rt) rt.addEventListener('click', function () { refresh(); });
      return;
    }
    asOf.textContent = 'As of ' + fmtDate(s.asOf) + ' · ' + plural(s.active, 'active pipeline');
    sum.innerHTML = chip('ok', s.ok + ' OK') + (s.warn ? chip('warn', s.warn + ' warn') : '') + (s.stale ? chip('stale', s.stale + ' stale') : '') +
      (s.superseded ? chip('superseded', s.superseded + ' superseded') : '');
    var by = function (lv) { return rows.filter(function (r) { return r.level === lv; }); };
    var attention = by('stale').concat(by('warn'));
    var html = '';
    if (attention.length) html += '<div class="ps-group">Needs attention (' + attention.length + ')</div>' + attention.map(cardHtml).join('');
    var sup = by('superseded');
    if (sup.length) html += '<div class="ps-group">Superseded (' + sup.length + ')</div>' + sup.map(cardHtml).join('');
    var ok = by('ok').sort(function (a, b) { return a.name.localeCompare(b.name); });
    html += '<div class="ps-group">Operating normally (' + ok.length + ')</div>' + ok.map(function (r) {
      return '<div class="ps-row"><span class="ps-row-name"><span class="ps-dot ps-ok" aria-hidden="true"></span><span>' + esc(r.name) + '</span></span>' +
        '<span class="ps-row-meta">' + (r.latest ? esc(fmtDate(r.latest)) : esc(r.head === 'REFERENCE' ? 'Reference' : '—')) + '</span></div>';
    }).join('');
    html += '<div class="ps-foot">Each pipeline runs fetch → parse → tables → series. A pipeline counts as OK only when its latest issue is on schedule; behind-schedule, due and stale pipelines are listed above. ' +
      (s.superseded ? 'Superseded channels have been replaced by another source and are not counted in the total.' : '') + '</div>';
    body.innerHTML = html;
  }

  function focusables() {
    return Array.prototype.slice.call(drawer.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')).filter(function (n) { return !n.disabled && n.offsetParent !== null; });
  }
  function trapTab(e) {
    if (e.key !== 'Tab') return;
    var f = focusables();
    if (!f.length) { e.preventDefault(); return; }
    var first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  function open() {
    mountPill();
    buildDrawer();
    if (isOpen) return;
    opener = document.activeElement && document.activeElement !== document.body ? document.activeElement : pill;
    isOpen = true;
    renderDrawer();
    if (!summary.ready && !loadPromise) refresh();
    backdrop.classList.add('ps-open');
    drawer.classList.add('ps-open');
    drawer.setAttribute('aria-hidden', 'false');
    if (pill) pill.setAttribute('aria-expanded', 'true');
    var c = drawer.querySelector('#psClose');
    if (c) c.focus();
  }
  function close() {
    if (!isOpen) return;
    isOpen = false;
    backdrop.classList.remove('ps-open');
    drawer.classList.remove('ps-open');
    drawer.setAttribute('aria-hidden', 'true');
    if (pill) pill.setAttribute('aria-expanded', 'false');
    var back = opener && document.contains(opener) ? opener : pill;
    if (back && back.focus) back.focus({ preventScroll: true });
    opener = null;
  }
  document.addEventListener('keydown', function (e) {
    if (isOpen && (e.key === 'Escape' || e.code === 'Escape')) { e.preventDefault(); e.stopPropagation(); close(); }
  }, true);

  /* ------------------------------------------------------------------ data */
  function fire() {
    renderPill();
    renderDrawer();
    var cbs = readyCbs.splice(0);
    cbs.forEach(function (cb) { try { cb(summary); } catch (e) { console.warn('[pipeline status] callback', e); } });
    try { window.dispatchEvent(new CustomEvent('pipelinestatus:ready', { detail: summary })); } catch (e2) {}
  }
  function refresh() {
    summary.failed = false;
    renderPill();
    loadPromise = fetch(URL, { cache: 'no-cache' }).then(function (r) {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    }).then(function (j) {
      compute(j);
      loadPromise = null;
      fire();
      return summary;
    }).catch(function (e) {
      console.warn('[pipeline status] load failed', e);
      summary.ready = false; summary.failed = true; summary.text = 'Unavailable';
      loadPromise = null;
      renderPill();
      renderDrawer();
      return summary;
    });
    return loadPromise;
  }
  function whenReady(cb) {
    if (summary.ready) { cb(summary); return; }
    readyCbs.push(cb);
  }

  window.PipelineStatus = {
    open: open, close: close, refresh: refresh, whenReady: whenReady,
    summary: summary,
    get rows() { return rows; }
  };

  function init() { mountPill(); refresh(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
