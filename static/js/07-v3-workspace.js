/* ==========================================================================
   Aether Quant Studio · 07-v3-workspace.js
   v3.0 四大聚焦工作区控制器 + 选币雷达 + 以损定仓计算器 + 内容运营台
   ========================================================================== */

let v3ActiveWorkspace = 'terminal';
let v3RadarTierFilter = 'all';
let v3RadarSetupFilter = 'all';
let v3RadarOnlyReady = false;
let v3RadarCache = null;
let v3QuickOrderSizingMode = 'margin'; // 'margin' | 'risk'
let v3CurrentContentDraft = null;

function v3Escape(val) {
  if (typeof escapeHtml === 'function') return escapeHtml(val);
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function switchWorkspace(wsName, subTab) {
  const valid = ['brief', 'radar', 'terminal', 'risk', 'simulation', 'reports', 'content'];
  const target = valid.includes(wsName) ? wsName : 'terminal';
  v3ActiveWorkspace = target;

  if (typeof closeTradingModeMenu === 'function') closeTradingModeMenu();
  if (typeof closeReportsDropdown === 'function') closeReportsDropdown();

  document.body.classList.toggle('v3-subpage-open', target !== 'terminal');
  document.body.classList.toggle('brief-open', target === 'brief');

  document.querySelectorAll('.v3-ws-tab').forEach(btn => {
    const isAct = btn.dataset.workspace === target;
    btn.classList.toggle('active', isAct);
    btn.setAttribute('aria-selected', isAct ? 'true' : 'false');
  });

  const terminalMain = document.getElementById('workspace-terminal');
  if (terminalMain) {
    terminalMain.style.display = target === 'terminal' ? '' : 'none';
  }

  valid.filter(name => name !== 'terminal').forEach(name => {
    const el = document.getElementById(`workspace-${name}`);
    if (el) el.classList.toggle('active', target === name);
  });

  try {
    localStorage.setItem('aether_v3_workspace', target);
  } catch (_) {}

  if (target === 'terminal') {
    setTimeout(() => {
      try {
        if (typeof triggerAllChartsResize === 'function') triggerAllChartsResize();
        else if (typeof chart !== 'undefined' && chart) chart.resize();
      } catch (_) {}
    }, 50);
  } else if (target === 'brief') {
    loadMarketBrief();
  } else if (target === 'radar') {
    loadV3Radar(false);
  } else if (target === 'risk') {
    loadV3RiskWorkspace();
  } else if (target === 'simulation') {
    loadSimulationWorkspace();
  } else if (target === 'reports') {
    if (subTab) switchReportsSubtab(subTab);
    else loadReportsWorkspace(false);
  } else if (target === 'content') {
    loadV3ContentWorkspace();
  }
}

/* ==================== 1. 选币雷达工作区 ==================== */

function setV3RadarTier(tier, btn) {
  v3RadarTierFilter = tier || 'all';
  document.querySelectorAll('.v3-tier-chip').forEach(el => el.classList.remove('active'));
  if (btn) btn.classList.add('active');
  renderV3Radar();
}

function setV3RadarSetup(setup, btn) {
  v3RadarSetupFilter = setup || 'all';
  document.querySelectorAll('.v3-setup-chip').forEach(el => el.classList.remove('active'));
  if (btn) btn.classList.add('active');
  renderV3Radar();
}

function toggleV3RadarReadyOnly(checked) {
  v3RadarOnlyReady = !!checked;
  renderV3Radar();
}

async function loadV3Radar(force = false) {
  const regimeEl = document.getElementById('v3-regime-banner');
  const gridEl = document.getElementById('v3-radar-grid');
  if (gridEl && (!v3RadarCache || force)) {
    gridEl.innerHTML = '<div class="v3-card v3-muted" style="grid-column:1/-1;text-align:center;padding:32px;">⏳ 正在扫描 BTC 大盘定调与全市场 5 维选币雷达...</div>';
  }
  try {
    const resp = await fetch(`/api/selector/radar?limit=16&force=${force ? 'true' : 'false'}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    v3RadarCache = await resp.json();
    renderV3Radar();
  } catch (err) {
    if (regimeEl) {
      regimeEl.innerHTML = `<span class="v3-pill warn">⚠️ 扫描暂不可用</span><div class="v3-muted">${v3Escape(err.message)}</div><button class="v3-btn sm" onclick="loadV3Radar(true)">重试</button>`;
    }
    if (gridEl) {
      gridEl.innerHTML = `<div class="v3-card v3-muted" style="grid-column:1/-1;text-align:center;padding:28px;">扫描失败: ${v3Escape(err.message)}</div>`;
    }
  }
}

function renderV3Radar() {
  const data = v3RadarCache;
  if (!data) return;
  const regime = data.market_regime || {};
  const regimeEl = document.getElementById('v3-regime-banner');
  if (regimeEl) {
    const rCode = regime.regime || 'UNKNOWN';
    const rPill = rCode === 'BULL_TREND' ? 'bull' : (rCode === 'BEAR_TREND' ? 'bear' : (rCode === 'HIGH_VOL_SHOCK' ? 'warn' : 'info'));
    regimeEl.innerHTML = `
      <div>
        <span class="v3-pill ${rPill}">${v3Escape(regime.label || '大盘状态')}</span>
        <div style="font-size:11px;color:var(--text-2);margin-top:6px;">BTC 现价: <strong>${regime.btc_price || '--'}</strong> · 4H: <strong>${regime.btc_change_4h != null ? (regime.btc_change_4h >= 0 ? '+' : '') + regime.btc_change_4h + '%' : '--'}</strong></div>
      </div>
      <div>
        <div style="font-size:13px;font-weight:600;color:var(--text-0);margin-bottom:3px;">大盘 Regime 定调指引</div>
        <div style="font-size:12px;color:var(--text-1);line-height:1.5;">${v3Escape(regime.summary || '正在等待行情定调')}</div>
      </div>
      <div style="text-align:right;min-width:140px;">
        <div style="font-size:11px;color:var(--text-2);">建议仓位系数</div>
        <div style="font-size:20px;font-weight:800;color:var(--text-0);">${regime.size_multiplier ?? 1.0}x</div>
        <div style="font-size:11px;color:var(--text-2);">${regime.allow_long ? '做多✅' : '做多🔒'} · ${regime.allow_short ? '做空✅' : '做空🔒'}</div>
      </div>
    `;
  }

  const hintEl = document.getElementById('v3-radar-summary-hint');
  if (hintEl && data.summary) {
    const tracked = data.summary.anomaly_tracked_count || 0;
    const sc = data.summary.setup_counts || {};
    const pbCnt = sc.TREND_PULLBACK || 0;
    const osCnt = sc.OVEREXTENDED_SHORT || 0;
    const sqCnt = sc.SQUEEZE_BREAKOUT || 0;
    hintEl.textContent = `2H波段异动追踪 ${tracked} 个 · 回踩 ${pbCnt} / 高位空 ${osCnt} / 突破 ${sqCnt} / 命中 ${data.summary.matched_count || 0}`;
  }

  const gridEl = document.getElementById('v3-radar-grid');
  if (!gridEl) return;
  let items = Array.isArray(data.items) ? data.items : [];
  if (v3RadarTierFilter !== 'all') {
    items = items.filter(it => it.tier === v3RadarTierFilter);
  }
  if (v3RadarSetupFilter !== 'all') {
    items = items.filter(it => it.setup_type === v3RadarSetupFilter);
  }
  if (v3RadarOnlyReady) {
    items = items.filter(it => it.actionable === 'READY');
  }

  if (!items.length) {
    const errMsg = data.error || (data.scan_rejections?.rate_limited ? '行情接口限流冷却中，请稍后点击「刷新雷达」重试。' : (data.scan_rejections?.evaluation_error ? `全市场 ${data.scanned_candidate_count || 0} 个合约评估异常（多为交易所限流或代理超时），请稍后重试。` : ''));
    if (errMsg) {
      gridEl.innerHTML = `<div class="v3-card" style="grid-column:1/-1;text-align:center;padding:32px;border-color:rgba(245,158,11,0.45);color:#fbbf24;">⚠️ ${v3Escape(errMsg)}<div style="margin-top:12px;"><button type="button" class="v3-btn primary sm" onclick="loadV3Radar(true)">🔄 重新扫描全市场</button></div></div>`;
    } else {
      gridEl.innerHTML = `<div class="v3-card v3-muted" style="grid-column:1/-1;text-align:center;padding:36px;">已扫描全市场 ${data.scanned_candidate_count || 0} 个合约，暂无符合当前过滤条件的合约机会（可切换层级或取消“仅看可执行”开关后重试）</div>`;
    }
    return;
  }

  gridEl.innerHTML = items.map(it => {
    const isLong = it.side_en === 'LONG';
    const act = it.actionable || 'WATCH';
    const actCls = act === 'READY' ? 'bull' : (act === 'WATCH' ? 'warn' : 'muted');
    const actText = act === 'READY' ? '✅ 可执行 (READY)' : (act === 'WATCH' ? '👀 观察等待 (WATCH)' : '⛔ 建议回避');
    const chaseCls = it.chase_risk === 'HIGH' ? 'bear' : (it.chase_risk === 'MEDIUM' ? 'warn' : 'bull');
    const chaseText = it.chase_risk === 'HIGH' ? '追高过热' : (it.chase_risk === 'MEDIUM' ? '轻度乖离' : '位置健康');
    const setupLbl = it.setup_label || '📊 多因子共振';
    const setupStage = it.setup_stage || 'SETUP';
    const setupCls = it.setup_type === 'TREND_PULLBACK' ? 'v3-setup-pill pullback' : (it.setup_type === 'OVEREXTENDED_SHORT' ? 'v3-setup-pill overextended' : (it.setup_type === 'SQUEEZE_BREAKOUT' ? 'v3-setup-pill breakout' : 'v3-setup-pill'));
    const stageText = setupStage === 'READY' ? '立即触发' : '蓄势埋伏';
    const setupReason = it.setup_reason || it.entry_zone || it.reason || '';
    const trigLine = it.trigger_price ? `触发参考: ${it.trigger_price}` : '';
    const bd = it.score_breakdown || {};
    const dims = [
      ['大盘', bd.regime_fit ?? 50],
      ['趋势', bd.trend_structure ?? 50],
      ['强弱', bd.relative_strength ?? 50],
      ['位置', bd.entry_quality ?? 50],
      ['资金', bd.flow_smart_money ?? 50],
    ];
    return `
      <div class="v3-radar-card">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
          <div>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <strong style="font-size:16px;color:var(--text-0);">${v3Escape(it.symbol)}</strong>
              <span class="v3-pill ${isLong ? 'bull' : 'bear'}">${isLong ? '做多 LONG' : '做空 SHORT'}</span>
              <span class="v3-pill muted">${v3Escape(it.tier_label || it.tier || '')}</span>
            </div>
            <div style="font-size:12px;color:var(--text-2);margin-top:4px;">
              现价 <strong>${it.price}</strong> · 24H <strong>${it.change_24h >= 0 ? '+' : ''}${it.change_24h}%</strong> · 相对BTC <strong>${it.rs_vs_btc >= 0 ? '+' : ''}${it.rs_vs_btc ?? 0}%</strong> (${v3Escape(it.rs_label || '--')})
            </div>
          </div>
          <div style="text-align:right;">
            <div style="font-size:22px;font-weight:800;color:${act === 'READY' ? '#10b981' : '#f59e0b'};">${it.selection_score ?? '--'}</div>
            <div style="font-size:10px;color:var(--text-2);">五维总分</div>
          </div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
          <span class="${setupCls}">${v3Escape(setupLbl)} · ${stageText}</span>
          <span class="v3-pill ${actCls}">${actText}</span>
          <span class="v3-pill ${chaseCls}">防追高: ${chaseText}</span>
        </div>
        <div class="v3-dim-bars">
          ${dims.map(([lbl, val]) => `
            <div class="v3-dim-item">
              <div style="display:flex;justify-content:space-between;"><span>${lbl}</span><strong>${Math.round(val)}</strong></div>
              <div class="v3-dim-track"><div class="v3-dim-fill" style="width:${Math.min(100, Math.max(0, val))}%"></div></div>
            </div>
          `).join('')}
        </div>
        <div class="v3-levels-row">
          <div><div class="v3-muted">1R 止损</div><strong style="color:#ef4444">${it.sl ?? '--'}</strong></div>
          <div><div class="v3-muted">TP1 (1.5R)</div><strong style="color:#10b981">${it.tp1 ?? '--'}</strong></div>
          <div><div class="v3-muted">建议杠杆</div><strong>${it.leverage ?? '--'}x</strong></div>
          <div><div class="v3-muted">1R 风险</div><strong>${it.risk_u ?? '--'}U</strong></div>
        </div>
        <div style="font-size:11.5px;color:var(--text-1);line-height:1.45;">
          ${v3Escape(setupReason)}${trigLine ? ` <span style="color:var(--blue);font-family:'JetBrains Mono',monospace;">(${v3Escape(trigLine)})</span>` : ''}
        </div>
        <div style="display:flex;gap:8px;margin-top:auto;">
          <button class="v3-btn sm" style="flex:1;" onclick="v3JumpToChart('${v3Escape(it.symbol)}')">📈 看盘</button>
          <button class="v3-btn sm" style="flex:1;" onclick="v3OpenLimitFromRadar('${v3Escape(it.symbol)}','${v3Escape(it.side_en)}',${Number(it.trigger_price || 0)},${Number(it.sl || 0)},${Number(it.tp1 || 0)})">📌 AI挂单</button>
          <button class="v3-btn sm primary" style="flex:1;" onclick="v3OpenQuickOrderFromRadar('${v3Escape(it.symbol)}','${v3Escape(it.side_en)}',${Number(it.sl || 0)},${Number(it.tp1 || 0)},${Number(it.leverage || 5)},${Number(it.margin || 20)})">⚡ 开单</button>
        </div>
      </div>
    `;
  }).join('');
}

function v3JumpToChart(symbol) {
  switchWorkspace('terminal');
  if (typeof selectSymbolAndShow === 'function') {
    selectSymbolAndShow(symbol);
  }
}

function v3OpenLimitFromRadar(symbol, side, triggerPrice, sl, tp) {
  switchWorkspace('terminal');
  if (typeof window.simplePickOpportunityLimit === 'function') {
    window.simplePickOpportunityLimit(symbol, side, triggerPrice, sl, tp);
  }
}

function v3OpenQuickOrderFromRadar(symbol, side, sl, tp, lev, margin) {
  switchWorkspace('terminal');
  if (typeof openQuickOrderModal === 'function') {
    openQuickOrderModal(symbol, side, lev || null, margin || null, sl || null, tp || null);
  }
}

/* ==================== 2. 仓位与风控工作区 ==================== */

async function loadV3RiskWorkspace() {
  try {
    const resp = await fetch('/api/risk/portfolio_heat');
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    renderV3RiskDashboard(data);
  } catch (err) {
    const box = document.getElementById('v3-heat-positions');
    if (box) box.innerHTML = `<div class="v3-muted">风控状态加载失败: ${v3Escape(err.message)}</div>`;
  }
  if (typeof loadV3HybridControl === 'function') {
    loadV3HybridControl();
  }
}

function renderV3RiskDashboard(data) {
  const activePreset = data.preset || 'balanced';
  document.querySelectorAll('.v3-preset-card').forEach(card => {
    card.classList.toggle('active', card.dataset.preset === activePreset);
  });

  const setVal = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
  setVal('v3-risk-heat-pct', `${data.total_heat_pct ?? 0}% / ${data.max_heat_pct ?? 4}%`);
  setVal('v3-risk-heat-rem', `${data.remaining_heat_u ?? 0} U`);
  setVal('v3-risk-net-exp', `${data.net_exposure_multiple ?? 0}x`);
  setVal('v3-risk-dir-cnt', `多 ${data.long_count ?? 0} / 空 ${data.short_count ?? 0}`);

  const bar = document.getElementById('v3-heat-bar-fill');
  if (bar) {
    const pct = Math.min(100, Math.max(0, Number(data.heat_utilization_pct || 0)));
    bar.style.width = `${pct}%`;
    bar.style.background = pct >= 85 ? '#ef4444' : (pct >= 60 ? '#f59e0b' : '#10b981');
  }

  const posBox = document.getElementById('v3-heat-positions');
  if (posBox) {
    const rows = data.positions_risk || [];
    if (!rows.length) {
      posBox.innerHTML = '<div class="v3-muted" style="padding:18px;text-align:center;">当前无活跃持仓，组合止损热力为 0%，风控状态健康。</div>';
    } else {
      posBox.innerHTML = rows.map(p => `
        <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-bottom:1px solid var(--border);font-size:12px;">
          <div>
            <strong>${v3Escape(p.symbol)}</strong>
            <span class="v3-pill ${p.side === 'LONG' ? 'bull' : 'bear'}" style="margin-left:4px;">${p.side}</span>
            <span class="v3-pill ${p.has_stop_protection ? 'bull' : 'bear'}" style="margin-left:4px;">${p.has_stop_protection ? '有止损保护' : '无止损裸奔'}</span>
          </div>
          <div style="text-align:right;">
            <strong>${p.risk_u} U (${p.risk_pct}%)</strong>
            <div class="v3-muted">名义 ${p.notional}U · 止损距 ${p.stop_dist_pct}%</div>
          </div>
        </div>
      `).join('');
    }
  }
}

async function applyV3RiskPreset(presetName) {
  const statusEl = document.getElementById('v3-preset-status');
  if (statusEl) statusEl.textContent = '⏳ 正在切换预设...';
  try {
    const resp = await fetch('/api/risk/apply_preset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ preset: presetName }),
    });
    const data = await resp.json();
    if (!data.ok) throw new Error(data.error || '切换失败');
    if (statusEl) statusEl.textContent = `✅ ${data.message}`;
    await loadV3RiskWorkspace();
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ ${err.message}`;
  }
}

async function runV3RiskCalc() {
  const sym = (document.getElementById('v3-calc-symbol')?.value || 'BTCUSDT').trim().toUpperCase();
  const side = document.getElementById('v3-calc-side')?.value || 'LONG';
  const entry = parseFloat(document.getElementById('v3-calc-entry')?.value || 0);
  const stop = parseFloat(document.getElementById('v3-calc-stop')?.value || 0);
  const riskPct = parseFloat(document.getElementById('v3-calc-risk')?.value || 1.25);
  const resBox = document.getElementById('v3-calc-result');
  if (!entry || !stop) {
    if (resBox) resBox.innerHTML = '<div class="v3-muted">请输入有效的入场价与止损价以测算 R 仓位。</div>';
    return;
  }
  try {
    const resp = await fetch('/api/risk/calc_plan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol: sym, side, entry_price: entry, stop_price: stop, risk_pct: riskPct }),
    });
    const plan = await resp.json();
    if (!resBox) return;
    resBox.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
        <span class="v3-pill ${plan.allowed ? 'bull' : 'bear'}">${plan.allowed ? '✅ 校验通过' : '⛔ 被组合风控拦截'}</span>
        <span class="v3-muted">${v3Escape(plan.reason || '')}</span>
      </div>
      <div class="v3-levels-row" style="grid-template-columns:repeat(3,1fr);">
        <div><div class="v3-muted">建议杠杆</div><strong>${plan.leverage}x (安全比 ${plan.liq_safety_ratio}x)</strong></div>
        <div><div class="v3-muted">所需保证金</div><strong>${plan.margin} U</strong></div>
        <div><div class="v3-muted">1R 止损额</div><strong style="color:#ef4444">${plan.risk_u} U (${plan.risk_pct}%)</strong></div>
        <div><div class="v3-muted">1R 保本触发</div><strong>${plan.breakeven_trigger}</strong></div>
        <div><div class="v3-muted">TP1 (1.5R)</div><strong style="color:#10b981">${plan.tp1}</strong></div>
        <div><div class="v3-muted">TP2 (2.5R)</div><strong style="color:#10b981">${plan.tp2}</strong></div>
      </div>
      <div style="margin-top:10px;display:flex;justify-content:flex-end;">
        <button class="v3-btn sm primary" onclick="v3OpenQuickOrderFromRadar('${v3Escape(sym)}','${v3Escape(side)}',${Number(plan.sl || 0)},${Number(plan.tp1 || 0)},${Number(plan.leverage || 5)},${Number(plan.margin || 20)})">⚡ 带入此计划开单</button>
      </div>
    `;
  } catch (err) {
    if (resBox) resBox.innerHTML = `<div class="v3-muted">测算异常: ${v3Escape(err.message)}</div>`;
  }
}

/* ==================== 3. 闪电开仓弹窗 R 风险模式联动 ==================== */

function setQuickOrderSizingMode(mode) {
  v3QuickOrderSizingMode = mode === 'risk' ? 'risk' : 'margin';
  const mBtn = document.getElementById('qo-mode-margin');
  const rBtn = document.getElementById('qo-mode-risk');
  const rPanel = document.getElementById('qo-risk-pills-row');
  if (mBtn) mBtn.classList.toggle('active', v3QuickOrderSizingMode === 'margin');
  if (rBtn) rBtn.classList.toggle('active', v3QuickOrderSizingMode === 'risk');
  if (rPanel) rPanel.style.display = v3QuickOrderSizingMode === 'risk' ? 'flex' : 'none';
}

async function applyQuickOrderRiskPct(riskPct) {
  setQuickOrderSizingMode('risk');
  const price = typeof currentQuickOrder !== 'undefined' ? Number(currentQuickOrder.price || 0) : 0;
  const slInput = document.getElementById('qo-sl-input');
  const sl = slInput ? parseFloat(slInput.value) : 0;
  const sym = typeof currentQuickOrder !== 'undefined' ? currentQuickOrder.symbol : 'BTCUSDT';
  const side = typeof currentQuickOrder !== 'undefined' ? currentQuickOrder.side : 'LONG';
  if (!price || !sl) {
    const errEl = document.getElementById('qo-error-msg');
    if (errEl) {
      errEl.textContent = '按风险定仓 (R 模式) 需要先填写有效止损价 (SL)';
      errEl.style.display = 'block';
    }
    return;
  }
  try {
    const resp = await fetch('/api/risk/calc_plan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol: sym, side, entry_price: price, stop_price: sl, risk_pct: riskPct }),
    });
    const plan = await resp.json();
    if (plan && plan.ok && plan.margin > 0) {
      if (typeof setQuickOrderLeverage === 'function') setQuickOrderLeverage(plan.leverage, false);
      if (typeof setQuickOrderMargin === 'function') setQuickOrderMargin(plan.margin, true);
      const errEl = document.getElementById('qo-error-msg');
      if (errEl) errEl.style.display = 'none';
    }
  } catch (_) {}
}

/* ==================== 4. 内容运营与观点兑现追踪工作区 ==================== */

async function loadV3ContentWorkspace() {
  await Promise.all([refreshV3TrackerSummary(false), populateV3ContentSymbols()]);
}

async function populateV3ContentSymbols() {
  const sel = document.getElementById('v3-content-symbol');
  if (!sel) return;
  const mainSel = document.getElementById('symbol-select');
  if (mainSel && mainSel.options.length > 0 && sel.options.length <= 1) {
    sel.innerHTML = Array.from(mainSel.options)
      .map(o => `<option value="${v3Escape(o.value)}">${v3Escape(o.textContent)}</option>`)
      .join('');
  }
}

async function refreshV3TrackerSummary(runLiveRefresh = false) {
  try {
    const url = runLiveRefresh ? '/api/square/tracker/refresh' : '/api/square/tracker/summary';
    const resp = await fetch(url, { method: runLiveRefresh ? 'POST' : 'GET' });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    renderV3TrackerSummary(data);
  } catch (err) {
    const list = document.getElementById('v3-tracker-list');
    if (list) list.innerHTML = `<div class="v3-muted">加载观点账本失败: ${v3Escape(err.message)}</div>`;
  }
}

function renderV3TrackerSummary(data) {
  const setVal = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
  setVal('v3-tr-winrate', `${data.win_rate_pct ?? 0}%`);
  setVal('v3-tr-total-r', `${(data.total_realized_r ?? 0) >= 0 ? '+' : ''}${data.total_realized_r ?? 0} R`);
  setVal('v3-tr-active', `${data.active_count ?? 0}`);
  setVal('v3-tr-pending', `${(data.pending_followup_posts || []).length}`);

  const list = document.getElementById('v3-tracker-list');
  if (!list) return;
  const posts = data.tracked_posts || [];
  if (!posts.length) {
    list.innerHTML = '<div class="v3-muted" style="padding:24px;text-align:center;">暂无带点位追踪的发布记录。在右侧生成含入场/止损/止盈的研报并发布后，系统将自动追踪实盘兑现结果。</div>';
    return;
  }

  list.innerHTML = posts.map(p => {
    const st = p.tracking_status || 'UNTRACKED';
    const badgeCls = st.includes('TP') ? 'bull' : (st === 'SL_HIT' ? 'bear' : (st === 'ACTIVE' ? 'info' : 'muted'));
    const canFollowup = ['TP1_HIT', 'TP2_HIT', 'SL_HIT', 'EXPIRED'].includes(st) && !p.followup_post_id;
    return `
      <div class="v3-track-item">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <div>
            <strong>${v3Escape(p.symbol || 'BTCUSDT')}</strong>
            <span class="v3-pill ${p.direction === 'SHORT' ? 'bear' : 'bull'}" style="margin-left:4px;">${p.direction || 'LONG'}</span>
            <span class="v3-pill ${badgeCls}" style="margin-left:4px;">${v3Escape(st)}</span>
          </div>
          <strong style="color:${Number(p.realized_r || 0) >= 0 ? '#10b981' : '#ef4444'}">${p.realized_r != null ? (p.realized_r >= 0 ? '+' : '') + p.realized_r + 'R' : '--'}</strong>
        </div>
        <div style="font-size:12px;font-weight:600;color:var(--text-0);">${v3Escape(p.title || '(无标题短帖)')}</div>
        <div class="v3-muted">入场 ${p.entry_price ?? '--'} · SL ${p.sl ?? '--'} · TP1 ${p.tp1 ?? '--'} · 发布于 ${v3Escape(p.date || '')}</div>
        ${canFollowup ? `<div style="display:flex;justify-content:flex-end;margin-top:4px;"><button class="v3-btn sm primary" onclick="generateV3Followup('${v3Escape(p.id)}')">🔁 一键生成战绩复盘连载</button></div>` : ''}
      </div>
    `;
  }).join('');
}

async function generateV3ContentDraft() {
  const columnType = document.getElementById('v3-content-column')?.value || 'setup_deep_dive';
  const symbol = document.getElementById('v3-content-symbol')?.value || 'BTCUSDT';
  const statusEl = document.getElementById('v3-content-status');
  if (statusEl) statusEl.textContent = '⏳ 正在结合实时行情与结构位生成栏目化稿件...';

  try {
    const candResp = await fetch(`/api/blog/candidates?source=symbol&symbol=${encodeURIComponent(symbol)}&limit=1`);
    const candData = await candResp.json();
    const items = candData.items || [];
    if (!items.length) throw new Error('暂未获取到该标的实时盘口数据');

    const aiResp = await fetch('/api/blog/ai_generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items, column_type: columnType, platform: 'binance_square' }),
    });
    const aiData = await aiResp.json();
    if (!aiData.ok || !aiData.data) throw new Error(aiData.error || 'AI 写作失败');

    v3CurrentContentDraft = {
      ...aiData.data,
      symbol: items[0].symbol,
      entry_price: items[0].price,
      sl: items[0].sl,
      tp1: items[0].tp1,
      tp2: items[0].tp2,
      direction: items[0].side_en || 'LONG',
      column_type: columnType,
      parent_post_id: null,
    };
    applyV3DraftToEditor(v3CurrentContentDraft);
    if (statusEl) statusEl.textContent = `✅ 已生成「${columnType}」草稿与 3 组 A/B 标题`;
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ ${err.message}`;
  }
}

async function generateV3Followup(postId) {
  const statusEl = document.getElementById('v3-content-status');
  if (statusEl) statusEl.textContent = '⏳ 正在核对实盘兑现战绩并生成复盘连载...';
  try {
    const resp = await fetch('/api/square/followup/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ post_id: postId }),
    });
    const data = await resp.json();
    if (!data.ok || !data.data) throw new Error(data.error || '生成失败');
    v3CurrentContentDraft = { ...data.data, column_type: 'review_followup', parent_post_id: postId };
    applyV3DraftToEditor(v3CurrentContentDraft);
    if (statusEl) statusEl.textContent = '✅ 复盘连载草稿已生成，可直接校对发布';
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ ${err.message}`;
  }
}

function applyV3DraftToEditor(draft) {
  const tEl = document.getElementById('v3-draft-title');
  const bEl = document.getElementById('v3-draft-body');
  const gEl = document.getElementById('v3-draft-tags');
  const hEl = document.getElementById('v3-draft-hook');
  const candsEl = document.getElementById('v3-title-candidates');
  if (tEl) tEl.value = draft.title || '';
  if (bEl) bEl.value = draft.body || '';
  if (gEl) gEl.value = draft.tags || '#币安广场 #量化交易';
  if (hEl) hEl.value = draft.engagement_hook || '';
  if (candsEl) {
    const cands = Array.isArray(draft.title_candidates) ? draft.title_candidates : [];
    candsEl.innerHTML = cands.map(c =>
      `<button type="button" class="v3-title-cand-btn" onclick="document.getElementById('v3-draft-title').value=this.dataset.t" data-t="${v3Escape(c)}">📌 备选标题: ${v3Escape(c)}</button>`
    ).join('');
  }
}

async function publishV3Draft() {
  const statusEl = document.getElementById('v3-content-status');
  const title = document.getElementById('v3-draft-title')?.value || '';
  const body = document.getElementById('v3-draft-body')?.value || '';
  const tags = document.getElementById('v3-draft-tags')?.value || '';
  const hook = document.getElementById('v3-draft-hook')?.value || '';
  const fullBody = hook && !body.includes(hook) ? `${body}\n\n💬 ${hook}` : body;
  if (!body.trim()) {
    if (statusEl) statusEl.textContent = '⚠️ 正文不能为空';
    return;
  }
  if (statusEl) statusEl.textContent = '⏳ 正在发布至币安广场并锚定追踪点位...';
  try {
    const draft = v3CurrentContentDraft || {};
    const resp = await fetch('/api/square/publish', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title,
        body: fullBody,
        tags,
        symbol: draft.symbol || (document.getElementById('v3-content-symbol')?.value || 'BTCUSDT'),
        sentiment: draft.sentiment || (draft.direction === 'SHORT' ? 'BEARISH' : 'BULLISH'),
        column_type: draft.column_type || (document.getElementById('v3-content-column')?.value || 'setup_deep_dive'),
        entry_price: draft.entry_price || null,
        sl: draft.sl || null,
        tp1: draft.tp1 || null,
        tp2: draft.tp2 || null,
        direction: draft.direction || 'LONG',
        parent_post_id: draft.parent_post_id || null,
      }),
    });
    const res = await resp.json();
    if (!res.ok) throw new Error(res.error || '发布失败');
    if (statusEl) statusEl.textContent = `✅ 发布成功（ID: ${res.id || '--'}），观点已纳入追踪账本`;
    await refreshV3TrackerSummary(false);
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ ${err.message}`;
  }
}

