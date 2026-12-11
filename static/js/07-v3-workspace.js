/* ==========================================================================
   Aether Quant Studio · 07-v3-workspace.js
   v3.0 四大聚焦工作区控制器 + 选币雷达 + 以损定仓计算器 + 内容运营台
   ========================================================================== */

let v3ActiveWorkspace = 'terminal';
let v3RadarTierFilter = 'all';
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

function switchWorkspace(wsName) {
  const valid = ['radar', 'terminal', 'risk', 'content'];
  const target = valid.includes(wsName) ? wsName : 'terminal';
  v3ActiveWorkspace = target;

  document.querySelectorAll('.v3-ws-tab').forEach(btn => {
    const isAct = btn.dataset.workspace === target;
    btn.classList.toggle('active', isAct);
    btn.setAttribute('aria-selected', isAct ? 'true' : 'false');
  });

  const terminalMain = document.getElementById('workspace-terminal');
  if (terminalMain) {
    terminalMain.style.display = target === 'terminal' ? '' : 'none';
  }

  ['radar', 'risk', 'content'].forEach(name => {
    const el = document.getElementById(`workspace-${name}`);
    if (el) el.classList.toggle('active', target === name);
  });

  try {
    localStorage.setItem('aether_v3_workspace', target);
  } catch (_) {}

  if (target === 'terminal' && typeof klineChart !== 'undefined' && klineChart) {
    setTimeout(() => { try { klineChart.resize(); } catch (_) {} }, 50);
  } else if (target === 'radar') {
    loadV3Radar(false);
  } else if (target === 'risk') {
    loadV3RiskWorkspace();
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

  const gridEl = document.getElementById('v3-radar-grid');
  if (!gridEl) return;
  let items = Array.isArray(data.items) ? data.items : [];
  if (v3RadarTierFilter !== 'all') {
    items = items.filter(it => it.tier === v3RadarTierFilter);
  }
  if (v3RadarOnlyReady) {
    items = items.filter(it => it.actionable === 'READY');
  }

  if (!items.length) {
    gridEl.innerHTML = `<div class="v3-card v3-muted" style="grid-column:1/-1;text-align:center;padding:36px;">暂无符合当前过滤条件的合约机会（可切换层级或取消“仅看可执行”开关后重试）</div>`;
    return;
  }

  gridEl.innerHTML = items.map(it => {
    const isLong = it.side_en === 'LONG';
    const act = it.actionable || 'WATCH';
    const actCls = act === 'READY' ? 'bull' : (act === 'WATCH' ? 'warn' : 'muted');
    const actText = act === 'READY' ? '✅ 可执行 (READY)' : (act === 'WATCH' ? '👀 观察等待 (WATCH)' : '⛔ 建议回避');
    const chaseCls = it.chase_risk === 'HIGH' ? 'bear' : (it.chase_risk === 'MEDIUM' ? 'warn' : 'bull');
    const chaseText = it.chase_risk === 'HIGH' ? '追高过热' : (it.chase_risk === 'MEDIUM' ? '轻度乖离' : '位置健康');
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
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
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
        <div style="font-size:11px;color:var(--text-2);">${v3Escape(it.entry_zone || it.reason || '')}</div>
        <div style="display:flex;gap:8px;margin-top:auto;">
          <button class="v3-btn sm" style="flex:1;" onclick="v3JumpToChart('${v3Escape(it.symbol)}')">📈 看盘分析</button>
          <button class="v3-btn sm primary" style="flex:1;" onclick="v3OpenQuickOrderFromRadar('${v3Escape(it.symbol)}','${v3Escape(it.side_en)}',${Number(it.sl || 0)},${Number(it.tp1 || 0)},${Number(it.leverage || 5)},${Number(it.margin || 20)})">⚡ 以损定仓开单</button>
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

function v3OpenQuickOrderFromRadar(symbol, side, sl, tp, lev, margin) {
  switchWorkspace('terminal');
  if (typeof openQuickOrderModal === 'function') {
    openQuickOrderModal(symbol, side, sl || null, tp || null, lev || null, margin || null);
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
    if (savedWs && ['radar', 'terminal', 'risk', 'content'].includes(savedWs) && savedWs !== 'terminal') {
      switchWorkspace(savedWs);
    }
  } catch (_) {}
});
