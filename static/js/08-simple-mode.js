/* ==========================================================================
   Aether Quant Studio · 08-simple-mode.js
   小白极简模式 (Simple Mode) <-> 专业量化模式 (Pro Mode) 控制器
   ========================================================================== */

let simpleUiState = {
  mode: 'simple',
  symbol: 'BTCUSDT',
  side: 'LONG',
  orderType: 'MARKET',
  limitPrice: null,
  limitReason: '',
  openLimitOrders: [],
  marginMode: 'CROSSED',
  leverage: 3,
  margin: 20,
  price: 0,
  sl: null,
  tp: null,
  manualSlTp: false,
  submitting: false,
  bottomTab: 'positions',
  layoutPreset: 'balanced',
  tradeCollapsed: false,
  customChartHeight: null,
  rightPanelTab: 'open',
  posFilter: 'all',
  posSort: 'pnl_desc',
  protectionsMap: {},
  protectionsFetchedAt: 0,
  mgrClosePct: 50,
  mgrProtRatio: 100,
  mgrSuggested: null,
  mgrActiveKey: '',
  rankType: 'gainers',
  oppCache: null,
  regimeCache: null,
  regimeFetchedAt: 0,
  smartCache: {},
  rankCache: null,
  newsCache: null,
  previewTimer: null,
  lastPreviewKey: '',
};

function simpleEsc(val) {
  if (typeof escapeHtml === 'function') return escapeHtml(val);
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function safeResizeMainChart() {
  try {
    if (typeof triggerAllChartsResize === 'function') {
      triggerAllChartsResize();
    } else if (typeof chart !== 'undefined' && chart && typeof chart.resize === 'function') {
      chart.resize();
    }
  } catch (_) {}
}

function getEffectiveUiMode() {
  try {
    const saved = localStorage.getItem('aether_ui_mode');
    return saved === 'pro' ? 'pro' : 'simple';
  } catch (_) {
    return 'simple';
  }
}

function setUiMode(mode) {
  const target = mode === 'pro' ? 'pro' : 'simple';
  simpleUiState.mode = target;
  document.body.classList.toggle('ui-simple-mode', target === 'simple');

  const btnSimple = document.getElementById('btn-ui-mode-simple');
  const btnPro = document.getElementById('btn-ui-mode-pro');
  if (btnSimple) btnSimple.classList.toggle('active', target === 'simple');
  if (btnPro) btnPro.classList.toggle('active', target === 'pro');

  try {
    localStorage.setItem('aether_ui_mode', target);
  } catch (_) {}

  if (target === 'simple') {
    if (typeof switchWorkspace === 'function' && typeof v3ActiveWorkspace !== 'undefined' && !['terminal', 'brief'].includes(v3ActiveWorkspace)) {
      switchWorkspace('terminal');
    }
    restoreSimpleLayoutPrefs();
    initSimpleSplitter();
    syncSimpleModeUI();
    scheduleSimplePreview(true);
    loadSimpleMarketRegime(false);
    loadSimpleSmartMoney(simpleUiState.symbol);
  }

  setTimeout(safeResizeMainChart, 60);
  setTimeout(safeResizeMainChart, 220);
}

function setSimpleLayoutPreset(preset, persist = true) {
  const valid = ['focus', 'balanced', 'split', 'expand'];
  const next = valid.includes(preset) ? preset : 'balanced';
  simpleUiState.layoutPreset = next;
  simpleUiState.customChartHeight = null;
  document.body.classList.remove('simple-layout-focus', 'simple-layout-split', 'simple-layout-expand');
  if (next !== 'balanced') {
    document.body.classList.add(`simple-layout-${next}`);
  }
  const mainEl = document.querySelector('.main');
  if (mainEl) mainEl.style.removeProperty('--simple-chart-h');

  document.querySelectorAll('.simple-layout-chip').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.simpleLayout === next);
  });

  if (persist) {
    try {
      localStorage.setItem('aether_simple_layout_preset', next);
      localStorage.removeItem('aether_simple_chart_h');
    } catch (_) {}
  }
  setTimeout(safeResizeMainChart, 40);
  setTimeout(safeResizeMainChart, 180);
}

function toggleSimpleTradePanel(forceCollapsed = null, persist = true) {
  const next = typeof forceCollapsed === 'boolean' ? forceCollapsed : !simpleUiState.tradeCollapsed;
  simpleUiState.tradeCollapsed = next;
  document.body.classList.toggle('simple-trade-collapsed', next);
  const btn = document.getElementById('simple-toggle-trade-btn');
  if (btn) {
    btn.textContent = next ? '⇤ 展开下单栏' : '收起下单栏 ⇥';
    btn.classList.toggle('active', next);
  }
  if (persist) {
    try { localStorage.setItem('aether_simple_trade_collapsed', next ? '1' : '0'); } catch (_) {}
  }
  setTimeout(safeResizeMainChart, 40);
  setTimeout(safeResizeMainChart, 180);
}

function restoreSimpleLayoutPrefs() {
  try {
    const savedPreset = localStorage.getItem('aether_simple_layout_preset');
    const savedHeight = parseInt(localStorage.getItem('aether_simple_chart_h') || '', 10);
    const savedCollapsed = localStorage.getItem('aether_simple_trade_collapsed') === '1';
    toggleSimpleTradePanel(savedCollapsed, false);
    if (Number.isFinite(savedHeight) && savedHeight >= 200 && savedHeight <= 900) {
      setSimpleLayoutPreset('balanced', false);
      simpleUiState.customChartHeight = savedHeight;
      const mainEl = document.querySelector('.main');
      if (mainEl) mainEl.style.setProperty('--simple-chart-h', `${savedHeight}px`);
      document.querySelectorAll('.simple-layout-chip').forEach(btn => btn.classList.remove('active'));
    } else if (savedPreset) {
      setSimpleLayoutPreset(savedPreset, false);
    }
  } catch (_) {}
}

let simpleSplitterInitialized = false;
function initSimpleSplitter() {
  if (simpleSplitterInitialized) return;
  const splitter = document.getElementById('simple-v-splitter');
  const chartArea = document.querySelector('.chart-area');
  const mainEl = document.querySelector('.main');
  if (!splitter || !chartArea || !mainEl) return;
  simpleSplitterInitialized = true;

  let dragging = false;
  let startY = 0;
  let startH = 0;
  let rafId = 0;

  splitter.addEventListener('pointerdown', e => {
    if (e.button !== 0 && e.pointerType === 'mouse') return;
    dragging = true;
    startY = e.clientY;
    startH = chartArea.getBoundingClientRect().height;
    splitter.classList.add('dragging');
    splitter.setPointerCapture?.(e.pointerId);
    document.body.style.userSelect = 'none';
    document.body.style.cursor = 'ns-resize';
  });

  splitter.addEventListener('pointermove', e => {
    if (!dragging) return;
    const maxH = Math.max(280, window.innerHeight - 230);
    const nextH = Math.round(Math.max(200, Math.min(maxH, startH + (e.clientY - startY))));
    document.body.classList.remove('simple-layout-focus', 'simple-layout-split', 'simple-layout-expand');
    document.querySelectorAll('.simple-layout-chip').forEach(btn => btn.classList.remove('active'));
    mainEl.style.setProperty('--simple-chart-h', `${nextH}px`);
    simpleUiState.customChartHeight = nextH;
    if (!rafId) {
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        safeResizeMainChart();
      });
    }
  });

  const endDrag = () => {
    if (!dragging) return;
    dragging = false;
    splitter.classList.remove('dragging');
    document.body.style.userSelect = '';
    document.body.style.cursor = '';
    if (simpleUiState.customChartHeight) {
      try {
        localStorage.setItem('aether_simple_chart_h', String(simpleUiState.customChartHeight));
        localStorage.removeItem('aether_simple_layout_preset');
      } catch (_) {}
    }
    safeResizeMainChart();
  };

  splitter.addEventListener('pointerup', endDrag);
  splitter.addEventListener('pointercancel', endDrag);
  splitter.addEventListener('dblclick', () => setSimpleLayoutPreset('balanced', true));
}

function toggleUiMode() {
  setUiMode(simpleUiState.mode === 'simple' ? 'pro' : 'simple');
}

