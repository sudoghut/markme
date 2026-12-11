/**
 * 收益分布板块（docs/add-return-distribution.md §4、§5）。**只画，不判断** —— 判断在 `lib/distribution.ts`。
 *
 * 全部是 Server Component，**零新增客户端 JS**（§7）：`<title>`、`<details>`、`<pattern>` 都是原生能力。
 * 唯一的例外是 M23 的小图 ↔ 表格行定位：一个静态脚本 `public/jump.js`，不是客户端组件（docs/add-card-row-link.md）。
 * 这里只输出它要的属性与按钮（约定见 `lib/jump.ts`）。
 */
import type { CSSProperties } from "react";
import type { SkillPoint } from "@/lib/config";
import {
  CARD,
  COLORS,
  TABLE_HORIZON,
  type AxisSet,
  type Band,
  bandLowers,
  cardState,
  cellNum,
  bandParts,
  tickTexts,
  xTicks,
  fanSvg,
  pctFromLog,
  quantilesAt,
  rulerPos,
  symLabel,
  type DistRow,
  type Quantiles,
} from "@/lib/distribution";
import { Missing } from "./widgets";
import { JUMP_HINT, toRowLabel } from "@/lib/jump";

const DOT_PATTERN = "dist-dots";

/**
 * 全页共用的 `<pattern>`（§7）：独立的 0×0、`position:absolute`、`aria-hidden`、**不是** `display:none`
 * 的 `<svg><defs>` —— `display:none` 的 SVG 里的 pattern 在部分浏览器里引用不到。
 */
export function DistributionDefs({ axes = null, lowers = [] }: { axes?: AxisSet; lowers?: number[] } = {}) {
  return (
    <svg width="0" height="0" aria-hidden="true" style={{ position: "absolute" }} focusable="false">
      <defs>
        <pattern id={DOT_PATTERN} width="3" height="3" patternUnits="userSpaceOnUse">
          <rect x="0" y="0" width="1" height="1" fill={COLORS.ink950} />
        </pattern>
        {/* M21（§0.5 #5）：放大后的绘图组裁到绘图区 */}
        <clipPath id="dist-clip" clipPathUnits="userSpaceOnUse">
          <rect x={CARD.left} y={CARD.top} width={CARD.plotW} height={CARD.plotH} />
        </clipPath>
        {/* M21（§0.5 #6）：三套纵轴刻度与 x 轴刻度全池相同，每张图用 <use> 引用 */}
        {/* 分隔线与优势色带（池级，每张图相同）：内容由服务端从数字生成，与 fanSvg 的旧写法同一个函数 */}
        {axes ? <symbol id="dist-band" overflow="visible" dangerouslySetInnerHTML={{ __html: bandParts(lowers).join("") }} /> : null}
        {axes ? (
          <symbol id="dist-xt" overflow="visible">
            {xTicks().map((xt) => (
              <text key={xt.h} className="dt" x={xt.x} y={CARD.tickY} textAnchor={xt.anchor}>
                {xt.h}
              </text>
            ))}
          </symbol>
        ) : null}
        {axes
          ? ([95, 80, 50] as const).map((b) => (
              <symbol key={b} id={`dist-tk${b}`} overflow="visible">
                {tickTexts(axes[b]).map((tk) => (
                  <text key={tk.label} className="dt" x={CARD.left - 3} y={tk.y} textAnchor="end">
                    {tk.label}
                  </text>
                ))}
              </symbol>
            ))
          : null}
      </defs>
    </svg>
  );
}

// ---------------------------------------------------------------------------
// 表格列（§4.2）
// ---------------------------------------------------------------------------

/**
 * 一格（§4.2 M20，按实测采用的两行形态）：一行四个数（外侧 95% 两端取整，内侧 80% 两端一位小数，固定列宽网格，
 * 整列对齐）+ 对称线性尺上的嵌套条（粗段 q10–q90，须线到 q025/q975，0 竖线画在粗段之上）。
 */
