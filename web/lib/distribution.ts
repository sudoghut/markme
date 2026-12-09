/**
 * 收益分布板块的**纯逻辑**（docs/add-return-distribution.md §4、§5、§7）。
 *
 * 组件只负责把这里算好的数画出来；几何、配色、文案、状态判断全在这里，用 `node:test` 逐条断言
 * （`lib/distribution.test.ts`）—— 同 `lib/rates.ts` 的做法：逻辑放在组件里就只能靠肉眼验收。
 *
 * 口径提醒（§0.1）：
 * - **不出方向**：这里没有任何函数读 `q50` 或触及概率；视图本来也不提供（§8）。
 * - 分位数是**对数收益**；刻度、条与印出来的数一律用**简单收益**（`exp(x) − 1`），刻度上下对称（M20，§0.4）。
 */

// ---------------------------------------------------------------------------
// 视图行（`v_distribution_latest`，§8）
// ---------------------------------------------------------------------------

export const HORIZONS = Array.from({ length: 30 }, (_, i) => i + 1);
export const TABLE_HORIZON = 10;

export type Status =
  | "ok"
  | "insufficient_history"
  | "missing_session"
  | "missing_ohlc"
  | "bad_bar"
  | "source_mismatch"
  | "fetch_failed"
  | "fit_failed";

/** 视图一行：每个标的一行，数组按期限 1..30 排好（下标 0 = 1 日）。 */
export type DistRow = {
  symbol: string;
  date: string;
  spec_hash: string;
  close_used: number | null;
  status: Status[];
  q025: (number | null)[];
  q10: (number | null)[];
  q25: (number | null)[];
  q75: (number | null)[];
  q90: (number | null)[];
  q975: (number | null)[];
};

/** 一个期限的六个画图分位数（对数收益）。 */
export type Quantiles = { q025: number; q10: number; q25: number; q75: number; q90: number; q975: number };

/** 第 h 期（1..30）的分位数；该期不是 ok 或有任一缺失时为 `null`。 */
export function quantilesAt(row: DistRow, h: number): Quantiles | null {
  const i = h - 1;
  if (row.status[i] !== "ok") return null;
  const q = {
    q025: row.q025[i],
    q10: row.q10[i],
    q25: row.q25[i],
    q75: row.q75[i],
    q90: row.q90[i],
    q975: row.q975[i],
  };
  for (const v of Object.values(q)) if (typeof v !== "number" || !Number.isFinite(v)) return null;
  return q as Quantiles;
}

/** 连续可用的期限数（§5.5：在第一个非 ok 期限处截断扇面）。0 = 一个都没有。 */
export function okPrefix(row: DistRow): number {
  let n = 0;
  for (const h of HORIZONS) {
    if (quantilesAt(row, h) === null) break;
    n = h;
  }
  return n;
}

// ---------------------------------------------------------------------------
// 非理想态（§5.5）
// ---------------------------------------------------------------------------

export type CardState =
  | { kind: "ok"; upTo: number }
  | { kind: "gray"; text: string; cell: string };

/**
 * 一个标的的卡片与表格单元该怎么画。`row` 为 `undefined` 表示该标的在 D 日没有分布行；
 * `poolRowMissing` 为 `true` 表示全池表格里这一行本身就是「数据缺失」。
 */
export function cardState(row: DistRow | undefined, poolRowMissing: boolean): CardState {
  if (poolRowMissing) return { kind: "gray", text: "数据缺失", cell: "数据缺失" };
  if (!row) return { kind: "gray", text: "分布未更新", cell: "未更新" };
  const upTo = okPrefix(row);
  if (upTo > 0) return { kind: "ok", upTo };
  const s = row.status[0];
  switch (s) {
    case "insufficient_history":
      return { kind: "gray", text: "历史不足（满 30 日需 1,312 根）", cell: "历史不足" };
    case "missing_session":
    case "missing_ohlc":
    case "bad_bar":
      return { kind: "gray", text: "数据有缺口或异常，今日不出分布", cell: "数据异常" };
    case "source_mismatch":
      return { kind: "gray", text: "收盘价对不上，今日不出分布", cell: "对账失败" };
    default:
      // fetch_failed / fit_failed，以及 ok 却有缺失值（不该发生，按计算失败处理，不画错数）
      return { kind: "gray", text: "今日计算失败", cell: "计算失败" };
  }
}