function showSimpleToast(message, type = 'info') {
  const container = document.getElementById('simple-toast-container');
  if (!container) return;
  const el = document.createElement('div');
  el.className = `simple-toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transform = 'translateY(6px)';
    setTimeout(() => { try { el.remove(); } catch (_) {} }, 220);
  }, 3200);
}

function formatSimplePrice(val) {
  const n = Number(val);
  if (!Number.isFinite(n) || n <= 0) return '--';
  if (n >= 1000) return n.toFixed(2);
  if (n >= 10) return n.toFixed(3);
  if (n >= 1) return n.toFixed(4);
  return parseFloat(n.toPrecision(5)).toString();
}

function getRuntimeTradingMode() {
  if (typeof currentTradingMode !== 'undefined' && currentTradingMode) {
    return String(currentTradingMode).toUpperCase();
  }
  const label = document.getElementById('trading-mode-label')?.textContent || '';
  if (label.includes('PAPER')) return 'PAPER';
  if (label.includes('MICRO_LIVE')) return 'MICRO_LIVE';
  if (label.includes('LIVE')) return 'LIVE';
  if (label.includes('SHADOW')) return 'SHADOW';
  return 'READONLY';
}

function syncSimpleModeUI() {
  // 1. 同步账户三项核心大数字
  const srcBal = document.getElementById('s-balance')?.textContent || '--';
  const srcUpnlEl = document.getElementById('s-upnl');
  const srcUpnl = srcUpnlEl?.textContent || '--';
  const srcAvail = document.getElementById('s-avail')?.textContent || '--';

  const balEl = document.getElementById('simple-stat-balance');
  const upnlEl = document.getElementById('simple-stat-upnl');
  const availEl = document.getElementById('simple-stat-avail');
  const hintEl = document.getElementById('st-avail-hint');

  if (balEl) balEl.textContent = srcBal;
  if (upnlEl) {
    upnlEl.textContent = srcUpnl;
    upnlEl.className = 'simple-stat-val ' + (srcUpnlEl?.classList.contains('pos') ? 'pos' : (srcUpnlEl?.classList.contains('neg') ? 'neg' : ''));
  }
  if (availEl) availEl.textContent = srcAvail;
  if (hintEl) hintEl.textContent = srcAvail.replace(/\s*U$/, '');

  // 2. 同步交易模式大白话徽章与只读提醒条
  const tMode = getRuntimeTradingMode();
  const modePill = document.getElementById('st-mode-pill');
  const roBanner = document.getElementById('simple-readonly-banner');
  const isReadonlyLike = tMode === 'READONLY' || tMode === 'SHADOW';
  if (roBanner) {
    roBanner.style.display = isReadonlyLike ? 'inline-flex' : 'none';
  }
  if (modePill) {
    if (tMode === 'PAPER') {
      modePill.textContent = '模拟 · 市价';
      modePill.className = 'st-mode-pill paper';
      modePill.title = '当前为模拟盘，使用实时行情仿真成交，零资金风险';
    } else if (tMode === 'MICRO_LIVE' || tMode === 'LIVE') {
      modePill.textContent = tMode === 'MICRO_LIVE' ? '小额实盘 · 市价' : '实盘 · 市价';
      modePill.className = 'st-mode-pill live';
      modePill.title = '当前使用真实资金下单，请留意止损';
    } else {
      modePill.textContent = '只读看盘';
      modePill.className = 'st-mode-pill readonly';
      modePill.title = '只读模式下不可下单，点击一键切换到「模拟练手」';
    }
  }

  // 3. 同步币种选择框、热门胶囊与现价
  const mainSel = document.getElementById('symbol-select');
  const simpleSel = document.getElementById('simple-symbol-select');
  if (mainSel && simpleSel && mainSel.options.length > 0) {
    const mainOpts = Array.from(mainSel.options).map(o => o.value);
    const simpleOpts = Array.from(simpleSel.options).map(o => o.value);
    if (JSON.stringify(mainOpts) !== JSON.stringify(simpleOpts)) {
      simpleSel.innerHTML = mainOpts.map(s => `<option value="${simpleEsc(s)}">${simpleEsc(s)}</option>`).join('');
    }
  }

  const activeSym = (typeof currentSymbol !== 'undefined' && currentSymbol) || mainSel?.value || simpleUiState.symbol || 'BTCUSDT';
  if (activeSym !== simpleUiState.symbol) {
    simpleUiState.symbol = activeSym;
    simpleResetAutoLevels();
    hideSimpleInlineMsg();
  }
  if (simpleSel && simpleSel.value !== activeSym) {
    if (!Array.from(simpleSel.options).some(o => o.value === activeSym)) {
      simpleSel.add(new Option(activeSym, activeSym));
    }
    simpleSel.value = activeSym;
  }

  document.querySelectorAll('.simple-coin-pill').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.symbol === activeSym);
  });

  const stSym = document.getElementById('st-symbol');
  if (stSym) stSym.textContent = activeSym;

  const priceDispEl = document.getElementById('price-display');
  const liveDatasetNum = Number(priceDispEl?.dataset?.lastPrice);
  const livePriceText = priceDispEl?.textContent || '';
  const liveNum = Number.isFinite(liveDatasetNum) && liveDatasetNum > 0
    ? liveDatasetNum
    : parseFloat(livePriceText.replace(/[^0-9.]/g, ''));
  if (priceDispEl?.dataset?.symbol === activeSym && Number.isFinite(liveNum) && liveNum > 0) {
    simpleUiState.price = liveNum;
    const stPriceEl = document.getElementById('st-price');
    if (stPriceEl) stPriceEl.textContent = formatSimplePrice(liveNum);
  } else {
    simpleUiState.price = 0;
    document.getElementById('st-price').textContent = '--';
  }

  // 4. 同步 AI 大白话解读 & 4维市场脉冲条
  syncSimpleAiSummary();
  syncSimpleMarketPulse();

  // 5. 同步持仓列表
  renderSimplePositions();

  // 6. 刷新下单预览与按钮文案
  updateSimpleSubmitBtnText();
  recalcSimpleRiskCard();
}

function syncSimpleMarketPulse() {
  const sym = simpleUiState.symbol || 'BTCUSDT';

  // (1) 大盘风向
  const regVal = document.getElementById('sp-regime-val');
  const regSub = document.getElementById('sp-regime-sub');
  const reg = simpleUiState.regimeCache;
  if (reg && regVal && regSub) {
    const code = String(reg.regime || '');
    regVal.textContent = reg.label || '震荡整理';
    regVal.className = 'sp-val ' + (code === 'BULL_TREND' ? 'bull' : (code === 'BEAR_TREND' ? 'bear' : (code === 'HIGH_VOL_SHOCK' ? 'warn' : '')));
    const btcPx = reg.btc_price ? formatSimplePrice(reg.btc_price) : '--';
    const chg4h = reg.btc_change_4h != null ? `${reg.btc_change_4h >= 0 ? '+' : ''}${reg.btc_change_4h}%` : '--';
    regSub.textContent = `BTC ${btcPx} · 4H ${chg4h}`;
  }

  // (2) 主力资金 / 聪明钱
  const smVal = document.getElementById('sp-smart-val');
  const smSub = document.getElementById('sp-smart-sub');
  const liveSm = (typeof lastSmartMoney !== 'undefined' && lastSmartMoney && (!lastSmartMoney.symbol || lastSmartMoney.symbol === sym))
    ? lastSmartMoney
    : simpleUiState.smartCache[sym];
  if (smVal && smSub) {
    if (liveSm) {
      const sc = Number(liveSm.score || 0);
      const dir = liveSm.direction === 'LONG' ? '偏多' : (liveSm.direction === 'SHORT' ? '偏空' : '观望');
      smVal.textContent = `${dir} (${sc >= 0 ? '+' : ''}${Math.round(sc)})`;
      smVal.className = 'sp-val ' + (sc >= 15 ? 'bull' : (sc <= -15 ? 'bear' : ''));
      const ttRatio = liveSm.top_trader?.ratio;
      const oiChg = liveSm.open_interest?.change_1h_pct;
      smSub.textContent = ttRatio != null
        ? `大户多空比 ${ttRatio}${oiChg != null ? ` · 持仓1h ${oiChg >= 0 ? '+' : ''}${oiChg}%` : ''}`
        : (liveSm.interpretation || '多空资金相对均衡');
    } else {
      smVal.textContent = '--';
      smVal.className = 'sp-val';
      smSub.textContent = '正在读取大户资金流';
    }
  }

  // (3) 资金费率（读取顶部实时值并翻译成大白话）
  const frVal = document.getElementById('sp-funding-val');
  const frSub = document.getElementById('sp-funding-sub');
  const rawFrText = document.getElementById('s-funding')?.textContent || '--';
  if (frVal && frSub) {
    frVal.textContent = rawFrText;
    const numFr = parseFloat(rawFrText);
    if (Number.isFinite(numFr)) {
      if (numFr >= 0.03) {
        frVal.className = 'sp-val warn';
        frSub.textContent = '偏热 · 追涨人群较多';
      } else if (numFr <= -0.02) {
        frVal.className = 'sp-val bull';
        frSub.textContent = '空头偏挤 · 做多领费率';
      } else if (numFr >= 0) {
        frVal.className = 'sp-val';
        frSub.textContent = '温和偏多 · 持仓成本正常';
      } else {
        frVal.className = 'sp-val';
        frSub.textContent = '温和偏空 · 费率平稳';
      }
    } else {
      frVal.className = 'sp-val';
      frSub.textContent = '每8小时结算一次';
    }
  }

  // (4) 关键支撑 / 压力位
  const lvlVal = document.getElementById('sp-levels-val');
  const lvlSub = document.getElementById('sp-levels-sub');
  if (lvlVal && lvlSub) {
    const aiOk = typeof lastAiPayload !== 'undefined' && lastAiPayload && (typeof lastAiSymbol === 'undefined' || !lastAiSymbol || lastAiSymbol === sym);
    const indOk = typeof lastIndicators !== 'undefined' && lastIndicators && (typeof lastIndicatorsSymbol === 'undefined' || !lastIndicatorsSymbol || lastIndicatorsSymbol === sym);
    const sup = aiOk && lastAiPayload.supports?.length ? lastAiPayload.supports[0] : (indOk ? lastIndicators.sr_support : null);
    const res = aiOk && lastAiPayload.resistances?.length ? lastAiPayload.resistances[0] : (indOk ? lastIndicators.sr_resistance : null);
    if (sup || res) {
      lvlVal.textContent = `${sup ? formatSimplePrice(sup) : '--'} / ${res ? formatSimplePrice(res) : '--'}`;
      lvlSub.textContent = '跌近支撑留意企稳 · 涨近压力注意止盈';
    } else {
      lvlVal.textContent = '--';
      lvlSub.textContent = '正在测算近期高低关键位';
    }
  }
}

async function loadSimpleMarketRegime(force = false) {
  const now = Date.now();
  if (!force && simpleUiState.regimeCache && (now - simpleUiState.regimeFetchedAt < 60000)) {
    syncSimpleMarketPulse();
    return;
  }
  try {
    const resp = await fetch(`/api/selector/regime?force=${force ? 'true' : 'false'}`);
    if (!resp.ok) return;
    const data = await resp.json();
    simpleUiState.regimeCache = data;
    simpleUiState.regimeFetchedAt = Date.now();
    syncSimpleMarketPulse();
  } catch (_) {}
}

async function loadSimpleSmartMoney(symbol) {
  const sym = (symbol || simpleUiState.symbol || 'BTCUSDT').toUpperCase();
  try {
    const resp = await fetch(`/api/smart_money/${encodeURIComponent(sym)}`);
    if (!resp.ok) return;
    const data = await resp.json();
    if (data && !data.error) {
      simpleUiState.smartCache[sym] = { ...data, symbol: sym };
      if (sym === simpleUiState.symbol) syncSimpleMarketPulse();
    }
  } catch (_) {}
}

function syncSimpleAiSummary() {
  const headlineEl = document.getElementById('simple-ai-headline');
  const subEl = document.getElementById('simple-ai-sub');
  const applyBtn = document.getElementById('simple-ai-apply-btn');
  if (!headlineEl || !subEl) return;

  const d = typeof lastAiPayload !== 'undefined' ? lastAiPayload : null;
  if (!d?.action || lastAiSymbol !== simpleUiState.symbol) {
    headlineEl.textContent = '行情分析';
    headlineEl.className = 'simple-ai-tag';
    subEl.textContent = '暂无该合约的最新分析';
    if (applyBtn) applyBtn.style.display = 'none';
    return;
  }

  const conf = Number(d.confidence || 0);
  if (d.action === '偏多') {
    headlineEl.textContent = `偏多 · 模型评分 ${conf}`;
    headlineEl.className = 'simple-ai-tag long';
  } else if (d.action === '偏空') {
    headlineEl.textContent = `偏空 · 模型评分 ${conf}`;
    headlineEl.className = 'simple-ai-tag short';
  } else {
    headlineEl.textContent = `观望 · 模型评分 ${conf}`;
    headlineEl.className = 'simple-ai-tag';
  }

  const rawSummary = String(d.summary || '当前趋势尚未完全明确，建议轻仓或等待方向确认。');
  const pa = d.position_advice || null;
  const ep = d.entry_plan || {};
  let tpHint = '';
  if (pa?.scaled_tp?.length) {
    const t1 = pa.scaled_tp[0];
    const t2 = pa.scaled_tp[1];
    tpHint = ` ｜ 持仓前瞻止盈 ${formatSimplePrice(t1.price)}(+${t1.pct}%)${t2 ? ` / ${formatSimplePrice(t2.price)}(+${t2.pct}%)` : ''}`;
  } else if (ep.tp1 && ep.tp2) {
    tpHint = ` ｜ 波段止盈 ${formatSimplePrice(ep.tp1)}${ep.tp1_pct ? `(+${ep.tp1_pct}%)` : ''} / ${formatSimplePrice(ep.tp2)}${ep.tp2_pct ? `(+${ep.tp2_pct}%)` : ''}`;
  }
  const shortSummary = rawSummary.length > 56 ? rawSummary.slice(0, 54) + '…' : rawSummary;
  subEl.textContent = shortSummary + tpHint;

  const hasLevels = Boolean(ep.stop_loss || ep.tp1 || pa?.scaled_tp?.length);
  if (applyBtn) applyBtn.style.display = hasLevels ? '' : 'none';
}

function simpleApplyAiLevels() {
  if (lastAiSymbol !== simpleUiState.symbol) return;
  const d = typeof lastAiPayload !== 'undefined' ? lastAiPayload : null;
  const ep = d?.entry_plan || {};
  const pa = d?.position_advice || null;
  const tpCandidate = pa?.scaled_tp?.[0]?.price || ep.tp1;
  const slCandidate = ep.stop_loss || pa?.trailing_stop;
  if (!slCandidate && !tpCandidate) {
    showSimpleToast('当前暂无 AI 推荐止盈止损位', 'warn');
    return;
  }
  if (simpleUiState.tradeCollapsed) {
    toggleSimpleTradePanel(false, false);
  }
  if (ep.side === 'LONG' || ep.side === 'SHORT') {
    simpleSetSide(ep.side);
  }
  if (slCandidate) simpleUiState.sl = Number(slCandidate);
  if (tpCandidate) simpleUiState.tp = Number(tpCandidate);
  simpleUiState.manualSlTp = true;

  const slInput = document.getElementById('st-sl-input');
  const tpInput = document.getElementById('st-tp-input');
  if (slInput && simpleUiState.sl) slInput.value = formatSimplePrice(simpleUiState.sl);
  if (tpInput && simpleUiState.tp) tpInput.value = formatSimplePrice(simpleUiState.tp);

  recalcSimpleRiskCard();
  showSimpleToast('✨ 已按个人波段习惯将 AI 建议止盈止损填入右侧下单卡', 'success');
}

function simpleFindSymbol(form) {
  const symbol = form.elements.pair.value.trim().toUpperCase().replace('/', '').replace(/USDT$/, '') + 'USDT';
  if (!/^[A-Z0-9]{2,20}USDT$/.test(symbol)) return showSimpleToast('请输入合约代码，例如 BTC', 'warn');
  simpleSelectSymbol(symbol);
  form.reset();
}

function simpleSelectSymbol(symbol) {
  if (!symbol) return;
  hideSimpleInlineMsg();
  simpleUiState.symbol = symbol;
  simpleUiState.manualSlTp = false;
  simpleUiState.sl = null;
  simpleUiState.tp = null;

  const slInput = document.getElementById('st-sl-input');
  const tpInput = document.getElementById('st-tp-input');
  if (slInput) slInput.value = '';
  if (tpInput) tpInput.value = '';

  if (typeof selectSymbolAndShow === 'function') {
    selectSymbolAndShow(symbol);
  }
  syncSimpleModeUI();
  syncRightPositionCockpit(true);
  scheduleSimplePreview(true);
  loadSimpleSmartMoney(symbol);
}

function simpleSetSide(side) {
  const nextSide = String(side || 'LONG').toUpperCase() === 'SHORT' ? 'SHORT' : 'LONG';
  simpleUiState.side = nextSide;
  simpleResetAutoLevels();
  hideSimpleInlineMsg();

  document.getElementById('st-btn-long')?.classList.toggle('active', nextSide === 'LONG');
  document.getElementById('st-btn-short')?.classList.toggle('active', nextSide === 'SHORT');

  updateSimpleSubmitBtnText();
  scheduleSimplePreview(true);
}

function simpleSetMargin(amount) {
  const n = Math.max(1, Number(amount) || 20);
  simpleUiState.margin = n;
  const input = document.getElementById('st-margin-input');
  if (input && Number(input.value) !== n) input.value = n;

  document.querySelectorAll('.st-pill').forEach(btn => {
    btn.classList.toggle('active', Number(btn.dataset.margin) === n);
  });
  recalcSimpleRiskCard();
}

function simpleOnMarginInput(val) {
  const n = parseFloat(val);
  simpleUiState.margin = Number.isFinite(n) && n > 0 ? n : 0;
  document.querySelectorAll('.st-pill').forEach(btn => {
    btn.classList.toggle('active', Number(btn.dataset.margin) === simpleUiState.margin);
  });
  recalcSimpleRiskCard();
}

function simpleSetMarginMode(mode) {
  const nextMode = String(mode || 'CROSSED').toUpperCase() === 'ISOLATED' ? 'ISOLATED' : 'CROSSED';
  simpleUiState.marginMode = nextMode;
  document.getElementById('st-margin-crossed')?.classList.toggle('active', nextMode === 'CROSSED');
  document.getElementById('st-margin-isolated')?.classList.toggle('active', nextMode === 'ISOLATED');
  hideSimpleInlineMsg();
}

function simpleSetLeverage(lev) {
  const n = Math.max(1, Math.min(125, parseInt(lev, 10) || 3));
  simpleUiState.leverage = n;
  const input = document.getElementById('st-leverage-input');
  if (input && Number(input.value) !== n) input.value = n;
  document.querySelectorAll('.st-risk-card').forEach(card => {
    card.classList.toggle('active', Number(card.dataset.lev) === n);
  });
  recalcSimpleRiskCard();
}

function simpleOnLeverageInput(val) {
  const parsed = parseInt(val, 10);
  if (!Number.isFinite(parsed) || parsed < 1) return;
  const n = Math.max(1, Math.min(125, parsed));
  simpleUiState.leverage = n;
  document.querySelectorAll('.st-risk-card').forEach(card => {
    card.classList.toggle('active', Number(card.dataset.lev) === n);
  });
  recalcSimpleRiskCard();
}

function simpleOnSlTpManualEdit() {
  const slVal = parseFloat(document.getElementById('st-sl-input')?.value || '');
  const tpVal = parseFloat(document.getElementById('st-tp-input')?.value || '');
  simpleUiState.sl = Number.isFinite(slVal) && slVal > 0 ? slVal : null;
  simpleUiState.tp = Number.isFinite(tpVal) && tpVal > 0 ? tpVal : null;
  simpleUiState.manualSlTp = true;
  recalcSimpleRiskCard();
}

function simpleResetAutoLevels() {
  simpleUiState.manualSlTp = false;
  simpleUiState.sl = simpleUiState.tp = null;
  document.getElementById('st-sl-input').value = '';
  document.getElementById('st-tp-input').value = '';
  recalcSimpleRiskCard();
}

// 编辑阶段仅使用当前合约报价估算，用户点击核对后才请求交易所精度与余额。
function scheduleSimplePreview() { recalcSimpleRiskCard(); }
function refreshSimpleOrderPreview() { recalcSimpleRiskCard(); }

function recalcSimpleRiskCard() {
  const px = simpleUiState.price;
  const margin = simpleUiState.margin;
  const lev = simpleUiState.leverage;
  const side = simpleUiState.side;

  const slEl = document.getElementById('st-preview-sl');
  const tpEl = document.getElementById('st-preview-tp');
  const lossEl = document.getElementById('st-preview-loss');
  const profitEl = document.getElementById('st-preview-profit');
  const safetyEl = document.getElementById('st-preview-safety');

  if (!px || !margin) {
    if (slEl) slEl.textContent = '--';
    if (tpEl) tpEl.textContent = '--';
    if (lossEl) lossEl.textContent = '--';
    if (profitEl) profitEl.textContent = '--';
    if (safetyEl) safetyEl.textContent = margin ? `名义约 ${(margin * lev).toFixed(2)} USDT` : '请输入保证金';
    return;
  }

  const notional = margin * lev;
  const sl = simpleUiState.sl;
  const tp = simpleUiState.tp;

  if (sl && Number.isFinite(sl) && sl > 0) {
    const slPct = Math.abs(px - sl) / px;
    const estLoss = notional * slPct;
    if (slEl) slEl.textContent = formatSimplePrice(sl);
    if (lossEl) lossEl.textContent = `约 -${estLoss.toFixed(2)} U`;
  } else {
    if (slEl) slEl.textContent = '未设置';
    if (lossEl) lossEl.textContent = '不挂止损';
  }

  if (tp && Number.isFinite(tp) && tp > 0) {
    const tpPct = Math.abs(tp - px) / px;
    const estProfit = notional * tpPct;
    if (tpEl) tpEl.textContent = formatSimplePrice(tp);
    if (profitEl) profitEl.textContent = `约 +${estProfit.toFixed(2)} U`;
  } else {
    if (tpEl) tpEl.textContent = '未设置';
    if (profitEl) profitEl.textContent = '不挂止盈';
  }

  if (safetyEl) safetyEl.textContent = `名义约 ${notional.toFixed(2)} USDT`;
}

function updateSimpleSubmitBtnText() {
  const btn = document.getElementById('st-submit-btn');
  if (!btn || simpleUiState.submitting) return;
  const isLong = simpleUiState.side === 'LONG';
  const isLimit = simpleUiState.orderType === 'LIMIT';
  btn.className = `st-submit-btn ${isLong ? 'long' : 'short'}`;
  const locked = ['READONLY','SHADOW'].includes(getRuntimeTradingMode());
  btn.textContent = locked
    ? '查看可用交易模式'
    : (isLimit
      ? `📌 一键挂限价${isLong ? '做多' : '做空'} · ${simpleUiState.symbol}`
      : `核对${isLong ? '做多' : '做空'} · ${simpleUiState.symbol}`);
  const reserved = simpleUiState.aiSymbols?.includes(simpleUiState.symbol) && ['LIVE','MICRO_LIVE'].includes(getRuntimeTradingMode());
  document.getElementById('st-boundary').textContent = reserved ? 'AI 专属合约 · 请切换合约后手动开仓' : '手动仓位 · AI 不接管';
  btn.disabled = !!reserved;
}

function simpleSetOrderType(type) {
  const next = String(type || 'MARKET').toUpperCase() === 'LIMIT' ? 'LIMIT' : 'MARKET';
  simpleUiState.orderType = next;
  document.getElementById('st-omode-market')?.classList.toggle('active', next === 'MARKET');
  document.getElementById('st-omode-limit')?.classList.toggle('active', next === 'LIMIT');
  const box = document.getElementById('st-limit-box');
  if (box) box.style.display = next === 'LIMIT' ? 'flex' : 'none';
  const listWrap = document.getElementById('st-limit-orders-wrap');
  if (listWrap) listWrap.style.display = next === 'LIMIT' ? 'block' : 'none';
  hideSimpleInlineMsg();
  updateSimpleSubmitBtnText();
  if (next === 'LIMIT') {
    loadSimpleOpenLimitOrders();
  }
}

function simpleOnLimitPriceInput(val) {
  const p = parseFloat(val);
  simpleUiState.limitPrice = Number.isFinite(p) && p > 0 ? p : null;
  recalcSimpleRiskCard();
}

async function simpleFetchAiLimitPrice(opts = {}) {
  const sym = simpleUiState.symbol;
  const side = opts.side || simpleUiState.side;
  const btn = document.getElementById('st-ai-limit-btn');
  const reasonEl = document.getElementById('st-ai-limit-reason');
  if (btn) { btn.disabled = true; btn.textContent = '计算中…'; }
  try {
    const resp = await fetch(`/api/limit/recommend?symbol=${encodeURIComponent(sym)}&side=${encodeURIComponent(side)}`);
    const d = await resp.json();
    if (!resp.ok || !d.ok) {
      throw new Error(d.error || '推荐挂单价失败');
    }
    simpleUiState.limitPrice = Number(d.limit_price);
    simpleUiState.limitReason = d.reason || '';
    const lpInput = document.getElementById('st-limit-price-input');
    if (lpInput) lpInput.value = formatSimplePrice(d.limit_price);
    if (d.sl) {
      simpleUiState.sl = Number(d.sl);
      const slInput = document.getElementById('st-sl-input');
      if (slInput) slInput.value = formatSimplePrice(d.sl);
    }
    if (d.tp) {
      simpleUiState.tp = Number(d.tp);
      const tpInput = document.getElementById('st-tp-input');
      if (tpInput) tpInput.value = formatSimplePrice(d.tp);
    }
    simpleUiState.manualSlTp = true;
    if (reasonEl) {
      reasonEl.style.display = 'block';
      reasonEl.textContent = `✨ ${d.reason}`;
    }
    recalcSimpleRiskCard();
    if (!opts.silent) showSimpleToast(`已填入 AI 推荐挂单价 ${formatSimplePrice(d.limit_price)}`, 'success');
  } catch (err) {
    if (reasonEl) {
      reasonEl.style.display = 'block';
      reasonEl.textContent = `⚠️ ${err.message}`;
    }
    if (!opts.silent) showSimpleToast(err.message, 'warn');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '✨ AI 推荐挂单价'; }
  }
}

async function submitSimpleLimitOrder() {
  const { symbol, side, marginMode, margin, leverage, sl, tp, limitPrice } = simpleUiState;
  const rawInput = parseFloat(document.getElementById('st-limit-price-input')?.value || '');
  const lp = Number.isFinite(rawInput) && rawInput > 0 ? rawInput : limitPrice;
  if (!lp || lp <= 0) {
    showSimpleInlineMsg('请先输入限价挂单价，或点击「✨ AI 推荐挂单价」');
    return;
  }
  if (!margin || margin < 1) {
    showSimpleInlineMsg('保证金至少 1 USDT');
    return;
  }
  const btn = document.getElementById('st-submit-btn');
  simpleUiState.submitting = true;
  if (btn) { btn.disabled = true; btn.textContent = '正在提交限价挂单…'; }
  try {
    const resp = await fetch('/api/limit/order', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        symbol, side, margin_mode: marginMode || 'CROSSED',
        limit_price: lp, margin, leverage, sl, tp,
      }),
    });
    const d = await resp.json();
    if (!resp.ok || !d.ok) {
      showSimpleInlineMsg(simpleEsc(d.error || '提交限价挂单失败'));
      return;
    }
    const armTip = d.protection_armed ? '，成交后将自动挂载交易所整仓止盈止损' : '';
    showSimpleToast(`✅ ${d.symbol} ${d.side === 'LONG' ? '多' : '空'}限价单已挂出 @ ${formatSimplePrice(d.limit_price)}${armTip}`, 'success');
    loadSimpleOpenLimitOrders();
  } catch (err) {
    showSimpleInlineMsg('限价挂单异常：' + simpleEsc(err.message));
  } finally {
    simpleUiState.submitting = false;
    updateSimpleSubmitBtnText();
  }
}

async function loadSimpleOpenLimitOrders() {
  const listEl = document.getElementById('st-limit-orders-list');
  if (!listEl) return;
  try {
    const resp = await fetch('/api/limit/open_orders');
    const d = await resp.json();
    const orders = Array.isArray(d.orders) ? d.orders : [];
    simpleUiState.openLimitOrders = orders;
    if (!orders.length) {
      listEl.innerHTML = '<div class="st-limit-empty">暂无未成交限价挂单</div>';
      return;
    }
    listEl.innerHTML = orders.map(o => {
      const isBuy = String(o.side).toUpperCase() === 'BUY';
      const safeSym = simpleEsc(o.symbol);
      const jsSym = typeof escapeJsStr === 'function' ? escapeJsStr(o.symbol) : safeSym;
      const protTxt = (o.sl || o.tp) ? ` · SL:${o.sl ? formatSimplePrice(o.sl) : '-'} TP:${o.tp ? formatSimplePrice(o.tp) : '-'}` : '';
      return `
        <div class="st-limit-order-row">
          <div style="min-width:0;">
            <strong style="color:${isBuy ? 'var(--green)' : 'var(--red)'}">${isBuy ? '买' : '卖'} ${safeSym}</strong>
            <span style="font-family:'JetBrains Mono',monospace;margin-left:4px;">@ ${formatSimplePrice(o.price)} × ${o.qty}</span>
            <div style="font-size:10px;color:var(--text-2);">${protTxt ? '成交自动挂保护' + protTxt : '未设成交保护'}</div>
          </div>
          <button type="button" class="st-limit-cancel-btn" onclick="cancelSimpleLimitOrder('${jsSym}','${simpleEsc(o.order_id)}')">撤单</button>
        </div>
      `;
    }).join('');
  } catch (err) {
    listEl.innerHTML = `<div class="st-limit-empty">查询失败：${simpleEsc(err.message)}</div>`;
  }
}

async function cancelSimpleLimitOrder(symbol, orderId) {
  try {
    const resp = await fetch('/api/limit/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol, order_id: orderId }),
    });
    const d = await resp.json();
    if (!resp.ok || !d.ok) {
      showSimpleToast(d.error || '撤单失败', 'error');
      return;
    }
    showSimpleToast(`已撤销 ${symbol} 限价挂单`, 'success');
    loadSimpleOpenLimitOrders();
  } catch (err) {
    showSimpleToast('撤单异常：' + err.message, 'error');
  }
}

function simplePickOpportunityLimit(symbol, side, triggerPrice, sl, tp) {
  if (simpleUiState.layoutPreset === 'expand') {
    setSimpleLayoutPreset('balanced', false);
  }
  if (simpleUiState.tradeCollapsed) {
    toggleSimpleTradePanel(false, false);
  }
  simpleSelectSymbol(symbol);
  simpleSetSide(side);
  simpleSetOrderType('LIMIT');
  if (triggerPrice > 0) {
    simpleUiState.limitPrice = triggerPrice;
    const lpInput = document.getElementById('st-limit-price-input');
    if (lpInput) lpInput.value = formatSimplePrice(triggerPrice);
  }
  if (sl > 0 || tp > 0) {
    simpleUiState.sl = sl > 0 ? sl : null;
    simpleUiState.tp = tp > 0 ? tp : null;
    simpleUiState.manualSlTp = true;
    const slInput = document.getElementById('st-sl-input');
    const tpInput = document.getElementById('st-tp-input');
    if (slInput) slInput.value = sl > 0 ? formatSimplePrice(sl) : '';
    if (tpInput) tpInput.value = tp > 0 ? formatSimplePrice(tp) : '';
  }
  recalcSimpleRiskCard();
  simpleFetchAiLimitPrice({ side, silent: true });
  showSimpleToast(`已切至 ${symbol} 限价挂单并由 AI 填好建议价`, 'info');
}

function showSimpleInlineMsg(htmlText) {
  const box = document.getElementById('st-inline-msg');
  if (!box) return;
  box.innerHTML = htmlText;
  box.style.display = 'flex';
}

function hideSimpleInlineMsg() {
  const box = document.getElementById('st-inline-msg');
  if (!box) return;
  box.style.display = 'none';
  box.innerHTML = '';
}

async function simpleSwitchToPaper() {
  if (['LIVE','MICRO_LIVE'].includes(getRuntimeTradingMode()) &&
      !confirm('切换到模拟将关闭自动交易，原实盘仓位转为人工管理。交易所已有委托仍有效。确认切换？')) return;
  try {
    const res = await fetch('/api/mode/switch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: 'PAPER' }),
    });
    const data = await res.json();
    if (data.ok || data.trading_mode === 'PAPER') {
      if (typeof applyTradingModeUI === 'function') {
        applyTradingModeUI(data.trading_mode || 'PAPER');
      }
      hideSimpleInlineMsg();
      syncSimpleModeUI();
      showSimpleToast('已进入模拟模式，仅记录模拟成交回执。', 'success');
    } else {
      showSimpleToast(data.message || data.error || '切换模拟模式失败', 'error');
    }
  } catch (err) {
    showSimpleToast('切换失败: ' + err.message, 'error');
  }
}

function simpleTicketRequest() {
  const {symbol, side, marginMode, margin, leverage, sl, tp} = simpleUiState;
  return {symbol, side, margin_mode: marginMode || 'CROSSED', margin, leverage, sl, tp, mode: getRuntimeTradingMode()};
}

async function simpleTicketPost(action, payload) {
  const response = await fetch('/api/manual/' + action, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload),
  });
  const result = await response.json();
  if (!response.ok || !result.ok) {
    const err = new Error(result.error || '请检查合约、方向与订单参数');
    err.minimum = Number(result.minimum_margin);
    throw err;
  }
  return result;
}

async function submitSimpleOrder() {
  if (simpleUiState.submitting) return;
  hideSimpleInlineMsg();
  if (simpleUiState.orderType === 'LIMIT') {
    await submitSimpleLimitOrder();
    return;
  }
  const req = simpleTicketRequest();
  if (['READONLY','SHADOW'].includes(req.mode)) {
    showSimpleInlineMsg('<span>当前为只读或影子模式。</span><button class="simple-paper-cta" onclick="simpleSwitchToPaper()">切换到模拟</button>');
    return;
  }
  if (req.margin < 1 || !Number.isFinite(req.margin)) {
    showSimpleInlineMsg('保证金至少 1 USDT');
    document.getElementById('st-margin-input').focus();
    return;
  }
  if (['st-sl-input','st-tp-input'].some(id => {
    const el = document.getElementById(id);
    return el.validity.badInput || (el.value && Number(el.value) <= 0);
  })) {
    showSimpleInlineMsg('止盈止损价应大于零，留空则使用默认价差。');
    return;
  }
  const btn = document.getElementById('st-submit-btn');
  btn.disabled = simpleUiState.submitting = true;
  btn.textContent = '正在核对价格和数量…';
  try {
    const plan = await simpleTicketPost('preview', req);
    if (JSON.stringify(req) !== JSON.stringify(simpleTicketRequest())) throw new Error('参数已变化，请重新核对');
    const dialog = document.getElementById('st-confirm');
    const mode = plan.mode === 'PAPER' ? '模拟' : plan.mode === 'MICRO_LIVE' ? '小额实盘' : '实盘';
    const side = plan.side === 'LONG' ? '做多' : '做空';
    document.getElementById('st-confirm-title').textContent = `${mode} · ${side} ${plan.symbol}`;
    const u = n => `${Number(n).toFixed(2)} USDT`;
    const marginModeLabel = plan.margin_mode === 'ISOLATED' ? '逐仓 (ISOLATED)' : '全仓 (CROSSED)';
    const slLine = plan.sl ? `${plan.sl} / −${u(Math.abs(plan.price - plan.sl) * plan.qty)}` : '未设置（不挂保护单）';
    const tpLine = plan.tp ? `${plan.tp} / +${u(Math.abs(plan.tp - plan.price) * plan.qty)}` : '未设置（不挂保护单）';
    const lines = [
      ['保证金模式', marginModeLabel],
      ['预计保证金 / 杠杆', `${u(plan.margin)} / ${plan.leverage}×`],
      ['市价参考 / 数量', `${plan.price} / ${plan.qty}`],
      ['实际委托名义估算', u(plan.notional)],
      ['止损 / 预计亏损', slLine],
      ['止盈 / 预计盈利', tpLine],
      ['仓位归属', '手动 · AI 不接管'],
    ];
    document.getElementById('st-confirm-lines').innerHTML = lines.map(([label, value]) =>
      `<div><span>${label}</span><b>${simpleEsc(value)}</b></div>`).join('');
    simpleUiState.review = {ticket: plan.ticket, req};
    const send = document.getElementById('st-confirm-send');
    send.textContent = `确认${mode}${side}`;
    send.disabled = false;
    dialog.showModal();
  } catch (err) {
    const shortcut = err.minimum > 0 && Number.isFinite(err.minimum)
      ? `<button class="simple-paper-cta" onclick="simpleSetMargin(${err.minimum});hideSimpleInlineMsg()">填入 ${err.minimum} U</button>` : '';
    showSimpleInlineMsg(`<span>${simpleEsc(err.message)}</span>${shortcut}`);
  } finally {
    btn.disabled = simpleUiState.submitting = false;
    updateSimpleSubmitBtnText();
  }
}

async function confirmSimpleOrder() {
  const review = simpleUiState.review;
  if (!review || simpleUiState.submitting) return;
  simpleUiState.review = null;
  document.getElementById('st-confirm-send').disabled = true;
  document.getElementById('st-confirm').close();
  if (JSON.stringify(review.req) !== JSON.stringify(simpleTicketRequest())) {
    showSimpleInlineMsg('模式或订单参数已变更，请重新核对。');
    return;
  }
  const btn = document.getElementById('st-submit-btn');
  btn.disabled = simpleUiState.submitting = true;
  btn.textContent = '等待订单回执…';
  try {
    const data = await simpleTicketPost('confirm', {ticket: review.ticket});
    const modeTag = data.margin_mode === 'ISOLATED' ? '逐仓' : '全仓';
    const fill = `${data.symbol} ${modeTag}${data.side === 'LONG' ? '做多' : '做空'} · ${data.qty} @ ${data.price}`;
    if (data.paper) {
      showSimpleToast('模拟成交 · ' + fill, 'info');
      showSimpleInlineMsg('模拟成交，仅记录模拟回执，不产生交易所持仓。');
    } else if (data.protection_requested && !data.protection_confirmed) {
      showSimpleInlineMsg(simpleEsc(fill + ' 已有成交，止盈止损未全部确认。请立即到交易所核对，勿重复开仓。'));
    } else if (!data.protection_requested) {
      showSimpleToast(fill + ' · 已成交（未设止盈止损）', 'success');
    } else {
      showSimpleToast(fill + ' · 保护单已受理', 'success');
    }
    switchSimpleBottomTab('positions');
  } catch (err) {
    showSimpleInlineMsg(simpleEsc(err.message) + '。请核对订单记录，勿重复提交。');
  } finally {
    btn.disabled = simpleUiState.submitting = false;
    updateSimpleSubmitBtnText();
  }
}

function renderSimplePositions() {
  const pane = document.getElementById('simple-pos-pane');
  const countEl = document.getElementById('simple-pos-count');
  const positions = typeof lastPositions !== 'undefined' && Array.isArray(lastPositions) ? lastPositions : [];

  if (countEl) countEl.textContent = String(positions.length);
  renderSimpleHeldStrip(positions);
  syncRightPositionCockpit(false);
  if (positions.length && (Date.now() - (simpleUiState.protectionsFetchedAt || 0)) > 20000) {
    refreshAllPositionProtections(false);
  }
  if (!pane) return;

  const notice = simpleUiState.positionsStale ? '<div class="st-stale">持仓同步中断 · 仅显示上次快照，请在交易所核对</div>' : '';
  if (!positions.length) {
    pane.innerHTML = notice || '<div class="simple-empty-box">暂无交易所持仓</div>';
    return;
  }

  const filter = simpleUiState.posFilter || 'all';
  const sort = simpleUiState.posSort || 'pnl_desc';
  const protMap = simpleUiState.protectionsMap || {};

  const enriched = positions.map(p => {
    const isLong = String(p.side || '').toUpperCase() === 'LONG';
    const sideEn = isLong ? 'LONG' : 'SHORT';
    const pnl = Number(p.unrealized_pnl || 0);
    const entry = Number(p.entry_price || 0);
    const mark = Number(p.mark_price || 0);
    const qty = Number(p.qty || 0);
    const notional = qty * (mark || entry);
    const movePct = entry > 0 && mark > 0 ? ((isLong ? (mark - entry) : (entry - mark)) / entry * 100) : 0;
    const prot = protMap[`${p.symbol}:${sideEn}`] || { sl: [], tp: [] };
    const hasProt = Boolean((prot.sl && prot.sl.length) || (prot.tp && prot.tp.length));
    return { p, isLong, sideEn, pnl, entry, mark, qty, notional, movePct, prot, hasProt };
  });

  const filtered = enriched.filter(x => {
    if (filter === 'profit') return x.pnl > 0;
    if (filter === 'loss') return x.pnl < 0;
    if (filter === 'unprotected') return !x.hasProt;
    return true;
  });

  filtered.sort((a, b) => {
    if (sort === 'pnl_asc') return a.pnl - b.pnl;
    if (sort === 'pct_desc') return b.movePct - a.movePct;
    if (sort === 'notional_desc') return b.notional - a.notional;
    return b.pnl - a.pnl;
  });

  if (!filtered.length) {
    pane.innerHTML = notice + '<div class="simple-empty-box">当前筛选条件下无匹配持仓</div>';
    return;
  }

  const canOperate = !simpleUiState.positionsStale && ['LIVE', 'MICRO_LIVE'].includes(getRuntimeTradingMode());
  const disAttr = canOperate ? '' : 'disabled';

  pane.innerHTML = notice + filtered.map(({ p, isLong, sideEn, pnl, entry, mark, qty, notional, movePct, prot, hasProt }) => {
    const pnlColor = pnl >= 0 ? 'var(--green)' : 'var(--red)';
    const safeSym = simpleEsc(p.symbol);
    const jsSym = typeof escapeJsStr === 'function' ? escapeJsStr(p.symbol) : safeSym;
    const isSelected = p.symbol === simpleUiState.symbol;
    const protBadges = [];
    if (prot.sl?.length) {
      const slTag = prot.sl[0].close_position ? '整仓' : '部分';
      protBadges.push(`<span class="simple-prot-badge sl">🛡️ 交易所止损(${slTag}) ${formatSimplePrice(prot.sl[0].trigger_price)}</span>`);
    }
    if (prot.tp?.length) {
      const tpTag = prot.tp[0].close_position ? '整仓' : '部分';
      protBadges.push(`<span class="simple-prot-badge tp">🎯 交易所止盈(${tpTag}) ${formatSimplePrice(prot.tp[0].trigger_price)}</span>`);
    }
    if (!hasProt) protBadges.push('<span class="simple-prot-badge warn">⚠️ 未设交易所止盈止损</span>');
    return `
      <div class="simple-pos-card ${isSelected ? 'selected' : ''}">
        <div class="simple-pos-top">
          <div style="display:flex;align-items:center;gap:6px;">
            <button type="button" class="simple-pos-sym-btn" onclick="focusManagePosition('${jsSym}','${sideEn}')" title="切图并在右侧管理 ${safeSym}">${safeSym}</button>
            <span class="simple-side-pill ${isLong ? 'long' : 'short'}">${isLong ? '多' : '空'} ${p.leverage || 2}×</span>
          </div>
          <strong style="font-family:'JetBrains Mono',monospace;font-size:13px;color:${pnlColor}">${pnl >= 0 ? '+' : ''}${pnl.toFixed(2)} U (${movePct >= 0 ? '+' : ''}${movePct.toFixed(1)}%)</strong>
        </div>
        <div class="simple-pos-meta">
          <span>均价 ${formatSimplePrice(entry)}</span>
          <span>现价 ${formatSimplePrice(mark)}</span>
          <span>≈${notional.toFixed(1)}U · ${qty}</span>
        </div>
        <div class="simple-pos-prot-bar">${protBadges.join('')}</div>
        <div class="simple-pos-actions">
          <button type="button" class="simple-pos-action-btn" onclick="focusManagePosition('${jsSym}','${sideEn}')">🛡️ 管仓 / 止盈止损</button>
          <button type="button" class="simple-pos-action-btn" onclick="openSimplePartialClose('${jsSym}','${sideEn}')" ${disAttr}>部分平仓</button>
          <button type="button" class="simple-pos-close" onclick="closePosition('${jsSym}','${sideEn}')" ${disAttr}>全平</button>
        </div>
      </div>
    `;
  }).join('');
}

function setSimplePosFilter(filter) {
  simpleUiState.posFilter = ['all', 'profit', 'loss', 'unprotected'].includes(filter) ? filter : 'all';
  document.querySelectorAll('#simple-pos-toolbar [data-pos-filter]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.posFilter === simpleUiState.posFilter);
  });
  renderSimplePositions();
}

function setSimplePosSort(sort) {
  simpleUiState.posSort = sort || 'pnl_desc';
  renderSimplePositions();
}

async function refreshAllPositionProtections(force = false) {
  simpleUiState.protectionsFetchedAt = Date.now();
  try {
    const resp = await fetch(`/api/positions/protections?force=${force ? 'true' : 'false'}`);
    const data = await resp.json();
    if (data.ok && data.protections) {
      simpleUiState.protectionsMap = data.protections;
      renderSimplePositions();
      syncRightPositionCockpit(false);
      if (typeof renderPositions === 'function' && typeof lastPositions !== 'undefined') {
        renderPositions(lastPositions);
      }
      if (typeof currentView !== 'undefined' && currentView === 'positions' && typeof renderPositionsGrid === 'function' && typeof lastPositions !== 'undefined') {
        renderPositionsGrid(lastPositions);
      }
    }
  } catch (_) {}
}

function renderSimpleHeldStrip(positions) {
  const strip = document.getElementById('simple-held-strip');
  if (!strip) return;
  if (!positions || !positions.length) {
    strip.style.display = 'none';
    strip.innerHTML = '';
    return;
  }
  const protMap = simpleUiState.protectionsMap || {};
  const sorted = [...positions].sort((a, b) => Number(b.unrealized_pnl || 0) - Number(a.unrealized_pnl || 0));
  strip.style.display = 'flex';
  strip.innerHTML = `<span class="simple-held-label">我的持仓 (${sorted.length})</span>` + sorted.map(p => {
    const isLong = String(p.side || '').toUpperCase() === 'LONG';
    const sideEn = isLong ? 'LONG' : 'SHORT';
    const entry = Number(p.entry_price || 0);
    const mark = Number(p.mark_price || 0);
    const pct = entry > 0 && mark > 0 ? ((isLong ? (mark - entry) : (entry - mark)) / entry * 100) : 0;
    const prot = protMap[`${p.symbol}:${sideEn}`];
    const hasProt = Boolean(prot && ((prot.sl && prot.sl.length) || (prot.tp && prot.tp.length)));
    const shortName = simpleEsc(p.symbol.replace(/USDT$/, ''));
    const jsSym = typeof escapeJsStr === 'function' ? escapeJsStr(p.symbol) : simpleEsc(p.symbol);
    const active = p.symbol === simpleUiState.symbol ? 'active' : '';
    return `<button type="button" class="simple-held-pill ${active}" onclick="focusManagePosition('${jsSym}','${sideEn}')" title="${simpleEsc(p.symbol)} ${isLong ? '多' : '空'} ${p.leverage || ''}× ｜ ${hasProt ? '已设保护单' : '未设保护单'}"><span class="sh-dot ${hasProt ? 'protected' : ''}"></span><span>${shortName}</span><span style="opacity:.75">${isLong ? '多' : '空'}</span><span class="sh-pct ${pct >= 0 ? 'pos' : 'neg'}">${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%</span></button>`;
  }).join('');
}

function focusManagePosition(symbol, side) {
  if (simpleUiState.layoutPreset === 'expand') {
    setSimpleLayoutPreset('balanced', false);
  }
  if (simpleUiState.tradeCollapsed) {
    toggleSimpleTradePanel(false, false);
  }
  simpleUiState.rightPanelTab = 'manage';
  if (symbol !== simpleUiState.symbol) {
    simpleSelectSymbol(symbol);
  } else {
    syncRightPositionCockpit(true);
  }
  setRightPanelTab('manage');
}

function setRightPanelTab(tab) {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  const target = (tab === 'manage' && pos) ? 'manage' : 'open';
  simpleUiState.rightPanelTab = target;
  document.getElementById('st-tab-manage')?.classList.toggle('active', target === 'manage');
  document.getElementById('st-tab-open')?.classList.toggle('active', target === 'open');
  const mgrView = document.getElementById('st-manage-view');
  const openView = document.getElementById('st-open-view');
  if (mgrView) mgrView.style.display = target === 'manage' ? 'flex' : 'none';
  if (openView) openView.style.display = target === 'open' ? 'flex' : 'none';
  if (target === 'manage') renderRightPositionCockpit(pos);
}

function findLivePositionForSymbol(symbol) {
  const list = typeof lastPositions !== 'undefined' && Array.isArray(lastPositions) ? lastPositions : [];
  return list.find(p => p.symbol === symbol) || null;
}

function syncRightPositionCockpit(autoSwitch = false) {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  const tabsEl = document.getElementById('st-panel-tabs');
  if (!pos) {
    if (tabsEl) tabsEl.style.display = 'none';
    setRightPanelTab('open');
    return;
  }
  if (tabsEl) tabsEl.style.display = 'grid';
  const key = `${pos.symbol}:${String(pos.side).toUpperCase()}`;
  const symbolChanged = simpleUiState.mgrActiveKey !== key;
  if (symbolChanged) {
    simpleUiState.mgrActiveKey = key;
    simpleUiState.mgrSuggested = null;
    const slIn = document.getElementById('st-mgr-sl-input');
    const tpIn = document.getElementById('st-mgr-tp-input');
    if (slIn) slIn.value = '';
    if (tpIn) tpIn.value = '';
    if (autoSwitch) simpleUiState.rightPanelTab = 'manage';
    loadMgrProtectionDetails(pos.symbol, String(pos.side).toUpperCase());
  }
  setRightPanelTab(simpleUiState.rightPanelTab);
}

async function loadMgrProtectionDetails(symbol, side) {
  try {
    const resp = await fetch(`/api/position/protection?symbol=${encodeURIComponent(symbol)}&side=${encodeURIComponent(side)}`);
    const data = await resp.json();
    if (!data.ok) return;
    const key = `${symbol}:${side}`;
    simpleUiState.protectionsMap[key] = {
      symbol, side, sl: data.sl_orders || [], tp: data.tp_orders || [],
    };
    if (simpleUiState.mgrActiveKey === key) {
      simpleUiState.mgrSuggested = data.suggested || null;
      const pos = findLivePositionForSymbol(symbol);
      if (pos && simpleUiState.rightPanelTab === 'manage') renderRightPositionCockpit(pos);
    }
  } catch (_) {}
}

function renderRightPositionCockpit(pos) {
  if (!pos) return;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const sideEn = isLong ? 'LONG' : 'SHORT';
  const entry = Number(pos.entry_price || 0);
  const mark = Number(pos.mark_price || 0);
  const qty = Number(pos.qty || 0);
  const pnl = Number(pos.unrealized_pnl || 0);
  const movePct = entry > 0 && mark > 0 ? ((isLong ? (mark - entry) : (entry - mark)) / entry * 100) : 0;
  const pnlColor = pnl >= 0 ? 'var(--green)' : 'var(--red)';
  const canOp = !simpleUiState.positionsStale && ['LIVE', 'MICRO_LIVE'].includes(getRuntimeTradingMode());

  const hud = document.getElementById('st-mgr-hud');
  if (hud) {
    hud.innerHTML = `
      <div class="st-mgr-hud-top">
        <span class="simple-side-pill ${isLong ? 'long' : 'short'}">${isLong ? '做多' : '做空'} ${pos.leverage || 2}×</span>
        <span class="st-mgr-hud-pnl" style="color:${pnlColor}">${pnl >= 0 ? '+' : ''}${pnl.toFixed(2)} U (${movePct >= 0 ? '+' : ''}${movePct.toFixed(1)}%)</span>
      </div>
      <div class="st-mgr-hud-grid">
        <div>开仓均价<strong>${formatSimplePrice(entry)}</strong></div>
        <div>标记现价<strong>${formatSimplePrice(mark)}</strong></div>
        <div>持仓量 / 价值<strong>${qty} · ${(qty * (mark || entry)).toFixed(1)}U</strong></div>
      </div>
    `;
  }

  const prot = (simpleUiState.protectionsMap || {})[`${pos.symbol}:${sideEn}`] || { sl: [], tp: [] };
  const ordersEl = document.getElementById('st-mgr-orders');
  if (ordersEl) {
    const slRow = prot.sl?.length
      ? `<div class="st-mgr-order-row"><span>🛡️ 止损：<b>${formatSimplePrice(prot.sl[0].trigger_price)}</b>（量 ${prot.sl[0].quantity}）</span><button type="button" class="st-mgr-mini-cancel" onclick="mgrSubmitProtection({cancelSl:true})" ${canOp ? '' : 'disabled'}>撤销</button></div>`
      : '<div class="st-mgr-order-row"><span style="color:#f59e0b;">⚠️ 当前未挂止损委托</span></div>';
    const tpRow = prot.tp?.length
      ? `<div class="st-mgr-order-row"><span>🎯 止盈：<b>${formatSimplePrice(prot.tp[0].trigger_price)}</b>（量 ${prot.tp[0].quantity}）</span><button type="button" class="st-mgr-mini-cancel" onclick="mgrSubmitProtection({cancelTp:true})" ${canOp ? '' : 'disabled'}>撤销</button></div>`
      : '<div class="st-mgr-order-row"><span style="color:var(--text-2);">未挂止盈委托</span></div>';
    ordersEl.innerHTML = slRow + tpRow;
  }

  // 一键 AI / 保本套组按钮
  const aiEl = document.getElementById('st-mgr-ai-presets');
  if (aiEl) {
    const sug = simpleUiState.mgrSuggested || (lastAiSymbol === pos.symbol ? lastAiPayload?.position_advice : null) || {};
    const btns = [];
    if (movePct > 0.8) {
      btns.push('<button type="button" class="st-mgr-chip ai" onclick="mgrQuickSl(\'breakeven\')">🛡️ 移至成本保本</button>');
    }
    if (sug.trailing_stop || sug.scaled_tp?.length) {
      btns.push('<button type="button" class="st-mgr-chip ai" onclick="mgrApplyAiPreset(\'both\')">✨ 一键填 AI 保盈+波段目标</button>');
    }
    aiEl.innerHTML = btns.join('');
    aiEl.style.display = btns.length ? 'flex' : 'none';
  }

  // 止损快捷芯片（浮盈用锁盈芯片，浮亏用防守跌幅芯片）
  const slChipsEl = document.getElementById('st-mgr-sl-chips');
  if (slChipsEl) {
    if (movePct >= 2.0) {
      slChipsEl.innerHTML = `
        <button type="button" class="st-mgr-chip" onclick="mgrQuickSl('breakeven')">成本保本</button>
        <button type="button" class="st-mgr-chip" onclick="mgrQuickSl('lock30')">锁 30% 浮盈</button>
        <button type="button" class="st-mgr-chip" onclick="mgrQuickSl('lock60')">锁 60% 浮盈</button>
        <button type="button" class="st-mgr-chip ai" onclick="mgrApplyAiPreset('sl')">AI保盈位</button>
      `;
    } else {
      slChipsEl.innerHTML = `
        <button type="button" class="st-mgr-chip" onclick="mgrQuickSl(-5)">现价 -5%</button>
        <button type="button" class="st-mgr-chip" onclick="mgrQuickSl(-8)">现价 -8%</button>
        <button type="button" class="st-mgr-chip" onclick="mgrQuickSl(-12)">现价 -12%</button>
        <button type="button" class="st-mgr-chip ai" onclick="mgrApplyAiPreset('sl')">AI防守位</button>
      `;
    }
  }

  // 止盈快捷芯片
  const tpChipsEl = document.getElementById('st-mgr-tp-chips');
  if (tpChipsEl) {
    tpChipsEl.innerHTML = `
      <button type="button" class="st-mgr-chip" onclick="mgrQuickTp(8)">+8%</button>
      <button type="button" class="st-mgr-chip" onclick="mgrQuickTp(15)">+15%</button>
      <button type="button" class="st-mgr-chip" onclick="mgrQuickTp(25)">+25%</button>
      <button type="button" class="st-mgr-chip ai" onclick="mgrApplyAiPreset('tp0')">AI目标1</button>
      <button type="button" class="st-mgr-chip ai" onclick="mgrApplyAiPreset('tp1')">AI目标2</button>
    `;
  }

  const closeBtn = document.getElementById('st-mgr-close-btn');
  const saveBtn = document.getElementById('st-mgr-save-btn');
  if (closeBtn) closeBtn.disabled = !canOp;
  if (saveBtn) saveBtn.disabled = !canOp;

  mgrSelectClosePct(simpleUiState.mgrClosePct || 50);
  mgrSetProtRatio(simpleUiState.mgrProtRatio || 100);
}

function mgrSelectClosePct(pct) {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  const p = [25, 50, 75, 100].includes(Number(pct)) ? Number(pct) : 50;
  simpleUiState.mgrClosePct = p;
  document.querySelectorAll('#st-mgr-close-pills .st-pill').forEach(btn => {
    btn.classList.toggle('active', Number(btn.dataset.mgrClose) === p);
  });
  const btn = document.getElementById('st-mgr-close-btn');
  if (btn) btn.textContent = p >= 100 ? '确认一键全平' : `确认平 ${p}%`;
  const est = document.getElementById('st-mgr-close-est');
  if (est && pos) {
    const q = Number((Number(pos.qty || 0) * p / 100).toPrecision(5));
    const pnl = Number(pos.unrealized_pnl || 0) * (p / 100);
    est.innerHTML = `平 <b>${q}</b> · 预计落袋 <b style="color:${pnl >= 0 ? 'var(--green)' : 'var(--red)'}">${pnl >= 0 ? '+' : ''}${pnl.toFixed(2)} U</b>`;
  }
}

async function mgrSubmitPartialClose() {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  if (!pos) return;
  const pct = simpleUiState.mgrClosePct || 50;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const label = pct >= 100 ? `全平 ${pos.symbol} ${isLong ? '多仓' : '空仓'}` : `市价平仓 ${pos.symbol} ${pct}%`;
  if (!confirm(`确认${label}？`)) return;
  const btn = document.getElementById('st-mgr-close-btn');
  if (btn) { btn.disabled = true; btn.textContent = '提交中...'; }
  try {
    const payload = { symbol: pos.symbol, side: String(pos.side).toUpperCase() };
    if (pct < 100) payload.ratio = pct;
    const resp = await fetch('/api/close', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    const d = await resp.json();
    if (!d.ok || d.error) {
      showSimpleToast(d.error || d.msg || '平仓失败', 'error');
    } else {
      showSimpleToast(`${pos.symbol} ${d.partial ? `已平仓 ${pct}%` : '已全平'}`, 'success');
      setTimeout(() => refreshAllPositionProtections(true), 800);
    }
  } catch (err) {
    showSimpleToast('平仓异常：' + err.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = pct >= 100 ? '确认一键全平' : `确认平 ${pct}%`; }
  }
}

function mgrQuickSl(mode) {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  if (!pos) return;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const entry = Number(pos.entry_price || 0);
  const mark = Number(pos.mark_price || 0);
  let px = 0;
  if (mode === 'breakeven') {
    px = isLong ? entry * 1.001 : entry * 0.999;
  } else if (mode === 'lock30') {
    px = entry + (mark - entry) * 0.30;
  } else if (mode === 'lock60') {
    px = entry + (mark - entry) * 0.60;
  } else {
    const pct = Math.abs(Number(mode) || 8) / 100;
    px = isLong ? mark * (1 - pct) : mark * (1 + pct);
  }
  const input = document.getElementById('st-mgr-sl-input');
  if (input && px > 0) input.value = formatSimplePrice(px);
  mgrUpdateTpSlEstimates();
}

function mgrQuickTp(pct) {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  if (!pos) return;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const mark = Number(pos.mark_price || 0);
  const ratio = Math.abs(Number(pct) || 10) / 100;
  const px = isLong ? mark * (1 + ratio) : mark * Math.max(0.05, 1 - ratio);
  const input = document.getElementById('st-mgr-tp-input');
  if (input && px > 0) input.value = formatSimplePrice(px);
  mgrUpdateTpSlEstimates();
}

function mgrApplyAiPreset(kind) {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  if (!pos) return;
  const sug = simpleUiState.mgrSuggested || (lastAiSymbol === pos.symbol ? lastAiPayload?.position_advice : null) || {};
  const slIn = document.getElementById('st-mgr-sl-input');
  const tpIn = document.getElementById('st-mgr-tp-input');
  if ((kind === 'sl' || kind === 'both') && sug.trailing_stop && slIn) {
    slIn.value = formatSimplePrice(sug.trailing_stop);
  }
  if ((kind === 'tp0' || kind === 'both') && sug.scaled_tp?.[0]?.price && tpIn) {
    tpIn.value = formatSimplePrice(sug.scaled_tp[0].price);
  }
  if (kind === 'tp1' && sug.scaled_tp?.[1]?.price && tpIn) {
    tpIn.value = formatSimplePrice(sug.scaled_tp[1].price);
  }
  mgrUpdateTpSlEstimates();
}

function mgrClearField(which) {
  const el = document.getElementById(which === 'sl' ? 'st-mgr-sl-input' : 'st-mgr-tp-input');
  if (el) el.value = '';
  mgrUpdateTpSlEstimates();
}

function mgrSetProtRatio(ratio) {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  const r = [30, 50, 100].includes(Number(ratio)) ? Number(ratio) : 100;
  simpleUiState.mgrProtRatio = r;
  document.querySelectorAll('#st-mgr-prot-ratios .st-pill').forEach(btn => {
    btn.classList.toggle('active', Number(btn.dataset.mgrProt) === r);
  });
  const hint = document.getElementById('st-mgr-prot-qty-hint');
  if (hint && pos) {
    const q = Number((Number(pos.qty || 0) * r / 100).toPrecision(5));
    hint.textContent = r === 100 ? `整仓 ${q}` : `${r}% 约 ${q}`;
  }
  mgrUpdateTpSlEstimates();
}

function mgrUpdateTpSlEstimates() {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  if (!pos) return;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const entry = Number(pos.entry_price || 0);
  const qty = Number(pos.qty || 0) * ((simpleUiState.mgrProtRatio || 100) / 100);
  const sl = parseFloat(document.getElementById('st-mgr-sl-input')?.value || '');
  const tp = parseFloat(document.getElementById('st-mgr-tp-input')?.value || '');
  const slEl = document.getElementById('st-mgr-sl-est');
  const tpEl = document.getElementById('st-mgr-tp-est');
  if (slEl) {
    if (Number.isFinite(sl) && sl > 0) {
      const v = (isLong ? (sl - entry) : (entry - sl)) * qty;
      slEl.textContent = `触发 ${v >= 0 ? '+' : ''}${v.toFixed(2)} U`;
      slEl.style.color = v >= 0 ? 'var(--green)' : 'var(--red)';
    } else {
      slEl.textContent = '未修改';
      slEl.style.color = 'var(--text-2)';
    }
  }
  if (tpEl) {
    if (Number.isFinite(tp) && tp > 0) {
      const v = (isLong ? (tp - entry) : (entry - tp)) * qty;
      tpEl.textContent = `触发 ${v >= 0 ? '+' : ''}${v.toFixed(2)} U`;
      tpEl.style.color = v >= 0 ? 'var(--green)' : 'var(--red)';
    } else {
      tpEl.textContent = '未修改';
      tpEl.style.color = 'var(--text-2)';
    }
  }
}

async function mgrSubmitProtection(opts = {}) {
  const pos = findLivePositionForSymbol(simpleUiState.symbol);
  if (!pos) return;
  const msgEl = document.getElementById('st-mgr-msg');
  const btn = document.getElementById('st-mgr-save-btn');
  const slRaw = document.getElementById('st-mgr-sl-input')?.value?.trim();
  const tpRaw = document.getElementById('st-mgr-tp-input')?.value?.trim();
  const payload = {
    symbol: pos.symbol,
    side: String(pos.side).toUpperCase(),
    ratio: simpleUiState.mgrProtRatio || 100,
    sl: opts.cancelSl ? null : (slRaw ? Number(slRaw) : null),
    tp: opts.cancelTp ? null : (tpRaw ? Number(tpRaw) : null),
    cancel_sl: Boolean(opts.cancelSl),
    cancel_tp: Boolean(opts.cancelTp),
  };
  if (payload.sl === null && payload.tp === null && !payload.cancel_sl && !payload.cancel_tp) {
    if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = '请先点击快捷价位或填写止损/止盈价'; }
    return;
  }
  if (msgEl) msgEl.style.display = 'none';
  if (btn) { btn.disabled = true; btn.textContent = '正在更新委托...'; }
  try {
    const resp = await fetch('/api/position/protection', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    const d = await resp.json();
    if (!d.ok) {
      if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = d.error || '更新失败'; }
    } else {
      showSimpleToast(`${pos.symbol} 止盈止损委托已更新`, 'success');
      if (!opts.cancelSl && !opts.cancelTp) {
        mgrClearField('sl');
        mgrClearField('tp');
      }
      await refreshAllPositionProtections(true);
    }
  } catch (err) {
    if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = '请求异常：' + err.message; }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '提交更新止盈止损'; }
  }
}

let simplePosModalState = {
  pcPos: null,
  pcRatio: 50,
  pcQty: 0,
  tpslPos: null,
  tpslRatio: 100,
  tpslSuggested: null,
};

function findLivePosition(symbol, side) {
  const list = typeof lastPositions !== 'undefined' && Array.isArray(lastPositions) ? lastPositions : [];
  return list.find(p => p.symbol === symbol && String(p.side || '').toUpperCase() === String(side || '').toUpperCase()) || null;
}

function openSimplePartialClose(symbol, side) {
  if (!['LIVE', 'MICRO_LIVE'].includes(getRuntimeTradingMode()) || simpleUiState.positionsStale) {
    return showSimpleToast('仅在实盘且持仓同步正常时可执行部分平仓', 'warn');
  }
  const pos = findLivePosition(symbol, side);
  if (!pos) return showSimpleToast('未找到该持仓，请刷新后重试', 'warn');
  simplePosModalState.pcPos = pos;
  simplePosModalState.pcRatio = 50;

  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const totalQty = Number(pos.qty || 0);
  const pnl = Number(pos.unrealized_pnl || 0);
  document.getElementById('st-pc-title').textContent = `部分平仓 · ${pos.symbol} ${isLong ? '多仓' : '空仓'}`;
  document.getElementById('st-pc-meta').innerHTML = `
    <div><span>持仓均价</span><b>${formatSimplePrice(pos.entry_price)}</b></div>
    <div><span>当前标记价</span><b>${formatSimplePrice(pos.mark_price)}</b></div>
    <div><span>当前浮盈</span><b style="color:${pnl >= 0 ? 'var(--green)' : 'var(--red)'}">${pnl >= 0 ? '+' : ''}${pnl.toFixed(2)} U</b></div>
  `;
  document.getElementById('st-pc-total-hint').textContent = `总持仓 ${totalQty}`;
  document.getElementById('st-pc-unit').textContent = pos.symbol.replace(/USDT$/, '');
  const msgEl = document.getElementById('st-pc-msg');
  if (msgEl) { msgEl.style.display = 'none'; msgEl.textContent = ''; }
  setPartialCloseRatio(50);
  document.getElementById('st-partial-close-dialog')?.showModal();
}

function setPartialCloseRatio(ratio) {
  const pos = simplePosModalState.pcPos;
  if (!pos) return;
  const r = Math.max(1, Math.min(100, Number(ratio) || 50));
  simplePosModalState.pcRatio = r;
  const totalQty = Number(pos.qty || 0);
  const qty = r >= 100 ? totalQty : Number((totalQty * r / 100).toPrecision(6));
  simplePosModalState.pcQty = qty;
  const input = document.getElementById('st-pc-qty-input');
  if (input) input.value = qty;
  document.querySelectorAll('#st-pc-ratios .st-pill').forEach(btn => {
    btn.classList.toggle('active', Number(btn.dataset.pcRatio) === r);
  });
  renderPartialClosePreview();
}

function onPartialCloseQtyInput(val) {
  const pos = simplePosModalState.pcPos;
  if (!pos) return;
  const totalQty = Number(pos.qty || 0);
  const q = parseFloat(val);
  simplePosModalState.pcQty = Number.isFinite(q) && q > 0 ? Math.min(q, totalQty) : 0;
  simplePosModalState.pcRatio = totalQty > 0 ? Math.round(simplePosModalState.pcQty / totalQty * 100) : 0;
  document.querySelectorAll('#st-pc-ratios .st-pill').forEach(btn => {
    btn.classList.toggle('active', Number(btn.dataset.pcRatio) === simplePosModalState.pcRatio);
  });
  renderPartialClosePreview();
}

function renderPartialClosePreview() {
  const pos = simplePosModalState.pcPos;
  const box = document.getElementById('st-pc-preview');
  if (!pos || !box) return;
  const totalQty = Number(pos.qty || 0);
  const qty = simplePosModalState.pcQty;
  const frac = totalQty > 0 ? Math.min(1, qty / totalQty) : 0;
  const estNotional = qty * Number(pos.mark_price || pos.entry_price || 0);
  const estPnl = Number(pos.unrealized_pnl || 0) * frac;
  const remain = Math.max(0, totalQty - qty);
  box.innerHTML = `
    <div class="st-preview-row"><span>预计市价平仓</span><strong>${qty}（约 ${estNotional.toFixed(2)} U）</strong></div>
    <div class="st-preview-row"><span>预计落袋盈亏</span><strong style="color:${estPnl >= 0 ? 'var(--green)' : 'var(--red)'}">${estPnl >= 0 ? '+' : ''}${estPnl.toFixed(2)} U</strong></div>
    <div class="st-preview-row"><span>平仓后剩余持仓</span><strong>${Number(remain.toPrecision(6))}</strong></div>
  `;
}

async function submitSimplePartialClose() {
  const pos = simplePosModalState.pcPos;
  if (!pos) return;
  const msgEl = document.getElementById('st-pc-msg');
  const btn = document.getElementById('st-pc-submit');
  const totalQty = Number(pos.qty || 0);
  const qty = simplePosModalState.pcQty;
  if (!Number.isFinite(qty) || qty <= 0) {
    if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = '请输入大于 0 的平仓数量'; }
    return;
  }
  const payload = { symbol: pos.symbol, side: String(pos.side).toUpperCase() };
  if (qty < totalQty * 0.999) {
    payload.qty = qty;
  }
  btn.disabled = true;
  btn.textContent = '正在提交平仓...';
  try {
    const resp = await fetch('/api/close', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const d = await resp.json();
    if (!d.ok || d.error) {
      if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = d.error || d.msg || '部分平仓未成功'; }
    } else {
      document.getElementById('st-partial-close-dialog')?.close();
      showSimpleToast(`${pos.symbol} ${d.partial ? '部分平仓' : '全平'}已成交`, 'success');
      setTimeout(() => refreshAllPositionProtections(true), 800);
    }
  } catch (err) {
    if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = '请求异常：' + err.message; }
  } finally {
    btn.disabled = false;
    btn.textContent = '确认市价减仓';
  }
}

async function openSimpleTpSlModal(symbol, side) {
  if (!['LIVE', 'MICRO_LIVE'].includes(getRuntimeTradingMode()) || simpleUiState.positionsStale) {
    return showSimpleToast('仅在实盘且持仓同步正常时可调整止盈止损', 'warn');
  }
  const pos = findLivePosition(symbol, side);
  if (!pos) return showSimpleToast('未找到该持仓，请刷新后重试', 'warn');
  simplePosModalState.tpslPos = pos;
  simplePosModalState.tpslRatio = 100;
  simplePosModalState.tpslSuggested = null;

  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const pnl = Number(pos.unrealized_pnl || 0);
  document.getElementById('st-tpsl-title').textContent = `调整止盈止损 · ${pos.symbol} ${isLong ? '多仓' : '空仓'}`;
  document.getElementById('st-tpsl-meta').innerHTML = `
    <div><span>持仓均价</span><b>${formatSimplePrice(pos.entry_price)}</b></div>
    <div><span>当前标记价</span><b>${formatSimplePrice(pos.mark_price)}</b></div>
    <div><span>持仓量 / 浮盈</span><b style="color:${pnl >= 0 ? 'var(--green)' : 'var(--red)'}">${pos.qty} / ${pnl >= 0 ? '+' : ''}${pnl.toFixed(2)} U</b></div>
  `;
  const slInput = document.getElementById('st-tpsl-sl-input');
  const tpInput = document.getElementById('st-tpsl-tp-input');
  if (slInput) slInput.value = '';
  if (tpInput) tpInput.value = '';
  const msgEl = document.getElementById('st-tpsl-msg');
  if (msgEl) { msgEl.style.display = 'none'; msgEl.textContent = ''; }
  const existEl = document.getElementById('st-tpsl-existing');
  if (existEl) existEl.textContent = '正在读取交易所当前委托...';
  const aiBar = document.getElementById('st-tpsl-ai-bar');
  if (aiBar) { aiBar.style.display = 'none'; aiBar.innerHTML = ''; }

  setTpSlRatio(100);
  renderTpSlDialogQuickChips(pos);
  document.getElementById('st-tpsl-dialog')?.showModal();

  try {
    const resp = await fetch(`/api/position/protection?symbol=${encodeURIComponent(symbol)}&side=${encodeURIComponent(side)}`);
    const data = await resp.json();
    if (!data.ok) {
      if (existEl) existEl.textContent = data.error || '暂无法读取交易所条件单';
      return;
    }
    if (data.position) simplePosModalState.tpslPos = data.position;
    const slTxt = data.sl_orders?.length
      ? data.sl_orders.map(o => `${formatSimplePrice(o.trigger_price)} (量 ${o.quantity})`).join(' / ')
      : '未挂止损';
    const tpTxt = data.tp_orders?.length
      ? data.tp_orders.map(o => `${formatSimplePrice(o.trigger_price)} (量 ${o.quantity})`).join(' / ')
      : '未挂止盈';
    if (existEl) {
      existEl.innerHTML = `<div><strong>当前止损委托：</strong>${simpleEsc(slTxt)}</div><div><strong>当前止盈委托：</strong>${simpleEsc(tpTxt)}</div>`;
    }
    if (data.sl_orders?.[0]?.trigger_price && slInput) slInput.placeholder = `当前 ${formatSimplePrice(data.sl_orders[0].trigger_price)}`;
    if (data.tp_orders?.[0]?.trigger_price && tpInput) tpInput.placeholder = `当前 ${formatSimplePrice(data.tp_orders[0].trigger_price)}`;

    const sug = data.suggested || {};
    simplePosModalState.tpslSuggested = sug;
    const btns = [];
    if (sug.trailing_stop) {
      btns.push(`<button type="button" class="simple-ai-apply-btn" onclick="applyAiSuggestedTpSl('sl')">🛡️ 填入AI保盈/防守 ${formatSimplePrice(sug.trailing_stop)}</button>`);
    }
    (sug.scaled_tp || []).slice(0, 2).forEach((t, i) => {
      btns.push(`<button type="button" class="simple-ai-apply-btn" onclick="applyAiSuggestedTpSl('tp${i}')">🎯 填入AI目标${i + 1} ${formatSimplePrice(t.price)} (+${t.pct}%)</button>`);
    });
    if (aiBar && btns.length) {
      btns.unshift('<button type="button" class="simple-ai-apply-btn" onclick="applyAiSuggestedTpSl(\'both\')">✨ 一键填 AI 保盈+目标</button>');
      aiBar.innerHTML = btns.join('');
      aiBar.style.display = 'flex';
    }
    renderTpSlDialogQuickChips(simplePosModalState.tpslPos);
    updateTpSlEstimate();
  } catch (err) {
    if (existEl) existEl.textContent = '读取交易所条件单失败：' + err.message;
  }
}

function renderTpSlDialogQuickChips(pos) {
  if (!pos) return;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const entry = Number(pos.entry_price || 0);
  const mark = Number(pos.mark_price || 0);
  const movePct = entry > 0 && mark > 0 ? ((isLong ? (mark - entry) : (entry - mark)) / entry * 100) : 0;
  const slBox = document.getElementById('st-tpsl-quick-sl');
  const tpBox = document.getElementById('st-tpsl-quick-tp');
  if (slBox) {
    slBox.innerHTML = movePct >= 2.0
      ? `<span style="font-size:11px;color:var(--text-2);align-self:center;">止损快捷:</span>
         <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickSl('breakeven')">成本保本</button>
         <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickSl('lock30')">锁30%浮盈</button>
         <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickSl('lock60')">锁60%浮盈</button>`
      : `<span style="font-size:11px;color:var(--text-2);align-self:center;">止损快捷:</span>
         <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickSl(-5)">现价-5%</button>
         <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickSl(-8)">现价-8%</button>
         <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickSl(-12)">现价-12%</button>`;
  }
  if (tpBox) {
    tpBox.innerHTML = `<span style="font-size:11px;color:var(--text-2);align-self:center;">止盈快捷:</span>
      <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickTp(8)">+8%</button>
      <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickTp(15)">+15%</button>
      <button type="button" class="st-mgr-chip" onclick="tpslDlgQuickTp(25)">+25%</button>`;
  }
}

