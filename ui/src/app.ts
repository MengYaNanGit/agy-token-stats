import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps/app-with-deps';

/* eslint-disable @typescript-eslint/no-explicit-any */
type ModelPrice = {
  input: number;
  cache_read: number;
  output: number;
  custom?: boolean;
};

type Agg = {
  calls: number;
  input_tokens: number;
  cache_read_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cache_hit_rate: number | null;
  timed_calls: number;
  latency_p50_s: number | null;
  latency_p90_s: number | null;
  tps_p50: number | null;
  tps_weighted: number | null;
  cost_usd?: number | null;
  cost_input_usd?: number | null;
  cost_cache_usd?: number | null;
  cost_output_usd?: number | null;
  cache_saved_usd?: number | null;
  unpriced_calls?: number;
  title?: string;
  last_active?: string;
  by_model?: Record<string, Agg>;
};

type Report = {
  empty?: boolean;
  generated_at: string;
  titles_synced_at: string | null;
  pricing?: {
    usd_to_cny: number;
    models: Record<string, ModelPrice | null>;
    defaults: Record<string, ModelPrice | null>;
  };
  overall: Agg;
  by_model: Record<string, Agg>;
  by_day: Record<string, Agg>;
  by_conversation: Record<string, Agg>;
  calls: any[];
  calls_total: number;
  notes: string[];
  filters: {days: number | null; conversation: string | null};
  conversation_options: {id: string; title: string; last_active: string; total_tokens: number}[];
};

type TabKey = 'models' | 'conversations' | 'calls';
type Currency = 'USD' | 'CNY';

const AUTO_REFRESH_MS = 60_000;
const $ = (id: string) => document.getElementById(id)!;
const state = {
  days: '' as string,
  conversation: '' as string,
  selectedDay: '' as string,
  tab: 'models' as TabKey,
  currency: 'USD' as Currency,
  pricingOpen: false,
  report: null as Report | null,
  loading: false,
  auto: true,
  lastConvOptions: [] as Report['conversation_options'],
};

const NOTES_ZH = [
  '未缓存输入 = 未命中缓存的提示词 token；缓存命中 = 从提示词缓存读取的 token。',
  '缓存命中率 = 缓存命中 /（未缓存输入 + 缓存命中）。',
  'API 费用按各模型公开标准单价（未缓存输入 / 缓存读取 / 输出，单位 $/1M tokens）估算，未计入缓存写入溢价及超长上下文（>200K）阶梯加价；点击顶部“单价”可随时修改并持久化。',
  '对话日志未记录首 token 延迟（TTFT），无法单独拆分。',
  '延迟为单次模型调用的端到端耗时（精度 1 秒），按该次调用最后一次工具调用的开始时间估算；不含工具调用的最终回复无结束时间，不计入延迟与 TPS。',
  'TPS = 输出 token / 延迟，包含首 token 等待与思考时间，因此低于纯解码速度。',
  'Antigravity 出于隔离机制未向 MCP 后台开放会话名称接口；改名后在侧边栏面板点“同步名称”，或在任意对话中说“同步对话名称”即可更新缓存。',
];
const KEY_ZH: Record<string, string> = {
  cache_read_tokens: '缓存命中',
  input_tokens: '未缓存输入',
  output_tokens: '输出',
};

// ---------------------------------------------------------------- formatting
function fmtN(n: number | null | undefined): string {
  if (n == null) return '—';
  const a = Math.abs(n);
  if (a >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (a >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (a >= 1e3) return (n / 1e3).toFixed(1) + 'k';
  return String(Math.round(n));
}
const fmtPct = (x: number | null | undefined) => (x == null ? '—' : (x * 100).toFixed(1) + '%');
const fmtF = (x: number | null | undefined, u = '') => (x == null ? '—' : x.toFixed(1) + u);
const esc = (s: unknown) =>
  String(s ?? '').replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]!);

function fxRate(): number {
  return state.currency === 'CNY' ? (state.report?.pricing?.usd_to_cny || 7.25) : 1;
}
function currSym(): string {
  return state.currency === 'CNY' ? '¥' : '$';
}
function fmtCost(usd: number | null | undefined, compact = false): string {
  if (usd == null) return '—';
  const v = usd * fxRate();
  const sym = currSym();
  if (v === 0) return `${sym}0.00`;
  if (v < 0.0001) return `<${sym}0.0001`;
  if (v < 0.01) return `${sym}${v.toFixed(4)}`;
  if (compact && v >= 1000) return `${sym}${(v / 1000).toFixed(2)}k`;
  if (v >= 100) return `${sym}${v.toFixed(1)}`;
  return `${sym}${v.toFixed(2)}`;
}