// ---------------------------------------------------------------------------
// 数字与文案
// ---------------------------------------------------------------------------

const MINUS = "−";

/** 对数收益 → 简单收益百分比文本，带常驻符号与真减号，`digits` 位小数。 */
export function pctFromLog(x: number, digits = 0): string {
  const r = Math.expm1(x) * 100;
  const body = Math.abs(r).toFixed(digits);
  if (Number(body) === 0) return `${body}%`;
  return `${r > 0 ? "+" : MINUS}${body}%`;
}

/** 80% 区间的宽度（简单收益，`exp(q90) − exp(q10)`）：表格按它排序（§4.2、§4.3）。 */
export function width80(q: Quantiles): number {
  return Math.exp(q.q90) - Math.exp(q.q10);
}

/** 表格单元格里的数：简单收益百分数（默认一位小数，95% 两端取整），常驻符号、真减号，**不带 %**（§4.2 M20）。 */
export function cellNum(x: number, digits = 1): string {
  const r = Math.expm1(x) * 100;
  const body = Math.abs(r).toFixed(digits);
  if (Number(body) === 0) return body;
  return `${r > 0 ? "+" : MINUS}${body}`;
}

/** low-buy T-029 夹具（formula_version 2，去漂移）的 spec_hash；管道测试断言它等于 config 的 spec_hash。 */
export const DRIFT_REMOVED_SPEC = "603bcf16050bc22014dd030ab0dfccd23efb8acaf8240d2d03da0e178d16f91c";
/** M17–M19 上线时的模型（含漂移）。 */
export const DRIFT_INCLUDED_SPEC = "0b1302dfe2ea5328b32249faaad1895d5087eaf3326a3ca3571de2dc74e7c034";

/** 漂移句（§4.2「漂移句（M20 定稿）」）：哈希 → 句子。未知哈希不对漂移下任何断言。 */
export const DRIFT_NOTES: Record<string, string> = {
  [DRIFT_REMOVED_SPEC]: "已去除平均漂移；上下不对称来自复利（对数上同幅的涨跌印成 −26% / +35%）与分布形状，不是方向预测",
  [DRIFT_INCLUDED_SPEC]: "区间含过去五年的平均漂移，且按百分比印出时上沿天然更长；不对称不是方向预测",
};
export const DRIFT_NOTE_NEUTRAL = "不对称不是方向预测";

/**
 * 按**正在展示的**分布行整体选漂移句（§4.2）：全部同一个已知哈希 → 那一句；混合或未知 → 中性句。
 * caption、排序 title、阵列说明各只有一句，所以不逐行选。
 */
export function driftNote(specHashes: string[]): string {
  const set = new Set(specHashes);
  const h = specHashes[0];
  if (set.size !== 1 || h === undefined) return DRIFT_NOTE_NEUTRAL;
  return DRIFT_NOTES[h] ?? DRIFT_NOTE_NEUTRAL;
}

// ---------------------------------------------------------------------------
// 表格列：对称的简单收益线性尺（§4.2 M20）
// ---------------------------------------------------------------------------

/** 一组分位数里离 0 最远的简单收益（`max(1 − exp(q025), exp(q975) − 1)`）。 */
export function reach(q: Quantiles): number {
  return reachOf(q, "q025", "q975");
}

/** 一层（lo/hi 两个分位数）离 0 最远的简单收益。 */
export function reachOf(q: Quantiles, lo: keyof Quantiles, hi: keyof Quantiles): number {
  return Math.max(-Math.expm1(q[lo]), Math.expm1(q[hi]));
}

// ---------------------------------------------------------------------------
// 小图分层开关（§0.5 M21）：纯 CSS 切换，服务端预先算好三个量程
// ---------------------------------------------------------------------------