document.addEventListener('DOMContentLoaded', () => {
  document.body.classList.add('v3-compact-terminal');
  try {
    const savedWs = localStorage.getItem('aether_v3_workspace');
    if (!location.hash && savedWs && savedWs !== 'terminal') {
      switchWorkspace(savedWs);
    }
  } catch (_) {}
});

/* ==================== 5. 三模式混合控制 + 审批队列 + 主力出货雷达 ==================== */

function openHybridApprovalsPanel() {
  switchWorkspace('risk');
  setTimeout(() => {
    const panel = document.getElementById('v3-approvals-panel');
    if (panel && typeof panel.scrollIntoView === 'function') {
      panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, 60);
}

function syncV3HybridControlFromWS(d) {
  if (!d || typeof d !== 'object') return;
  if (Array.isArray(d.pending_approvals)) {
    renderApprovalQueue(d.pending_approvals);
  }
  if (d.hybrid_control && typeof d.hybrid_control === 'object') {
    renderHybridControlModes(d.hybrid_control);
  }
  if (d.distribution_radar && typeof d.distribution_radar === 'object') {
    renderDistributionRadarList(d.distribution_radar);
  }
}

async function loadV3HybridControl() {
  try {
    const [cfgResp, aprResp, radResp, notifResp] = await Promise.all([
      fetch('/api/hybrid_control/config'),
      fetch('/api/approvals'),
      fetch('/api/distribution_radar'),
      fetch('/api/notifications/config'),
    ]);
    if (cfgResp.ok) {
      renderHybridControlModes(await cfgResp.json());
    }
    if (aprResp.ok) {
      const apr = await aprResp.json();
      renderApprovalQueue(apr.pending || []);
    }
    if (radResp.ok) {
      const rad = await radResp.json();
      renderDistributionRadarList(rad.reports || {});
    }
    if (notifResp.ok) {
      const notifData = await notifResp.json();
      renderNotificationConfig(notifData.notifications || {});
    }
  } catch (_) {}
}

function renderHybridControlModes(cfg) {
  const modes = (cfg && cfg.action_modes) || {};
  document.querySelectorAll('.v3-mode-btn').forEach(btn => {
    const act = btn.dataset.action;
    const mode = btn.dataset.mode;
    btn.classList.toggle('active', Boolean(act && modes[act] === mode));
  });
}

async function setHybridActionMode(action, mode) {
  const statusEl = document.getElementById('v3-hybrid-mode-status');
  if (statusEl) statusEl.textContent = '⏳ 正在同步模式配置...';
  try {
    const resp = await fetch('/api/hybrid_control/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: true, action_modes: { [action]: mode } }),
    });
    const data = await resp.json();
    if (data && data.hybrid_control) {
      renderHybridControlModes(data.hybrid_control);
    }
    if (statusEl) statusEl.textContent = '✅ 三模式配置已实时生效（止损规则兜底锁定）';
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ 切换失败: ${v3Escape(err.message)}`;
  }
}

function _v3TrafficLabel(report) {
  const level = (report && report.level) || 'healthy';
  if (level === 'danger') return { cls: 'red', text: `🔴 高危出货 ${report.score ?? 0}分` };
  if (level === 'warning') return { cls: 'yellow', text: `🟡 派发预警 ${report.score ?? 0}分` };
  return { cls: 'green', text: `🟢 筹码健康 ${report.score ?? 0}分` };
}

function renderApprovalQueue(pending) {
  const items = Array.isArray(pending) ? pending : [];
  const countEl = document.getElementById('hybrid-approval-count');
  const badgeBtn = document.getElementById('hybrid-approval-badge');
  const panelBadge = document.getElementById('v3-approvals-badge');
  if (countEl) countEl.textContent = String(items.length);
  if (badgeBtn) badgeBtn.classList.toggle('has-pending', items.length > 0);
  if (panelBadge) panelBadge.textContent = `${items.length} 待审`;

  const listEl = document.getElementById('v3-approvals-list');
  if (!listEl) return;
  if (!items.length) {
    listEl.innerHTML = '<div class="v3-muted" style="padding:20px;text-align:center;">暂无待人工确认的开仓或加仓请求。</div>';
    return;
  }

  const actionCn = { open: '新开仓', scale_in: '加仓', scale_out: '减仓' };
  listEl.innerHTML = items.map(it => {
    const id = v3Escape(it.approval_id || '');
    const sym = v3Escape(it.symbol || '');
    const act = actionCn[it.action] || v3Escape(it.action || 'open');
    const isLong = it.side === 'LONG';
    const vol = it.volatility_tier || {};
    const dist = it.distribution_report || {};
    const tl = _v3TrafficLabel(dist);
    const remain = it.remaining_sec != null ? `${it.remaining_sec}s` : '--';
    const reasons = Array.isArray(it.rule_reasons) ? it.rule_reasons.filter(Boolean).map(v3Escape).join(' · ') : '';
    const summary = dist.human_summary ? v3Escape(dist.human_summary) : '';

    return `
      <div class="v3-approval-card" data-approval-id="${id}">
        <div class="v3-approval-head">
          <div>
            <strong style="font-size:14px;color:var(--text-0);">${sym}</strong>
            <span class="v3-pill ${isLong ? 'bull' : 'bear'}" style="margin-left:4px;">${act} · ${isLong ? '做多' : '做空'}</span>
            <span class="v3-pill info" style="margin-left:4px;">${v3Escape(vol.label || '常规波动')}</span>
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            <span class="v3-traffic-pill ${tl.cls}">${tl.text}</span>
            <span class="v3-muted">⏳ ${remain}</span>
          </div>
        </div>
        <div class="v3-approval-meta">
          <div><span class="v3-muted">信号价:</span> <strong>${it.signal_price ?? '--'}</strong></div>
          <div><span class="v3-muted">建议保证金:</span> <strong>${it.suggested_margin_u ?? '--'} U</strong></div>
          <div><span class="v3-muted">受控杠杆:</span> <strong>${it.suggested_leverage ?? '--'}x</strong></div>
        </div>
        ${reasons ? `<div class="v3-muted">📐 规则依据：${reasons}</div>` : ''}
        ${summary ? `<div class="v3-muted">🚨 主力诊断：${summary}</div>` : ''}
        <div class="v3-approval-actions">
          <button type="button" class="v3-btn sm primary" onclick="approveHybridItem('${id}', 1.0)">✅ 100% 批准</button>
          <button type="button" class="v3-btn sm" onclick="approveHybridItem('${id}', 0.75)">75% 批准</button>
          <button type="button" class="v3-btn sm" onclick="approveHybridItem('${id}', 0.5)">50% 轻仓批</button>
          <button type="button" class="v3-btn sm" onclick="rejectHybridItem('${id}', 0)">❌ 拒绝</button>
          <button type="button" class="v3-btn sm" onclick="rejectHybridItem('${id}', 1800)">🔇 拒绝并冷却30m</button>
        </div>
      </div>
    `;
  }).join('');
}

async function approveHybridItem(approvalId, sizeRatio = 1.0) {
  const fb = document.getElementById('v3-approvals-feedback');
  if (fb) fb.textContent = '⏳ 正在校验实时盘口漂移与硬风控门禁...';
  try {
    const resp = await fetch(`/api/approvals/${encodeURIComponent(approvalId)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ size_ratio: sizeRatio }),
    });
    const res = await resp.json();
    if (!res.ok) {
      if (fb) fb.textContent = `⚠️ 未执行：${res.error || res.status || '校验未通过'}`;
    } else {
      if (fb) fb.textContent = `✅ 已批准执行（${Math.round((res.approval?.approved_size_ratio || sizeRatio) * 100)}% 仓位），保护单已同步校验`;
    }
    await loadV3HybridControl();
  } catch (err) {
    if (fb) fb.textContent = `❌ 审批请求失败: ${v3Escape(err.message)}`;
  }
}

