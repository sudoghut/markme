/**
 * 收益分布板块（docs/add-return-distribution.md §4、§5）。**只画，不判断** —— 判断在 `lib/distribution.ts`。
 *
 * 全部是 Server Component，**零新增客户端 JS**（§7）：`<title>`、`<details>`、`<pattern>` 都是原生能力。
 */
import type { SkillPoint } from "@/lib/config";
import {
  CARD,
  COLORS,
  DRIFT_NOTE,
  TABLE_HORIZON,
  bandColor,
  bandParam,
  bandPolygon,
  bandSegment,
  cardState,
  edgeLine,
  half,
  innerEdgeSegments,
  pctFromLog,
  quantilesAt,
  rulerPos,
  widthText,
  xAt,
  yAt,
  yTicks,
  type DistRow,
  type Quantiles,
} from "@/lib/distribution";
import { Missing } from "./widgets";

const DOT_PATTERN = "dist-dots";

/**
 * 全页共用的 `<pattern>`（§7）：独立的 0×0、`position:absolute`、`aria-hidden`、**不是** `display:none`
 * 的 `<svg><defs>` —— `display:none` 的 SVG 里的 pattern 在部分浏览器里引用不到。
 */
export function DistributionDefs() {
  return (
    <svg width="0" height="0" aria-hidden="true" style={{ position: "absolute" }} focusable="false">
      <defs>
        <pattern id={DOT_PATTERN} width="3" height="3" patternUnits="userSpaceOnUse">
          <rect x="0" y="0" width="1" height="1" fill={COLORS.ink950} />
        </pattern>
      </defs>
    </svg>
  );
}

// ---------------------------------------------------------------------------
// 表格列（§4.2）
// ---------------------------------------------------------------------------