function fmtTime(iso: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  const p = (x: number) => String(x).padStart(2, '0');
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function fmtShortTime(iso: string | null): string {
  if (!iso) return '从未';
  const d = new Date(iso);
  const p = (x: number) => String(x).padStart(2, '0');
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function priceTitle(model: string): string {
  const p = state.report?.pricing?.models?.[model];
  if (!p) return '未配置该模型单价，可在顶部“单价”中补充';
  return `单价（$/1M）：未缓存输入 $${p.input} · 缓存命中 $${p.cache_read} · 输出 $${p.output}${p.custom ? '（自定义）' : ''}`;
}

// ---------------------------------------------------------------- views
function pricingPanel(r: Report) {
  if (!state.pricingOpen) return '';
  const pm = r.pricing;
  const models = Object.keys(pm?.models || r.by_model);
  const rate = pm?.usd_to_cny ?? 7.25;
  const rows = models.map((m) => {
    const p = pm?.models?.[m];
    const vIn = p ? p.input : '';
    const vCa = p ? p.cache_read : '';
    const vOut = p ? p.output : '';
    return `<tr data-pmodel="${esc(m)}">
      <td class="l mono">${esc(m)}${p?.custom ? ' <span class="tag">自定义</span>' : !p ? ' <span class="tag">未配置</span>' : ''}</td>
      <td><input class="p-in" type="number" step="any" min="0" data-field="input" value="${vIn}" placeholder="—"></td>
      <td><input class="p-in" type="number" step="any" min="0" data-field="cache_read" value="${vCa}" placeholder="—"></td>
      <td><input class="p-in" type="number" step="any" min="0" data-field="output" value="${vOut}" placeholder="—"></td>
    </tr>`;
  }).join('');
  return `<section class="pricing-panel" id="pricingPanel">
    <div class="panel-head">
      <h2 class="panel-title">API 单价配置 <span class="faint" style="font-weight:400;font-size:11px">单位：USD / 1M tokens</span></h2>
      <button id="closePricing" class="btn ghost xs">关闭</button>
    </div>
    <div class="tablewrap"><table><thead><tr>
      <th class="l">模型</th><th>未缓存输入</th><th>缓存命中</th><th>输出</th>
    </tr></thead><tbody>${rows}</tbody></table></div>
    <div class="pricing-foot">
      <label class="muted">汇率 USD → CNY <input id="fxInput" class="p-in" style="width:68px;margin-left:6px" type="number" step="0.01" min="0.01" value="${rate}"></label>
      <span class="spacer"></span>
      <button id="resetPricing" class="btn ghost xs">恢复默认</button>
      <button id="savePricing" class="btn primary xs">保存并重算</button>
    </div>
  </section>`;
}

function summaryStrip(o: Agg) {
  const tot = o.total_tokens || 1;
  const pCache = (o.cache_read_tokens / tot) * 100;
  const pInput = (o.input_tokens / tot) * 100;
  const pOut = (o.output_tokens / tot) * 100;
  const hitW = Math.round((o.cache_hit_rate ?? 0) * 100);
  const savedBadge = o.cache_saved_usd && o.cache_saved_usd > 0
    ? `<span class="saved-badge num" title="相比全部按未缓存输入计费节省的金额">省 ${fmtCost(o.cache_saved_usd, true)}</span>`
    : '';
  const unpriced = o.unpriced_calls ? ` · ${o.unpriced_calls} 次未定价` : '';

  return `<section class="summary">
    <div class="metric">
      <div class="metric-label"><span>总 Token</span><span class="num">${o.calls.toLocaleString()} 次调用</span></div>
      <div class="metric-val num">${fmtN(o.total_tokens)}</div>
      <div>
        <div class="split-bar" title="缓存命中 ${pCache.toFixed(1)}% · 未缓存输入 ${pInput.toFixed(1)}% · 输出 ${pOut.toFixed(1)}%">
          ${o.cache_read_tokens > 0 ? `<span class="c-cache" style="width:${pCache.toFixed(2)}%"></span>` : ''}
          ${o.input_tokens > 0 ? `<span class="c-input" style="width:${pInput.toFixed(2)}%"></span>` : ''}
          ${o.output_tokens > 0 ? `<span class="c-output" style="width:${pOut.toFixed(2)}%"></span>` : ''}
        </div>
        <div class="split-legend num" style="margin-top:6px">
          <span class="item"><span class="dot c-cache"></span>缓存 <b>${fmtN(o.cache_read_tokens)}</b></span>
          <span class="item"><span class="dot c-input"></span>输入 <b>${fmtN(o.input_tokens)}</b></span>
          <span class="item"><span class="dot c-output"></span>输出 <b>${fmtN(o.output_tokens)}</b></span>
        </div>
      </div>
    </div>
    <div class="metric">
      <div class="metric-label"><span>估算 API 费用</span>${savedBadge}</div>
      <div class="metric-val num">${fmtCost(o.cost_usd)}</div>
      <div class="metric-sub num">缓存 ${fmtCost(o.cost_cache_usd, true)} · 输入 ${fmtCost(o.cost_input_usd, true)} · 输出 ${fmtCost(o.cost_output_usd, true)}${unpriced}</div>
    </div>
    <div class="metric">
      <div class="metric-label">缓存命中率</div>
      <div class="metric-val num">${fmtPct(o.cache_hit_rate)}</div>
      <div>
        <div class="track"><span style="width:${hitW}%"></span></div>
        <div class="metric-sub" style="margin-top:5px">占全部输入比例</div>
      </div>
    </div>
    <div class="metric">
      <div class="metric-label"><span>延迟 P50</span><span class="num">P90 ${fmtF(o.latency_p90_s, 's')}</span></div>
      <div class="metric-val num">${fmtF(o.latency_p50_s, 's')}</div>
      <div class="metric-sub num">${o.timed_calls} 次可计时调用</div>
    </div>
    <div class="metric">
      <div class="metric-label"><span>TPS 加权</span><span class="num">中位 ${fmtF(o.tps_p50)}</span></div>
      <div class="metric-val num">${fmtF(o.tps_weighted)}<span style="font-size:12px;font-weight:400;margin-left:3px" class="muted">tok/s</span></div>
      <div class="metric-sub">含首字等待 · 无 TTFT</div>
    </div>
  </section>`;
}

function dayDetailHtml(day: string, a: Agg | undefined) {
  if (!day || !a) return '';
  const tot = a.total_tokens || 1;
  const pct = (n: number) => ((n / tot) * 100).toFixed(1) + '%';
  const cell = (label: string, dot: string, n: number, costUsd: number | null | undefined, showPct = true) => `
    <div class="dd-cell">
      <div class="dd-label">${dot ? `<span class="dot ${dot}"></span>` : ''}${label}<span class="faint num" style="margin-left:auto">${costUsd != null ? fmtCost(costUsd) : ''}${showPct ? `${costUsd != null ? ' · ' : ''}${pct(n)}` : ''}</span></div>
      <div class="dd-val num">${n.toLocaleString()}<span class="dd-sub">${fmtN(n)}</span></div>
    </div>`;
  const usedModels = Object.entries(a.by_model || {})
    .filter(([, m]) => m.calls > 0 && m.total_tokens > 0)
    .sort((x, y) => y[1].total_tokens - x[1].total_tokens);
  const modelRows = usedModels.map(([name, m]) => {
    const share = (m.total_tokens / tot) * 100;
    return `<tr>
      <td class="name mono" title="${esc(name)}">${esc(name)}</td>
      <td class="muted">${share.toFixed(1)}%</td>
      <td>${m.calls}</td>
      <td title="${fmtN(m.total_tokens)}"><b>${m.total_tokens.toLocaleString()}</b></td>
      <td title="${fmtN(m.cache_read_tokens)}">${m.cache_read_tokens.toLocaleString()}</td>
      <td title="${fmtN(m.input_tokens)}">${m.input_tokens.toLocaleString()}</td>
      <td title="${fmtN(m.output_tokens)}">${m.output_tokens.toLocaleString()}</td>
      <td>${fmtPct(m.cache_hit_rate)}</td>
      <td title="${esc(priceTitle(name))}"><b>${fmtCost(m.cost_usd)}</b></td>
      <td>${fmtF(m.tps_weighted)}</td>
    </tr>`;
  }).join('');
  const modelsBlock = usedModels.length
    ? `<div class="day-models">
        <div class="day-models-title">当日模型明细 <span class="faint num">${usedModels.length} 个已用模型</span></div>
        <div class="tablewrap"><table><thead><tr>
          <th>模型</th><th>占比</th><th>调用</th><th>总计</th><th>缓存命中</th><th>未缓存输入</th><th>输出</th><th>命中率</th><th>估算费用</th><th>TPS</th>
        </tr></thead><tbody>${modelRows}</tbody></table></div>
      </div>`
    : '';
  return `<div class="day-detail-head">
      <strong class="num">${esc(day)}</strong>
      <span class="muted num">${a.calls} 次调用 · 估算 ${fmtCost(a.cost_usd)} · 缓存命中率 ${fmtPct(a.cache_hit_rate)} · 延迟 P50 ${fmtF(a.latency_p50_s, 's')} · TPS ${fmtF(a.tps_weighted)}</span>
      <button id="closeDay" class="btn ghost xs close" title="收起">收起</button>
    </div>
    <div class="day-detail-grid">
      ${cell('总 Token', '', a.total_tokens, a.cost_usd, false)}
      ${cell('缓存命中', 'c-cache', a.cache_read_tokens, a.cost_cache_usd)}
      ${cell('未缓存输入', 'c-input', a.input_tokens, a.cost_input_usd)}
      ${cell('输出', 'c-output', a.output_tokens, a.cost_output_usd)}
    </div>${modelsBlock}`;
}

function daySection(days: [string, Agg][]) {
  if (!days.length) return '';
  const w = 960, h = 176, padL = 50, padB = 22, padT = 8;
  const plotH = h - padB - padT;
  const max = Math.max(...days.map(([, a]) => a.total_tokens)) || 1;
  const slot = (w - padL) / days.length;
  const bw = Math.max(8, Math.min(36, slot * 0.52));
  const hitW = Math.max(bw + 10, Math.min(slot, bw + 28));

  const parts: string[] = [];
  for (const f of [0, 0.5, 1]) {
    const y = padT + plotH * (1 - f);
    parts.push(`<line x1="${padL}" x2="${w}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" class="grid${f === 0 ? ' base' : ''}"/>
      <text x="${padL - 8}" y="${(y + 3.5).toFixed(1)}" class="axis" text-anchor="end">${fmtN(max * f)}</text>`);
  }
  const step = Math.max(1, Math.ceil(days.length / 12));
  days.forEach(([day, a], i) => {
    const cx = padL + slot * i + slot / 2;
    const x = cx - bw / 2;
    const hx = cx - hitW / 2;
    const active = state.selectedDay === day;
    let y = padT + plotH;
    const col: string[] = [
      `<rect x="${hx.toFixed(1)}" y="${padT}" width="${hitW.toFixed(1)}" height="${(plotH + 20).toFixed(1)}" rx="4" class="day-bg"/>`,
    ];
    const segs = (['cache_read_tokens', 'input_tokens', 'output_tokens'] as const)
      .map((k) => [k, (a as any)[k] as number] as const)
      .filter(([, v]) => v > 0);
    segs.forEach(([key, val], idx) => {
      const cls = key === 'cache_read_tokens' ? 'c-cache' : key === 'input_tokens' ? 'c-input' : 'c-output';
      const bh = Math.max(2, (plotH * val) / max);
      y = Math.max(padT, y - bh);
      const isTop = idx === segs.length - 1;
      col.push(`<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}"${isTop ? ' rx="2"' : ''} class="${cls}"><title>${esc(day)} ${KEY_ZH[key]}：${val.toLocaleString()}</title></rect>`);
    });
    if (i % step === 0 || active) {
      col.push(`<text x="${cx.toFixed(1)}" y="${h - 4}" class="axis" text-anchor="middle">${esc(day.slice(5))}</text>`);
    }
    col.push(`<rect x="${(cx - 10).toFixed(1)}" y="${(h - 1.5).toFixed(1)}" width="20" height="1.5" rx="1" class="day-ind"/>`);
    parts.push(`<g class="day-col${active ? ' active' : ''}" data-day="${esc(day)}" role="button" tabindex="0"><title>${esc(day)} 共 ${a.total_tokens.toLocaleString()} token · 估算 ${fmtCost(a.cost_usd)}（点击查看明细）</title>${col.join('')}</g>`);
  });

  const selectedAgg = state.selectedDay ? state.report?.by_day[state.selectedDay] : undefined;
  return `<section class="panel">
    <div class="panel-head">
      <h2 class="panel-title">每日用量 <span class="faint" style="font-weight:400;font-size:11px">点击柱子查看当天及各模型明细</span></h2>
      <div class="legend">
        <span class="item"><span class="dot c-cache"></span>缓存命中</span>
        <span class="item"><span class="dot c-input"></span>未缓存输入</span>
        <span class="item"><span class="dot c-output"></span>输出</span>
      </div>
    </div>
    <div class="panel-body">
      <svg viewBox="0 0 ${w} ${h}" class="chart">${parts.join('')}</svg>
      <div id="dayDetail" class="day-detail${selectedAgg ? ' open' : ''}">${dayDetailHtml(state.selectedDay, selectedAgg)}</div>
    </div>
  </section>`;
}

function hitCell(x: number | null) {
  const w = Math.round((x ?? 0) * 100);
  return `<span class="inline-bar"><span class="mini-track cache"><span style="width:${w}%"></span></span><span class="val">${fmtPct(x)}</span></span>`;
}

function tpsCell(x: number | null, maxTps: number) {
  if (x == null) return '—';
  const w = maxTps > 0 ? Math.min(100, Math.round((x / maxTps) * 100)) : 0;
  return `<span class="inline-bar"><span class="mini-track tps"><span style="width:${w}%"></span></span><span class="val">${x.toFixed(1)}</span></span>`;
}

function modelsTab(models: [string, Agg][]) {
  const maxTps = Math.max(...models.map(([, a]) => a.tps_weighted ?? 0), 1);
  const rows = models.map(([m, a]) => `<tr>
    <td class="name mono" title="${esc(m)}">${esc(m)}</td>
    <td>${a.calls}</td>
    <td>${fmtN(a.total_tokens)}</td>
    <td>${fmtN(a.input_tokens)}</td>
    <td>${fmtN(a.cache_read_tokens)}</td>
    <td>${fmtN(a.output_tokens)}</td>
    <td>${hitCell(a.cache_hit_rate)}</td>
    <td title="${esc(priceTitle(m))}"><b>${fmtCost(a.cost_usd)}</b></td>
    <td>${fmtF(a.latency_p50_s, 's')} <span class="faint">/ ${fmtF(a.latency_p90_s, 's')}</span></td>
    <td>${tpsCell(a.tps_weighted, maxTps)}</td>
  </tr>`).join('');
  return `<div class="tablewrap"><table><thead><tr>
    <th>模型</th><th>调用</th><th>总计</th><th>未缓存输入</th><th>缓存命中</th><th>输出</th>
    <th>缓存命中率</th><th>估算费用</th><th>延迟 P50 / P90</th><th>TPS（加权）</th>
  </tr></thead><tbody>${rows}</tbody></table></div>`;
}

function convsTab(convs: [string, Agg][]) {
  const rows = convs.map(([id, a]) => {
    const selected = state.conversation === id;
    const title = a.title || '（无标题）';
    return `<tr class="click${selected ? ' selected' : ''}" data-conv="${esc(id)}">
      <td class="name" title="${esc(title)} (${esc(id)})"><span class="conv-title">${esc(title)}</span><span class="conv-id mono">${esc(id.slice(0, 8))}</span></td>
      <td class="muted">${esc(a.last_active || '—')}</td>
      <td>${a.calls}</td>
      <td>${fmtN(a.total_tokens)}</td>
      <td>${fmtN(a.input_tokens)}</td>
      <td>${fmtN(a.cache_read_tokens)}</td>
      <td>${fmtN(a.output_tokens)}</td>
      <td>${hitCell(a.cache_hit_rate)}</td>
      <td><b>${fmtCost(a.cost_usd)}</b></td>
      <td>${fmtF(a.tps_weighted)}</td>
    </tr>`;
  }).join('');
  return `<div class="tablewrap"><table><thead><tr>
    <th>对话（点击筛选）</th><th>最近活跃</th><th>调用</th><th>总计</th><th>未缓存输入</th><th>缓存命中</th><th>输出</th>
    <th>缓存命中率</th><th>估算费用</th><th>TPS</th>
  </tr></thead><tbody>${rows}</tbody></table></div>`;
}

function callsTab(calls: any[], total: number) {
  const rows = calls.map((c) => `<tr>
    <td class="l muted">${fmtTime(c.time)}</td>
    <td class="l mono faint">${esc(String(c.conversation).slice(0, 8))}#${c.step}</td>
    <td class="l mono">${esc(c.model)}</td>
    <td>${fmtN(c.input_tokens)}</td>
    <td>${fmtN(c.cache_read_tokens)}</td>
    <td>${fmtN(c.output_tokens)}</td>
    <td>${fmtPct(c.prompt_tokens ? c.cache_read_tokens / c.prompt_tokens : null)}</td>
    <td>${fmtCost(c.cost_usd)}</td>
    <td>${fmtF(c.latency_s, 's')}</td>
    <td>${fmtF(c.tps)}</td>
    <td class="l"><span class="tag">${c.tool_call ? '工具' : '回复'}</span>${c.thinking ? '<span class="tag">思考</span>' : ''}</td>
  </tr>`).join('');
  return `<div class="tablewrap scroll"><table><thead><tr>
    <th class="l">时间</th><th class="l">对话#步</th><th class="l">模型</th><th>未缓存输入</th><th>缓存命中</th>
    <th>输出</th><th>命中率</th><th>费用</th><th>延迟</th><th>TPS</th><th class="l">类型</th>
  </tr></thead><tbody>${rows}</tbody></table></div>` +
    (total > calls.length ? `<div class="panel-body faint" style="padding:8px 12px;font-size:11px;border-top:1px solid var(--line-subtle)">仅展示最近 ${calls.length} 次（共 ${total.toLocaleString()} 次）</div>` : '');
}

function render() {
  const r = state.report;
  const main = $('main');
  if (!r) {
    main.innerHTML = '<div class="empty">加载中…</div>';
    return;
  }
  if (r.empty) {
    main.innerHTML = '<div class="empty">当前筛选条件下没有模型调用记录</div>';
    return;
  }
  if (r.conversation_options) state.lastConvOptions = r.conversation_options;
  renderConvSelect();
  syncDaysSeg();
  syncCurrSeg();
  if (state.selectedDay && !r.by_day[state.selectedDay]) state.selectedDay = '';

  const models = Object.entries(r.by_model).sort((a, b) => b[1].total_tokens - a[1].total_tokens);
  const days = Object.entries(r.by_day);
  const convs = Object.entries(r.by_conversation);
  const calls = [...r.calls].reverse();

  const activeConv = state.conversation
    ? state.lastConvOptions.find((c) => c.id === state.conversation || c.id.startsWith(state.conversation))
    : null;
  const filterChip = state.conversation
    ? `<div class="filter-bar"><span class="muted">筛选对话</span><span class="chip"><span>${esc(activeConv?.title || state.conversation.slice(0, 8))}</span><button id="clearConv" title="清除筛选">×</button></span></div>`
    : '';

  const tabBody = state.tab === 'models'
    ? modelsTab(models)
    : state.tab === 'conversations'
      ? convsTab(convs)
      : callsTab(calls, r.calls_total);

  const canMsg = Boolean(app.getHostCapabilities()?.message);
  const convActions = state.tab === 'conversations'
    ? `<span class="meta-time" title="${canMsg ? '' : '全页视图受隔离限制，改名后在任意对话中说“同步对话名称”即可更新'}">名称同步于 ${esc(fmtShortTime(r.titles_synced_at))}</span>${canMsg ? '<button id="syncTitles" class="btn xs">同步名称</button>' : '<span class="meta-time">· 对话中说“同步对话名称”更新</span>'}`
    : '';

  main.innerHTML = `
    ${pricingPanel(r)}
    ${filterChip}
    ${summaryStrip(r.overall)}
    ${daySection(days)}
    <section class="panel">
      <div class="tabs" role="tablist">
        <button class="tab${state.tab === 'models' ? ' active' : ''}" data-tab="models" role="tab">模型 <span class="cnt num">${models.length}</span></button>
        <button class="tab${state.tab === 'conversations' ? ' active' : ''}" data-tab="conversations" role="tab">对话 <span class="cnt num">${convs.length}</span></button>
        <button class="tab${state.tab === 'calls' ? ' active' : ''}" data-tab="calls" role="tab">调用明细 <span class="cnt num">${r.calls_total}</span></button>
        <div class="tab-actions">${convActions}</div>
      </div>
      ${tabBody}
    </section>
    <details class="footnote">
      <summary>统计口径说明</summary>
      <ul>${NOTES_ZH.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>
    </details>`;

  // Wire pricing drawer
  document.getElementById('closePricing')?.addEventListener('click', () => {
    state.pricingOpen = false;
    render();
  });
  document.getElementById('savePricing')?.addEventListener('click', () => savePricing(false));
  document.getElementById('resetPricing')?.addEventListener('click', () => savePricing(true));

  // Wire day bar clicks
  const updateDayDetail = (day: string) => {
    state.selectedDay = state.selectedDay === day ? '' : day;
    main.querySelectorAll<SVGGElement>('g.day-col').forEach((g) =>
      g.classList.toggle('active', g.dataset.day === state.selectedDay),
    );
    const box = document.getElementById('dayDetail');
    if (!box) return;
    const agg = state.selectedDay ? r.by_day[state.selectedDay] : undefined;
    box.innerHTML = dayDetailHtml(state.selectedDay, agg);
    box.classList.toggle('open', Boolean(agg));
    document.getElementById('closeDay')?.addEventListener('click', () => updateDayDetail(state.selectedDay));
  };
  main.querySelectorAll<SVGGElement>('g.day-col').forEach((g) => {
    const pick = () => updateDayDetail(g.dataset.day || '');
    g.addEventListener('click', pick);
    g.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        pick();
      }
    });
  });
  document.getElementById('closeDay')?.addEventListener('click', () => updateDayDetail(state.selectedDay));

  // Wire tabs
  main.querySelectorAll<HTMLButtonElement>('button.tab').forEach((btn) =>
    btn.addEventListener('click', () => {
      state.tab = (btn.dataset.tab as TabKey) || 'models';
      render();
    }),
  );

  // Wire conversation filter click & clear
  main.querySelectorAll<HTMLTableRowElement>('tr.click').forEach((tr) =>
    tr.addEventListener('click', () => {
      const id = tr.dataset.conv || '';
      state.conversation = state.conversation === id ? '' : id;
      (document.getElementById('conv') as HTMLSelectElement).value = state.conversation;
      refresh();
    }),
  );
  document.getElementById('clearConv')?.addEventListener('click', () => {
    state.conversation = '';
    (document.getElementById('conv') as HTMLSelectElement).value = '';
    refresh();
  });

  // Wire sync conversation titles
  document.getElementById('syncTitles')?.addEventListener('click', async () => {
    try {
      await app.sendMessage({
        role: 'user',
        content: [{type: 'text', text: '同步 Token 用量统计看板的对话名称（运行 token-stats 技能的 sync_titles.py）'}],
      } as any);
      $('error').textContent = '';
      $('updated').textContent = '已请求同步，完成后点刷新';
    } catch (e: any) {
      $('error').textContent = '发送同步请求失败：' + (e?.message || e);
    }
  });

  $('updated').textContent = new Date(r.generated_at).toLocaleTimeString('zh-CN', {hour12: false});
}

