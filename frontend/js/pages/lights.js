/* 色牢度染厂台 · lights */
(function () {
  DF.bindPage({
    active: 'lights',
    apiBase: '/api/lights',
    preferredKeys: ['id', 'test_no', 'lot_no', 'hours', 'grade', 'status', 'note'],
    formMap: {
      hours: (v) => Number(v),
      grade: (v) => Number(v),
    },
  });

  // ---- df-f11 · 晒样开窗 · 点收联锁（LOT-朱红12 锁定巡检） ----
  const LOT_LOCK = 'LOT-朱红12';
  const $ = (id) => document.getElementById(id);
  const lampEl = $('light-lamp');
  const barEl = $('light-detail-bar');
  const lotInput = $('window-lot');
  const boardEl = $('light-board');

  function renderLightLamp(lamp) {
    if (!lampEl) return;
    const canOpen = lamp && lamp.can_open_light === true;
    const tone = lamp && lamp.lamp === 'green'
      ? 'lamp-green'
      : lamp && lamp.lamp === 'red'
        ? 'lamp-red'
        : 'lamp-off';
    lampEl.className = 'lamp ' + tone;
    const text = lampEl.querySelector('.lamp-text');
    if (text) text.textContent = lamp ? (lamp.label || (canOpen ? '可晒' : '不可晒')) : '灯未读';
  }

  function pinDetailBar(kind, html) {
    if (!barEl) return;
    barEl.className = 'detail-bar ' + (kind === 'bad' ? 'detail-bad' : kind === 'ok' ? 'detail-ok' : 'detail-idle');
    barEl.innerHTML = html;
  }

  function renderDetail(data) {
    if (!data) return;
    renderLightLamp(data.lamp);
    // 现行窗在窗优先：这是正常态（绿条），不是拒因。
    if (data.active_window && !data.refusal) {
      pinDetailBar(
        'ok',
        '<strong>日晒窗现行中：</strong>窗号 ' + DF.esc(data.active_window.window_no || '') +
          '（' + DF.esc(data.lot_no || '') + ' · 日晒中）；同窗单份锁生效，禁止叠开第二份。'
      );
      return;
    }
    if (data.refusal) {
      pinDetailBar('bad', '<strong>拒因 · 钉在晒样详情条：</strong>' + DF.esc(data.refusal));
      return;
    }
    const clothStatus = data.cloth ? data.cloth.status : (data.lamp && data.lamp.status) || '未知';
    pinDetailBar(
      'ok',
      '点收态：<span class="st-ok">' + DF.esc(clothStatus) + '</span>；点收灯绿，可开日晒窗。'
    );
  }

  async function refreshReadiness() {
    const lot = (lotInput && lotInput.value || '').trim();
    if (!lot) {
      pinDetailBar('idle', '请先填写坯布批号。');
      return null;
    }
    try {
      const data = await DF.api('GET', '/api/lights/readiness?lot_no=' + encodeURIComponent(lot));
      renderDetail(data);
      return data;
    } catch (ex) {
      renderLightLamp({ lamp: 'red', can_open_light: false, label: '读灯失败' });
      pinDetailBar('bad', '读灯失败：' + DF.esc(ex.message || String(ex)));
      return null;
    }
  }

  async function refreshBoard() {
    if (!boardEl) return;
    try {
      const board = await DF.api('GET', '/api/lights/board');
      const ready = board.ready_collection || [];
      const excluded = board.pending_excluded || [];
      boardEl.innerHTML =
        '<div class="board-col"><h3>日晒可晒集合 · 已点收（' + ready.length + '）</h3><ul>' +
        (ready.map((r) =>
          '<li><span class="st-ok">' + DF.esc(r.lot_no) + '</span> · ' + DF.esc(r.cloth_status || '') +
          (r.active_window ? ' · 现行窗 ' + DF.esc(r.active_window.window_no || '') + '「日晒中」' : '') +
          '</li>').join('') || '<li class="muted">无已点收批</li>') +
        '</ul></div>' +
        '<div class="board-col"><h3>跨表联剔 · 待点收（' + excluded.length + '）</h3><ul>' +
        (excluded.map((r) =>
          '<li><span class="st-bad">' + DF.esc(r.lot_no) + '</span> · ' + DF.esc(r.cloth_status || '') +
          ' — ' + DF.esc(r.reason || '待点收禁测日晒') + '</li>').join('') ||
          '<li class="muted">无待点收批</li>') +
        '</ul></div>';
    } catch (ex) {
      boardEl.innerHTML = '<p class="muted">联读板加载失败：' + DF.esc(ex.message || ex) + '</p>';
    }
  }

  function refreshMainTable() {
    document.getElementById('btn-refresh')?.click();
  }

  $('btn-readiness')?.addEventListener('click', refreshReadiness);
  lotInput?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') refreshReadiness();
  });

  $('btn-open-window')?.addEventListener('click', async () => {
    const lot = (lotInput && lotInput.value || '').trim();
    if (!lot) {
      pinDetailBar('bad', '请先填写坯布批号。');
      return;
    }
    pinDetailBar('idle', '正在为 ' + DF.esc(lot) + ' 联读 cloth_svc 点收灯与 dye_gate 联读锁，并抢开日晒窗…');
    try {
      const data = await DF.api('POST', '/api/lights/window/open', {
        lot_no: lot,
        note: '晒样席点开日晒窗',
      });
      renderDetail(data.detail || null);
      pinDetailBar(
        'ok',
        '<strong>开窗成功：</strong>窗号 ' + DF.esc(data.window && data.window.window_no || '') +
          '，' + DF.esc(lot) + ' 进入「日晒中」；同窗现行记录已加单份锁。'
      );
      DF.flash('日晒窗已开：' + (data.window && data.window.window_no || ''), false);
      await refreshReadiness();
      await refreshBoard();
      refreshMainTable();
    } catch (ex) {
      const msg = ex.message || String(ex);
      renderLightLamp({ lamp: 'red', can_open_light: false, label: '拒开 · 待点收' });
      pinDetailBar(
        'bad',
        '<strong>开窗被联读锁拒回 · 拒因钉在晒样详情条：</strong>' + DF.esc(msg) +
          '（日晒计数不涨，坯布保持点收态）'
      );
      DF.flash(msg, true);
      await refreshReadiness();
      await refreshBoard();
      refreshMainTable();
    }
  });

  // 进入日晒页即锁定 LOT-朱红12 读灯并扫联读板（五页巡扫之第一页）。
  if (lotInput && !lotInput.value) lotInput.value = LOT_LOCK;
  refreshReadiness();
  refreshBoard();
})();