export function DistRangeCell({ q, L }: { q: Quantiles | null; L: number | null }) {
  if (!q || L === null) return <Missing hint="分布暂不可用" />;
  const p = (x: number) => `${(rulerPos(x, L) * 100).toFixed(2)}%`;
  const span = (a: number, b: number) => `${((rulerPos(b, L) - rulerPos(a, L)) * 100).toFixed(2)}%`;
  const text =
    `80% 区间 ${pctFromLog(q.q10, 1)} 至 ${pctFromLog(q.q90, 1)}；` +
    `95% 区间 ${pctFromLog(q.q025, 1)} 至 ${pctFromLog(q.q975, 1)}`;
  return (
    // 数字在上、条在下（§4.2 的 M19 实测：并排放会把全池表格撑出 1104px 的容器）。
    <span className="inline-flex flex-col items-center gap-1">
      {/* 一行四个数，按位置读：外侧 95%（取整、zinc-400），内侧 80%（一位小数、zinc-200）。表头第二行写明「内 80% · 外 95%」。 */}
      <span className="dist-nums num text-xs leading-4" aria-hidden="true" title={text}>
        <span className="text-zinc-400">{cellNum(q.q025, 0)}</span>
        <span className="text-zinc-200">{cellNum(q.q10)}</span>
        <span className="text-zinc-200">{cellNum(q.q90)}</span>
        <span className="text-zinc-400">{cellNum(q.q975, 0)}</span>
      </span>
      <span className="relative inline-block h-1 w-20" aria-hidden="true" title={text}>
        {/* 须线 1px：q025–q975；不画底轨（§4.2）。 */}
        <span className="absolute top-1/2 h-px -translate-y-1/2 bg-zinc-300" style={{ left: p(q.q025), width: span(q.q025, q.q975) }} />
        {/* 粗段 4px：q10–q90。 */}
        <span className="absolute inset-y-0 bg-zinc-300" style={{ left: p(q.q10), width: span(q.q10, q.q90) }} />
        {/* 0 竖线：zinc-500，与粗段同高，画在粗段之上。 */}
        <span className="absolute inset-y-0 w-px bg-zinc-500" style={{ left: p(0) }} />
      </span>
      <span className="sr-only">{text}</span>
    </span>
  );
}

// ---------------------------------------------------------------------------
// 一张小图（§5.2、§5.3）
// ---------------------------------------------------------------------------

function summary(row: DistRow, upTo: number): string {
  const q = upTo >= TABLE_HORIZON ? quantilesAt(row, TABLE_HORIZON) : null;
  const md = row.date.slice(5);
  if (!q) return `${row.symbol}：按 ${md} 收盘，可用期限只到 ${upTo} 日`;
  const c = row.close_used;
  const usd = c === null ? "" : `（总回报等价 ${(c * Math.exp(q.q10)).toFixed(1)}–${(c * Math.exp(q.q90)).toFixed(1)} 美元）`;
  return (
    `${row.symbol}：按 ${md} 收盘${c === null ? "" : ` ${c.toFixed(2)} 美元`}，` +
    `${TABLE_HORIZON} 个交易日后的 80% 区间 ${pctFromLog(q.q10, 1)} 至 ${pctFromLog(q.q90, 1)}${usd}，` +
    `95% 区间 ${pctFromLog(q.q025, 1)} 至 ${pctFromLog(q.q975, 1)}`
  );
}