function syncDaysSeg() {
  document.querySelectorAll<HTMLButtonElement>('#daysSeg button').forEach((b) =>
    b.classList.toggle('active', (b.dataset.days || '') === state.days),
  );
}

function syncCurrSeg() {
  document.querySelectorAll<HTMLButtonElement>('#currSeg button').forEach((b) =>
    b.classList.toggle('active', (b.dataset.curr || 'USD') === state.currency),
  );
}

function renderConvSelect() {
  const sel = document.getElementById('conv') as HTMLSelectElement;
  const opts = state.lastConvOptions;
  const html = ['<option value="">全部对话</option>']
    .concat(opts.map((c) => `<option value="${esc(c.id)}">${esc(c.title || '（无标题）')} · ${fmtN(c.total_tokens)}</option>`))
    .join('');
  if (sel.dataset.sig !== html) {
    sel.innerHTML = html;
    sel.dataset.sig = html;
  }
  sel.value = state.conversation;
}

function setLoading(on: boolean) {
  state.loading = on;
  $('refresh').classList.toggle('spin', on);
}

// ---------------------------------------------------------------- data
const app = new App({name: 'Token Stats', version: '0.4.0'}, {});

function applyResult(result: any) {
  const sc = result?.structuredContent;
  if (!sc) return;
  state.report = sc as Report;
  if (sc.filters) {
    state.days = sc.filters.days ? String(sc.filters.days) : '';
    state.conversation = sc.filters.conversation || '';
    syncDaysSeg();
  }
  $('error').textContent = '';
  render();
}