export type Band = 50 | 80 | 95;
/** 由内到外。 */
export const BANDS: readonly Band[] = [50, 80, 95];
/** 每一层的下沿、上沿分位数。 */
export const BAND_KEYS: Record<Band, readonly [keyof Quantiles, keyof Quantiles]> = {
  50: ["q25", "q75"],
  80: ["q10", "q90"],
  95: ["q025", "q975"],
};

/** 三个量程：最外层分别是 95% / 80% / 50% 时（§0.5 #5）。全为 null 表示没有可画的行。 */
export type AxisSet = Record<Band, number> | null;

export function axisSet(rows: DistRow[]): AxisSet {
  const m95 = yRange(rows, 95);
  const m80 = yRange(rows, 80);
  const m50 = yRange(rows, 50);
  return m95 === null || m80 === null || m50 === null ? null : { 95: m95, 80: m80, 50: m50 };
}

/** 尺子半宽 P（简单收益）：池内 10 日 `reach`，向上取整到 5%；没有 ok 行时为 `null`。 */
export function rulerHalfWidth(qs: (Quantiles | null)[]): number | null {
  let m = 0;
  let any = false;
  for (const q of qs) {
    if (!q) continue;
    any = true;
    m = Math.max(m, reach(q));
  }
  if (!any || !Number.isFinite(m)) return null;
  return Math.max(0.05, Math.ceil(m / 0.05 - 1e-9) * 0.05);
}

/** 尺子上的位置（0..1）：对数值 x 换成简单收益后在 [−P, P] 里。 */
export function rulerPos(x: number, P: number): number {
  return Math.min(1, Math.max(0, (Math.expm1(x) + P) / (2 * P)));
}

/** 「±40%」这类对称标签（P 是简单收益）。 */
export function symLabel(P: number): string {
  return `±${Math.round(P * 100)}%`;
}

// ---------------------------------------------------------------------------
// 小图几何（§5.2、§7）：136×112 的固定 SVG
// ---------------------------------------------------------------------------

export const CARD = {
  w: 136,
  h: 112,
  left: 36,
  plotW: 96,
  right: 4,
  top: 8,
  plotH: 80,
  /** 分隔线（1px）落在 .5 坐标上（§7），避免糊成 2px。 */
  sepY: 94.5,
  bandY: 95,
  bandH: 3,
  tickY: 108,
} as const;

/** √h 刻度：期限 h 在绘图区里的 x（像素）。 */
export function xAt(h: number): number {
  const t = (Math.sqrt(h) - 1) / (Math.sqrt(30) - 1);
  return CARD.left + t * CARD.plotW;
}

/** 色带第 h 段的左右边界：与相邻期限位置的中点（h=1 从左缘起、h=30 到右缘止）。 */
export function bandSegment(h: number): [number, number] {
  const lo = h === 1 ? CARD.left : (xAt(h - 1) + xAt(h)) / 2;
  const hi = h === 30 ? CARD.left + CARD.plotW : (xAt(h) + xAt(h + 1)) / 2;
  return [lo, hi];
}

/**
 * 纵轴量程 M（简单收益，§5.2 M20）：池内所有画出的 ok 期限的 `reach` 再留 10%，向上取整到 10%
 * （超过 100% 时取整到 20%），所以 `M/2` 总是整数百分比；没有 ok 行时为 `null`。
 */
export function yRange(rows: DistRow[], outer: Band = 95): number | null {
  const [lo, hi] = BAND_KEYS[outer];
  let m = 0;
  let any = false;
  for (const r of rows) {
    // 只看扇面画到的期限（与 okPrefix 一致；截断之后的期限不画，也不参与量程）。
    for (let h = 1; h <= okPrefix(r); h++) {
      const q = quantilesAt(r, h);
      if (!q) continue;
      any = true;
      m = Math.max(m, reachOf(q, lo, hi));
    }
  }
  if (!any || !Number.isFinite(m)) return null;
  const raw = m * 1.1;
  const step = raw > 1 ? 0.2 : 0.1;
  return Math.max(0.1, Math.ceil(raw / step - 1e-9) * step);
}