function tpslDlgQuickSl(mode) {
  const pos = simplePosModalState.tpslPos;
  if (!pos) return;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const entry = Number(pos.entry_price || 0);
  const mark = Number(pos.mark_price || 0);
  let px = 0;
  if (mode === 'breakeven') px = isLong ? entry * 1.001 : entry * 0.999;
  else if (mode === 'lock30') px = entry + (mark - entry) * 0.30;
  else if (mode === 'lock60') px = entry + (mark - entry) * 0.60;
  else {
    const pct = Math.abs(Number(mode) || 8) / 100;
    px = isLong ? mark * (1 - pct) : mark * (1 + pct);
  }
  const el = document.getElementById('st-tpsl-sl-input');
  if (el && px > 0) el.value = formatSimplePrice(px);
  updateTpSlEstimate();
}

function tpslDlgQuickTp(pct) {
  const pos = simplePosModalState.tpslPos;
  if (!pos) return;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const mark = Number(pos.mark_price || 0);
  const r = Math.abs(Number(pct) || 10) / 100;
  const px = isLong ? mark * (1 + r) : mark * Math.max(0.05, 1 - r);
  const el = document.getElementById('st-tpsl-tp-input');
  if (el && px > 0) el.value = formatSimplePrice(px);
  updateTpSlEstimate();
}