async function savePricing(reset: boolean) {
  if (state.loading) return;
  if (!app.getHostCapabilities()?.serverTools) {
    $('error').textContent = '当前界面不支持保存单价。';
    return;
  }
  const args: Record<string, unknown> = {reset};
  if (state.days) args.days = Number(state.days);
  if (state.conversation) args.conversation = state.conversation;
  if (!reset) {
    const fx = Number((document.getElementById('fxInput') as HTMLInputElement)?.value);
    if (fx > 0) args.usd_to_cny = fx;
    const models: Record<string, ModelPrice> = {};
    const defaults = state.report?.pricing?.defaults || {};
    document.querySelectorAll<HTMLTableRowElement>('#pricingPanel tr[data-pmodel]').forEach((tr) => {
      const m = tr.dataset.pmodel!;
      const getVal = (f: string) => (tr.querySelector<HTMLInputElement>(`input[data-field="${f}"]`)?.value ?? '').trim();
      const sIn = getVal('input'), sCa = getVal('cache_read'), sOut = getVal('output');
      if (sIn === '' || sCa === '' || sOut === '') return;
      const p: ModelPrice = {input: Number(sIn), cache_read: Number(sCa), output: Number(sOut)};
      if ([p.input, p.cache_read, p.output].some((v) => !Number.isFinite(v) || v < 0)) return;
      const d = defaults[m];
      if (!d || d.input !== p.input || d.cache_read !== p.cache_read || d.output !== p.output) {
        models[m] = p;
      }
    });
    args.models = models;
  }
  setLoading(true);
  try {
    const res = await app.callServerTool({name: 'app_save_pricing', arguments: args});
    if ((res as any).isError) throw new Error(JSON.stringify((res as any).content));
    state.pricingOpen = false;
    applyResult(res);
  } catch (e: any) {
    $('error').textContent = '保存单价失败：' + (e?.message || e);
  } finally {
    setLoading(false);
  }
}