/** 简单收益 r 在绘图区里的 y（像素，向上为正；量程 ±M 线性）。 */
export function yAtSimple(r: number, M: number): number {
  return CARD.top + (CARD.plotH / 2) * (1 - r / M);
}

/** 对数收益 x 在绘图区里的 y：先换成简单收益（M20：纵轴是线性百分比）。 */
export function yAt(x: number, M: number): number {
  return yAtSimple(Math.expm1(x), M);
}

/** 坐标取整到 0.5px（§7）。 */
export function half(v: number): number {
  return Math.round(v * 2) / 2;
}

/** 纵轴五个刻度：值（简单收益）与成对对称的标签（`+60%` / `−60%`）。 */
export function yTicks(M: number): { r: number; label: string }[] {
  return [M, M / 2, 0, -M / 2, -M].map((r) => {
    const p = Math.round(Math.abs(r) * 100);
    return { r, label: p === 0 ? "0%" : `${r > 0 ? "+" : MINUS}${p}%` };
  });
}

/**
 * 实际画的期限（§7 的降级：未压缩 HTML 增量实测超过 250 KB，所以每张图从 30 点降到 18 点 ——
 * 1–5 日逐日，之后 7、9、…、29 隔日，再加 30）。截断的扇面在最后一个可用期限处收尾。
 */
export const DRAWN_HORIZONS = [1, 2, 3, 4, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23, 25, 27, 29, 30];

export function drawnHorizons(upTo: number): number[] {
  const hs = DRAWN_HORIZONS.filter((h) => h <= upTo);
  if (upTo > 0 && hs[hs.length - 1] !== upTo) hs.push(upTo);
  return hs;
}

/** 第 upTo 期以内，一层带子（lo/hi 两条分位数）的闭合多边形 `points`。 */
export function bandPolygon(
  row: DistRow,
  upTo: number,
  lo: keyof Quantiles,
  hi: keyof Quantiles,
  M: number,
): string {
  const top: string[] = [];
  const bottom: string[] = [];
  for (const h of drawnHorizons(upTo)) {
    const q = quantilesAt(row, h);
    if (!q) break;
    top.push(`${half(xAt(h))},${half(yAt(q[hi], M))}`);
    bottom.unshift(`${half(xAt(h))},${half(yAt(q[lo], M))}`);
  }
  return [...top, ...bottom].join(" ");
}

/** 一条外缘折线 `points`。 */
export function edgeLine(row: DistRow, upTo: number, key: keyof Quantiles, M: number): string {
  const pts: string[] = [];
  for (const h of drawnHorizons(upTo)) {
    const q = quantilesAt(row, h);
    if (!q) break;
    pts.push(`${half(xAt(h))},${half(yAt(q[key], M))}`);
  }
  return pts.join(" ");
}

// ---------------------------------------------------------------------------
// 配色（§7）
// ---------------------------------------------------------------------------

export const COLORS = {
  ink950: "#0b0d10",
  ink800: "#1a1f26",
  ink700: "#252b34",
  zinc200: "#e4e4e7",
  zinc300: "#d4d4d8",
  zinc400: "#a1a1aa",
  zinc500: "#71717a",
  /** 带子填充：zinc-400 以 0.05 / 0.10 / 0.16 合成到 ink-950 上（不透明，§7）。 */
  fill95: "#121418",
  fill80: "#1a1c1f",
  fill50: "#232529",
} as const;