function setTpSlRatio(ratio) {
  const pos = simplePosModalState.tpslPos;
  const r = [30, 50, 100].includes(Number(ratio)) ? Number(ratio) : 100;
  simplePosModalState.tpslRatio = r;
  document.querySelectorAll('#st-tpsl-ratios .st-pill').forEach(btn => {
    btn.classList.toggle('active', Number(btn.dataset.tpslRatio) === r);
  });
  const hint = document.getElementById('st-tpsl-qty-hint');
  if (hint && pos) {
    const q = Number((Number(pos.qty || 0) * r / 100).toPrecision(6));
    hint.textContent = `保护数量约 ${q}`;
  }
  updateTpSlEstimate();
}

function applyAiSuggestedTpSl(kind) {
  const sug = simplePosModalState.tpslSuggested;
  if (!sug) return;
  if ((kind === 'sl' || kind === 'both') && sug.trailing_stop) {
    document.getElementById('st-tpsl-sl-input').value = formatSimplePrice(sug.trailing_stop);
  }
  if ((kind === 'tp0' || kind === 'both') && sug.scaled_tp?.[0]?.price) {
    document.getElementById('st-tpsl-tp-input').value = formatSimplePrice(sug.scaled_tp[0].price);
  }
  if (kind === 'tp1' && sug.scaled_tp?.[1]?.price) {
    document.getElementById('st-tpsl-tp-input').value = formatSimplePrice(sug.scaled_tp[1].price);
  }
  updateTpSlEstimate();
}