async function rejectHybridItem(approvalId, cooldownSec = 0) {
  const fb = document.getElementById('v3-approvals-feedback');
  try {
    const resp = await fetch(`/api/approvals/${encodeURIComponent(approvalId)}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason: '人工审慎拒绝', cooldown_sec: cooldownSec }),
    });
    const res = await resp.json();
    if (fb) {
      fb.textContent = res.ok
        ? (cooldownSec > 0 ? `🔇 已拒绝并冷却该标的 ${Math.round(cooldownSec / 60)} 分钟` : '✅ 已拒绝该请求')
        : `⚠️ ${res.error || '操作失败'}`;
    }
    await loadV3HybridControl();
  } catch (err) {
    if (fb) fb.textContent = `❌ 拒绝失败: ${v3Escape(err.message)}`;
  }
}

function renderDistributionRadarList(reportsMap) {
  const listEl = document.getElementById('v3-distribution-radar-list');
  if (!listEl) return;
  const entries = Object.entries(reportsMap || {});
  if (!entries.length) {
    listEl.innerHTML = '<div class="v3-muted" style="padding:14px;text-align:center;">等待信号或持仓扫描后展示各标的筹码健康度。</div>';
    return;
  }
  entries.sort((a, b) => Number(b[1]?.score || 0) - Number(a[1]?.score || 0));
  listEl.innerHTML = entries.map(([sym, rep]) => {
    const tl = _v3TrafficLabel(rep);
    return `
      <div class="v3-radar-item">
        <div class="v3-radar-head">
          <div>
            <strong>${v3Escape(sym)}</strong>
            <span class="v3-muted" style="margin-left:6px;">方向视角: ${v3Escape(rep.side || 'LONG')}</span>
          </div>
          <span class="v3-traffic-pill ${tl.cls}">${tl.text}</span>
        </div>
        <div style="font-size:12px;color:var(--text-1);line-height:1.5;">${v3Escape(rep.human_summary || '')}</div>
      </div>
    `;
  }).join('');
}

async function submitOnchainAlert() {
  const sym = (document.getElementById('v3-onchain-symbol')?.value || '').trim().toUpperCase();
  const type = document.getElementById('v3-onchain-type')?.value || 'exchange_inflow';
  const severity = document.getElementById('v3-onchain-severity')?.value || 'high';
  const summary = (document.getElementById('v3-onchain-summary')?.value || '').trim();
  if (!sym) return;
  try {
    const resp = await fetch('/api/distribution_radar/onchain_alert', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        symbol: sym,
        type,
        severity,
        summary: summary || `${sym} 监测到链上大额转入交易所异动`,
      }),
    });
    if (resp.ok) {
      const sumInput = document.getElementById('v3-onchain-summary');
      if (sumInput) sumInput.value = '';
      await loadV3HybridControl();
    }
  } catch (_) {}
}

/* ==================== 6. 模拟实盘独立工作区控制器 ==================== */

async function loadSimulationWorkspace() {
  const mode = typeof currentTradingMode !== 'undefined' ? currentTradingMode : 'READONLY';
  if (typeof applyTradingModeUI === 'function') {
    applyTradingModeUI(mode);
  }
  const balTxt = document.getElementById('s-balance')?.textContent || '--';
  const upnlTxt = document.getElementById('s-upnl')?.textContent || '--';
  const heroBal = document.getElementById('sim-ws-balance');
  if (heroBal) heroBal.textContent = `${balTxt} / ${upnlTxt}`;

  const autoBadge = document.getElementById('auto-badge');
  const kpiAuto = document.getElementById('sim-kpi-auto');
  if (kpiAuto && autoBadge) {
    kpiAuto.textContent = autoBadge.classList.contains('on') ? '已开启' : '已关闭';
  }

  const listEl = document.getElementById('sim-recent-trades-box');
  try {
    const resp = await fetch('/api/daily_report?sync=false&force=false');
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const rpt = await resp.json();
    const summary = rpt.summary || {};
    const records = Array.isArray(rpt.records) ? rpt.records : [];
    const netPnl = Number(summary.net_pnl ?? summary.total_pnl ?? 0);

    const kpiTrades = document.getElementById('sim-kpi-trades');
    const kpiPnl = document.getElementById('sim-kpi-pnl');
    if (kpiTrades) kpiTrades.textContent = String(records.length);
    if (kpiPnl) {
      kpiPnl.textContent = `${netPnl >= 0 ? '+' : ''}${netPnl.toFixed(2)} U`;
      kpiPnl.style.color = netPnl >= 0 ? 'var(--green)' : 'var(--red)';
    }

    if (listEl) {
      if (!records.length) {
        listEl.innerHTML = '<div class="v3-muted" style="padding:18px;text-align:center;">今日暂无成交记录。可先切换至「📝 模拟实盘 (PAPER)」并在看盘页试用下单。</div>';
      } else {
        listEl.innerHTML = records.slice(0, 6).map(r => `
          <div class="v3-sim-check-item">
            <div>
              <strong>${v3Escape(r.symbol || '--')} · ${v3Escape(r.type || '--')}</strong>
              <div class="v3-muted">${v3Escape(r.time || '--')} · 方向 ${v3Escape(r.side || '--')} · 数量 ${v3Escape(r.qty ?? '--')}</div>
            </div>
            <span class="v3-pill info">${v3Escape(r.reason || '常规执行')}</span>
          </div>
        `).join('');
      }
    }
  } catch (err) {
    if (listEl) {
      listEl.innerHTML = `<div class="v3-muted" style="padding:18px;text-align:center;">暂未能加载成交摘要: ${v3Escape(err.message)}</div>`;
    }
  }
}

/* ==================== 7. 复盘与研报独立工作台控制器 ==================== */

let v3ActiveReportsSubtab = 'daily';

function switchReportsSubtab(subName) {
  const valid = ['daily', 'habits', 'evolution'];
  const target = valid.includes(subName) ? subName : 'daily';
  v3ActiveReportsSubtab = target;

  document.querySelectorAll('.v3-subtab[data-rep-sub]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.repSub === target);
  });
  valid.forEach(name => {
    const pane = document.getElementById(`v3-rep-pane-${name}`);
    if (pane) {
      pane.style.display = name === target ? 'block' : 'none';
      pane.classList.toggle('active', name === target);
    }
  });

  if (target === 'daily') {
    loadReportsWorkspace(false);
  } else if (target === 'habits') {
    loadReportsHabitsPane();
  } else if (target === 'evolution') {
    loadReportsEvolutionCandidates();
  }
}

async function loadReportsWorkspace(forceSync = false) {
  const tbody = document.getElementById('rep-records-tbody');
  const summaryEl = document.getElementById('rep-ai-summary');
  const syncPill = document.getElementById('rep-sync-pill');
  if (syncPill) syncPill.textContent = forceSync ? '⏳ 正在同步交易所流水...' : '⏳ 正在加载战报...';

  try {
    const resp = await fetch(`/api/daily_report?sync=true&force=${forceSync ? 'true' : 'false'}`);
    const report = await resp.json();
    if (!resp.ok || report.error) throw new Error(report.error || `HTTP ${resp.status}`);

    const summary = report.summary || {};
    const netPnl = Number(summary.net_pnl ?? summary.total_pnl ?? 0);
    const bySource = report.by_source || {};
    const records = Array.isArray(report.records) ? report.records : [];

    const datePill = document.getElementById('rep-date-pill');
    if (datePill) datePill.textContent = report.date || new Date().toISOString().slice(0, 10);
    if (syncPill) syncPill.textContent = report.sync?.success ? '✅ 已同步最新账户成交' : 'ℹ️ 本地缓存战报';

    const kpiPnl = document.getElementById('rep-kpi-netpnl');
    if (kpiPnl) {
      kpiPnl.textContent = `${netPnl >= 0 ? '+' : ''}${netPnl.toFixed(4)} U`;
      kpiPnl.style.color = netPnl >= 0 ? 'var(--green)' : 'var(--red)';
    }
    const kpiWr = document.getElementById('rep-kpi-winrate');
    if (kpiWr) kpiWr.textContent = `${summary.win_rate ?? '--'}%`;

    const botNet = Number(bySource.bot?.net_pnl || 0);
    const extNet = Number(bySource.external?.net_pnl || 0);
    const kpiBot = document.getElementById('rep-kpi-bot');
    const kpiExt = document.getElementById('rep-kpi-ext');
    if (kpiBot) kpiBot.textContent = `${botNet >= 0 ? '+' : ''}${botNet.toFixed(2)} U (${bySource.bot?.close_count || 0}笔)`;
    if (kpiExt) kpiExt.textContent = `${extNet >= 0 ? '+' : ''}${extNet.toFixed(2)} U (${bySource.external?.close_count || 0}笔)`;

    const cntEl = document.getElementById('rep-records-count');
    if (cntEl) cntEl.textContent = `${records.length} 条记录`;

    if (tbody) {
      if (!records.length) {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;padding:24px;color:var(--text-2);">今日暂无已归档成交或平仓记录。</td></tr>';
      } else {
        tbody.innerHTML = records.map(r => `
          <tr>
            <td>${v3Escape(r.time || '--')}</td>
            <td>${v3Escape(r.type || '--')}</td>
            <td><strong>${v3Escape(r.symbol || '--')}</strong></td>
            <td>${v3Escape(r.side || '--')}</td>
            <td class="font-mono">${v3Escape(r.qty ?? '--')}</td>
            <td>${v3Escape(r.reason || '--')}</td>
          </tr>
        `).join('');
      }
    }
    if (summaryEl) {
      summaryEl.textContent = report.ai_summary || '暂无 AI 复盘总结（产生今日交易后将自动生成结构化复盘点评）。';
    }
  } catch (err) {
    if (syncPill) syncPill.textContent = `❌ 加载失败: ${err.message}`;
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;padding:24px;color:var(--red);">加载复盘战报失败: ${v3Escape(err.message)}</td></tr>`;
    }
  }
}