function hexToRgb(h: string): [number, number, number] {
  const n = parseInt(h.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function rgbToHex([r, g, b]: [number, number, number]): string {
  return `#${[r, g, b].map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;
}

/** 合成：前景 `fg` 以不透明度 `a` 叠在 `bg` 上。 */
export function composite(fg: string, a: number, bg: string): string {
  const f = hexToRgb(fg);
  const b = hexToRgb(bg);
  return rgbToHex([0, 1, 2].map((i) => f[i]! * a + b[i]! * (1 - a)) as [number, number, number]);
}

/** 色带的插值参数：`clamp(下限 / 0.025, 0, 1)`；下限 ≤ 0（区间跨 0）一律 0（§5.3）。 */
export function bandParam(lower: number): number {
  if (!Number.isFinite(lower) || lower <= 0) return 0;
  return Math.min(1, lower / 0.025);
}

/** 色带颜色：`ink-700` → `zinc-300` 线性插值。 */
export function bandColor(t: number): string {
  const a = hexToRgb(COLORS.ink700);
  const b = hexToRgb(COLORS.zinc300);
  return rgbToHex([0, 1, 2].map((i) => a[i]! + (b[i]! - a[i]!) * t) as [number, number, number]);
}

/** 点纹在一段宽 `w` 像素、高 3px 的色带里的实际覆盖率（1px 点、横纵间距 3px、从段左缘对齐）。 */
export function dotCoverage(x0: number, x1: number): number {
  const w = x1 - x0;
  if (w <= 0) return 0;
  // 点的横坐标：3 的倍数落在 [x0, x1) 里的个数；色带 3px 高里有 1 行点。
  const first = Math.ceil(x0 / 3) * 3;
  const nx = first < x1 ? Math.floor((x1 - 1e-9 - first) / 3) + 1 : 0;
  return nx / (w * CARD.bandH);
}

/**
 * 构建期亮度核验（§5.3）：h = 1、2 两段叠点纹后的插值参数，各自都必须高于 h ≥ 3 各段的最大值。
 * 返回失败说明，通过时返回 `null`。快照是人工照抄的，失败发生在照抄的那个 PR 的构建里。
 */
export function checkBandBrightness(lowerByH: number[]): string | null {
  const t = lowerByH.map(bandParam);
  const rest = Math.max(...t.slice(2));
  for (const h of [1, 2]) {
    const [a, b] = bandSegment(h);
    const eff = t[h - 1]! * (1 - dotCoverage(a, b));
    if (!(eff > rest)) {
      return `色带亮度核验失败：h=${h} 叠点纹后 ${eff.toFixed(3)} 不高于 h≥3 的最大值 ${rest.toFixed(3)}`;
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// 快照钥匙（§3.2）
// ---------------------------------------------------------------------------

export type CoverageBlock = { anchor: string; spec_hash: string };

/**
 * 覆盖率能不能印：`anchor = close`，且三个 `spec_hash` 相等（快照的、配置的、正在展示的行的）。
 * 不满足就退回「未验证」—— 宁可少说，不可错配。
 */
export function coverageUsable(
  block: CoverageBlock | undefined,
  configHash: string,
  rowHashes: string[],
): boolean {
  if (!block || block.anchor !== "close") return false;
  if (block.spec_hash !== configHash) return false;
  return rowHashes.length > 0 && rowHashes.every((h) => h === configHash);
}

/**
 * 内侧外缘折线，按段拆开（§5.2）：相邻两个期限之间的一段，若任一端与外侧那条的间距 < 1.5px，
 * 这一段从内侧折线中断开；外侧那条始终完整。返回若干段 `points`（每段至少两点）。
 */
export function innerEdgeSegments(
  row: DistRow,
  upTo: number,
  inner: keyof Quantiles,
  outer: keyof Quantiles,
  M: number,
): string[] {
  const out: string[] = [];
  let cur: string[] = [];
  const flush = () => {
    if (cur.length >= 2) out.push(cur.join(" "));
    cur = [];
  };
  let prevOk = false;
  for (const h of drawnHorizons(upTo)) {
    const q = quantilesAt(row, h);
    if (!q) break;
    const ok = Math.abs(yAt(q[inner], M) - yAt(q[outer], M)) >= 1.5;
    const pt = `${half(xAt(h))},${half(yAt(q[inner], M))}`;
    if (ok) {
      if (!prevOk) flush();
      cur.push(pt);
    } else {
      flush();
    }
    prevOk = ok;
  }
  flush();
  return out;
}

/**
 * `innerEdgeSegments` 断开的那几段（相邻两点里至少一个间距 < 1.5px 的边），用来在外层隐藏时把内层外缘补成整条
 * （§0.5 #4）：两者合起来正好覆盖整条折线。没有断开时返回空。
 */
export function innerEdgeGaps(
  row: DistRow,
  upTo: number,
  inner: keyof Quantiles,
  outer: keyof Quantiles,
  M: number,
): string[] {
  const pts: { p: string; ok: boolean }[] = [];
  for (const h of drawnHorizons(upTo)) {
    const q = quantilesAt(row, h);
    if (!q) break;
    pts.push({
      p: `${half(xAt(h))},${half(yAt(q[inner], M))}`,
      ok: Math.abs(yAt(q[inner], M) - yAt(q[outer], M)) >= 1.5,
    });
  }
  const out: string[] = [];
  let cur: string[] = [];
  for (let k = 0; k + 1 < pts.length; k++) {
    const a = pts[k]!;
    const b = pts[k + 1]!;
    if (!(a.ok && b.ok)) {
      if (cur.length === 0) cur.push(a.p);
      cur.push(b.p);
    } else if (cur.length) {
      out.push(cur.join(" "));
      cur = [];
    }
  }
  if (cur.length) out.push(cur.join(" "));
  return out;
}

// ---------------------------------------------------------------------------
// 视图行解析与快照下限（不做 I/O，所以放在这里、能被 node:test 直接测）
// ---------------------------------------------------------------------------

const STATUSES: ReadonlySet<string> = new Set<Status>([
  "ok",
  "insufficient_history",
  "missing_session",
  "missing_ohlc",
  "bad_bar",
  "source_mismatch",
  "fetch_failed",
  "fit_failed",
]);

export type RawRow = Record<string, unknown>;

function numArray(v: unknown): (number | null)[] {
  if (!Array.isArray(v) || v.length !== 30) throw new Error("分位数数组长度不是 30");
  return v.map((x) => (x === null ? null : Number(x)));
}

/** 视图的一行 → `DistRow`。形状不对就抛（由 `loadDistribution` 折成 unavailable，不画错数）。 */
function finiteOrNull(v: unknown): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

export function parseRow(r: RawRow): DistRow {
  const status = r.status;
  if (!Array.isArray(status) || status.length !== 30 || !status.every((s) => STATUSES.has(String(s)))) {
    throw new Error(`${String(r.symbol)} 的状态数组不合法`);
  }
  return {
    symbol: String(r.symbol),
    date: String(r.date),
    spec_hash: String(r.spec_hash),
    close_used: finiteOrNull(r.close_used),
    status: status as Status[],
    q025: numArray(r.q025),
    q10: numArray(r.q10),
    q25: numArray(r.q25),
    q75: numArray(r.q75),
    q90: numArray(r.q90),
    q975: numArray(r.q975),
  };
}


/** 快照里 h = 1..30 的技能下限（§5.3 色带）。缺任何一个期限就抛。 */
export function bandLowers(points: { h: number; lo: number }[]): number[] {
  const byH = new Map(points.map((p) => [p.h, p.lo]));
  return Array.from({ length: 30 }, (_, i) => {
    const v = byH.get(i + 1);
    if (typeof v !== "number") throw new Error(`distribution_evidence.yaml 缺 h=${i + 1} 的技能下限`);
    return v;
  });
}

/**
 * 降级后的色带分段（§7）：h = 1、2 各自独立（点纹与亮度核验逐段做），h ≥ 3 并成 8 段；
 * 合并段按成员下限的**最小值**着色，免得把 9 日附近点亮。返回 [左, 右, 下限]。
 */
export const BAND_GROUPS: number[][] = [[1], [2], [3, 4], [5, 6], [7, 8], [9, 10, 11], [12, 13, 14, 15], [16, 17, 18, 19, 20], [21, 22, 23, 24, 25], [26, 27, 28, 29, 30]];

export function bandGroups(lowers: number[]): [number, number, number][] {
  return BAND_GROUPS.map((g) => {
    const a = bandSegment(g[0]!)[0];
    const b = bandSegment(g[g.length - 1]!)[1];
    return [a, b, Math.min(...g.map((h) => lowers[h - 1]!))];
  });
}

// ---------------------------------------------------------------------------
// 小图的 SVG 字符串（§7 体积）
// ---------------------------------------------------------------------------

/** 文本转义：SVG 里只有 `<title>` 一处文本来自数据（标的代码），也一样转义。 */
export function esc(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * 一张小图的完整 SVG，作为**一个字符串**输出。
 *
 * 为什么不是 JSX：Server Component 的输出会在 RSC flight 里再序列化一次，JSX 元素树在那里是冗长的 JSON；
 * 实测 17 张小图让未压缩 HTML 增量越过 §7 的 250 KB 线。字符串在 flight 里只占它自己的长度。
 * 全部内容由本函数从数字生成，唯一的数据文本（`summary`）经 `esc` 转义。
 * 属性一律用**单引号**：双引号在 flight 字符串里要被转义两层，单引号不用（实测省下一大截）。
 */
/**
 * `axes` 给出时（M21，§0.5）：绘图组带上层的类与放大用的类，额外印 M80 / M50 两套刻度、内层外缘的切换版本。
 * 不给时输出与 M20 相同的结构（测试与非 M21 调用）。
 */
export function fanSvg(
  row: DistRow,
  upTo: number,
  M: number,
  lowers: number[],
  summary: string,
  axes: AxisSet = null,
): string {
  const parts: string[] = [];
  // §7：role="img" + aria-labelledby 指向自己的 <title>；id 只留字母数字，免得标的代码里的字符破坏属性。
  const tid = `dist-t-${[...row.symbol].map((ch) => (/[A-Za-z0-9]/.test(ch) ? ch : `_${ch.codePointAt(0)}_`)).join("")}`;
  const zeroY = half(yAt(0, M)) + 0.5;
  parts.push(
    `<svg xmlns='http://www.w3.org/2000/svg' width='${CARD.w}' height='${CARD.h}' role='img' aria-labelledby='${tid}' style='display:block'>`,
    `<title id='${tid}'>${esc(summary)}</title>`,
  );
  const t = axes !== null;
  // 绘图组：外层 <g> 裁到绘图区，内层 <g class='pl'> 由 CSS 按显示中的最外层放大（§0.5 #5）。
  const open = t ? "<g clip-path='url(#dist-clip)'><g class='pl'>" : "";
  const close = t ? "</g></g>" : "";
  const cls = (c: string) => (t ? ` class='${c}'` : "");
  // 由下到上：三层填充 → 0% 线 → 三层外缘描边 → 色带（§5.3）
  parts.push(
    open,
    `<polygon${cls("b95")} points='${bandPolygon(row, upTo, "q025", "q975", M)}' fill='${COLORS.fill95}'/>`,
    `<polygon${cls("b80")} points='${bandPolygon(row, upTo, "q10", "q90", M)}' fill='${COLORS.fill80}'/>`,
    `<polygon${cls("b50")} points='${bandPolygon(row, upTo, "q25", "q75", M)}' fill='${COLORS.fill50}'/>`,
    close,
    `<line x1='${CARD.left}' x2='${CARD.left + CARD.plotW}' y1='${zeroY}' y2='${zeroY}' stroke='${COLORS.zinc400}' stroke-width='1'/>`,
  );
  const line = (pts: string, color: string, extra = "") =>
    // class `de`（globals.css）：fill none、1px、3-2 虚线 —— 未验证：外缘一律虚线（§5.3）
    `<polyline class='de${extra}' points='${pts}' stroke='${color}'/>`;
  parts.push(open);
  const x = (c: string) => (t ? ` ${c}` : "");
  parts.push(
    line(edgeLine(row, upTo, "q975", M), COLORS.zinc400, x("b95")),
    line(edgeLine(row, upTo, "q025", M), COLORS.zinc400, x("b95")),
  );
  // 内层外缘与外侧那条间距 < 1.5px 时逐段断开（§5.2）；M21 另出「外层隐藏时」的版本（§0.5 #4），类切换。
  for (const [inner, outer, color, c] of [
    ["q90", "q975", COLORS.zinc300, "b80 v80a"],
    ["q10", "q025", COLORS.zinc300, "b80 v80a"],
    ["q75", "q90", COLORS.zinc200, "b50 v50a"],
    ["q25", "q10", COLORS.zinc200, "b50 v50a"],
  ] as const) {
    for (const pts of innerEdgeSegments(row, upTo, inner, outer, M)) parts.push(line(pts, color, x(c)));
  }
  if (t) {
    // 某层成为显示中的最外层时，把它断开的那几段补上（§0.5 #4）：95% 关 → 补 80%；80%、95% 都关 → 补 50%。
    for (const [inner, outer, color, c] of [
      ["q90", "q975", COLORS.zinc300, " b80 g80"],
      ["q10", "q025", COLORS.zinc300, " b80 g80"],
      ["q75", "q90", COLORS.zinc200, " b50 g50"],
      ["q25", "q10", COLORS.zinc200, " b50 g50"],
    ] as const) {
      for (const pts of innerEdgeGaps(row, upTo, inner, outer, M)) parts.push(line(pts, color, c));
    }
  }
  parts.push(close);
  // 纵轴刻度：M21 时印三套（对应 M95 / M80 / M50），CSS 只显示一套（§0.5 #6）。
  // 纵轴刻度。M21：三套刻度全池相同（量程是全池一个值），引用共享的 <symbol>（§0.5 #6，体积）。
  if (t) {
    parts.push("<use class='tk95' href='#dist-tk95'/><use class='tk80' href='#dist-tk80'/><use class='tk50' href='#dist-tk50'/>");
  } else {
    for (const tk of yTicks(M)) {
      parts.push(
        `<text class='dt' x='${CARD.left - 3}' y='${half(yAtSimple(tk.r, M) + 3.5)}' text-anchor='end'>${tk.label}</text>`,
      );
    }
  }
  // 分隔线与优势色带：每张图都一样（色带是池级的，§5.3）。M21 时引用共享的 <symbol>（体积）。
  if (t) parts.push("<use href='#dist-band'/>");
  else parts.push(...bandParts(lowers));
  // x 轴刻度：每张图都一样。M21 时引用共享的 <symbol>（体积）。
  if (t) parts.push("<use href='#dist-xt'/>");
  else for (const xt of xTicks()) parts.push(`<text class='dt' x='${xt.x}' y='${CARD.tickY}' text-anchor='${xt.anchor}'>${xt.h}</text>`);
  parts.push("</svg>");
  return parts.join("");
}

/** 共享刻度 <symbol> 的内容（M21，§0.5 #6）：与 `fanSvg` 里 M95 那一套同样的位置与格式。 */
export function tickTexts(M: number): { y: number; label: string }[] {
  return yTicks(M).map((tk) => ({ y: half(yAtSimple(tk.r, M) + 3.5), label: tk.label }));
}

/** x 轴刻度（1、5、10、20、30）：位置与对齐（§5.2）。 */
export function xTicks(): { h: number; x: number; anchor: "start" | "middle" | "end" }[] {
  return [1, 5, 10, 20, 30].map((h) => ({ h, x: half(xAt(h)), anchor: h === 1 ? "start" : h === 30 ? "end" : "middle" }));
}

/** 分隔线 + 优势色带（10 段）+ h = 1、2 的点纹：每张小图相同（§5.3、§7）。 */
export function bandParts(lowers: number[]): string[] {
  const out = [`<line x1='0' x2='${CARD.w}' y1='${CARD.sepY}' y2='${CARD.sepY}' stroke='${COLORS.ink800}' stroke-width='1'/>`];
  for (const [a, b, lo] of bandGroups(lowers)) {
    out.push(`<rect x='${half(a)}' y='${CARD.bandY}' width='${half(b) - half(a)}' height='${CARD.bandH}' fill='${bandColor(bandParam(lo))}'/>`);
  }
  for (const h of [1, 2]) {
    const [a, b] = bandSegment(h);
    out.push(`<rect x='${a}' y='${CARD.bandY}' width='${b - a}' height='${CARD.bandH}' fill='url(#dist-dots)'/>`);
  }
  return out;
}