/** 一格：「宽 10.7%」+ 对数尺上的区间条（粗段 q10–q90，须线到 q025/q975，0 竖线画在粗段之上）。 */
export function DistRangeCell({ q, L }: { q: Quantiles | null; L: number | null }) {
  if (!q || L === null) return <Missing hint="分布暂不可用" />;
  const p = (x: number) => `${(rulerPos(x, L) * 100).toFixed(2)}%`;
  const span = (a: number, b: number) => `${((rulerPos(b, L) - rulerPos(a, L)) * 100).toFixed(2)}%`;
  const text =
    `80% 区间 ${pctFromLog(q.q10, 1)} 至 ${pctFromLog(q.q90, 1)}；` +
    `95% 区间 ${pctFromLog(q.q025, 1)} 至 ${pctFromLog(q.q975, 1)}`;
  return (
    <span className="inline-flex items-center gap-2">
      <span className="num w-16 text-right text-zinc-200">{widthText(q)}</span>
      <span className="relative inline-block h-1 w-24" aria-hidden="true" title={text}>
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
  const usd = c === null ? "" : `（${(c * Math.exp(q.q10)).toFixed(1)}–${(c * Math.exp(q.q90)).toFixed(1)} 美元）`;
  return (
    `${row.symbol}：按 ${md} 收盘 ${c === null ? "" : `${c.toFixed(2)} 美元`}，` +
    `${TABLE_HORIZON} 个交易日后的 80% 区间 ${pctFromLog(q.q10, 1)} 至 ${pctFromLog(q.q90, 1)}${usd}，` +
    `95% 区间 ${pctFromLog(q.q025)} 至 ${pctFromLog(q.q975)}`
  );
}

function FanSvg({ row, upTo, M, lowers }: { row: DistRow; upTo: number; M: number; lowers: number[] }) {
  const zeroY = half(yAt(0, M)) + 0.5;
  const dash = "3 2"; // 未验证：外缘一律虚线（§5.3）
  const edges: { lo: keyof Quantiles; hi: keyof Quantiles; color: string }[] = [
    { lo: "q025", hi: "q975", color: COLORS.zinc400 },
    { lo: "q10", hi: "q90", color: COLORS.zinc300 },
    { lo: "q25", hi: "q75", color: COLORS.zinc200 },
  ];
  return (
    <svg width={CARD.w} height={CARD.h} role="img" style={{ display: "block" }}>
      <title>{summary(row, upTo)}</title>
      {/* 由下到上：三层填充 → 0% 线 → 三层外缘描边 → 色带（§5.3） */}
      <polygon points={bandPolygon(row, upTo, "q025", "q975", M)} fill={COLORS.fill95} />
      <polygon points={bandPolygon(row, upTo, "q10", "q90", M)} fill={COLORS.fill80} />
      <polygon points={bandPolygon(row, upTo, "q25", "q75", M)} fill={COLORS.fill50} />
      <line x1={CARD.left} x2={CARD.left + CARD.plotW} y1={zeroY} y2={zeroY} stroke={COLORS.zinc400} strokeWidth="1" />
      {edges.map((e, i) =>
        i === 0 ? (
          <g key={e.lo}>
            <polyline points={edgeLine(row, upTo, e.hi, M)} fill="none" stroke={e.color} strokeWidth="1" strokeDasharray={dash} />
            <polyline points={edgeLine(row, upTo, e.lo, M)} fill="none" stroke={e.color} strokeWidth="1" strokeDasharray={dash} />
          </g>
        ) : (
          // 内层外缘与外侧那条间距 < 1.5px 时只画外侧（§5.2），所以内层按段画。
          <g key={e.lo}>
            {innerEdgeSegments(row, upTo, e.hi, edges[i - 1]!.hi, M).map((pts, k) => (
              <polyline key={`h${k}`} points={pts} fill="none" stroke={e.color} strokeWidth="1" strokeDasharray={dash} />
            ))}
            {innerEdgeSegments(row, upTo, e.lo, edges[i - 1]!.lo, M).map((pts, k) => (
              <polyline key={`l${k}`} points={pts} fill="none" stroke={e.color} strokeWidth="1" strokeDasharray={dash} />
            ))}
          </g>
        ),
      )}
      {/* 纵轴刻度（简单收益标签，右对齐，离绘图区 3px） */}
      {yTicks(M).map((t) => (
        <text
          key={t.label}
          x={CARD.left - 3}
          y={yAt(t.x, M) + 3.5}
          textAnchor="end"
          fontSize="10"
          fill={COLORS.zinc400}
          style={{ fontVariantNumeric: "tabular-nums" }}
        >
          {t.label}
        </text>
      ))}
      <line x1="0" x2={CARD.w} y1={CARD.sepY} y2={CARD.sepY} stroke={COLORS.ink800} strokeWidth="1" />
      <Band lowers={lowers} />
      {[1, 5, 10, 20, 30].map((h) => (
        <text
          key={h}
          x={xAt(h)}
          y={CARD.tickY}
          textAnchor={h === 1 ? "start" : h === 30 ? "end" : "middle"}
          fontSize="10"
          fill={COLORS.zinc400}
        >
          {h}
        </text>
      ))}
    </svg>
  );
}

/** 优势色带（§5.3）：按置信区间下限着色，h = 1、2 叠稀疏点纹（只作示意）。 */
function Band({ lowers }: { lowers: number[] }) {
  return (
    <g aria-hidden="true">
      {lowers.map((lo, i) => {
        const h = i + 1;
        const [a, b] = bandSegment(h);
        return <rect key={h} x={a} y={CARD.bandY} width={b - a} height={CARD.bandH} fill={bandColor(bandParam(lo))} />;
      })}
      {[1, 2].map((h) => {
        const [a, b] = bandSegment(h);
        return <rect key={`d${h}`} x={a} y={CARD.bandY} width={b - a} height={CARD.bandH} fill={`url(#${DOT_PATTERN})`} />;
      })}
    </g>
  );
}

function Card({
  symbol,
  row,
  top3,
  poolMissing,
  M,
  lowers,
}: {
  symbol: string;
  row: DistRow | undefined;
  top3: boolean;
  poolMissing: boolean;
  M: number | null;
  lowers: number[];
}) {
  const st = cardState(row, poolMissing);
  const q10 = st.kind === "ok" && st.upTo >= TABLE_HORIZON && row ? quantilesAt(row, TABLE_HORIZON) : null;
  return (
    <figure className="m-0 w-[136px]">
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
          <FanSvg row={row} upTo={st.upTo} M={M} lowers={lowers} />
        ) : (
          // 非理想态：HTML 盒子（SVG 文本不换行、会被裁，§7）
          <div className="flex h-[112px] w-[136px] items-center p-2 text-xs leading-4 text-zinc-400">
            {st.kind === "gray" ? st.text : "分布暂不可用"}
          </div>
        )}
      </div>
    </figure>
  );
}