function updateTpSlEstimate() {
  const pos = simplePosModalState.tpslPos;
  const box = document.getElementById('st-tpsl-estimate');
  if (!pos || !box) return;
  const isLong = String(pos.side).toUpperCase() === 'LONG';
  const entry = Number(pos.entry_price || 0);
  const qty = Number(pos.qty || 0) * (simplePosModalState.tpslRatio / 100);
  const sl = parseFloat(document.getElementById('st-tpsl-sl-input')?.value || '');
  const tp = parseFloat(document.getElementById('st-tpsl-tp-input')?.value || '');
  const calcPnl = px => (isLong ? (px - entry) : (entry - px)) * qty;
  const slRow = Number.isFinite(sl) && sl > 0
    ? (() => { const v = calcPnl(sl); return `<strong style="color:${v >= 0 ? 'var(--green)' : 'var(--red)'}">${v >= 0 ? '+' : ''}${v.toFixed(2)} U</strong>`; })()
    : '<span style="color:var(--text-2)">不修改</span>';
  const tpRow = Number.isFinite(tp) && tp > 0
    ? (() => { const v = calcPnl(tp); return `<strong style="color:${v >= 0 ? 'var(--green)' : 'var(--red)'}">${v >= 0 ? '+' : ''}${v.toFixed(2)} U</strong>`; })()
    : '<span style="color:var(--text-2)">不修改</span>';
  box.innerHTML = `
    <div class="st-preview-row"><span>触发止损/保盈预计盈亏</span>${slRow}</div>
    <div class="st-preview-row"><span>触发止盈预计盈亏</span>${tpRow}</div>
  `;
}