async function loadReportsHabitsPane() {
  const habitsEl = document.getElementById('rep-habits-summary');
  const stratsEl = document.getElementById('rep-strategies-summary');
  if (habitsEl) {
    try {
      const res = await fetch('/api/obsidian/habits?days=7');
      const data = await res.json();
      if (data.ok && data.habits) {
        const h = data.habits;
        const strengths = (h.strengths || []).map(s => `<div class="v3-sim-check-item"><span>✅ ${v3Escape(s)}</span></div>`).join('');
        const warnings = (h.warnings || []).map(w => `<div class="v3-sim-check-item"><span>⚠️ ${v3Escape(w)}</span></div>`).join('');
        habitsEl.innerHTML = `
          <div style="display:flex;align-items:center;justify-content:space-between;padding:12px 14px;border-radius:10px;border:1px solid var(--border);background:rgba(139,92,246,0.08);">
            <div><div class="v3-muted">综合行为纪律评分</div><strong style="font-size:22px;color:var(--text-0);">${v3Escape(h.overall_score ?? 85)} 分</strong></div>
            <span class="v3-pill info">${v3Escape(h.stage || '稳健探索期')}</span>
          </div>
          ${strengths || '<div class="v3-muted">暂无优势习惯记录</div>'}
          ${warnings || '<div class="v3-muted">暂无严重违纪警告</div>'}
        `;
      } else {
        habitsEl.innerHTML = '<div class="v3-muted" style="padding:18px;text-align:center;">未检测到习惯诊断数据，点击右上角「打开雷达图与配置」查看详情。</div>';
      }
    } catch (e) {
      habitsEl.innerHTML = `<div class="v3-muted" style="padding:18px;text-align:center;">加载习惯诊断失败: ${v3Escape(e.message)}</div>`;
    }
  }

  if (stratsEl) {
    try {
      const res = await fetch('/api/obsidian/strategies?force=false');
      const data = await res.json();
      const strats = Array.isArray(data.strategies) ? data.strategies : [];
      if (!strats.length) {
        stratsEl.innerHTML = '<div class="v3-muted" style="padding:18px;text-align:center;">暂未扫描到 Obsidian 策略笔记，可点击「管理知识库」设置 Vault 路径并初始化模板。</div>';
      } else {
        stratsEl.innerHTML = strats.slice(0, 8).map(s => `
          <div class="v3-sim-check-item">
            <div>
              <strong>${v3Escape(s.title || s.name || '未命名策略')}</strong>
              <div class="v3-muted">${v3Escape(s.type || s.category || '策略笔记')} · ${v3Escape(s.timeframe || '--')}</div>
            </div>
            <span class="v3-pill bull">${v3Escape(s.status || '已收录')}</span>
          </div>
        `).join('');
      }
    } catch (e) {
      stratsEl.innerHTML = `<div class="v3-muted" style="padding:18px;text-align:center;">加载策略库失败: ${v3Escape(e.message)}</div>`;
    }
  }
}

