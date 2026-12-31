/* Three-Channel Communication Drawer Widget (apps/web/public/personal_transfer_widget.js).
 * Upgrades #chatPanel into:
 *   Tab 1 (default): Owner-Only Personal Cross-Device Transfer Assistant (100% verbatim, zero redaction, files + text, zero Bot access)
 *   Tab 2: Team Human-Bot Group Chat (/relay iframe, with compact 1-row avatar bar & machine ticket-receipt filter)
 */
(function () {
  'use strict';

  var mode = 'transfer'; // 'transfer' | 'team'
  var hideReceipts = true;
  var items = [];
  var loading = false;
  var pollTimer = null;

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function fmtSize(n) {
    n = Number(n || 0);
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / (1024 * 1024)).toFixed(2) + ' MB';
  }

  function injectStyle() {
    if (document.getElementById('tmTransferStyle')) return;
    var st = document.createElement('style');
    st.id = 'tmTransferStyle';
    st.textContent = [
      '.tm-tr-tabs{display:flex;align-items:center;gap:4px;background:#f4f4f5;padding:3px;border-radius:9px;}',
      '.tm-tr-tab{border:0;background:transparent;color:#52525b;font-size:12px;font-weight:500;padding:4px 9px;border-radius:7px;cursor:pointer;white-space:nowrap;}',
      '.tm-tr-tab.is-on{background:#fff;color:#18181b;font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08);}',
      '.tm-tr-pane{flex:1;min-height:0;display:flex;flex-direction:column;background:#fafafa;}',
      '.tm-tr-subbar{display:flex;align-items:center;justify-content:space-between;gap:6px;padding:6px 12px;background:#fff;border-bottom:1px solid #ececef;font-size:11.5px;color:#71717a;}',
      '.tm-tr-list{flex:1;min-height:0;overflow-y:auto;-webkit-overflow-scrolling:touch;padding:10px 12px;display:flex;flex-direction:column;gap:8px;}',
      '.tm-tr-card{background:#fff;border:1px solid #e4e4e7;border-radius:11px;padding:9px 11px;display:flex;flex-direction:column;gap:6px;font-size:13px;color:#18181b;}',
      '.tm-tr-text{white-space:pre-wrap;word-break:break-word;overflow-wrap:anywhere;line-height:1.5;user-select:text;}',
      '.tm-tr-meta{display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:11px;color:#71717a;flex-wrap:wrap;}',
      '.tm-tr-acts{display:flex;align-items:center;gap:6px;}',
      '.tm-tr-btn{border:1px solid #d4d4d8;background:#fff;color:#18181b;border-radius:7px;padding:3px 8px;font-size:11.5px;cursor:pointer;}',
      '.tm-tr-btn:hover{border-color:#18181b;}.tm-tr-btn.is-pri{background:#18181b;color:#fff;border-color:#18181b;}.tm-tr-btn.is-dng{color:#dc2626;border-color:#fecaca;}',
      '.tm-tr-comp{padding:8px 10px calc(10px + env(safe-area-inset-bottom,0px));background:#fff;border-top:1px solid #e4e4e7;display:flex;flex-direction:column;gap:6px;}',
      '.tm-tr-ta{width:100%;min-height:54px;max-height:140px;resize:vertical;padding:8px 10px;border:1px solid #d4d4d8;border-radius:9px;font-size:13.5px;font-family:inherit;box-sizing:border-box;color:#18181b;background:#fff;}',
      '.tm-tr-ta:focus{outline:none;border-color:#18181b;}',
      '.tm-tr-row{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;}',
      '.tm-tr-sel{height:30px;padding:0 7px;border:1px solid #d4d4d8;border-radius:7px;font-size:11.5px;background:#fff;color:#18181b;}'
    ].join('');
    document.head.appendChild(st);
  }

  function apiJson(path, body) {
    var opts = { method: body ? 'POST' : 'GET', credentials: 'same-origin', headers: { Accept: 'application/json' } };
    if (body) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    return fetch(path, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        if (!r.ok || d.ok === false) { var e = new Error(d.error || ('HTTP ' + r.status)); e.status = r.status; throw e; }
        return d;
      });
    });
  }

  function styleRelayIframe() {
    var fr = document.getElementById('chatPanelFrame');
    if (!fr) return;
    try {
      var doc = fr.contentDocument || (fr.contentWindow && fr.contentWindow.document);
      if (!doc || !doc.head) return;
      var st = doc.getElementById('tmCompactRelayStyle');
      if (!st) {
        st = doc.createElement('style');
        st.id = 'tmCompactRelayStyle';
        doc.head.appendChild(st);
      }
      st.textContent = [
        '.avatar-grid,.bot-avatars,.roster-bar,.members-bar,#memberBar,#avatarRow{display:flex !important;flex-wrap:nowrap !important;overflow-x:auto !important;max-height:62px !important;gap:8px !important;padding:4px 8px !important;align-items:center !important;-webkit-overflow-scrolling:touch;}',
        '.avatar-grid > *,.bot-avatars > *,.roster-bar > *,.members-bar > *,#memberBar > *,#avatarRow > *{flex-shrink:0 !important;}'
      ].join('');
      applyReceiptFilter(doc);
    } catch (_) {}
  }

  function applyReceiptFilter(doc) {
    if (!doc) return;
    var nodes = doc.querySelectorAll('.msg, .msg-item, .bubble, [data-msg-id]');
    Array.prototype.forEach.call(nodes, function (n) {
      var txt = n.textContent || '';
      var isAuto = txt.indexOf('[工单回执') !== -1 || txt.indexOf('状态→进行中') !== -1;
      if (isAuto) n.style.display = hideReceipts ? 'none' : '';
    });
  }

  function renderTransferList() {
    var box = document.getElementById('tmTrList');
    if (!box) return;
    if (!items.length) {
      box.innerHTML = '<div style="padding:26px 14px;text-align:center;color:#71717a;font-size:12.5px;line-height:1.6;">📱 <strong>我的跨设备传输助手</strong><br>仅你登录的多台手机/电脑可见，所有 Bot 零权限。<br>发邮箱、验证码、链接、截图或文件，<strong>100% 原样直传不打码</strong>。</div>';
      return;
    }
    box.innerHTML = items.map(function (it) {
      var ttlLabel = it.ttl_hours > 0 ? (it.ttl_hours === 24 ? '24h自动清' : (it.ttl_hours + 'h自动清')) : '永久保留';
      var fileHtml = '';
      if (it.filename) {
        var dl = '/v1/personal-transfer/file?id=' + encodeURIComponent(it.id);
        var isImg = String(it.mime || '').indexOf('image/') === 0;
        fileHtml = isImg
          ? '<div><a href="' + dl + '" download><img src="' + dl + '" alt="' + esc(it.filename) + '" style="max-width:100%;max-height:180px;border-radius:8px;border:1px solid #e4e4e7;"></a></div>'
          : '<div><a href="' + dl + '" download class="tm-tr-btn" style="display:inline-flex;align-items:center;gap:5px;text-decoration:none;">📎 ' + esc(it.filename) + ' (' + fmtSize(it.size) + ')</a></div>';
      }
      return [
        '<div class="tm-tr-card" data-tr-id="' + esc(it.id) + '">',
        it.text ? '<div class="tm-tr-text">' + esc(it.text) + '</div>' : '',
        fileHtml,
        '  <div class="tm-tr-meta">',
        '    <span>' + esc(it.created_at || '') + ' · ' + ttlLabel + '</span>',
        '    <div class="tm-tr-acts">',
        it.text ? '<button type="button" class="tm-tr-btn" data-tr-copy="' + esc(it.id) + '">复制原文</button>' : '',
        '      <button type="button" class="tm-tr-btn is-dng" data-tr-del="' + esc(it.id) + '">删</button>',
        '    </div>',
        '  </div>',
        '</div>'
      ].join('');
    }).join('');
    box.scrollTop = box.scrollHeight;

    Array.prototype.forEach.call(box.querySelectorAll('[data-tr-copy]'), function (btn) {
      btn.addEventListener('click', function () {
        var id = btn.getAttribute('data-tr-copy');
        var found = items.filter(function (x) { return x.id === id; })[0];
        if (!found) return;
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(found.text || '').then(function () { btn.textContent = '已复制 ✓'; setTimeout(function () { btn.textContent = '复制原文'; }, 1200); });
        }
      });
    });
    Array.prototype.forEach.call(box.querySelectorAll('[data-tr-del]'), function (btn) {
      btn.addEventListener('click', function () {
        var id = btn.getAttribute('data-tr-del');
        apiJson('/v1/personal-transfer/delete', { id: id }).then(loadTransfers);
      });
    });
  }

  function setComposerLocked(locked) {
    ['tmTrInput', 'tmTrTtl', 'tmTrPickBtn', 'tmTrSendBtn'].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.disabled = Boolean(locked);
    });
    var comp = document.querySelector('#tmTrPane .tm-tr-compose');
    if (comp) comp.style.display = locked ? 'none' : '';
  }

  function loadTransfers() {
    if (loading) return;
    loading = true;
    apiJson('/v1/personal-transfer?limit=80')
      .then(function (d) { setComposerLocked(false); items = d.items || []; renderTransferList(); })
      .catch(function (e) {
        var box = document.getElementById('tmTrList');
        if (box && e && (e.status === 403 || e.status === 401)) {
          setComposerLocked(true);
          box.innerHTML = '<div style="padding:20px;text-align:center;color:#71717a;font-size:12.5px;">此通道仅限管理员本人多设备使用（沙箱/访客账号自动隔离，输入与发送入口已锁定）。</div>';
        }
      })
      .finally(function () { loading = false; });
  }

  function sendTransfer(fileObj) {
    var ta = document.getElementById('tmTrInput');
    var ttlSel = document.getElementById('tmTrTtl');
    var txt = ta ? String(ta.value || '') : '';
    var ttl = ttlSel ? Number(ttlSel.value || 0) : 0;
    if (!txt.trim() && !fileObj) return;

    var doPost = function (b64, fname, mime) {
      apiJson('/v1/personal-transfer', {
        text: txt, filename: fname || '', content_b64: b64 || '', mime: mime || '',
        ttl_hours: ttl, device_label: /Mobile|Android|iPhone/i.test(navigator.userAgent) ? '手机端' : '电脑端'
      }).then(function () {
        if (ta) ta.value = '';
        loadTransfers();
      }).catch(function (e) {
        var box = document.getElementById('tmTrList');
        if (box) box.insertAdjacentHTML('beforeend', '<div class="tm-tr-card" style="border-color:#fecaca;color:#dc2626;">发送失败：' + esc(e.message) + '</div>');
      });
    };

    if (fileObj) {
      var rd = new FileReader();
      rd.onload = function () { doPost(String(rd.result || ''), fileObj.name, fileObj.type || 'application/octet-stream'); };
      rd.readAsDataURL(fileObj);
    } else {
      doPost('', '', '');
    }
  }

  function switchMode(next) {
    mode = next;
    var pane = document.getElementById('tmTrPane');
    var fr = document.getElementById('chatPanelFrame');
    var filterBtn = document.getElementById('tmTeamFilterBtn');
    Array.prototype.forEach.call(document.querySelectorAll('[data-ch-tab]'), function (b) {
      b.classList.toggle('is-on', b.getAttribute('data-ch-tab') === mode);
    });
    if (pane) pane.style.display = 'flex';
    if (fr) fr.style.display = 'none';
    if (filterBtn) filterBtn.style.display = 'none';
    loadTransfers();
  }

  function mount() {
    var panel = document.getElementById('chatPanel');
    var fr = document.getElementById('chatPanelFrame');
    if (!panel || !fr || document.getElementById('tmTrPane')) return;
    injectStyle();

    var head = panel.firstElementChild;
    if (head) {
      var titleSpan = head.querySelector('span');
      if (titleSpan) {
        titleSpan.innerHTML = [
          '<div class="tm-tr-tabs">',
          '  <button type="button" class="tm-tr-tab is-on" data-ch-tab="transfer">跨设备私传通道（零脱敏）</button>',
          '</div>'
        ].join('');
      }
      var closeBtn = head.querySelector('[data-action="toggle-chat-panel"]');
      if (closeBtn) {
        var fbtn = document.createElement('button');
        fbtn.type = 'button';
        fbtn.id = 'tmTeamFilterBtn';
        fbtn.className = 'tm-tr-btn';
        fbtn.style.display = 'none';
        fbtn.textContent = '已隐藏回执';
        fbtn.title = '切换显示/隐藏自动工单回执消息';
        fbtn.addEventListener('click', function () {
          hideReceipts = !hideReceipts;
          fbtn.textContent = hideReceipts ? '已隐藏回执' : '显示全部';
          styleRelayIframe();
        });
        closeBtn.parentNode.insertBefore(fbtn, closeBtn);
      }
      head.addEventListener('click', function (e) {
        var tb = e.target.closest('[data-ch-tab]');
        if (tb) switchMode(tb.getAttribute('data-ch-tab'));
      });
    }

    var pane = document.createElement('div');
    pane.id = 'tmTrPane';
    pane.className = 'tm-tr-pane';
    pane.innerHTML = [
      '<div class="tm-tr-subbar">',
      '  <span>仅本人多设备原样互通 · 零打码 · Bot 不可见</span>',
      '  <div style="display:flex;gap:5px;">',
      '    <button type="button" class="tm-tr-btn" id="tmTrRefreshBtn">刷新</button>',
      '    <button type="button" class="tm-tr-btn is-dng" id="tmTrClearBtn">清空</button>',
      '  </div>',
      '</div>',
      '<div class="tm-tr-list" id="tmTrList"></div>',
      '<div class="tm-tr-comp">',
      '  <textarea id="tmTrInput" class="tm-tr-ta" placeholder="输入邮箱、链接、验证码或任意原文（Ctrl+Enter 发送，支持直接粘贴截图）…"></textarea>',
      '  <div class="tm-tr-row">',
      '    <div style="display:flex;align-items:center;gap:6px;">',
      '      <input type="file" id="tmTrFile" style="display:none;">',
      '      <button type="button" class="tm-tr-btn" id="tmTrPickBtn">📎 传文件/图</button>',
      '      <select id="tmTrTtl" class="tm-tr-sel" title="自动清理周期"><option value="0">永久保留</option><option value="24">24小时后清</option><option value="168">7天后清</option></select>',
      '    </div>',
      '    <button type="button" class="tm-tr-btn is-pri" id="tmTrSendBtn" style="padding:5px 14px;">原样发送</button>',
      '  </div>',
      '</div>'
    ].join('');
    panel.insertBefore(pane, fr);

    pane.querySelector('#tmTrRefreshBtn').addEventListener('click', loadTransfers);
    pane.querySelector('#tmTrClearBtn').addEventListener('click', function () {
      if (!items.length) return;
      apiJson('/v1/personal-transfer/clear', {}).then(loadTransfers);
    });
    pane.querySelector('#tmTrPickBtn').addEventListener('click', function () { pane.querySelector('#tmTrFile').click(); });
    pane.querySelector('#tmTrFile').addEventListener('change', function (e) {
      var f = e.target.files && e.target.files[0];
      if (f) { sendTransfer(f); e.target.value = ''; }
    });
    pane.querySelector('#tmTrSendBtn').addEventListener('click', function () { sendTransfer(null); });
    var ta = pane.querySelector('#tmTrInput');
    ta.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); sendTransfer(null); }
    });
    ta.addEventListener('paste', function (e) {
      var clip = e.clipboardData && e.clipboardData.items;
      if (!clip) return;
      for (var i = 0; i < clip.length; i++) {
        if (clip[i].kind === 'file') {
          var f = clip[i].getAsFile();
          if (f) { e.preventDefault(); sendTransfer(f); return; }
        }
      }
    });

    fr.addEventListener('load', styleRelayIframe);

    var obs = new MutationObserver(function () {
      var visible = panel.style.display !== 'none';
      if (visible && mode === 'transfer') loadTransfers();
      if (visible && !pollTimer) {
        pollTimer = setInterval(function () { if (panel.style.display !== 'none' && mode === 'transfer') loadTransfers(); }, 8000);
      } else if (!visible && pollTimer) {
        clearInterval(pollTimer); pollTimer = null;
      }
    });
    obs.observe(panel, { attributes: true, attributeFilter: ['style'] });
    switchMode('transfer');
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