async function submitSimpleTpSl(opts = {}) {
  const pos = simplePosModalState.tpslPos;
  if (!pos) return;
  const msgEl = document.getElementById('st-tpsl-msg');
  const btn = document.getElementById('st-tpsl-submit');
  const slRaw = document.getElementById('st-tpsl-sl-input')?.value?.trim();
  const tpRaw = document.getElementById('st-tpsl-tp-input')?.value?.trim();
  const payload = {
    symbol: pos.symbol,
    side: String(pos.side).toUpperCase(),
    ratio: simplePosModalState.tpslRatio,
    sl: opts.cancelSl ? null : (slRaw ? Number(slRaw) : null),
    tp: opts.cancelTp ? null : (tpRaw ? Number(tpRaw) : null),
    cancel_sl: Boolean(opts.cancelSl),
    cancel_tp: Boolean(opts.cancelTp),
  };
  if (payload.sl === null && payload.tp === null && !payload.cancel_sl && !payload.cancel_tp) {
    if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = '请先填写新的止损价或止盈价'; }
    return;
  }
  btn.disabled = true;
  btn.textContent = '正在更新交易所委托...';
  if (msgEl) msgEl.style.display = 'none';
  try {
    const resp = await fetch('/api/position/protection', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const d = await resp.json();
    if (!d.ok) {
      if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = d.error || '更新失败'; }
    } else {
      const warnTxt = d.warnings?.length ? `（提示：${d.warnings.join('；')}）` : '';
      showSimpleToast(`${pos.symbol} 止盈止损委托已更新${warnTxt}`, 'success');
      document.getElementById('st-tpsl-dialog')?.close();
      await refreshAllPositionProtections(true);
    }
  } catch (err) {
    if (msgEl) { msgEl.style.display = 'flex'; msgEl.textContent = '请求异常：' + err.message; }
  } finally {
    btn.disabled = false;
    btn.textContent = '提交更新委托';
  }
}