async function loadReportsEvolutionCandidates() {
  const grid = document.getElementById('rep-evo-candidates-grid');
  if (!grid) return;
  try {
    const res = await fetch('/api/strategies/candidates');
    const data = await res.json();
    const list = Array.isArray(data.candidates) ? data.candidates : [];
    if (!list.length) {
      grid.innerHTML = '<div class="v3-muted" style="grid-column:1/-1;padding:24px;text-align:center;">暂无候选进化策略，请点击上方按钮打开完整自进化工作台。</div>';
      return;
    }
    grid.innerHTML = list.map(c => `
      <div class="v3-radar-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <strong style="font-size:15px;color:var(--text-0);">${v3Escape(c.title || c.id)}</strong>
          <span class="v3-pill info">${v3Escape(c.timeframe || '1h')}</span>
        </div>
        <div class="v3-muted" style="line-height:1.55;">${v3Escape(c.description || '支持 70% 样本内参数搜索与 30% 样本外过拟合防护校验')}</div>
        <div style="display:flex;gap:8px;margin-top:auto;">
          <button type="button" class="v3-btn sm primary" style="flex:1;" onclick="openObsidianHub('evolution')">🧪 进入回测与AI进化</button>
        </div>
      </div>
    `).join('');
  } catch (err) {
    grid.innerHTML = `<div class="v3-muted" style="grid-column:1/-1;padding:24px;text-align:center;">加载备选策略失败: ${v3Escape(err.message)}</div>`;
  }
}

