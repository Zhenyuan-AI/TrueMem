/* TrueMem task hall person panel.
 * Target: apps/web/public/task_hall_person_panel.js
 * Same-origin GET /api/tasks/dashboard only; no writes. */
(function () {
  'use strict';
  var cfg = window.TM_TASK_HALL_PERSON_PANEL || {};
  if (cfg.enabled === false) return;
  var BAR = '.task-filter-bar', STRIP = '#taskAttendanceStrip', LIST = '#taskTicketList';
  var API = '/api/tasks/dashboard';
  var GROUPS = [
    ['in_progress', '正在进行'], ['open', '待办'], ['review', '待验收'],
    ['blocked', '阻塞'], ['done', '近期已完成']
  ];
  var state = { data: null, at: 0, index: {}, agent: '', query: '', panel: null, search: null, pending: null };
  var observer = null, timer = null, dismissBound = false;
  function onOutsideClick(ev) {
    if (!state.panel || !state.panel.isConnected) return;
    var t = ev.target;
    if (state.panel.contains(t)) return;
    var strip = document.querySelector(STRIP);
    if (strip && strip.contains(t) && t.closest && t.closest('.task-att-pill')) return;
    closePanel();
  }
  function onEscapeKey(ev) {
    if (ev.key === 'Escape' && state.panel && state.panel.isConnected) closePanel();
  }
  function bindDismiss() {
    if (dismissBound) return;
    dismissBound = true;
    document.addEventListener('click', onOutsideClick, true);
    document.addEventListener('keydown', onEscapeKey);
  }
  function unbindDismiss() {
    if (!dismissBound) return;
    dismissBound = false;
    document.removeEventListener('click', onOutsideClick, true);
    document.removeEventListener('keydown', onEscapeKey);
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function norm(v) { return v == null ? '' : String(v).trim(); }
  function key(v) { return norm(v).toLowerCase(); }
  function byTime(a, b) { return norm(b.updated_at).localeCompare(norm(a.updated_at)); }
  function injectStyle() {
    if (document.getElementById('tm-task-person-style')) return;
    var s = el('style'); s.id = 'tm-task-person-style';
    s.textContent = [
      '.tm-task-search-wrap{display:inline-flex;align-items:center;max-width:100%}',
      '#tmTaskSearch{min-width:190px;padding:7px 10px;border:1px solid var(--line,#d9d2c5);border-radius:10px;background:var(--card,#fffdf8);font:inherit}',
      '.tm-person-panel{margin-top:10px;padding:12px;border:1px solid var(--line,#d9d2c5);border-radius:14px;background:var(--card,#fffdf8);color:var(--ink,#2b2418)}',
      '.tm-person-head{display:flex;align-items:center;justify-content:space-between;gap:8px}',
      '.tm-person-title{font-size:15px;line-height:1.4}',
      '.tm-person-close{min-height:36px;padding:4px 10px;border:1px solid var(--line,#d9d2c5);border-radius:999px;background:transparent;color:inherit;cursor:pointer}',
      '.tm-person-status{margin:6px 0;font-size:12px;line-height:1.55;color:var(--ink-variant,#6b6255)}',
      '.tm-person-status.is-error{color:var(--cinnabar,#a33a2b)}',
      '.tm-person-group{margin-top:10px}.tm-person-group-head{display:flex;align-items:center;gap:6px;margin-bottom:4px;font-size:13px}',
      '.tm-person-empty{font-size:12px;color:var(--ink-variant,#6b6255)}',
      '.tm-person-ticket{display:flex;flex-wrap:wrap;align-items:center;gap:6px;width:100%;min-height:40px;text-align:left;padding:7px 8px;margin:4px 0;border:1px solid var(--line,#e4ddd0);border-radius:10px;background:#fff;color:inherit;cursor:pointer}',
      '.tm-person-ticket:hover{border-color:var(--primary,#b5651d)}.tm-person-id{font-family:ui-monospace,monospace;font-size:11px;color:var(--primary,#b5651d)}',
      '.tm-person-name{flex:1 1 180px;font-size:12.5px;line-height:1.45}.tm-person-meta{font-size:11px;color:var(--ink-variant,#6b6255)}',
      '.tm-person-hit{outline:2px solid var(--primary,#b5651d);outline-offset:2px}',
      '@media(max-width:520px){.tm-task-search-wrap{display:flex;width:100%}#tmTaskSearch{width:100%;min-width:0;min-height:44px}.tm-person-close{min-height:44px;min-width:44px}.tm-person-ticket{min-height:44px;padding:9px 10px}}'
    ].join('');
    document.head.appendChild(s);
  }
  function indexTickets(data) {
    var map = {};
    (data && data.tickets || []).forEach(function (t) {
      if (t && t.id) map[t.id] = key([t.id, t.title, t.to, t.result].join(' '));
    });
    return map;
  }
  function loadData(force) {
    if (!force && state.data && Date.now() - state.at < 30000) return Promise.resolve(state.data);
    if (state.pending) return state.pending;
    state.pending = fetch(API, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (d) { state.data = d || {}; state.at = Date.now(); state.index = indexTickets(state.data); return state.data; })
      .then(function (d) { state.pending = null; return d; }, function (e) { state.pending = null; throw e; });
    return state.pending;
  }
  function applySearch() {
    var q = key(state.query), list = document.querySelector(LIST), cards = document.querySelectorAll(LIST + ' > *');
    var exactCard = null;
    var visibleCount = 0;
    Array.prototype.forEach.call(cards, function (card) {
      if (card.id === 'tmTaskSearchEmpty') return;
      var id = card.getAttribute('data-ticket-card') || '';
      var idKey = key(id);
      var hay = state.index[id] || key(card.textContent);
      var hit = !q || hay.indexOf(q) !== -1;
      card.style.display = hit ? '' : 'none';
      if (hit) visibleCount += 1;
      if (q && idKey && idKey === q) exactCard = card;
    });
    if (exactCard && list && list.firstChild !== exactCard) {
      list.insertBefore(exactCard, list.firstChild);
    }
    if (list) {
      var emptyEl = document.getElementById('tmTaskSearchEmpty');
      if (q && visibleCount === 0) {
        if (!emptyEl) {
          emptyEl = el('div', 'tm-task-search-empty');
          emptyEl.id = 'tmTaskSearchEmpty';
          emptyEl.style.cssText = 'position:relative;z-index:2;margin-bottom:36px;padding:22px 16px;text-align:center;border:1px dashed var(--outline,#d5d8de);border-radius:12px;background:var(--surface,#fff);color:var(--ink-variant,#6b6255);font-size:13px;display:flex;flex-direction:column;align-items:center;gap:8px;';
          var msgNode = el('div', 'tm-task-search-empty-msg', '');
          var clr = el('button', 'pill-btn pill-outline', '清空搜索');
          clr.id = 'tmTaskSearchClearBtn';
          clr.type = 'button';
          clr.style.cssText = 'position:relative;z-index:3;padding:6px 14px;font-size:12px;min-height:34px;cursor:pointer;';
          clr.addEventListener('click', function (ev) {
            ev.stopPropagation();
            state.query = '';
            if (state.search) state.search.value = '';
            applySearch();
          });
          emptyEl.appendChild(msgNode);
          emptyEl.appendChild(clr);
          list.appendChild(emptyEl);
        }
        var msgEl = emptyEl.querySelector('.tm-task-search-empty-msg');
        var nextTxt = '未找到与「' + norm(state.query) + '」匹配的工单';
        if (msgEl && msgEl.textContent !== nextTxt) msgEl.textContent = nextTxt;
        emptyEl.style.display = 'flex';
      } else if (emptyEl) {
        emptyEl.style.display = 'none';
      }
    }
  }
  function mountSearch() {
    var bar = document.querySelector(BAR);
    if (!bar || document.getElementById('tmTaskSearch')) return;
    var wrap = el('span', 'tm-task-search-wrap'), input = el('input', 'clean-input tm-task-search');
    input.id = 'tmTaskSearch'; input.type = 'search';
    input.placeholder = '搜索工单号 / 标题 / 收件人 / 结果';
    input.setAttribute('aria-label', '搜索工单');
    input.addEventListener('input', function () { state.query = input.value; applySearch(); });
    wrap.appendChild(input); bar.appendChild(wrap); state.search = input; applySearch();
  }
  function ensurePanel() {
    if (state.panel && state.panel.isConnected) return state.panel;
    var strip = document.querySelector(STRIP);
    if (!strip) return null;
    var p = el('section', 'tm-person-panel'); p.id = 'tmTaskPersonPanel'; p.setAttribute('aria-live', 'polite');
    var head = el('div', 'tm-person-head'), title = el('strong', 'tm-person-title');
    title.id = 'tmTaskPersonTitle';
    var close = el('button', 'tm-person-close', '收起'); close.type = 'button';
    close.addEventListener('click', closePanel);
    head.appendChild(title); head.appendChild(close); p.appendChild(head);
    var body = el('div', 'tm-person-body'); body.id = 'tmTaskPersonBody'; p.appendChild(body);
    strip.insertAdjacentElement('afterend', p); state.panel = p; bindDismiss(); return p;
  }
  function closePanel() {
    unbindDismiss();
    if (state.panel && state.panel.parentNode) state.panel.parentNode.removeChild(state.panel);
    state.panel = null; state.agent = '';
    var sel = document.getElementById('taskAssigneeFilter');
    if (sel && sel.value && sel.value !== 'all') {
      sel.value = 'all';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    }
  }
  function jumpToTicket(id) {
    var list = document.querySelector(LIST);
    var card = list ? list.querySelector('[data-ticket-card="' + norm(id).replace(/"/g, '') + '"]') : null;
    if (card) {
      if (card.scrollIntoView) card.scrollIntoView({ behavior: 'smooth', block: 'center' });
      card.classList.add('tm-person-hit');
      setTimeout(function () { card.classList.remove('tm-person-hit'); }, 1800);
      return;
    }
    var body = document.getElementById('tmTaskPersonBody');
    if (body) {
      var note = body.querySelector('.tm-person-note');
      if (!note) { note = el('p', 'tm-person-status tm-person-note'); body.appendChild(note); }
      note.textContent = '该工单当前不在任务列表（可能为已完成历史或被筛选隐藏）。';
    }
    if (list && list.scrollIntoView) list.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  function ticketButton(t) {
    var b = el('button', 'tm-person-ticket'); b.type = 'button'; b.setAttribute('data-ticket-jump', t.id);
    b.appendChild(el('span', 'tm-person-id', t.id));
    b.appendChild(el('span', 'tm-person-name', norm(t.title)));
    var meta = [];
    if (t.updated_at) meta.push('更新 ' + norm(t.updated_at).slice(0, 16));
    if (t.priority === 'high' || t.priority === 'urgent') meta.push('高优');
    b.appendChild(el('span', 'tm-person-meta', meta.join(' · ')));
    b.addEventListener('click', function () { jumpToTicket(t.id); });
    return b;
  }
  function render(agent, data) {
    var body = document.getElementById('tmTaskPersonBody');
    if (!body) return;
    body.textContent = '';
    var all = (data && data.tickets || []).filter(function (t) { return norm(t.to) === agent; });
    var counts = {};
    GROUPS.forEach(function (g) { counts[g[0]] = all.filter(function (t) { return t.state === g[0]; }).length; });
    var shown = GROUPS.reduce(function (n, g) { return n + counts[g[0]]; }, 0);
    var extra = all.length - shown;
    body.appendChild(el('p', 'tm-person-status', '共 ' + all.length + ' 张：' + GROUPS.map(function (g) {
      return g[1] + ' ' + counts[g[0]];
    }).join(' · ') + (extra > 0 ? ' · 其他状态 ' + extra : '')));
    GROUPS.forEach(function (g) {
      var total = counts[g[0]], items = all.filter(function (t) { return t.state === g[0]; }).sort(byTime);
      if (g[0] === 'done') items = items.slice(0, 10);
      var box = el('div', 'tm-person-group'), head = el('div', 'tm-person-group-head');
      head.appendChild(el('strong', '', g[1]));
      head.appendChild(el('span', 'mono-xs', g[0] === 'done' ? ' 近期 ' + items.length + ' / 共 ' + total : ' ' + items.length));
      box.appendChild(head);
      if (!items.length) box.appendChild(el('div', 'tm-person-empty', '暂无'));
      items.forEach(function (t) { box.appendChild(ticketButton(t)); });
      body.appendChild(box);
    });
  }
  function openPanel(agent) {
    if (!agent) return;
    if (state.agent === agent && state.panel && state.panel.isConnected) { closePanel(); return; }
    state.agent = agent;
    var p = ensurePanel();
    if (!p) return;
    document.getElementById('tmTaskPersonTitle').textContent = agent + ' · 专属工作与历史';
    var body = document.getElementById('tmTaskPersonBody');
    body.textContent = ''; body.appendChild(el('p', 'tm-person-status', '正在读取该伙伴的工单...'));
    loadData().then(function (d) { if (state.agent === agent) render(agent, d); }, function (e) {
      if (state.agent !== agent) return;
      body.textContent = ''; body.appendChild(el('p', 'tm-person-status is-error', '读取失败：' + (e && e.message ? e.message : '网络异常')));
    });
    if (p.scrollIntoView) p.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  function bindStrip() {
    var strip = document.querySelector(STRIP);
    if (!strip || strip.getAttribute('data-tm-person-bound')) return;
    strip.setAttribute('data-tm-person-bound', '1');
    strip.addEventListener('click', function (ev) {
      var pill = ev.target && ev.target.closest ? ev.target.closest('.task-att-pill') : null;
      if (!pill || !strip.contains(pill)) return;
      var agent = pill.getAttribute('data-agent') || '';
      if (agent) openPanel(agent);
    });
  }
  function observe() {
    if (observer) observer.disconnect();
    var root = document.querySelector('#view-tasks') || document.body;
    observer = new MutationObserver(function () {
      clearTimeout(timer); timer = setTimeout(function () {
        mountSearch(); bindStrip(); if (state.query) applySearch();
      }, 120);
    });
    observer.observe(root, { childList: true, subtree: true });
  }
  function start() { injectStyle(); mountSearch(); bindStrip(); observe(); loadData().catch(function () {}); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