window.openSimplePartialClose = openSimplePartialClose;
window.openSimpleTpSlModal = openSimpleTpSlModal;

function switchSimpleBottomTab(tab) {
  const valid = ['positions', 'opportunities', 'rankings', 'news'];
  const target = valid.includes(tab) ? tab : 'positions';
  simpleUiState.bottomTab = target;
  if (simpleUiState.layoutPreset === 'focus') {
    setSimpleLayoutPreset('balanced', false);
  }

  document.querySelectorAll('.simple-btab').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.simpleTab === target);
  });

  const paneMap = {
    positions: 'simple-pos-pane',
    opportunities: 'simple-opp-pane',
    rankings: 'simple-rank-pane',
    news: 'simple-news-pane',
  };
  Object.entries(paneMap).forEach(([k, id]) => {
    const el = document.getElementById(id);
    if (el) {
      const show = k === target;
      el.hidden = !show;
      el.style.display = show ? '' : 'none';
    }
  });

  const refreshBtn = document.getElementById('simple-opp-refresh-btn');
  if (refreshBtn) refreshBtn.style.display = target === 'positions' ? 'none' : '';
  const posToolbar = document.getElementById('simple-pos-toolbar');
  if (posToolbar) posToolbar.style.display = target === 'positions' ? 'flex' : 'none';

  if (target === 'opportunities') {
    loadSimpleOpportunities(false);
  } else if (target === 'rankings') {
    loadSimpleRankings(false);
  } else if (target === 'news') {
    loadSimpleNews(false);
  }
}

function refreshCurrentSimpleBottomTab() {
  if (simpleUiState.bottomTab === 'opportunities') loadSimpleOpportunities(true);
  else if (simpleUiState.bottomTab === 'rankings') loadSimpleRankings(true);
  else if (simpleUiState.bottomTab === 'news') loadSimpleNews(true);
}

function setSimpleRankType(type) {
  simpleUiState.rankType = ['gainers', 'losers', 'volume'].includes(type) ? type : 'gainers';
  renderSimpleRankings();
}

async function loadSimpleRankings(force = false) {
  const pane = document.getElementById('simple-rank-pane');
  if (!pane) return;
  if (simpleUiState.rankCache && !force) {
    renderSimpleRankings();
    return;
  }
  pane.innerHTML = '<div class="simple-empty-box">⏳ 正在拉取全市场 24 小时热门榜单...</div>';
  try {
    const resp = await fetch('/api/market_rankings?max_price=0&limit=12');
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    simpleUiState.rankCache = await resp.json();
    renderSimpleRankings();
  } catch (err) {
    pane.innerHTML = `<div class="simple-empty-box">热门榜单暂不可用：${simpleEsc(err.message)}</div>`;
  }
}