async function refresh() {
  if (state.loading) return;
  if (!app.getHostCapabilities()?.serverTools) {
    $('error').textContent = '当前界面不支持刷新。';
    return;
  }
  setLoading(true);
  try {
    const args: Record<string, unknown> = {};
    if (state.days) args.days = Number(state.days);
    if (state.conversation) args.conversation = state.conversation;
    const res = await app.callServerTool({name: 'app_get_stats', arguments: args});
    if ((res as any).isError) throw new Error(JSON.stringify((res as any).content));
    applyResult(res);
  } catch (e: any) {
    $('error').textContent = '刷新失败：' + (e?.message || e);
  } finally {
    setLoading(false);
  }
}

app.ontoolresult = (params: any) => applyResult(params);
app.onhostcontextchanged = (ctx: any) => {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

function wireControls() {
  $('refresh').addEventListener('click', () => refresh());
  document.querySelectorAll<HTMLButtonElement>('#daysSeg button').forEach((btn) =>
    btn.addEventListener('click', () => {
      const next = btn.dataset.days || '';
      if (next === state.days) return;
      state.days = next;
      syncDaysSeg();
      refresh();
    }),
  );
  document.querySelectorAll<HTMLButtonElement>('#currSeg button').forEach((btn) =>
    btn.addEventListener('click', () => {
      const next = (btn.dataset.curr as Currency) || 'USD';
      if (next === state.currency) return;
      state.currency = next;
      syncCurrSeg();
      render();
    }),
  );
  $('pricingBtn').addEventListener('click', () => {
    state.pricingOpen = !state.pricingOpen;
    render();
  });
  ($('conv') as HTMLSelectElement).addEventListener('change', (e) => {
    state.conversation = (e.target as HTMLSelectElement).value;
    refresh();
  });
  $('auto').addEventListener('click', () => {
    state.auto = !state.auto;
    const btn = $('auto');
    btn.classList.toggle('on', state.auto);
    btn.setAttribute('aria-pressed', String(state.auto));
  });
  setInterval(() => {
    if (state.auto && document.visibilityState === 'visible') refresh();
  }, AUTO_REFRESH_MS);
}

async function start() {
  wireControls();
  render();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  setTimeout(() => {
    if (!state.report) refresh();
  }, 1500);
}

start().catch((e) => {
  $('error').textContent = '连接失败：' + (e?.message || e);
});
