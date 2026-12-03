/* 色牢度染厂台 · cloths */
(function () {
  DF.bindPage({
    active: 'cloths',
    apiBase: '/api/cloths',
    preferredKeys: ['id', 'lot_no', 'fabric', 'gsm', 'status', 'note'],
    formMap: {
      gsm: (v) => Number(v),
    },
  });

  // ---- df-f11 · cloth_svc 点收灯：与日晒页齐套灯共用同一事实 ----
  const lampEl = document.getElementById('receipt-lamp');
  const barEl = document.getElementById('receipt-detail-bar');
  const lotInput = document.getElementById('receipt-lot');

  function renderReceiptLamp(lamp) {
    if (!lampEl) return;
    const tone = lamp && lamp.lamp === 'green'
      ? 'lamp-green'
      : lamp && lamp.lamp === 'red'
        ? 'lamp-red'
        : 'lamp-off';
    lampEl.className = 'lamp ' + tone;
    const text = lampEl.querySelector('.lamp-text');
    if (text) text.textContent = lamp ? (lamp.label || '灯未读') : '灯未读';
  }

  async function readReceiptLamp() {
    const lot = (lotInput && lotInput.value || '').trim();
    if (!lot) return;
    try {
      const data = await DF.api('GET', '/api/cloths/lamp/' + encodeURIComponent(lot));
      const lamp = data.lamp || {};
      renderReceiptLamp(lamp);
      if (barEl) {
        barEl.className = 'detail-bar ' + (lamp.can_open_light ? 'detail-ok' : 'detail-bad');
        barEl.textContent = lamp.reason
          || ('坯布「' + lot + '」状态：' + (lamp.status || '未知') + '；点收灯' + (lamp.can_open_light ? '绿，可开日晒窗' : '未绿，禁测日晒'));
      }
    } catch (ex) {
      renderReceiptLamp({ lamp: 'red', label: '读灯失败' });
      if (barEl) {
        barEl.className = 'detail-bar detail-bad';
        barEl.textContent = '点收灯读取失败：' + (ex.message || ex);
      }
    }
  }

  document.getElementById('btn-receipt-lamp')?.addEventListener('click', readReceiptLamp);
  lotInput?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') readReceiptLamp();
  });
  readReceiptLamp();
})();