function Card({
  symbol,
  row,
  top3,
  poolMissing,
  M,
  lowers,
  axes,
  jump,
}: {
  symbol: string;
  row: DistRow | undefined;
  top3: boolean;
  poolMissing: boolean;
  M: number | null;
  lowers: number[];
  axes: AxisSet;
  /** 输出定位入口（`jumpEnabled`，docs/add-card-row-link.md §4.1）。 */
  jump: boolean;
}) {
  const st = cardState(row, poolMissing);
  const q10 = st.kind === "ok" && st.upTo >= TABLE_HORIZON && row ? quantilesAt(row, TABLE_HORIZON) : null;
  return (
    <figure className="m-0 w-[136px]" data-c={jump ? symbol : undefined}>
      {/* 标题区：固定两行、高 32px（§5.2），所以同一行网格里 SVG 顶边对齐 */}
      <figcaption className="h-8 text-xs leading-4">
        <span className="block overflow-hidden text-ellipsis whitespace-nowrap">
          {top3 ? <span className="text-accent">★ </span> : null}
          <span className="text-zinc-200">{symbol}</span>
          {st.kind === "ok" && st.upTo < 30 ? <span className="text-zinc-400"> · 仅至 {st.upTo} 日</span> : null}
        </span>
        <span className="num block overflow-hidden text-ellipsis whitespace-nowrap text-zinc-400">
          {st.kind !== "ok"
            ? " "
            : q10
              ? `${TABLE_HORIZON}日 ${pctFromLog(q10.q10)} / ${pctFromLog(q10.q90)}`
              : `${TABLE_HORIZON}日 —`}
        </span>
      </figcaption>
      <div className="mt-1" style={{ outline: `1px solid ${COLORS.ink700}` }}>
        {st.kind === "ok" && row && M !== null ? (
          // 一个字符串而不是 JSX 元素树：见 `fanSvg` 的说明（§7 体积）。内容全部由服务端从数字生成并转义。
          <div dangerouslySetInnerHTML={{ __html: fanSvg(row, st.upTo, M, lowers, summary(row, st.upTo), axes) }} />
        ) : (
          // 非理想态：HTML 盒子（SVG 文本不换行、会被裁，§7）
          <div className="flex h-[112px] w-[136px] items-center p-2 text-xs leading-4 text-zinc-400">
            {st.kind === "gray" ? st.text : "分布暂不可用"}
          </div>
        )}
      </div>
      {/* 键盘入口（docs/add-card-row-link.md §4.2）：空的、铺满、不接鼠标，只负责能被 Tab 到与画焦点框；
          必须是 <figure> 的最后一个子元素（读屏顺序：标题 → 扇面 → 这个按钮）。鼠标点击由脚本在 <figure> 上委托。 */}
      {jump ? <button className="jump" aria-label={toRowLabel(symbol)} /> : null}
    </figure>
  );
}

// ---------------------------------------------------------------------------
// 阵列（§5）
// ---------------------------------------------------------------------------

export type ArrayItem = { symbol: string; row: DistRow | undefined; top3: boolean; poolMissing: boolean };