function renderNotificationConfig(notif) {
  if (!notif || typeof notif !== 'object') return;
  const em = notif.email || {};
  const dig = notif.anomaly_digest || {};
  const setVal = (id, val) => {
    const el = document.getElementById(id);
    if (el && val !== undefined && val !== null) el.value = String(val);
  };
  setVal('v3-email-enabled', em.enabled ? 'true' : 'false');
  setVal('v3-email-host', em.smtp_host || 'smtp.qq.com');
  setVal('v3-email-port', em.smtp_port || 465);
  setVal('v3-email-username', em.username || '');
  setVal('v3-email-password', em.password || '');
  setVal('v3-email-to', Array.isArray(em.to_emails) ? em.to_emails.join(',') : (em.to_emails || ''));
  setVal('v3-digest-times', Array.isArray(dig.schedule_times) ? dig.schedule_times.join(',') : '09:00,15:00,21:00');
  setVal('v3-digest-channels', Array.isArray(dig.onchain_channels) ? dig.onchain_channels.join(',') : 'lookonchain,EmberCN');
  setVal('v3-digest-urgent', dig.urgent_push_on_danger === false ? 'false' : 'true');
}

async function saveEmailDigestConfig() {
  const statusEl = document.getElementById('v3-email-digest-status');
  if (statusEl) statusEl.textContent = '⏳ 正在保存邮箱与定时巡检设置...';
  const payload = {
    email: {
      enabled: document.getElementById('v3-email-enabled')?.value === 'true',
      smtp_host: document.getElementById('v3-email-host')?.value?.trim() || 'smtp.qq.com',
      smtp_port: Number(document.getElementById('v3-email-port')?.value || 465),
      use_ssl: Number(document.getElementById('v3-email-port')?.value || 465) === 465,
      username: document.getElementById('v3-email-username')?.value?.trim() || '',
      password: document.getElementById('v3-email-password')?.value || '',
      to_emails: document.getElementById('v3-email-to')?.value?.trim() || '',
    },
    anomaly_digest: {
      enabled: true,
      schedule_times: document.getElementById('v3-digest-times')?.value?.trim() || '09:00,15:00,21:00',
      onchain_channels: document.getElementById('v3-digest-channels')?.value?.trim() || 'lookonchain,EmberCN',
      urgent_push_on_danger: document.getElementById('v3-digest-urgent')?.value !== 'false',
    },
  };
  try {
    const resp = await fetch('/api/notifications/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const res = await resp.json();
    if (res && res.notifications) renderNotificationConfig(res.notifications);
    if (statusEl) statusEl.textContent = '✅ 已保存！系统将在每日设定时间点自动巡检并推送邮件';
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ 保存失败: ${v3Escape(err.message)}`;
  }
}

async function sendTestDigestEmail() {
  const statusEl = document.getElementById('v3-email-digest-status');
  if (statusEl) statusEl.textContent = '⏳ 正在发送测试邮件...';
  try {
    const resp = await fetch('/api/notifications/test_email', { method: 'POST' });
    const res = await resp.json();
    if (res.ok) {
      if (statusEl) statusEl.textContent = `✅ 测试邮件已发送至 ${(res.recipients || []).join(', ')}，请查收`;
    } else {
      if (statusEl) statusEl.textContent = `⚠️ ${res.error || '发送失败，请检查 SMTP 服务器、邮箱与授权码'}`;
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ 发送异常: ${v3Escape(err.message)}`;
  }
}

async function runAnomalyDigestNow() {
  const statusEl = document.getElementById('v3-email-digest-status');
  if (statusEl) statusEl.textContent = '⏳ 正在抓取链上异动并计算主力雷达，请稍候...';
  try {
    const resp = await fetch('/api/anomaly_digest/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ send_email: true, reason: '手动触发全量巡检' }),
    });
    const res = await resp.json();
    const snap = res.snapshot || {};
    const emailInfo = res.email || {};
    const mailNote = emailInfo.ok
      ? `邮件已送达 ${(emailInfo.recipients || []).join(', ')}`
      : `（未发邮件：${emailInfo.reason || emailInfo.error || '未开启'}）`;
    if (statusEl) {
      statusEl.textContent = `✅ 巡检完成：扫描 ${(snap.reports || []).length} 币，命中 ${(snap.onchain_alerts || []).length} 条链上异动；${mailNote}`;
    }
    await loadV3HybridControl();
  } catch (err) {
    if (statusEl) statusEl.textContent = `❌ 巡检异常: ${v3Escape(err.message)}`;
  }
}
