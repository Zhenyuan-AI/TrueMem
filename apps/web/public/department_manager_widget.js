/* Commercial Department & Function Roster + Rollout Sampling Policy Widget.
   Mounts a standalone modal button inside #tmBotsSettingsBar (zero legacy UI bloat). */
(function () {
  'use strict';

  var FN_LABELS = {
    engineering: '研发与总装',
    qa_testing: '产品测试与体验 QA',
    peer_review_audit: '独立互审与合规审计',
    research_ops: '情报采集与中枢运营',
    general: '通用综合'
  };

  var state = { loaded: false, depts: [], activeMembers: [], unassigned: [], policy: null, editingId: '', notice: '' };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function apiJson(path, body) {
    var opts = { method: body ? 'POST' : 'GET', credentials: 'same-origin', headers: { Accept: 'application/json' } };
    if (body) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
        return d;
      });
    });
  }

  function injectStyle() {
    if (document.getElementById('tmDeptMgrStyle')) return;
    var st = document.createElement('style');
    st.id = 'tmDeptMgrStyle';
    st.textContent = [
      '.tm-dm-bd{position:fixed;inset:0;z-index:9992;background:rgba(24,24,27,.48);backdrop-filter:blur(3px);display:none;align-items:center;justify-content:center;padding:18px;box-sizing:border-box;}.tm-dm-bd.is-open{display:flex;}',
      '.tm-dm-box{width:min(920px,calc(100vw - 28px));max-height:min(86vh,840px);background:var(--surface,#fff);color:var(--ink,#1f2328);border:1px solid var(--outline,#e2e4e8);border-radius:16px;box-shadow:0 24px 64px rgba(15,23,42,.22);display:flex;flex-direction:column;overflow:hidden;}',
      '.tm-dm-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:12px 16px;border-bottom:1px solid var(--outline,#e2e4e8);background:var(--surface-container,#f8f8f7);}',
      '.tm-dm-body{padding:14px 18px 20px;overflow-y:auto;-webkit-overflow-scrolling:touch;display:flex;flex-direction:column;gap:14px;}',
      '.tm-dm-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px;}',
      '.tm-dm-card{border:1px solid var(--outline,#e2e4e8);border-radius:12px;padding:12px;background:var(--surface,#fff);display:flex;flex-direction:column;gap:8px;font-size:12.5px;}',
      '.tm-dm-tags{display:flex;flex-wrap:wrap;gap:5px;}.tm-dm-tag{font-size:11px;padding:2px 7px;border-radius:999px;background:var(--surface-container,#f4f4f5);color:var(--ink,#18181b);border:1px solid var(--outline,#e4e4e7);}',
      '.tm-dm-checks{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:5px;max-height:140px;overflow-y:auto;padding:8px;border:1px solid var(--outline,#e4e4e7);border-radius:9px;background:var(--surface-container,#fafafa);}',
      '.tm-dm-chk{display:flex;align-items:center;gap:5px;font-size:12px;cursor:pointer;min-width:0;}.tm-dm-chk span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}',
      '.tm-dm-form{border:1px solid var(--outline,#e2e4e8);border-radius:12px;padding:12px;background:var(--surface-container,#fafafa);display:flex;flex-direction:column;gap:8px;}',
      '.tm-dm-row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}.tm-dm-inp{height:34px;padding:0 10px;border:1px solid var(--outline,#d5d8de);border-radius:8px;background:var(--surface,#fff);color:var(--ink,#1f2328);font-size:12.5px;flex:1;min-width:160px;box-sizing:border-box;}',
      '.tm-dm-btn{height:32px;padding:0 11px;border-radius:8px;border:1px solid var(--outline,#d5d8de);background:var(--surface,#fff);color:var(--ink,#1f2328);font-size:12px;cursor:pointer;white-space:nowrap;}',
      '.tm-dm-btn.is-pri{background:var(--ink,#18181b);color:#fff;border-color:var(--ink,#18181b);}.tm-dm-btn.is-dng{color:var(--cinnabar,#c83e2b);border-color:rgba(200,62,43,.35);}',
      '@media (max-width:768px){.tm-dm-bd{padding:0;align-items:flex-end;}.tm-dm-box{width:100vw;max-width:100vw;max-height:90dvh;border-radius:16px 16px 0 0;}.tm-dm-grid{grid-template-columns:1fr;}}'
    ].join('');
    document.head.appendChild(st);
  }

  function ensureModal() {
    var bd = document.getElementById('tmDeptModalBackdrop');
    if (bd) return bd;
    bd = document.createElement('div');
    bd.id = 'tmDeptModalBackdrop';
    bd.className = 'tm-dm-bd';
    bd.setAttribute('role', 'dialog');
    bd.setAttribute('aria-modal', 'true');
    bd.innerHTML = [
      '<div class="tm-dm-box">',
      '  <div class="tm-dm-head">',
      '    <div><strong style="font-size:14.5px;">🏢 部门与职能编组 · 发版抽检策略</strong>',
      '    <div class="mono-xs" style="color:var(--ink-variant);">单一事实源同步 member_meta，支持按职能抽检发版（省 ~80% Token）</div></div>',
      '    <button type="button" class="tm-dm-btn" id="tmDmCloseBtn">✕ 关闭</button>',
      '  </div>',
      '  <div class="tm-dm-body" id="tmDmBody"><span class="mono-xs">加载中…</span></div>',
      '</div>'
    ].join('');
    document.body.appendChild(bd);
    bd.addEventListener('click', function (e) { if (e.target === bd) closeModal(); });
    bd.querySelector('#tmDmCloseBtn').addEventListener('click', closeModal);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && bd.classList.contains('is-open')) closeModal(); });
    return bd;
  }

  function loadAll() {
    apiJson('/v1/departments').then(function (d) {
      state.loaded = true;
      state.depts = (d.departments || []).filter(function (x) { return x.status !== 'archived'; });
      state.activeMembers = d.active_members || [];
      state.unassigned = d.unassigned_members || [];
      state.policy = d.rollout_policy || { mode: 'sampled_by_function', sample_per_function: { peer_review_audit: 1, qa_testing: 1 }, frontend_extra_qa: 1, fallback_sample_count: 2 };
      renderBody();
    }).catch(function (err) {
      state.notice = '加载失败：' + err.message;
      renderBody();
    });
  }

  function renderBody() {
    var body = document.getElementById('tmDmBody');
    if (!body) return;
    var p = state.policy || { mode: 'sampled_by_function', sample_per_function: { peer_review_audit: 1, qa_testing: 1 }, frontend_extra_qa: 1, fallback_sample_count: 2 };
    var spf = p.sample_per_function || {};

    var cardsHtml = state.depts.length ? state.depts.map(function (d) {
      var fnTags = (d.functions || []).map(function (f) { return '<span class="tm-dm-tag">' + esc(FN_LABELS[f] || f) + '</span>'; }).join('');
      var memChecks = state.activeMembers.map(function (m) {
        var checked = (d.members || []).indexOf(m) !== -1 ? ' checked' : '';
        return '<label class="tm-dm-chk"><input type="checkbox" data-assign-dept="' + esc(d.dept_id) + '" value="' + esc(m) + '"' + checked + '><span>' + esc(m) + '</span></label>';
      }).join('');
      return [
        '<div class="tm-dm-card">',
        '  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">',
        '    <strong>' + esc(d.name) + '</strong><span class="mono-xs" style="color:var(--ink-variant);">' + (d.member_count || 0) + ' 人</span>',
        '  </div>',
        '  <div class="tm-dm-tags">' + fnTags + '</div>',
        d.description ? '<div class="mono-xs" style="color:var(--ink-variant);">' + esc(d.description) + '</div>' : '',
        '  <details><summary class="mono-xs" style="cursor:pointer;color:var(--primary,#2563eb);">勾选调整部门成员（' + (d.members || []).length + ' 已划入）</summary>',
        '    <div class="tm-dm-checks" style="margin-top:6px;">' + (memChecks || '<span class="mono-xs">无在役成员</span>') + '</div>',
        '    <div style="display:flex;gap:6px;margin-top:6px;">',
        '      <button type="button" class="tm-dm-btn is-pri" data-save-assign="' + esc(d.dept_id) + '">保存成员归属</button>',
        '      <button type="button" class="tm-dm-btn is-dng" data-archive-dept="' + esc(d.dept_id) + '">软归档部门</button>',
        '    </div>',
        '  </details>',
        '</div>'
      ].join('');
    }).join('') : '<div class="mono-xs" style="color:var(--ink-variant);">尚未创建部门，可在下方一键新建。</div>';

    var fnBoxes = Object.keys(FN_LABELS).map(function (k) {
      return '<label class="tm-dm-chk"><input type="checkbox" name="tmDmFn" value="' + k + '"><span>' + FN_LABELS[k] + '</span></label>';
    }).join('');

    body.innerHTML = [
      state.notice ? '<div class="mono-xs" style="padding:7px 10px;border-radius:8px;background:#eef6f0;color:#166534;">' + esc(state.notice) + '</div>' : '',
      '<div class="mono-xs" style="color:var(--ink-variant);">在役总成员：' + state.activeMembers.length + ' 人 · 未分配部门：' + state.unassigned.length + ' 人' + (state.unassigned.length ? '（' + esc(state.unassigned.slice(0, 8).join('、')) + (state.unassigned.length > 8 ? '…' : '') + '）' : '') + '</div>',
      '<div class="tm-dm-grid">' + cardsHtml + '</div>',
      '<div class="tm-dm-form">',
      '  <strong style="font-size:13px;">+ 新建 / 更新部门</strong>',
      '  <div class="tm-dm-row">',
      '    <input type="text" id="tmDmName" class="tm-dm-inp" placeholder="部门名称（如：产品测试与体验部）">',
      '    <input type="text" id="tmDmDesc" class="tm-dm-inp" placeholder="职责简介（选填）">',
      '  </div>',
      '  <div class="tm-dm-checks">' + fnBoxes + '</div>',
      '  <div><button type="button" class="tm-dm-btn is-pri" id="tmDmCreateBtn">保存部门</button></div>',
      '</div>',
      '<div class="tm-dm-form">',
      '  <strong style="font-size:13px;">⚡ 发版核验抽检策略（成本治理）</strong>',
      '  <div class="tm-dm-row">',
      '    <select id="tmDmPolicyMode" class="tm-dm-inp" style="flex:0 1 240px;">',
      '      <option value="sampled_by_function"' + (p.mode === 'sampled_by_function' ? ' selected' : '') + '>按职能部门抽检（推荐 · 省 ~80% Token）</option>',
      '      <option value="all_active"' + (p.mode === 'all_active' ? ' selected' : '') + '>全员在役核验（传统全量模式）</option>',
      '    </select>',
      '    <label class="mono-xs">审计抽检 <input type="number" id="tmDmAuditN" min="0" max="5" value="' + esc(spf.peer_review_audit != null ? spf.peer_review_audit : 1) + '" style="width:48px;height:30px;padding:0 6px;border:1px solid var(--outline);border-radius:6px;"></label>',
      '    <label class="mono-xs">QA 抽检 <input type="number" id="tmDmQaN" min="0" max="5" value="' + esc(spf.qa_testing != null ? spf.qa_testing : 1) + '" style="width:48px;height:30px;padding:0 6px;border:1px solid var(--outline);border-radius:6px;"></label>',
      '    <label class="mono-xs">前端增抽 <input type="number" id="tmDmFeN" min="0" max="3" value="' + esc(p.frontend_extra_qa != null ? p.frontend_extra_qa : 1) + '" style="width:48px;height:30px;padding:0 6px;border:1px solid var(--outline);border-radius:6px;"></label>',
      '    <button type="button" class="tm-dm-btn is-pri" id="tmDmSavePolicyBtn">保存抽检策略</button>',
      '  </div>',
      '</div>'
    ].join('');

    body.querySelector('#tmDmCreateBtn').addEventListener('click', function () {
      var name = String(body.querySelector('#tmDmName').value || '').trim();
      if (!name) { state.notice = '请填写部门名称'; renderBody(); return; }
      var fns = Array.prototype.filter.call(body.querySelectorAll('input[name="tmDmFn"]:checked'), function (c) { return c.checked; }).map(function (c) { return c.value; });
      apiJson('/v1/departments', { name: name, description: body.querySelector('#tmDmDesc').value, functions: fns.length ? fns : ['general'] })
        .then(function () { state.notice = '部门已保存'; loadAll(); })
        .catch(function (e) { state.notice = '保存失败：' + e.message; renderBody(); });
    });

    body.querySelector('#tmDmSavePolicyBtn').addEventListener('click', function () {
      var payload = {
        mode: body.querySelector('#tmDmPolicyMode').value,
        sample_per_function: {
          peer_review_audit: Number(body.querySelector('#tmDmAuditN').value || 0),
          qa_testing: Number(body.querySelector('#tmDmQaN').value || 0)
        },
        frontend_extra_qa: Number(body.querySelector('#tmDmFeN').value || 0)
      };
      apiJson('/v1/departments/rollout-policy', payload)
        .then(function () { state.notice = '发版抽检策略已保存'; loadAll(); })
        .catch(function (e) { state.notice = '策略保存失败：' + e.message; renderBody(); });
    });

    Array.prototype.forEach.call(body.querySelectorAll('[data-save-assign]'), function (btn) {
      btn.addEventListener('click', function () {
        var did = btn.getAttribute('data-save-assign');
        var picked = Array.prototype.filter.call(body.querySelectorAll('input[data-assign-dept="' + did + '"]:checked'), function (c) { return c.checked; }).map(function (c) { return c.value; });
        apiJson('/v1/departments/assign', { dept_id: did, members: picked })
          .then(function () { state.notice = '成员归属已同步至 member_meta'; loadAll(); })
          .catch(function (e) { state.notice = '分配失败：' + e.message; renderBody(); });
      });
    });

    Array.prototype.forEach.call(body.querySelectorAll('[data-archive-dept]'), function (btn) {
      btn.addEventListener('click', function () {
        var did = btn.getAttribute('data-archive-dept');
        apiJson('/v1/departments/archive', { dept_id: did })
          .then(function () { state.notice = '部门已软归档（历史数据零删除）'; loadAll(); })
          .catch(function (e) { state.notice = '归档失败：' + e.message; renderBody(); });
      });
    });
  }

  function openModal() {
    injectStyle();
    var bd = ensureModal();
    bd.classList.add('is-open');
    state.notice = '';
    loadAll();
  }

  function closeModal() {
    var bd = document.getElementById('tmDeptModalBackdrop');
    if (bd) bd.classList.remove('is-open');
  }

  function attachButton() {
    var btns = document.querySelector('#tmBotsSettingsBar .tm-bots-settings-btns');
    if (!btns || document.getElementById('tmDeptMgrTriggerBtn')) return;
    var b = document.createElement('button');
    b.type = 'button';
    b.id = 'tmDeptMgrTriggerBtn';
    b.className = 'tm-bots-drawer-btn';
    b.textContent = '🏢 部门与职能编组';
    b.addEventListener('click', openModal);
    btns.insertBefore(b, btns.firstChild);
  }

  function attachMcpFold() {
    var grid = document.getElementById('botsPairedGrid');
    var sec = grid ? grid.closest('section') : null;
    var head = sec ? sec.firstElementChild : null;
    if (!sec || !head || document.getElementById('tmMcpCollapseBtn')) return;
    head.style.cursor = 'pointer';
    head.style.userSelect = 'none';
    var arrow = document.createElement('button');
    arrow.type = 'button';
    arrow.id = 'tmMcpCollapseBtn';
    arrow.setAttribute('aria-expanded', 'true');
    arrow.setAttribute('aria-label', '收起或展开远程员工列表');
    arrow.style.cssText = 'border:1px solid var(--outline,#d5d8de);background:var(--surface,#fff);color:var(--ink,#1f2328);border-radius:8px;padding:2px 8px;font-size:12px;cursor:pointer;margin-left:8px;';
    arrow.textContent = '▾ 收起';
    var h2 = head.querySelector('h2');
    if (h2) {
      var wrap = document.createElement('div');
      wrap.style.cssText = 'display:flex;align-items:center;gap:4px;';
      h2.parentNode.insertBefore(wrap, h2);
      wrap.appendChild(h2);
      wrap.appendChild(arrow);
    } else {
      head.appendChild(arrow);
    }
    var toggle = function (ev) {
      if (ev) ev.stopPropagation();
      var next = sec.getAttribute('data-mcp-collapsed') !== '1';
      sec.setAttribute('data-mcp-collapsed', next ? '1' : '0');
      arrow.setAttribute('aria-expanded', next ? 'false' : 'true');
      arrow.textContent = next ? '▸ 展开' : '▾ 收起';
      Array.prototype.forEach.call(sec.children, function (ch) {
        if (ch !== head) ch.style.display = next ? 'none' : '';
      });
    };
    arrow.addEventListener('click', toggle);
    head.addEventListener('click', toggle);
  }

  function boot() {
    injectStyle();
    attachButton();
    attachMcpFold();
    var tries = 0;
    var timer = setInterval(function () {
      attachButton();
      attachMcpFold();
      tries += 1;
      if ((document.getElementById('tmDeptMgrTriggerBtn') && document.getElementById('tmMcpCollapseBtn')) || tries > 20) clearInterval(timer);
    }, 250);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