function formatSimpleQuoteVol(val) {
  const n = Number(val || 0);
  if (n >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(0)}K`;
  return n.toFixed(0);
}

function renderSimpleRankings() {
  const pane = document.getElementById('simple-rank-pane');
  if (!pane || !simpleUiState.rankCache) return;
  const rType = simpleUiState.rankType || 'gainers';
  const rows = Array.isArray(simpleUiState.rankCache[rType]) ? simpleUiState.rankCache[rType].slice(0, 8) : [];

  const toolbarHtml = `
    <div class="simple-rank-toolbar">
      <div class="simple-rank-pills">
        <button type="button" class="simple-rank-chip ${rType === 'gainers' ? 'active' : ''}" onclick="setSimpleRankType('gainers')">🚀 涨幅榜</button>
        <button type="button" class="simple-rank-chip ${rType === 'losers' ? 'active' : ''}" onclick="setSimpleRankType('losers')">📉 跌幅榜</button>
        <button type="button" class="simple-rank-chip ${rType === 'volume' ? 'active' : ''}" onclick="setSimpleRankType('volume')">💰 成交热度</button>
      </div>
      <span style="font-size:11px;color:var(--text-2);">点击任意币种立即切换看图</span>
    </div>
  `;

  if (!rows.length) {
    pane.innerHTML = toolbarHtml + '<div class="simple-empty-box">暂无榜单数据</div>';
    return;
  }

  const gridHtml = `<div class="simple-rank-grid">${rows.map(item => {
    const chg = Number(item.change_pct || 0);
    const chgColor = chg >= 0 ? 'var(--green)' : 'var(--red)';
    const safeSym = simpleEsc(item.symbol);
    const jsSym = typeof escapeJsStr === 'function' ? escapeJsStr(item.symbol) : safeSym;
    return `
      <button type="button" class="simple-rank-card" onclick="simpleSelectSymbol('${jsSym}')">
        <div class="simple-pos-top">
          <strong style="font-size:13px;color:var(--text-0);">${safeSym}</strong>
          <strong style="font-family:'JetBrains Mono',monospace;font-size:12px;color:${chgColor}">${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%</strong>
        </div>
        <div class="simple-pos-meta">
          <span>现价 ${formatSimplePrice(item.price)}</span>
          <span>24h额 ${formatSimpleQuoteVol(item.quote_volume)}</span>
        </div>
      </button>
    `;
  }).join('')}</div>`;

  pane.innerHTML = toolbarHtml + gridHtml;
}

async function loadSimpleNews(force = false) {
  const pane = document.getElementById('simple-news-pane');
  if (!pane) return;
  if (simpleUiState.newsCache && !force) {
    renderSimpleNews();
    return;
  }
  pane.innerHTML = '<div class="simple-empty-box">⏳ 正在获取最新市场要闻与多空情绪...</div>';
  try {
    const resp = await fetch('/api/news');
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    simpleUiState.newsCache = await resp.json();
    renderSimpleNews();
  } catch (err) {
    pane.innerHTML = `<div class="simple-empty-box">市场快讯暂不可用：${simpleEsc(err.message)}</div>`;
  }
}

function renderSimpleNews() {
  const pane = document.getElementById('simple-news-pane');
  if (!pane || !simpleUiState.newsCache) return;
  const d = simpleUiState.newsCache;
  const s = d.summary || {};
  const bull = Number(s.bullish || 0);
  const bear = Number(s.bearish || 0);
  const totalDir = bull + bear;
  const bullPct = totalDir > 0 ? Math.round((bull / totalDir) * 100) : 50;
  const bearPct = 100 - bullPct;
  const biasText = s.bias === '偏多' ? '🟢 消息面偏利好' : (s.bias === '偏空' ? '🔴 消息面偏谨慎' : '⚖️ 消息面中性');

  const moodHtml = `
    <div class="simple-news-mood">
      <strong style="font-size:12px;color:var(--text-0);">${biasText}</strong>
      <div class="simple-news-bar" title="利好 ${bull} 条 / 利空 ${bear} 条">
        <div style="width:${bullPct}%;background:var(--green);"></div>
        <div style="width:${bearPct}%;background:var(--red);"></div>
      </div>
      <span style="font-size:11px;color:var(--text-2);">利好 ${bull} · 利空 ${bear} · 中性 ${s.neutral || 0}</span>
    </div>
  `;

  const newsList = Array.isArray(d.news) ? d.news.slice(0, 8) : [];
  if (!newsList.length) {
    pane.innerHTML = moodHtml + '<div class="simple-empty-box">当前暂无最新快讯（可能本地网络暂未连通外网资讯源）</div>';
    return;
  }

  const itemsHtml = `<div class="simple-news-list">${newsList.map(n => {
    const sent = Number(n.sentiment || 0);
    const pillCls = sent > 0 ? 'long' : (sent < 0 ? 'short' : '');
    const pillTxt = sent > 0 ? '利好' : (sent < 0 ? '利空' : '中性');
    const titleHtml = n.url
      ? `<a class="simple-news-title" href="${simpleEsc(n.url)}" target="_blank" rel="noopener noreferrer">${simpleEsc(n.title)}</a>`
      : `<span class="simple-news-title">${simpleEsc(n.title)}</span>`;
    return `
      <div class="simple-news-item">
        <span class="simple-side-pill ${pillCls}" style="${pillCls ? '' : 'background:rgba(148,163,184,0.14);color:var(--text-2);'}">${pillTxt}</span>
        ${titleHtml}
        <span class="simple-news-meta">${simpleEsc(n.source || n.time || '')}</span>
      </div>
    `;
  }).join('')}</div>`;

  pane.innerHTML = moodHtml + itemsHtml;
}

async function loadSimpleOpportunities(force = false) {
  const pane = document.getElementById('simple-opp-pane');
  if (!pane) return;
  if (simpleUiState.oppCache && !force) {
    renderSimpleOpportunities(simpleUiState.oppCache);
    return;
  }
  pane.innerHTML = '<div class="simple-empty-box">⏳ 正在挑选波动健康、不易追高的优质机会...</div>';
  try {
    const resp = await fetch(`/api/selector/radar?limit=12&force=${force ? 'true' : 'false'}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    simpleUiState.oppCache = data;
    renderSimpleOpportunities(data);
  } catch (err) {
    pane.innerHTML = `<div class="simple-empty-box">暂未能获取精选机会：${simpleEsc(err.message)}</div>`;
  }
}

function renderSimpleOpportunities(data) {
  const pane = document.getElementById('simple-opp-pane');
  if (!pane) return;
  const items = (Array.isArray(data?.items) ? data.items : []).slice(0, 12);
  const scannedCount = Number(data?.scanned_candidate_count || data?.summary?.scanned_count || 0);
  if (!items.length) {
    if (data?.error) {
      pane.innerHTML = `<div class="simple-empty-box" style="color:#f59e0b;border-color:rgba(245,158,11,0.4);">⚠️ ${simpleEsc(data.error)} <button type="button" class="simple-opp-refresh" style="margin-left:8px;" onclick="loadSimpleOpportunities(true)">🔄 重试</button></div>`;
    } else if (data?.scan_rejections?.rate_limited > 0 || data?.scan_rejections?.evaluation_error > 0) {
      pane.innerHTML = `<div class="simple-empty-box" style="color:#f59e0b;border-color:rgba(245,158,11,0.4);">⚠️ 全市场扫描暂时受限（已过滤 ${scannedCount} 个合约，触发行情限流/异常），请稍后点击刷新。</div>`;
    } else {
      pane.innerHTML = `<div class="simple-empty-box">已扫描全市场 ${scannedCount || '--'} 个活跃合约，当前暂无高胜率入场信号，建议观望等待。</div>`;
    }
    return;
  }
  pane.innerHTML = items.map(it => {
    const isLong = it.side_en === 'LONG';
    const safeSym = simpleEsc(it.symbol);
    const jsSym = typeof escapeJsStr === 'function' ? escapeJsStr(it.symbol) : safeSym;
    const chg = Number(it.change_24h || 0);
    const setupLbl = simpleEsc(it.setup_label || '📊 综合机会');
    const stageTag = it.setup_stage === 'READY' ? '可关注' : '蓄势';
    const reasonText = simpleEsc(it.setup_reason || it.entry_zone || '');
    return `
      <div class="simple-opp-card">
        <div class="simple-opp-top">
          <div style="display:flex;align-items:center;gap:6px;min-width:0;">
            <strong style="font-size:14px;color:var(--text-0);">${safeSym}</strong>
            <span class="simple-side-pill ${isLong ? 'long' : 'short'}">${isLong ? '看涨' : '看跌'}</span>
          </div>
          <span style="font-size:11px;font-weight:700;color:${chg >= 0 ? 'var(--green)' : 'var(--red)'};white-space:nowrap;">${chg >= 0 ? '+' : ''}${chg}%</span>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;font-size:11px;">
          <span style="color:var(--blue);font-weight:700;white-space:nowrap;">${setupLbl} · ${stageTag}</span>
          <span style="color:var(--text-2);white-space:nowrap;">分 ${it.selection_score ?? '--'}</span>
        </div>
        <div class="simple-opp-reason" title="${reasonText}">${reasonText || `现价 ${formatSimplePrice(it.price)}`}</div>
        <div style="display:flex;gap:6px;width:100%;">
          <button type="button" class="simple-ai-apply-btn" style="flex:1" onclick="simplePickOpportunity('${jsSym}','${isLong ? 'LONG' : 'SHORT'}',${Number(it.sl || 0)},${Number(it.tp1 || 0)})">👀 看图填入</button>
          <button type="button" class="simple-ai-apply-btn" style="flex:1;background:rgba(56,189,248,0.16);border-color:rgba(56,189,248,0.45);" onclick="simplePickOpportunityLimit('${jsSym}','${isLong ? 'LONG' : 'SHORT'}',${Number(it.trigger_price || 0)},${Number(it.sl || 0)},${Number(it.tp1 || 0)})">📌 AI挂单</button>
        </div>
      </div>
    `;
  }).join('');
}

function simplePickOpportunity(symbol, side, sl, tp) {
  if (simpleUiState.layoutPreset === 'expand') {
    setSimpleLayoutPreset('balanced', false);
  }
  if (simpleUiState.tradeCollapsed) {
    toggleSimpleTradePanel(false, false);
  }
  simpleSelectSymbol(symbol);
  simpleSetSide(side);
  if (sl > 0 || tp > 0) {
    simpleUiState.sl = sl > 0 ? sl : null;
    simpleUiState.tp = tp > 0 ? tp : null;
    simpleUiState.manualSlTp = true;
    const slInput = document.getElementById('st-sl-input');
    const tpInput = document.getElementById('st-tp-input');
    if (slInput) slInput.value = sl > 0 ? formatSimplePrice(sl) : '';
    if (tpInput) tpInput.value = tp > 0 ? formatSimplePrice(tp) : '';
    recalcSimpleRiskCard();
  }
  showSimpleToast(`已选中 ${symbol}，止盈止损已填入右侧下单卡`, 'info');
}

function openSimpleOnboarding() {
  const el = document.getElementById('simple-onboarding-overlay');
  if (el) el.style.display = 'flex';
}

function closeSimpleOnboarding(saveDone = true) {
  const el = document.getElementById('simple-onboarding-overlay');
  if (el) el.style.display = 'none';
  if (saveDone) {
    try { localStorage.setItem('aether_onboarding_done', '1'); } catch (_) {}
  }
}

async function startPaperModeFromOnboarding() {
  closeSimpleOnboarding(true);
  await simpleSwitchToPaper();
}

window.setUiMode = setUiMode;
window.toggleUiMode = toggleUiMode;
window.syncSimpleModeUI = syncSimpleModeUI;
window.simpleSelectSymbol = simpleSelectSymbol;
window.simpleSetSide = simpleSetSide;
window.simpleSetMargin = simpleSetMargin;
window.simpleOnMarginInput = simpleOnMarginInput;
window.simpleSetLeverage = simpleSetLeverage;
window.simpleOnSlTpManualEdit = simpleOnSlTpManualEdit;
window.simpleResetAutoLevels = simpleResetAutoLevels;
window.simpleApplyAiLevels = simpleApplyAiLevels;
window.simpleSwitchToPaper = simpleSwitchToPaper;
window.submitSimpleOrder = submitSimpleOrder;
window.switchSimpleBottomTab = switchSimpleBottomTab;
window.refreshCurrentSimpleBottomTab = refreshCurrentSimpleBottomTab;
window.setSimpleRankType = setSimpleRankType;
window.loadSimpleRankings = loadSimpleRankings;
window.loadSimpleNews = loadSimpleNews;
window.loadSimpleMarketRegime = loadSimpleMarketRegime;
window.loadSimpleSmartMoney = loadSimpleSmartMoney;
window.loadSimpleOpportunities = loadSimpleOpportunities;
window.simplePickOpportunity = simplePickOpportunity;
window.simplePickOpportunityLimit = simplePickOpportunityLimit;
window.simpleSetOrderType = simpleSetOrderType;
window.simpleOnLimitPriceInput = simpleOnLimitPriceInput;
window.simpleFetchAiLimitPrice = simpleFetchAiLimitPrice;
window.loadSimpleOpenLimitOrders = loadSimpleOpenLimitOrders;
window.cancelSimpleLimitOrder = cancelSimpleLimitOrder;
window.openSimpleOnboarding = openSimpleOnboarding;
window.closeSimpleOnboarding = closeSimpleOnboarding;
window.startPaperModeFromOnboarding = startPaperModeFromOnboarding;

document.addEventListener('DOMContentLoaded', () => {
  const initMode = getEffectiveUiMode();
  setUiMode(initMode);

  setTimeout(() => {
    syncSimpleModeUI();
    if (initMode === 'simple') {
      refreshSimpleOrderPreview();
      loadSimpleMarketRegime(false);
      loadSimpleSmartMoney(simpleUiState.symbol);
    }
  }, 450);
});