export function DistributionArray({
  items,
  axes,
  Msyms,
  skill,
  orderLabel,
  staleD,
  note,
  jump,
}: {
  items: ArrayItem[];
  /** 三个量程（最外层 95% / 80% / 50%，§0.5 #5）；没有可画的行时为 null。 */
  axes: AxisSet;
  /** 各量程「由 X 决定」的标的。 */
  Msyms: Record<Band, string | null>;
  skill: SkillPoint[];
  orderLabel: string;
  /** 页面「数据截至」比分布日 D 新时，D 的日期（§5.5）；否则 null。 */
  staleD: string | null;
  /** 漂移句（§4.2，按正在展示的行的 spec_hash 选，`driftNote`）。 */
  note: string;
  /** 输出定位入口（`jumpEnabled`）。 */
  jump: boolean;
}) {
  // 与构建期核验同一个函数（缺任何一个期限就抛 —— 而构建期核验已经保证了它不缺）。
  const lowers = bandLowers(skill);
  const M = axes ? axes[95] : null;
  // 放大比例（§0.5 #5）：全池一个值，挂成 CSS 变量。
  const vars = axes ? ({ "--k80": String(axes[95] / axes[80]), "--k50": String(axes[95] / axes[50]) } as CSSProperties) : undefined;
  return (
    <section className="dist-arr mt-8" aria-labelledby="dist" style={vars}>
      <DistributionDefs axes={axes} lowers={lowers} />
      <h2 id="dist" className="text-sm font-medium text-zinc-200">
        未来 1–30 个交易日的收益分布
      </h2>
      <div className="mt-1 space-y-0.5 text-xs text-zinc-400">
        <p>
          顺序同上表（{orderLabel}）
          {axes ? (
            <>
              {" · "}
              {/* 三份，按显示中的最外层只显示一份（§0.5 #6） */}
              {([95, 80, 50] as const).map((b) => (
                <span key={b} className={`ax${b}`}>
                  <span className="num">纵轴 {symLabel(axes[b])}</span>
                  {Msyms[b] ? `（由 ${Msyms[b]} 决定）` : null}
                </span>
              ))}
            </>
          ) : null}
          {staleD ? ` · 以下为 ${staleD} 收盘的分布` : null}
        </p>
        <p>区间由内到外是 50% / 80% / 95%（可在下方选择显示哪几层）；标题是 80% 区间</p>
        <p>{note}</p>
        <p>
          底部色带：相对历史分布的优势，按置信区间下限着色，越亮越大（开发期 2012–2018，开盘锚定版本，1–2
          日只作示意；各期限均未检验，见方法论）
        </p>
        <p>外缘虚线：未验证（见方法论）；标题旁的 ★ 同上表，表示今日三强（20 日动量），与分布无关</p>
        {/* 必须是最后一个 <p>：默认 display:none，后面若还有兄弟，space-y 照样给它上边距，禁用 JS 时会差 2px（§4.2） */}
        {jump ? <p className="jump-hint">{JUMP_HINT}</p> : null}
      </div>
      {axes ? <BandToggles /> : null}
      <div className="mt-3 grid gap-2" style={{ gridTemplateColumns: "repeat(auto-fill, 136px)" }}>
        {items.map((it) => (
          <Card key={it.symbol} {...it} M={M} lowers={lowers} axes={axes} jump={jump} />
        ))}
      </div>
      <DetailsTables items={items} skill={skill} note={note} />
    </section>
  );
}

/**
 * 分层开关（§0.5 #1、#2）：原生复选框，默认全勾，状态由浏览器报给读屏；切换由 globals.css 的 `:has()` 规则完成，
 * 零客户端 JS、不发请求、不进 URL。
 */
function BandToggles() {
  return (
    <fieldset className="dist-bt mt-2 flex-wrap items-center gap-x-3 gap-y-1 text-xs">
      <legend className="float-left mr-1 text-zinc-400">显示</legend>
      {([50, 80, 95] as const).map((b) => (
        <label key={b} className="num inline-flex min-h-6 cursor-pointer items-center gap-1 text-zinc-200">
          <input type="checkbox" id={`bt${b}`} className="bt accent-zinc-300" defaultChecked autoComplete="off" />
          {b}% 区间
        </label>
      ))}
    </fieldset>
  );
}

/** 阵列不可用时（§5.5「整块软失败」）：说一句话，不消失。 */
export function DistributionUnavailable() {
  return (
    <section className="mt-8" aria-labelledby="dist">
      <h2 id="dist" className="text-sm font-medium text-zinc-200">
        未来 1–30 个交易日的收益分布
      </h2>
      <p className="mt-1 text-xs text-zinc-400">分布暂不可用</p>
    </section>
  );
}

// ---------------------------------------------------------------------------
// 「以表格查看」（§5.4）
// ---------------------------------------------------------------------------

const TABLE_HS = [1, 5, 10, 20, 30];