// ---------------------------------------------------------------------------
// 阵列（§5）
// ---------------------------------------------------------------------------

export type ArrayItem = { symbol: string; row: DistRow | undefined; top3: boolean; poolMissing: boolean };

export function DistributionArray({
  items,
  M,
  Msym,
  skill,
  orderLabel,
  staleD,
}: {
  items: ArrayItem[];
  M: number | null;
  Msym: string | null;
  skill: SkillPoint[];
  orderLabel: string;
  /** 页面「数据截至」比分布日 D 新时，D 的日期（§5.5）；否则 null。 */
  staleD: string | null;
}) {
  const lowers = Array.from({ length: 30 }, (_, i) => skill.find((p) => p.h === i + 1)?.lo ?? -1);
  return (
    <section className="mt-8" aria-labelledby="dist">
      <DistributionDefs />
      <h2 id="dist" className="text-sm font-medium text-zinc-200">
        未来 1–30 个交易日的收益分布
      </h2>
      <div className="mt-1 space-y-0.5 text-xs text-zinc-400">
        <p>
          顺序同上表（{orderLabel}）
          {M !== null ? (
            <>
              {" · "}
              <span className="num">
                纵轴 {pctFromLog(-M)} … {pctFromLog(M)}
              </span>
              {Msym ? `（由 ${Msym} 决定）` : null}
            </>
          ) : null}
          {staleD ? ` · 以下为 ${staleD} 收盘的分布` : null}
        </p>
        <p>三层由内到外是 50% / 80% / 95% 区间；标题与表格列都是 80% 区间</p>
        <p>{DRIFT_NOTE}</p>
        <p>
          底部色带：相对历史分布的优势，按置信区间下限着色，越亮越大（开发期 2012–2018，开盘锚定版本，1–2
          日只作示意；各期限均未检验，见方法论）
        </p>
        <p>区间外缘虚线：覆盖率尚未验证（收盘锚定版本）；标题旁的 ★ 同上表，表示今日三强（20 日动量），与分布无关</p>
      </div>
      <div className="mt-3 grid gap-2" style={{ gridTemplateColumns: "repeat(auto-fill, 136px)" }}>
        {items.map((it) => (
          <Card key={it.symbol} {...it} M={M} lowers={lowers} />
        ))}
      </div>
      <DetailsTables items={items} skill={skill} />
    </section>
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

function DetailsTables({ items, skill }: { items: ArrayItem[]; skill: SkillPoint[] }) {
  const rng = (q: Quantiles | null, lo: keyof Quantiles, hi: keyof Quantiles) =>
    q ? `${pctFromLog(q[lo], 1)} 至 ${pctFromLog(q[hi], 1)}` : "—";
  return (
    <details className="mt-3 text-xs text-zinc-400">
      <summary className="cursor-pointer py-1">以表格查看</summary>
      <div role="region" aria-label="各标的收益区间" tabIndex={0} className="mt-2 overflow-auto">
        <table className="num w-full min-w-[56rem] border-collapse">
          <caption className="py-1 text-left text-zinc-400">
            各标的收益区间（简单收益；80% 区间 / 95% 区间）。{DRIFT_NOTE}
          </caption>
          <thead>
            <tr>
              <th scope="col" className="frozen-col px-2 py-1 text-left">标的</th>
              {TABLE_HS.map((h) => (
                <th key={h} scope="col" className="px-2 py-1 text-right">
                  {h} 日
                </th>
              ))}
              <th scope="col" className="px-2 py-1 text-right">{TABLE_HORIZON} 日（美元）</th>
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
                        {rng(q, "q10", "q90")} / {rng(q, "q025", "q975")}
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
        <table className="num border-collapse">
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
