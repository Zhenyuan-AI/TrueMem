/* TrueMem legacy teams widget v3 (TK-B8B00C).
 * Target: apps/web/public/legacy_teams_widget.js (served as /legacy_teams_widget.js).
 * Same-origin session only: GET /v1/teams, GET /api/bots/all, POST /v1/teams, /v1/teams/delete, /v1/bots/rename. */
(function () {
  'use strict';
  var cfg = window.TM_LEGACY_TEAMS_WIDGET || {};
  if (cfg.enabled === false) return;
  var ROOT = '#botsPairedGrid', CARD = 'article.bot-card-v5';
  var API = { teams: '/v1/teams', del: '/v1/teams/delete', rename: '/v1/bots/rename', bots: '/api/bots/all' };
  var state = { teams: [], bots: [], botMap: {}, names: {}, team: '', dept: '', online: '', query: '', error: '', notice: '', dom: null, modal: null, readOnly: cfg.readOnly === true || cfg.canWrite === false || cfg.writeEnabled === false, permissionDenied: false };
  var host, observer, debounce;
  function el(tag, attrs, label) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { if (k === 'class') n.className = attrs[k]; else n.setAttribute(k, attrs[k]); });
    if (label != null) n.textContent = label; return n;
  }
  function text(v) { return v == null ? '' : String(v); } function norm(v) { return text(v).trim(); } function key(v) { return text(v).toLowerCase(); }
  function canWrite() { return !state.readOnly && !state.permissionDenied; }
  function writeError() { return state.readOnly ? '当前为只读模式，未发起写请求。' : '无权限：仅 owner/dispatcher 可执行写操作。'; }
  function getAgent(card) { var n = card.querySelector('[data-agent]'); return n ? norm(n.getAttribute('data-agent')) : ''; } function getDept(b) { return norm(b && b.department); } function isOnline(b) { return key(b && b.checkin_status) === 'online'; }
  function inTeam(team, id) { var k = key(id); return (Array.isArray(team.members) ? team.members : []).some(function (m) { return key(m) === k; }); }
  function nameOf(id) { return state.names[key(id)] || ''; } function teamsOf(id) { return state.teams.filter(function (t) { return inTeam(t, id); }); } function addOption(select, value, label) { var o = el('option', {}, label); o.value = value; select.appendChild(o); }
  function fillSelect(select, firstLabel, items, withNone, current) {
    if (!select) return '';
    while (select.firstChild) select.removeChild(select.firstChild);
    addOption(select, '', firstLabel); if (withNone) addOption(select, '__none__', '未分组');
    items.forEach(function (it) { addOption(select, it.value, it.label); });
    var keep = ''; Array.prototype.forEach.call(select.options, function (o) { if (o.value === current) keep = current; });
    select.value = keep; return keep;
  }
  function request(method, path, body) {
    var opts = { method: method, credentials: 'same-origin', headers: { 'Accept': 'application/json' } };
    if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok || d.ok === false) { var e = new Error(text(d.error) || ('HTTP ' + r.status)); e.status = r.status; throw e; }
        return d;
      });
    });
  }
  function injectStyle() {
    if (document.getElementById('tm-legacy-widget-style')) return;
    var s = el('style', { id: 'tm-legacy-widget-style' });
    s.textContent = [
      '.tm-legacy-widget{border:1px solid var(--outline,#d8d8d8);border-radius:14px;padding:14px;margin:0 0 14px;background:var(--surface,#fff);display:flex;flex-direction:column;gap:10px}.tm-head{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}.tm-head h2{font-size:15px;margin:0}', '.tm-tools,.tm-filters,.tm-actions{display:flex;gap:8px;flex-wrap:wrap}.tm-filters select,.tm-filters input,.tm-field input,.tm-field select{border:1px solid var(--outline,#d8d8d8);border-radius:9px;padding:7px 9px;background:var(--surface,#fff);color:var(--ink,#111);font:inherit;font-size:12.5px}.tm-filters input{min-width:150px;flex:1}', '.tm-btn{border:1px solid var(--outline,#d8d8d8);border-radius:9px;padding:7px 11px;background:var(--surface,#fff);color:var(--ink,#111);font:inherit;font-size:12.5px;cursor:pointer}.tm-btn:disabled{opacity:.45;cursor:not-allowed}.tm-btn-primary{background:var(--primary,#1f5fbf);border-color:var(--primary,#1f5fbf);color:#fff}.tm-btn-danger{color:var(--cinnabar,#b42318);border-color:rgba(180,35,24,.35)}', '.tm-team-chips{display:flex;gap:6px;flex-wrap:wrap;font-size:12px;color:var(--ink-variant,#666)}.tm-chip{border:1px solid var(--outline,#d8d8d8);border-radius:999px;padding:4px 9px;background:transparent;color:inherit;font:inherit;cursor:pointer}.tm-chip.active{background:var(--primary,#1f5fbf);border-color:var(--primary,#1f5fbf);color:#fff}',
      '.tm-status{font-size:12.5px;color:var(--ink-variant,#666);margin:0}.tm-card-meta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:12px;color:var(--ink-variant,#666);margin-top:4px}.tm-link{border:0;background:none;color:var(--primary,#1f5fbf);cursor:pointer;padding:0;font:inherit;text-decoration:underline}.tm-link:disabled{opacity:.45;cursor:not-allowed}', '.tm-modal{position:fixed;inset:0;background:rgba(0,0,0,.35);display:flex;align-items:center;justify-content:center;z-index:9999;padding:16px}.tm-modal[hidden]{display:none}.tm-box{background:var(--surface,#fff);color:var(--ink,#111);border-radius:14px;padding:16px;width:min(520px,100%);max-height:85vh;overflow:auto;display:flex;flex-direction:column;gap:10px;box-shadow:0 18px 50px rgba(0,0,0,.25)}.tm-box h3{font-size:16px;margin:0}', '.tm-field{display:flex;flex-direction:column;gap:4px;font-size:12.5px}.tm-members{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:6px;max-height:180px;overflow:auto;border:1px solid var(--outline,#d8d8d8);padding:8px;border-radius:10px}.tm-member{display:flex;gap:6px;align-items:center;font-size:12.5px}.tm-confirm{border-top:1px solid var(--outline,#d8d8d8);padding-top:8px;font-weight:600}.tm-err{color:var(--cinnabar,#b42318);font-size:12.5px;min-height:18px;margin:0}',
    ].join('');
    (document.head || document.documentElement).appendChild(s);
  }
  function field(label, control) { var f = el('label', { class: 'tm-field' }); f.appendChild(el('span', {}, label)); f.appendChild(control); return f; }
  function ensureModal() {
    if (state.modal) return state.modal;
    var overlay = el('div', { class: 'tm-modal', hidden: 'hidden', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'tm-modal-title' });
    var box = el('div', { class: 'tm-box' }), title = el('h3', { id: 'tm-modal-title' });
    var body = el('div', { class: 'tm-form' }), err = el('p', { class: 'tm-err', 'aria-live': 'polite' }), actions = el('div', { class: 'tm-actions' });
    var cancel = el('button', { type: 'button', class: 'tm-btn' }, '取消'), save = el('button', { type: 'button', class: 'tm-btn tm-btn-primary' }, '保存');
    actions.appendChild(cancel); actions.appendChild(save);
    box.appendChild(title); box.appendChild(body); box.appendChild(err); box.appendChild(actions);
    overlay.appendChild(box); document.body.appendChild(overlay);
    overlay.addEventListener('click', function (e) { if (e.target === overlay) closeModal(); });
    cancel.addEventListener('click', closeModal); save.addEventListener('click', submitModal);
    state.modal = { overlay: overlay, title: title, body: body, err: err, save: save, submit: null, confirm: null }; return state.modal;
  }
  function openModal(title, body, submit, confirmLabel) {
    var m = ensureModal(); m.title.textContent = title;
    while (m.body.firstChild) m.body.removeChild(m.body.firstChild);
    if (body) m.body.appendChild(body);
    var cw = el('label', { class: 'tm-member tm-confirm' }), cb = el('input', { type: 'checkbox' });
    cw.appendChild(cb); cw.appendChild(el('span', {}, confirmLabel || '我确认执行以上变更')); m.body.appendChild(cw);
    m.confirm = cb; m.err.textContent = ''; m.save.disabled = true; m.submit = submit; m.overlay.hidden = false;
    cb.addEventListener('change', function () { m.save.disabled = !cb.checked || !canWrite(); });
    if (!canWrite()) m.err.textContent = writeError();
    var first = m.body.querySelector('input:not([type=checkbox]),select,textarea'); if (first) first.focus();
  }
  function closeModal() { if (!state.modal) return; state.modal.overlay.hidden = true; state.modal.submit = null; } function submitModal() {
    var m = state.modal; if (!m || !m.submit || m.save.disabled || !m.confirm || !m.confirm.checked) return;
    if (!canWrite()) { m.err.textContent = writeError(); m.save.disabled = true; return; }
    m.save.disabled = true; m.err.textContent = '';
    Promise.resolve().then(m.submit).then(function (msg) {
      m.save.disabled = false; closeModal();
      if (msg) state.notice = msg;
      refresh();
    }).catch(function (e) {
      if (e && (e.status === 401 || e.status === 403)) { state.permissionDenied = true; m.err.textContent = writeError(); m.save.disabled = true; apply(); return; }
      m.save.disabled = false; m.err.textContent = '保存失败：' + text(e && e.message ? e.message : e);
    });
  }
  function openTeamModal(team) {
    if (!canWrite()) { state.notice = writeError(); apply(); return; }
    var editing = !!team;
    var name = el('input', { type: 'text', maxlength: '64', placeholder: '例如：v6.8.1 验收组' });
    var lead = el('select', {}); addOption(lead, '', '自动（首位成员）');
    var goal = el('input', { type: 'text', maxlength: '280', placeholder: '可选：团队目标' });
    var members = el('div', { class: 'tm-members' }), picked = {};
    (team && Array.isArray(team.members) ? team.members : []).forEach(function (m) { picked[key(m)] = true; });
    state.bots.forEach(function (b) {
      var id = norm(b.agent); if (!id) return;
      var cb = el('input', { type: 'checkbox' }); cb.value = id; cb.checked = !!picked[key(id)];
      var lab = el('label', { class: 'tm-member' }); lab.appendChild(cb); lab.appendChild(el('span', {}, id + (nameOf(id) && key(nameOf(id)) !== key(id) ? '（' + nameOf(id) + '）' : '')));
      members.appendChild(lab); addOption(lead, id, id + (nameOf(id) && key(nameOf(id)) !== key(id) ? '（' + nameOf(id) + '）' : ''));
    });
    name.value = team ? text(team.name) : ''; goal.value = team ? text(team.project_goal) : ''; lead.value = team && team.lead ? text(team.lead) : '';
    var body = el('div', {}); body.appendChild(field('团队名称', name)); body.appendChild(field('负责人', lead)); body.appendChild(field('项目目标', goal)); body.appendChild(field('成员（保存后自动同步成员互看授权）', members));
    openModal(editing ? '编辑团队' : '新建团队', body, function () {
      var nm = norm(name.value); if (!nm) throw new Error('请填写团队名称');
      var ids = Array.prototype.filter.call(members.querySelectorAll('input[type=checkbox]'), function (c) { return c.checked; }).map(function (c) { return c.value; }).filter(function (v) { return !!norm(v); });
      if (!ids.length) throw new Error('请至少勾选一位成员');
      return request('POST', API.teams, { team_id: team ? team.team_id : '', name: nm, lead: lead.value, members: ids, project_goal: norm(goal.value) }).then(function () { return editing ? '团队已更新，成员互看授权已同步。' : '团队已创建，成员互看授权已同步。'; });
    }, editing ? '我确认保存团队变更并同步成员互看授权' : '我确认创建团队并同步成员互看授权');
  }
  function openDeleteModal(team) {
    if (!canWrite()) { state.notice = writeError(); apply(); return; }
    var body = el('div', {}); body.appendChild(el('p', { class: 'tm-status' }, '将解散团队「' + text(team.name) + '」。成员工号、子仓和密钥不变；团队互看授权将由网关回收。'));
    openModal('解散团队', body, function () {
      return request('POST', API.del, { team_id: team.team_id }).then(function () { return '团队「' + text(team.name) + '」已解散。'; });
    }, '我确认解散团队「' + text(team.name) + '」并回收互看授权');
  }
  function openRenameModal(agent) {
    var id = norm(agent); if (!id) { state.notice = '缺少成员工号，未发起改名。'; apply(); return; }
    if (!canWrite()) { state.notice = writeError(); apply(); return; }
    var input = el('input', { type: 'text', maxlength: '48', placeholder: '新的显示名称' }); input.value = nameOf(id) || id;
    var body = el('div', {});
    body.appendChild(el('p', { class: 'tm-status' }, '只修改显示名称；底层工号、专属密钥与子仓路径保持不变。'));
    body.appendChild(field('显示名称（' + id + '）', input));
    openModal('修改显示名', body, function () {
      var dn = norm(input.value); if (!dn) throw new Error('显示名称不能为空');
      return request('POST', API.rename, { agent: id, display_name: dn }).then(function (d) {
        state.names[key(id)] = text(d.display_name || dn);
        return '显示名已更新为「' + text(d.display_name || dn) + '」。';
      });
    }, '我确认修改显示名称（工号/密钥/子仓不变）');
  }
  function build() {
    injectStyle();
    host = el('section', { class: 'tm-legacy-widget', 'aria-label': '团队与工位筛选' });
    var head = el('div', { class: 'tm-head' });
    head.appendChild(el('h2', {}, '团队工位'));
    var tools = el('div', { class: 'tm-tools' });
    var refreshBtn = el('button', { type: 'button', class: 'tm-btn tm-refresh' }, '刷新');
    var newBtn = el('button', { type: 'button', class: 'tm-btn tm-btn-primary', 'data-tm-action': 'new' }, '新建团队');
    var editBtn = el('button', { type: 'button', class: 'tm-btn', 'data-tm-action': 'edit' }, '编辑当前团队');
    var delBtn = el('button', { type: 'button', class: 'tm-btn tm-btn-danger', 'data-tm-action': 'delete' }, '解散当前团队');
    tools.appendChild(refreshBtn); tools.appendChild(newBtn); tools.appendChild(editBtn); tools.appendChild(delBtn);
    head.appendChild(tools); host.appendChild(head);
    var filters = el('div', { class: 'tm-filters' });
    var team = el('select', { 'aria-label': '按团队筛选' }), dept = el('select', { 'aria-label': '按分部筛选' }), online = el('select', { 'aria-label': '按在线状态筛选' });
    addOption(online, '', '全部状态'); addOption(online, 'yes', '在线'); addOption(online, 'no', '离线');
    var search = el('input', { type: 'search', 'aria-label': '搜索成员', placeholder: '搜索成员/显示名/团队' });
    filters.appendChild(team); filters.appendChild(dept); filters.appendChild(online); filters.appendChild(search); host.appendChild(filters);
    var chips = el('div', { class: 'tm-team-chips' }), status = el('p', { class: 'tm-status', role: 'status', 'aria-live': 'polite' }); host.appendChild(chips); host.appendChild(status);
    var root = document.querySelector(ROOT); if (!root || !root.parentNode) return false;
    root.parentNode.insertBefore(host, root);
    state.dom = { team: team, dept: dept, online: online, search: search, status: status, chips: chips, new: newBtn, edit: editBtn, del: delBtn };
    team.addEventListener('change', function () { state.team = team.value; state.notice = ''; apply(); });
    dept.addEventListener('change', function () { state.dept = dept.value; state.notice = ''; apply(); });
    online.addEventListener('change', function () { state.online = online.value; state.notice = ''; apply(); });
    search.addEventListener('input', function () { state.query = key(norm(search.value)); state.notice = ''; apply(); });
    refreshBtn.addEventListener('click', function () { refresh(); });
    newBtn.addEventListener('click', function () { openTeamModal(null); });
    editBtn.addEventListener('click', function () { var t = selectedTeam(); if (t) openTeamModal(t); });
    delBtn.addEventListener('click', function () { var t = selectedTeam(); if (t) openDeleteModal(t); });
    chips.addEventListener('click', function (e) {
      var id = e.target && e.target.getAttribute ? e.target.getAttribute('data-team') : '';
      if (!id) return;
      state.team = id; team.value = id; state.notice = ''; apply();
    });
    return true;
  }
  function selectedTeam() { return state.teams.filter(function (t) { return text(t.team_id) === state.team; })[0] || null; } function ensureMeta(card, id, teams) {
    var meta = card.querySelector('.tm-card-meta');
    if (!meta) { meta = el('div', { class: 'tm-card-meta' }); card.appendChild(meta); }
    var span = meta.querySelector('.tm-meta-text');
    if (!span) { span = el('span', { class: 'tm-meta-text' }); meta.appendChild(span); }
    if (!id) { span.textContent = '缺少成员工号'; return; }
    var parts = []; var dn = nameOf(id);
    if (dn && key(dn) !== key(id)) parts.push('显示名：' + dn);
    if (teams.length) parts.push('团队：' + teams.map(function (t) { return text(t.name); }).join('、'));
    var next = parts.join(' · ') || '未设置显示名';
    if (span.textContent !== next) span.textContent = next;
    var btn = meta.querySelector('[data-tm-rename]');
    if (!btn) {
      btn = el('button', { type: 'button', class: 'tm-link', 'data-tm-rename': id }, '改名');
      btn.addEventListener('click', function (ev) { var a = ev.currentTarget.getAttribute('data-tm-rename'); if (a) openRenameModal(a); });
      meta.appendChild(btn);
    } else { btn.setAttribute('data-tm-rename', id); }
    btn.disabled = !canWrite(); btn.title = canWrite() ? '' : writeError();
  }
  function renderChips() {
    var box = state.dom.chips; while (box.firstChild) box.removeChild(box.firstChild);
    if (!state.teams.length) { box.appendChild(el('span', {}, '现有团队：暂无')); return; }
    state.teams.forEach(function (t) {
      var b = el('button', { type: 'button', class: 'tm-chip' + (text(t.team_id) === state.team ? ' active' : ''), 'data-team': text(t.team_id) },
        text(t.name) + '（' + (Array.isArray(t.members) ? t.members.length : 0) + '人）');
      box.appendChild(b);
    });
  }
  function observe() { if (observer) observer.observe(document.body, { childList: true, subtree: true }); } function apply() {
    if (observer) observer.disconnect();
    var root = document.querySelector(ROOT);
    if (!root) { if (host && host.parentNode) host.parentNode.removeChild(host); return; }
    if (!host || !document.body.contains(host)) { build(); }
    var cards = root.querySelectorAll(CARD), shown = 0;
    Array.prototype.forEach.call(cards, function (card) {
      var id = getAgent(card), bot = state.botMap[key(id)] || {}, teams = teamsOf(id);
      var teamOk = !state.team || (state.team === '__none__' ? teams.length === 0 : teams.some(function (t) { return text(t.team_id) === state.team; }));
      var deptOk = !state.dept || getDept(bot) === state.dept;
      var onlineOk = !state.online || isOnline(bot) === (state.online === 'yes');
      var hay = [id, nameOf(id), text(bot.role), getDept(bot), teams.map(function (t) { return text(t.name); }).join(' ')].join(' ').toLowerCase();
      var show = teamOk && deptOk && onlineOk && (!state.query || hay.indexOf(state.query) >= 0);
      card.hidden = !show; if (show) shown += 1; ensureMeta(card, id, teams);
    });
    if (state.dom) {
      renderChips();
      var t = selectedTeam(); state.dom.new.disabled = !canWrite(); state.dom.edit.disabled = !t || !canWrite(); state.dom.del.disabled = !t || !canWrite();
      state.dom.status.textContent = state.error ? ('读取失败：' + state.error)
        : ((state.notice ? state.notice + ' ' : '') + (canWrite() ? '' : '无写权限；') + '显示 ' + shown + ' / ' + cards.length + ' 位成员。');
    }
    observe();
  }
  function refresh() {
    state.error = '';
    return Promise.all([request('GET', API.teams), request('GET', API.bots)]).then(function (r) {
      var teamRes = r[0] || {}, botRes = r[1] || {};
      state.teams = Array.isArray(teamRes.teams) ? teamRes.teams : [];
      state.names = {}; var rawNames = teamRes.display_names && typeof teamRes.display_names === 'object' ? teamRes.display_names : {};
      Object.keys(rawNames).forEach(function (k) { state.names[key(k)] = text(rawNames[k]); });
      state.bots = Array.isArray(botRes.paired) ? botRes.paired : [];
      state.botMap = {}; state.bots.forEach(function (b) { var id = key(b && b.agent); if (id) state.botMap[id] = b; });
      if (state.dom) {
        state.team = fillSelect(state.dom.team, '所有团队', state.teams.map(function (t) { return { value: text(t.team_id), label: text(t.name) }; }), true, state.team);
        var depts = {}; state.bots.forEach(function (b) { var d = getDept(b); if (d) depts[d] = true; });
        state.dept = fillSelect(state.dom.dept, '所有分部', Object.keys(depts).sort().map(function (d) { return { value: d, label: d }; }), false, state.dept);
      }
      apply(); return true;
    }).catch(function (e) { state.error = text(e && e.message ? e.message : e); apply(); return false; });
  }
  function start() {
    if (!document.querySelector(ROOT) || !build()) return;
    refresh();
    observer = new MutationObserver(function () { clearTimeout(debounce);
      debounce = setTimeout(function () {
        if (!document.querySelector(ROOT)) { if (host && host.parentNode) host.parentNode.removeChild(host); if (observer) observer.disconnect(); return; }
        if (!host || !document.body.contains(host)) { build(); refresh(); return; }
        apply();
      }, 80);
    }); observe();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true }); else start();
})();