function DetailsTables({ items, skill, note }: { items: ArrayItem[]; skill: SkillPoint[]; note: string }) {
  const rng = (q: Quantiles | null, lo: keyof Quantiles, hi: keyof Quantiles) =>
    q ? `${pctFromLog(q[lo], 1)} 至 ${pctFromLog(q[hi], 1)}` : "—";
  return (
    <details className="mt-3 text-xs text-zinc-400">
      <summary className="cursor-pointer py-1">以表格查看</summary>
      <div role="region" aria-label="各标的收益区间" tabIndex={0} className="mt-2 overflow-auto">
        <table className="num w-full min-w-[56rem] border-collapse">
          <caption className="py-1 text-left text-zinc-400">
            各标的收益区间（简单收益；80% 区间 / 95% 区间）。{note}
          </caption>
          <thead>
            <tr>
              <th scope="col" className="frozen-col px-2 py-1 text-left">标的</th>
              {TABLE_HS.map((h) => (
                <th key={h} scope="col" className="px-2 py-1 text-right">
                  {h} 日
                </th>
              ))}
              <th scope="col" className="px-2 py-1 text-right">{TABLE_HORIZON} 日总回报等价（美元）</th>
            </tr>
          </thead>
          <tbody>
            {items.map(({ symbol, row, poolMissing }) => {
              const st = cardState(row, poolMissing);
              if (st.kind !== "ok" || !row) {
                return (
                  <tr key={symbol} className="border-t border-ink-800">
                    <th scope="row" className="frozen-col px-2 py-1 text-left font-normal text-zinc-200">{symbol}</th>
                    <td colSpan={TABLE_HS.length + 1} className="px-2 py-1">{st.kind === "gray" ? st.text : ""}</td>
                  </tr>
                );
              }
              const q10 = quantilesAt(row, TABLE_HORIZON);
              const c = row.close_used;
              return (
                <tr key={symbol} className="border-t border-ink-800">
                  <th scope="row" className="frozen-col px-2 py-1 text-left font-normal text-zinc-200">{symbol}</th>
                  {TABLE_HS.map((h) => {
                    const q = h <= st.upTo ? quantilesAt(row, h) : null;
                    return (
                      <td key={h} className="whitespace-nowrap px-2 py-1 text-right">
                        {q ? `${rng(q, "q10", "q90")} / ${rng(q, "q025", "q975")}` : "—"}
                      </td>
                    );
                  })}
                  <td className="whitespace-nowrap px-2 py-1 text-right">
                    {q10 && c !== null
                      ? `${(c * Math.exp(q10.q10)).toFixed(1)}–${(c * Math.exp(q10.q90)).toFixed(1)} / ` +
                        `${(c * Math.exp(q10.q025)).toFixed(1)}–${(c * Math.exp(q10.q975)).toFixed(1)}`
                      : "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div role="region" aria-label="各期限相对历史分布的优势" tabIndex={0} className="mt-3 overflow-auto">
        <table className="num min-w-[24rem] border-collapse">
          <caption className="py-1 text-left text-zinc-400">
            底部色带的文字版：各期限相对历史分布的优势；下限 = 95% 置信区间下限（开发期，开盘锚定版本；1–2 日只作示意）
          </caption>
          <thead>
            <tr>
              <th scope="col" className="px-2 py-1 text-right">期限</th>
              <th scope="col" className="px-2 py-1 text-right">下限</th>
              <th scope="col" className="px-2 py-1 text-left">是否区分出来</th>
            </tr>
          </thead>
          <tbody>
            {skill.map((p) => (
              <tr key={p.h} className="border-t border-ink-800">
                <th scope="row" className="px-2 py-1 text-right font-normal">{p.h} 日</th>
                <td className="px-2 py-1 text-right">{`${p.lo > 0 ? "+" : p.lo < 0 ? "−" : ""}${Math.abs(p.lo * 100).toFixed(2)}%`}</td>
                <td className="px-2 py-1 text-left">
                  {p.lo > 0 ? "下限为正" : "未区分出来（区间跨 0）"}
                  {p.h <= 2 ? "（只作示意）" : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
