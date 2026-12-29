/* TrueMem Bots View Compact Modal + Scalable Orca Ledger/Dossier Engine.
   Supports 10 -> 1,000+ active personas & archived alumni via ranked ledger rows,
   20/page pagination, localized Chinese capability tags, and click-to-open dossier detail. */
(function () {
  'use strict';

  var PAGE_SIZE = 20;
  var TABS = [
    { key: 'ecology', icon: '⚙️', label: '组织生态与协作配方' },
    { key: 'personas', icon: '🪪', label: '成员画像与信用账本', countClass: 'js-tm-personas-count', barBadgeId: 'tmPersonasCountBadge' },
    { key: 'pr', icon: '🔀', label: '代码镜像与 PR 审阅' },
    { key: 'local', icon: '📁', label: '本地历史记忆来源' },
    { key: 'alumni', icon: '🏛️', label: '历史伙伴档案', countClass: 'js-tm-alumni-count', barBadgeId: 'tmAlumniCountBadge' }
  ];

  var TAG_ZH = {
    ticket_patrol: '工单巡检', version_retest: '版本复测', permission_audit: '权限审计',
    doc_archive: '文档归档', code_audit: '代码审计', report_archive: '报告归档',
    browser_qa: '浏览器质检', coordination: '协同统筹', research: '深度调研',
    architecture: '架构统筹', pr_merger: '代码合入', code_review: '代码审阅',
    frontend: '前端界面', mobile_ui: '移动端适配', ux_polish: '体验打磨',
    css: '样式工程', typescript: 'TS工程', browser: '真机巡检', security: '安全审计',
    data_pipeline: '数据管道', memory_chain: '记忆链核', wuxing: '五行引擎'
  };

  var activeKey = '';
  var prevBodyOverflow = '';
  var store = {
    personas: { loaded: false, items: [], page: 1, q: '', sort: 'score', selected: null },
    alumni: { loaded: false, items: [], page: 1, q: '', sort: 'score', selected: null }
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function zhTag(raw) {
    var k = String(raw || '').trim().toLowerCase();
    return TAG_ZH[k] || String(raw || '').trim();
  }

  function gradeOf(score) {
    if (score >= 100) return { g: 'S', cls: 'is-s' };
    if (score >= 45) return { g: 'A', cls: 'is-a' };
    if (score >= 15) return { g: 'B', cls: 'is-b' };
    return { g: 'C', cls: 'is-c' };
  }

  function calcScore(m) {
    if (m && m.merit_score != null && Number(m.merit_score) > 0) return Number(m.merit_score);
    var done = Number((m && m.completed_done) || 0);
    var rev = Number((m && m.peer_reviews_verified) || 0);
    var sl = Number((m && m.slices_completed) || 0);
    var win = Number((m && m.best_of_n_wins) || 0);
    return done * 5 + rev * 10 + sl * 3 + win * 15;
  }

  function briefOf(text, fallback) {
    var s = String(text || '').replace(/\s+/g, ' ').trim();
    if (!s) return fallback;
    var cut = s.split(/[。！？\n]/)[0] || s;
    return cut.length > 68 ? cut.slice(0, 68) + '…' : cut;
  }

  function injectStyle() {
    if (document.getElementById('tmBotsCompactStyle')) return;
    var st = document.createElement('style');
    st.id = 'tmBotsCompactStyle';
    st.textContent = [
      '.tm-bots-settings-bar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:12px 16px;border:1px solid var(--outline,#e2e4e8);border-radius:14px;background:var(--surface-card,var(--surface,#fff));}',
      '.tm-bots-settings-btns{display:flex;gap:8px;flex-wrap:wrap;align-items:center;}.tm-bots-drawer-btn{padding:7px 13px;font-size:12.5px;border-radius:999px;border:1px solid var(--outline,#d5d8de);background:var(--surface,#fff);color:var(--ink,#1f2328);cursor:pointer;transition:all .15s ease;display:inline-flex;align-items:center;gap:5px;line-height:1.2;}.tm-bots-drawer-btn:hover{border-color:var(--primary,#2563eb);}.tm-bots-drawer-btn.is-open{background:var(--ink,#1f2328);color:var(--surface,#fff);border-color:var(--ink,#1f2328);}',
      '.tm-bots-modal-backdrop{position:fixed;inset:0;z-index:9990;background:rgba(24,24,27,0.48);backdrop-filter:blur(3px);-webkit-backdrop-filter:blur(3px);display:none;align-items:center;justify-content:center;padding:20px;box-sizing:border-box;}.tm-bots-modal-backdrop.is-open{display:flex;}',
      '.tm-bots-modal{width:min(980px,calc(100vw - 32px));max-height:min(86vh,860px);background:var(--surface,#fff);color:var(--ink,#1f2328);border:1px solid var(--outline,#e2e4e8);border-radius:16px;box-shadow:0 24px 64px rgba(15,23,42,0.22);display:flex;flex-direction:column;overflow:hidden;box-sizing:border-box;}',
      '.tm-bots-modal-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:12px 16px;border-bottom:1px solid var(--outline,#e2e4e8);background:var(--surface-container,#f8f8f7);flex-shrink:0;}.tm-bots-modal-tabs{display:flex;align-items:center;gap:6px;overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:none;min-width:0;flex:1;}.tm-bots-modal-tabs::-webkit-scrollbar{display:none;}',
      '.tm-bots-modal-tab{padding:7px 12px;font-size:12.5px;border-radius:999px;border:1px solid var(--outline,#d5d8de);background:var(--surface,#fff);color:var(--ink,#1f2328);cursor:pointer;white-space:nowrap;flex-shrink:0;transition:all .15s ease;}.tm-bots-modal-tab:hover{border-color:var(--primary,#2563eb);}.tm-bots-modal-tab.is-active{background:var(--ink,#1f2328);color:var(--surface,#fff);border-color:var(--ink,#1f2328);font-weight:600;}',
      '.tm-bots-modal-close{padding:6px 12px;font-size:12.5px;border-radius:999px;border:1px solid var(--outline,#d5d8de);background:var(--surface,#fff);color:var(--ink,#1f2328);cursor:pointer;flex-shrink:0;}.tm-bots-modal-close:hover{border-color:var(--cinnabar,#c83e2b);color:var(--cinnabar,#c83e2b);}',
      '.tm-bots-modal-body{padding:16px 20px 22px;overflow-y:auto;-webkit-overflow-scrolling:touch;flex:1;min-height:0;box-sizing:border-box;}.tm-bots-modal-body > section{margin-top:0 !important;border:none !important;box-shadow:none !important;padding:0 !important;background:transparent !important;border-radius:0 !important;}',
      '.tm-led-kpi{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-bottom:10px;}.tm-led-kpi-box{border:1px solid var(--outline,#e2e4e8);border-radius:10px;padding:8px 10px;background:var(--surface-container,#f9f9f8);text-align:center;}.tm-led-kpi-lbl{font-size:11px;color:var(--ink-variant,#71717a);}.tm-led-kpi-val{font-size:16px;font-weight:700;font-variant-numeric:tabular-nums;margin-top:2px;}',
      '.tm-led-tools{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;}.tm-led-search{flex:1;min-width:180px;height:34px;padding:0 11px;border-radius:9px;border:1px solid var(--outline,#d5d8de);background:var(--surface,#fff);color:var(--ink,#1f2328);font-size:12.5px;box-sizing:border-box;}.tm-led-sort{height:34px;padding:0 10px;border-radius:9px;border:1px solid var(--outline,#d5d8de);background:var(--surface,#fff);color:var(--ink,#1f2328);font-size:12.5px;cursor:pointer;}',
      '.tm-led-list{border:1px solid var(--outline,#e2e4e8);border-radius:12px;overflow:hidden;background:var(--surface,#fff);}.tm-led-row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 14px;border-bottom:1px solid var(--outline-subtle,#f0f0ef);cursor:pointer;transition:background .12s ease;}.tm-led-row:last-child{border-bottom:none;}.tm-led-row:hover{background:var(--surface-container,#f6f6f5);}',
      '.tm-led-left{display:flex;align-items:center;gap:10px;min-width:0;flex:1;}.tm-led-grade{width:30px;height:30px;border-radius:999px;display:inline-flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;flex-shrink:0;}.tm-led-grade.is-s{background:#18181b;color:#fff;}.tm-led-grade.is-a{background:#e6f4ec;color:#059669;border:1px solid #a7f3d0;}.tm-led-grade.is-b{background:#f4f4f5;color:#3f3f46;border:1px solid #e4e4e7;}.tm-led-grade.is-c{background:#fff;color:#71717a;border:1px solid #e4e4e7;}',
      '.tm-led-name-row{display:flex;align-items:center;gap:6px;min-width:0;}.tm-led-name{font-size:13.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}.tm-led-dept{font-size:11px;padding:1px 6px;border-radius:6px;background:var(--surface-container,#f4f4f5);color:var(--ink-variant,#71717a);white-space:nowrap;flex-shrink:0;}.tm-led-sub{font-size:12px;color:var(--ink-variant,#71717a);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;}',
      '.tm-led-right{display:flex;align-items:center;gap:12px;flex-shrink:0;}.tm-led-nums{text-align:right;font-variant-numeric:tabular-nums;}.tm-led-score{font-size:12.5px;font-weight:700;color:var(--emerald,#059669);}.tm-led-meta{font-size:11px;color:var(--ink-variant,#71717a);}',
      '.tm-led-pager{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:10px;font-size:12px;color:var(--ink-variant,#71717a);}.tm-led-pgbtn{height:30px;padding:0 11px;border-radius:8px;border:1px solid var(--outline,#d5d8de);background:var(--surface,#fff);color:var(--ink,#1f2328);font-size:12px;cursor:pointer;}.tm-led-pgbtn:disabled{opacity:.4;cursor:not-allowed;}',
      '.tm-dos-card{border:1px solid var(--outline,#e2e4e8);border-radius:14px;padding:16px;background:var(--surface,#fff);display:flex;flex-direction:column;gap:12px;}.tm-dos-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding-bottom:10px;border-bottom:1px solid var(--outline-subtle,#ececeb);}.tm-dos-bio{background:var(--surface-container,#f9f9f8);border:1px solid var(--outline,#e4e4e7);border-radius:10px;padding:12px 14px;font-size:13px;line-height:1.65;color:var(--ink,#1f2328);white-space:pre-wrap;overflow-wrap:anywhere;}.tm-dos-tags{display:flex;flex-wrap:wrap;gap:6px;}.tm-dos-tag{font-size:11.5px;padding:3px 9px;border-radius:999px;border:1px solid var(--outline,#e4e4e7);background:var(--surface,#fff);color:var(--ink,#1f2328);}',
      '@media (max-width:768px){.tm-bots-settings-bar{flex-direction:row;align-items:center;padding:6px 8px;gap:6px;border-radius:12px;}.tm-bots-settings-bar > span{display:none;}.tm-bots-settings-btns{display:flex;flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:none;gap:6px;width:100%;padding:1px 0;}.tm-bots-settings-btns::-webkit-scrollbar{display:none;}.tm-bots-drawer-btn{justify-content:center;height:32px;padding:0 11px;font-size:12px;white-space:nowrap;flex-shrink:0;border-radius:999px;}.tm-bots-modal-backdrop{padding:0;align-items:flex-end;}.tm-bots-modal{width:100vw;max-width:100vw;max-height:90dvh;border-radius:16px 16px 0 0;border-left:0;border-right:0;border-bottom:0;}.tm-bots-modal-head{padding:8px 10px;}.tm-bots-modal-tab,.tm-bots-modal-close{height:32px;padding:0 10px;font-size:12px;}.tm-bots-modal-body{padding:12px 12px calc(18px + env(safe-area-inset-bottom,0px));}.tm-led-kpi{grid-template-columns:repeat(4,minmax(0,1fr));gap:5px;}.tm-led-kpi-val{font-size:14px;}.tm-led-dept{display:none;}.tm-led-row{padding:9px 10px;gap:8px;}}'
    ].join('');
    document.head.appendChild(st);
  }

  function ensureModal() {
    var backdrop = document.getElementById('tmBotsModalBackdrop');
    if (backdrop) return backdrop;
    backdrop = document.createElement('div');
    backdrop.id = 'tmBotsModalBackdrop';
    backdrop.className = 'tm-bots-modal-backdrop';
    backdrop.setAttribute('role', 'dialog');
    backdrop.setAttribute('aria-modal', 'true');
    backdrop.setAttribute('aria-label', '高级设置与独立治理模块');

    var tabsHtml = TABS.map(function (t) {
      var badge = t.countClass ? '<span class="' + t.countClass + '"></span>' : '';
      return '<button type="button" class="tm-bots-modal-tab" data-modal-tab="' + t.key + '">' + t.icon + ' ' + t.label + badge + '</button>';
    }).join('');

    backdrop.innerHTML = [
      '<div class="tm-bots-modal" id="tmBotsModal">',
      '  <div class="tm-bots-modal-head">',
      '    <div class="tm-bots-modal-tabs" id="tmBotsModalTabs">' + tabsHtml + '</div>',
      '    <button type="button" class="tm-bots-modal-close" id="tmBotsModalCloseBtn" aria-label="关闭弹窗">✕ 关闭</button>',
      '  </div>',
      '  <div class="tm-bots-modal-body" id="tmBotsModalBody"></div>',
      '</div>'
    ].join('');
    document.body.appendChild(backdrop);

    backdrop.addEventListener('click', function (e) {
      if (e.target === backdrop) { closeModal(); return; }
      var tabBtn = e.target.closest('[data-modal-tab]');
      if (tabBtn) openModal(tabBtn.getAttribute('data-modal-tab'));
    });
    var closeBtn = backdrop.querySelector('#tmBotsModalCloseBtn');
    if (closeBtn) closeBtn.addEventListener('click', closeModal);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && activeKey) closeModal(); });
    return backdrop;
  }

  function syncCountBadges() {
    var pLen = store.personas.items.length;
    var aLen = store.alumni.items.length;
    var pTxt = pLen ? ' (' + pLen + ')' : '';
    var aTxt = aLen ? ' (' + aLen + ')' : '';
    Array.prototype.forEach.call(document.querySelectorAll('#tmPersonasCountBadge, .js-tm-personas-count'), function (n) { n.textContent = pTxt; });
    Array.prototype.forEach.call(document.querySelectorAll('#tmAlumniCountBadge, .js-tm-alumni-count'), function (n) { n.textContent = aTxt; });
  }

  function renderLedger(kind) {
    var host = document.getElementById(kind === 'personas' ? 'tmPersonasLedgerHost' : 'tmAlumniLedgerHost');
    if (!host) return;
    var st = store[kind];
    if (!st.loaded) {
      host.innerHTML = '<div class="mono-xs" style="padding:18px;text-align:center;color:var(--ink-variant);">正在加载档案账本…</div>';
      return;
    }

    if (st.selected) {
      var it = st.selected;
      var gr = gradeOf(it.score);
      var tagsHtml = (it.tags || []).length
        ? it.tags.map(function (t) { return '<span class="tm-dos-tag">' + esc(zhTag(t)) + '</span>'; }).join('')
        : '<span class="mono-xs" style="color:var(--ink-variant);">暂无能力标签</span>';
      host.innerHTML = [
        '<div class="tm-dos-card">',
        '  <div class="tm-dos-head">',
        '    <button type="button" class="tm-led-pgbtn" data-dos-back="' + kind + '">← 返回名录</button>',
        '    <span class="tm-led-grade ' + gr.cls + '" style="width:auto;padding:0 10px;height:26px;">' + gr.g + ' 级 · 信用 ' + esc(it.score) + '</span>',
        '  </div>',
        '  <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">',
        '    <div><div style="font-size:16px;font-weight:700;">' + esc(it.handle) + '</div>',
        '    <div class="mono-xs" style="color:var(--ink-variant);margin-top:2px;">' + esc(it.dept || (kind === 'alumni' ? '历史归档' : '在役成员')) + (it.archivedAt ? ' · 归档于 ' + esc(it.archivedAt) : '') + '</div></div>',
        '    <div class="tm-led-kpi" style="margin:0;min-width:210px;grid-template-columns:repeat(3,minmax(0,1fr));">',
        '      <div class="tm-led-kpi-box"><div class="tm-led-kpi-lbl">信用分</div><div class="tm-led-kpi-val" style="color:var(--emerald,#059669);">' + esc(it.score) + '</div></div>',
        '      <div class="tm-led-kpi-box"><div class="tm-led-kpi-lbl">结单</div><div class="tm-led-kpi-val">' + esc(it.done) + '</div></div>',
        '      <div class="tm-led-kpi-box"><div class="tm-led-kpi-lbl">互审</div><div class="tm-led-kpi-val">' + esc(it.rev) + '</div></div>',
        '    </div>',
        '  </div>',
        '  <div><div class="mono-xs" style="color:var(--ink-variant);margin-bottom:4px;">自主演进画像全文</div><div class="tm-dos-bio">' + esc(it.bio) + '</div></div>',
        '  <div><div class="mono-xs" style="color:var(--ink-variant);margin-bottom:5px;">核心能力标签</div><div class="tm-dos-tags">' + tagsHtml + '</div></div>',
        it.workspace ? '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;"><span class="mono-xs" style="color:var(--ink-variant);">保留只读子仓：<code>' + esc(it.workspace) + '</code></span>' + (kind === 'alumni' ? '<a class="tm-led-pgbtn" style="display:inline-flex;align-items:center;text-decoration:none;" href="/v1/alumni/export?handle=' + encodeURIComponent(it.handle) + '" download>导出档案 JSON</a>' : '') + '</div>' : (kind === 'alumni' ? '<div><a class="tm-led-pgbtn" style="display:inline-flex;align-items:center;text-decoration:none;" href="/v1/alumni/export?handle=' + encodeURIComponent(it.handle) + '" download>导出档案 JSON</a></div>' : ''),
        '</div>'
      ].join('');
      var backBtn = host.querySelector('[data-dos-back]');
      if (backBtn) backBtn.addEventListener('click', function () { st.selected = null; renderLedger(kind); });
      return;
    }

    var all = st.items;
    var q = st.q.trim().toLowerCase();
    var filtered = all.filter(function (x) {
      if (!q) return true;
      var hay = (x.handle + ' ' + x.dept + ' ' + x.bio + ' ' + (x.tags || []).map(zhTag).join(' ') + ' ' + (x.tags || []).join(' ')).toLowerCase();
      return hay.indexOf(q) !== -1;
    });
    filtered.sort(function (a, b) {
      if (st.sort === 'done') return b.done - a.done || b.score - a.score;
      if (st.sort === 'rev') return b.rev - a.rev || b.score - a.score;
      if (st.sort === 'name') return a.handle.localeCompare(b.handle);
      return b.score - a.score || b.done - a.done;
    });

    var totalDone = 0, totalRev = 0, sCount = 0;
    all.forEach(function (x) { totalDone += x.done; totalRev += x.rev; if (x.score >= 100) sCount += 1; });

    var totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
    if (st.page > totalPages) st.page = totalPages;
    var start = (st.page - 1) * PAGE_SIZE;
    var slice = filtered.slice(start, start + PAGE_SIZE);

    var rowsHtml = slice.length ? slice.map(function (it) {
      var gr = gradeOf(it.score);
      return [
        '<div class="tm-led-row" data-led-id="' + esc(it.handle) + '">',
        '  <div class="tm-led-left">',
        '    <span class="tm-led-grade ' + gr.cls + '">' + gr.g + '</span>',
        '    <div style="min-width:0;flex:1;">',
        '      <div class="tm-led-name-row"><span class="tm-led-name">' + esc(it.handle) + '</span>' + (it.dept ? '<span class="tm-led-dept">' + esc(it.dept) + '</span>' : '') + '</div>',
        '      <div class="tm-led-sub">' + esc(briefOf(it.bio, '点击查看完整档案')) + '</div>',
        '    </div>',
        '  </div>',
        '  <div class="tm-led-right">',
        '    <div class="tm-led-nums"><div class="tm-led-score">信用 ' + esc(it.score) + '</div><div class="tm-led-meta">结单 ' + esc(it.done) + ' · 互审 ' + esc(it.rev) + '</div></div>',
        '    <span style="color:var(--ink-variant);font-size:14px;">›</span>',
        '  </div>',
        '</div>'
      ].join('');
    }).join('') : '<div class="mono-xs" style="padding:20px;text-align:center;color:var(--ink-variant);">暂无匹配档案</div>';

    host.innerHTML = [
      '<div class="tm-led-kpi">',
      '  <div class="tm-led-kpi-box"><div class="tm-led-kpi-lbl">档案总数</div><div class="tm-led-kpi-val">' + all.length + '</div></div>',
      '  <div class="tm-led-kpi-box"><div class="tm-led-kpi-lbl">累计结单</div><div class="tm-led-kpi-val" style="color:var(--emerald,#059669);">' + totalDone + '</div></div>',
      '  <div class="tm-led-kpi-box"><div class="tm-led-kpi-lbl">异人互审</div><div class="tm-led-kpi-val">' + totalRev + '</div></div>',
      '  <div class="tm-led-kpi-box"><div class="tm-led-kpi-lbl">S 级高信</div><div class="tm-led-kpi-val">' + sCount + ' 人</div></div>',
      '</div>',
      '<div class="tm-led-tools">',
      '  <input type="search" class="tm-led-search" data-led-q="' + kind + '" value="' + esc(st.q) + '" placeholder="搜成员名 / 部门 / 中文专长…">',
      '  <select class="tm-led-sort" data-led-sort="' + kind + '">',
      '    <option value="score"' + (st.sort === 'score' ? ' selected' : '') + '>按信用分 ↓</option>',
      '    <option value="done"' + (st.sort === 'done' ? ' selected' : '') + '>按结单数 ↓</option>',
      '    <option value="rev"' + (st.sort === 'rev' ? ' selected' : '') + '>按互审数 ↓</option>',
      '    <option value="name"' + (st.sort === 'name' ? ' selected' : '') + '>按名称 A→Z</option>',
      '  </select>',
      '</div>',
      '<div class="tm-led-list">' + rowsHtml + '</div>',
      '<div class="tm-led-pager">',
      '  <span>第 ' + st.page + ' / ' + totalPages + ' 页 · 共 ' + filtered.length + ' 条（每页 ' + PAGE_SIZE + ' 条 · 点行看全文）</span>',
      '  <div style="display:flex;gap:6px;">',
      '    <button type="button" class="tm-led-pgbtn" data-led-pg="prev"' + (st.page <= 1 ? ' disabled' : '') + '>上一页</button>',
      '    <button type="button" class="tm-led-pgbtn" data-led-pg="next"' + (st.page >= totalPages ? ' disabled' : '') + '>下一页</button>',
      '  </div>',
      '</div>'
    ].join('');

    var qInp = host.querySelector('[data-led-q]');
    if (qInp) {
      qInp.addEventListener('input', function () { st.q = qInp.value; st.page = 1; renderLedger(kind); });
    }
    var sSel = host.querySelector('[data-led-sort]');
    if (sSel) {
      sSel.addEventListener('change', function () { st.sort = sSel.value; st.page = 1; renderLedger(kind); });
    }
    Array.prototype.forEach.call(host.querySelectorAll('.tm-led-row'), function (row) {
      row.addEventListener('click', function () {
        var id = row.getAttribute('data-led-id');
        st.selected = all.filter(function (x) { return x.handle === id; })[0] || null;
        renderLedger(kind);
      });
    });
    var prevB = host.querySelector('[data-led-pg="prev"]');
    var nextB = host.querySelector('[data-led-pg="next"]');
    if (prevB) prevB.addEventListener('click', function () { if (st.page > 1) { st.page -= 1; renderLedger(kind); } });
    if (nextB) nextB.addEventListener('click', function () { if (st.page < totalPages) { st.page += 1; renderLedger(kind); } });
  }

  function loadPersonas(force) {
    if (store.personas.loaded && !force) return;
    fetch('/api/ecology', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var personas = (d && d.personas) || {};
        var merit = (d && d.merit_ledger) || {};
        var keys = Object.keys(merit).concat(Object.keys(personas)).filter(function (v, i, a) { return v && a.indexOf(v) === i; });
        store.personas.items = keys.map(function (ag) {
          var p = personas[ag] || {};
          var m = merit[ag] || {};
          return {
            handle: p.agent || m.agent || ag,
            dept: p.department || '',
            done: Number(m.completed_done || 0),
            rev: Number(m.peer_reviews_verified || 0),
            score: calcScore(m),
            bio: p.persona_summary || '尚未申报自主画像（待调 org_update_persona 演化）',
            tags: Array.isArray(p.capabilities) ? p.capabilities : [],
            archivedAt: '',
            workspace: ''
          };
        });
        store.personas.loaded = true;
        syncCountBadges();
        renderLedger('personas');
      })
      .catch(function () {
        store.personas.loaded = true;
        renderLedger('personas');
      });
  }

  function loadAlumni(force) {
    if (store.alumni.loaded && !force) return;
    fetch('/v1/alumni', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var list = (d && d.alumni) || [];
        store.alumni.items = list.map(function (a) {
          var m = a.merit_ledger || {};
          var meta = a.member_meta || {};
          var eco = (a.ecology_snapshot && a.ecology_snapshot.personas) || {};
          return {
            handle: a.handle || 'unknown',
            dept: meta.department || '原归档部门',
            done: Number(m.completed_done || 0),
            rev: Number(m.peer_reviews_verified || 0),
            score: calcScore(m),
            bio: eco.persona_summary || eco.bio || meta.role || '历史协作伙伴（原数据完整保留）',
            tags: Array.isArray(eco.capabilities) ? eco.capabilities : (Array.isArray(meta.capabilities) ? meta.capabilities : []),
            archivedAt: a.archived_at || '',
            workspace: a.workspace_preserved || ''
          };
        });
        store.alumni.loaded = true;
        syncCountBadges();
        renderLedger('alumni');
      })
      .catch(function () {
        store.alumni.loaded = true;
        renderLedger('alumni');
      });
  }

  function buildSection(id, title, desc, hostId, onRefresh) {
    var sec = document.getElementById(id);
    if (sec) return sec;
    sec = document.createElement('section');
    sec.id = id;
    sec.className = 'conn-hero-card';
    sec.style.cssText = 'gap:10px;display:none;flex-direction:column;';
    sec.innerHTML = [
      '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">',
      '  <div><h2 style="font-size:15.5px;font-weight:600;margin:0;">' + title + '</h2>',
      '  <div style="font-size:12px;color:var(--ink-variant);margin-top:2px;">' + desc + '</div></div>',
      '  <button type="button" class="pill-btn pill-outline" style="padding:5px 12px;font-size:12px;" data-sec-refresh="1">刷新账本</button>',
      '</div>',
      '<div id="' + hostId + '"></div>'
    ].join('');
    var rbtn = sec.querySelector('[data-sec-refresh]');
    if (rbtn) rbtn.addEventListener('click', onRefresh);
    return sec;
  }

  function ensurePanels(modalBody) {
    var eco = document.getElementById('orgEcologySection');
    var rawPersonas = document.getElementById('orgPersonasBox');
    if (rawPersonas && rawPersonas.parentNode && rawPersonas.parentNode.parentNode && rawPersonas.parentNode.parentNode.id === 'orgEcologySection') {
      rawPersonas.parentNode.style.display = 'none';
    }
    var personasSec = buildSection(
      'tmPersonasSection', '成员自主画像与客观履约信用账本',
      '独立 Orca 治理模块 · 信用排行紧凑名录 + 20条分页（支持千级扩容），点任意行查看完整个人档案。',
      'tmPersonasLedgerHost', function () { store.personas.selected = null; loadPersonas(true); }
    );
    var alumniSec = buildSection(
      'tmAlumniSection', '历史伙伴档案（退场无损归档 · 只读）',
      '退场成员信用账本、完整画像与原专属子仓只读保留，支持千级分页检索与点行查阅。',
      'tmAlumniLedgerHost', function () { store.alumni.selected = null; loadAlumni(true); }
    );
    var pr = document.getElementById('prPipelineSection');
    var localGrid = document.getElementById('botsLocalGrid');
    var localSec = localGrid ? localGrid.closest('section') : null;
    var panels = { ecology: eco, personas: personasSec, pr: pr, local: localSec, alumni: alumniSec };
    if (modalBody) {
      ['ecology', 'personas', 'pr', 'local', 'alumni'].forEach(function (k) {
        var el = panels[k];
        if (el && el.parentNode !== modalBody) modalBody.appendChild(el);
      });
    }
    return panels;
  }

  function applyState() {
    var backdrop = ensureModal();
    var modalBody = document.getElementById('tmBotsModalBody');
    var panels = ensurePanels(modalBody);
    var bar = document.getElementById('tmBotsSettingsBar');

    ['ecology', 'personas', 'pr', 'local', 'alumni'].forEach(function (k) {
      var el = panels[k];
      if (el) el.style.display = (activeKey === k) ? 'flex' : 'none';
    });
    if (bar) {
      Array.prototype.forEach.call(bar.querySelectorAll('[data-drawer-key]'), function (btn) {
        btn.classList.toggle('is-open', btn.getAttribute('data-drawer-key') === activeKey);
      });
    }
    Array.prototype.forEach.call(backdrop.querySelectorAll('[data-modal-tab]'), function (tab) {
      tab.classList.toggle('is-active', tab.getAttribute('data-modal-tab') === activeKey);
    });

    var isOpen = Boolean(activeKey);
    if (isOpen && !backdrop.classList.contains('is-open')) {
      prevBodyOverflow = document.body.style.overflow || '';
      document.body.style.overflow = 'hidden';
    } else if (!isOpen && backdrop.classList.contains('is-open')) {
      document.body.style.overflow = prevBodyOverflow;
    }
    backdrop.classList.toggle('is-open', isOpen);
    if (isOpen && modalBody) modalBody.scrollTop = 0;
    if (activeKey === 'personas') { loadPersonas(false); renderLedger('personas'); }
    if (activeKey === 'alumni') { loadAlumni(false); renderLedger('alumni'); }
    syncCountBadges();
  }

  function openModal(key) {
    if (!key) return closeModal();
    activeKey = key;
    applyState();
  }

  function closeModal() {
    activeKey = '';
    applyState();
  }

  function mount() {
    var view = document.getElementById('view-bots');
    if (!view) return;
    injectStyle();
    var backdrop = ensureModal();
    ensurePanels(backdrop.querySelector('#tmBotsModalBody'));

    var bar = document.getElementById('tmBotsSettingsBar');
    if (!bar) {
      var col = view.querySelector('.conn-col');
      var hero = col ? col.querySelector('.conn-hero-card') : null;
      if (!col || !hero) return;
      bar = document.createElement('div');
      bar.id = 'tmBotsSettingsBar';
      bar.className = 'tm-bots-settings-bar';
      var btnsHtml = TABS.map(function (t) {
        var badge = t.barBadgeId ? '<span id="' + t.barBadgeId + '"></span>' : '';
        return '<button type="button" class="tm-bots-drawer-btn" data-drawer-key="' + t.key + '">' + t.icon + ' ' + t.label + badge + '</button>';
      }).join('');
      bar.innerHTML = [
        '<span class="mono-xs" style="color:var(--ink-variant);font-weight:600;">高级设置与独立治理模块（点击弹窗查看）</span>',
        '<div class="tm-bots-settings-btns">' + btnsHtml + '</div>'
      ].join('');
      hero.insertAdjacentElement('afterend', bar);
      bar.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-drawer-key]');
        if (!btn) return;
        var k = btn.getAttribute('data-drawer-key');
        if (activeKey === k) closeModal(); else openModal(k);
      });
      loadPersonas(false);
      loadAlumni(false);
    }
    if (!view.dataset.tmModalObserverBound) {
      view.dataset.tmModalObserverBound = '1';
      var obs = new MutationObserver(function () { if (view.hidden && activeKey) closeModal(); });
      obs.observe(view, { attributes: true, attributeFilter: ['hidden'] });
    }
    applyState();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mount);
  } else {
    mount();
  }
})();
