/* 市场简报：与现有看盘共享选币入口，绝不调用交易接口。 */
(() => {
  const byId = id => document.getElementById('mb-' + id);
  const esc = v3Escape;
  const coin = s => esc(s.replace(/USDT$/, ''));
  const price = n => Number(n).toLocaleString('en-US', {maximumSignificantDigits: 8});
  const change = v => `<span class="${v > 0 ? 'mb-up' : v < 0 ? 'mb-down' : ''}">${v > 0 ? '+' : ''}${Number(v).toFixed(2)}%</span>`;
  let data = null;
  let pending = false;

  function renderTape(m) {
    const tape = byId('tape');
    tape.hidden = !m;
    if (!m) return;
    const quote = (q, heading) => `<button type="button" data-mb-symbol="${esc(q.symbol)}" title="打开 ${esc(q.symbol)} 小时图">
      <small>${heading}</small>
      <strong>${coin(q.symbol)} ${change(q.change)}</strong>
      <span>${price(q.price)} USDT</span>
    </button>`;
    tape.innerHTML = `<div class="mb-breadth">
      <small>24h 涨跌分布 · ${m.total} 个活跃合约</small>
      <strong><span class="mb-up">${m.up} 涨</span><span class="mb-down">${m.down} 跌</span></strong>
      <div class="mb-stack"><i style="width:${100*m.up/m.total}%"></i><i style="width:${100*m.down/m.total}%"></i></div>
    </div>${m.leaders.map(q => quote(q, '主流 / 24h')).join('')}
    ${quote(m.gainer, '涨跌幅最高')}${quote(m.loser, '涨跌幅最低')}`;
  }

  function renderWatch() {
    if (!data) return;
    const m = data.market || data.previous?.market;
    const only = byId('confirmed').checked;
    for (const key of ['longs', 'shorts']) {
      const isLong = key === 'longs';
      const hits = (m?.[key] || []).filter(r => !only || r.stage === 'CONFIRMED');
      byId(key + '-count').textContent = m?.scanned ? hits.length : '–';
      const empty = !m?.scanned ? '等待可用的小时行情' : only ? '暂未出现放量确认' : '本轮没有符合条件的标的';
      byId(key).innerHTML = hits.map(r => {
        const ready = r.stage === 'CONFIRMED';
        const label = !data.market ? '历史快照' : ready ? '放量已确认' : '待确认';
        return `<article>
          <div class="mb-row">
            <strong>${coin(r.symbol)}<small> / USDT</small></strong>
            <span class="mb-stage ${data.market && ready ? 'ready' : ''}">${label}</span>
          </div>
          <div class="mb-row mb-price"><b>${price(r.price)}</b>${change(r.change)}</div>
          <p>${esc(r.reason)}</p>
          <div class="mb-range"><i style="left:${Number(r.range_pct)}%"></i></div>
          <div class="mb-row mb-stats"><span>72h 位置 ${r.range_pct}%</span><span>量比 ${Number(r.volume_ratio).toFixed(2)}×</span></div>
          <div class="mb-levels">
            <div><small>${isLong ? '收盘站上' : '收盘跌破'} · 量比 ≥ 1.2×</small><b>${price(r.trigger)}</b></div>
            <div><small>${isLong ? '跌破' : '突破'}失效</small><b>${price(r.invalid)}</b></div>
          </div>
          <button type="button" class="mb-chart" data-mb-symbol="${esc(r.symbol)}" data-mb-side="${isLong ? 'LONG' : 'SHORT'}">查看 ${coin(r.symbol)} 1h 图${document.body.classList.contains('ui-simple-mode') && data.market ? (isLong ? ' · 带入做多' : ' · 带入做空') : ''} ↗</button>
        </article>`;
      }).join('') || `<p class="mb-empty">${empty}</p>`;
    }
  }

  function renderNewsFeed() {
    const sources = Object.entries(data.sources);
    byId('sources').textContent = sources.length ? `${sources.filter(([, v]) => v === 'ok').length}/${sources.length} 个源已更新` : '';
    byId('sources').title = sources.map(([k, v]) => k + '：' + ({ok:'已更新', cached:'缓存', unavailable:'暂不可用'}[v])).join(' · ');
    byId('news').innerHTML = data.news.map(n => {
      const headline = /^https?:\/\//i.test(n.url)
        ? `<a href="${esc(n.url)}" target="_blank" rel="noopener noreferrer">${esc(n.title)} ↗</a>`
        : `<span>${esc(n.title)}</span>`;
      return `<article>
        <div class="mb-news-meta"><b>${esc(n.topic)}</b><time>${esc(n.time)}</time>${esc(n.source)}${n.cached ? ' · 缓存' : ''}</div>
        ${headline}
        ${n.symbols.map(sym => `<button type="button" data-mb-symbol="${esc(sym)}">${coin(sym)} ↗</button>`).join('')}
      </article>`;
    }).join('') || '<p class="mb-empty">暂无 24 小时内可核实时间的要闻</p>';
  }

  function render(snapshot) {
    data = snapshot;
    const d = data.delivery;
    byId('mail').textContent = d.error ? 'Gmail · 异常' : d.online ? 'Gmail · 运行中' : 'Gmail · 未连接';
    byId('mail-status').textContent = [
      d.online ? '服务在线' : '尚未检测到服务心跳',
      d.online && '下一封日报 ' + d.next_daily,
      d.last_check && '上次检查 ' + d.last_check,
      d.last_delivery && '最近投递 ' + d.last_delivery,
      d.error,
    ].filter(Boolean).join(' ｜ ');
    const warnings = [...data.warnings];
    if (data.previous) warnings.push(`正在展示 ${data.previous.time} 的历史快照，请勿视作当前信号`);
    byId('notice').hidden = !warnings.length;
    byId('notice').textContent = warnings.join(' · ');
    byId('stamp').textContent = `${data.generated_at} 北京时间 · 1h 收盘截至 ${data.bar_end} · ${data.market?.scanned ?? 0} 个标的完成筛选`;
    byId('summary').hidden = !data.summary;
    byId('summary').textContent = data.summary;
    renderTape(data.market || data.previous?.market);
    renderWatch();
    renderNewsFeed();
  }

  window.loadMarketBrief = async () => {
    if (pending) return;
    pending = true;
    const btn = byId('refresh');
    btn.disabled = true;
    btn.textContent = '汇总中…';
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 26000);
    try {
      const res = await fetch('/api/market-brief', {cache:'no-store', signal:controller.signal});
      if (!res.ok) throw new Error('HTTP ' + res.status);
      render(await res.json());
    } catch (_) {
      if (data?.market) {
        data = {...data, previous: {market: data.market, time: data.generated_at}, market: null};
        renderWatch();
      }
      byId('mail').textContent = 'Gmail · 状态待核实';
      byId('notice').hidden = false;
      byId('notice').textContent = data ? '刷新失败，以下为上次快照，请勿视作当前信号。' : '暂时无法取得简报，请稍后点「刷新简报」重试。';
    } finally {
      clearTimeout(timer);
      pending = false;
      btn.disabled = false;
      btn.textContent = '刷新简报';
    }
  };

  function openChart(symbol, side) {
    if (!/^[A-Z0-9]{2,20}USDT$/.test(symbol)) return;
    window.briefChartSelected = true;
    switchWorkspace('terminal');
    document.getElementById('interval-select').value = '1h';
    syncChartTimeframeButtons();
    if (document.body.classList.contains('ui-simple-mode')) {
      simpleSelectSymbol(symbol);
      if (side && data?.market) simpleSetSide(side);
    } else selectSymbolAndShow(symbol);
    document.getElementById('workspace-terminal').scrollTop = 0;
  }

  document.getElementById('workspace-brief').addEventListener('click', event => {
    const button = event.target.closest('[data-mb-symbol]');
    if (button) openChart(button.dataset.mbSymbol, button.dataset.mbSide);
  });
  byId('confirmed').addEventListener('change', renderWatch);
  byId('refresh').addEventListener('click', window.loadMarketBrief);
  byId('mail').addEventListener('click', () => {
    const panel = byId('delivery');
    panel.hidden = !panel.hidden;
    byId('mail').setAttribute('aria-expanded', String(!panel.hidden));
  });

  function followLink() {
    const match = /^#chart=([A-Z0-9]{2,20}USDT)$/.exec(location.hash);
    if (match) openChart(match[1]);
    else if (location.hash === '#brief') switchWorkspace('brief');
    else return;
    history.replaceState(null, '', location.pathname + location.search);
  }
  document.addEventListener('DOMContentLoaded', followLink);
  window.addEventListener('hashchange', followLink);
  const visibleRefresh = () => {
    if (!document.hidden && v3ActiveWorkspace === 'brief') window.loadMarketBrief();
  };
  document.addEventListener('visibilitychange', visibleRefresh);
  setInterval(visibleRefresh, 300000);
})();
