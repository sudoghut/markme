/**
 * 读收益分布视图，折成一个 `DistributionStatus`（docs/add-return-distribution.md §5.5「整块软失败」）。
 *
 * **永远不抛、永远不 `failClosed`** —— 同 `lib/ratesData.ts`：分布是附加信息，它的读取失败
 * 不能让整页变 500。三种画法：
 *
 * - `hidden`：`config/distribution.yaml` 的 `enabled: false`（迁移执行前）。整块不画；
 * - `unavailable`：`enabled: true` 时读失败（表或视图不存在、授权丢失）**或视图为空**。说一句话，不消失；
 * - `ok`：画。
 */
import { distribution } from "./config";
import type { DistRow, Status } from "./distribution";
import { rest } from "./supabase";

export type DistributionStatus =
  | { kind: "hidden" }
  | { kind: "unavailable"; reason: string }
  | { kind: "ok"; rows: DistRow[] };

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

type RawRow = Record<string, unknown>;

function numArray(v: unknown): (number | null)[] {
  if (!Array.isArray(v) || v.length !== 30) throw new Error("分位数数组长度不是 30");
  return v.map((x) => (x === null ? null : Number(x)));
}

/** 视图的一行 → `DistRow`。形状不对就抛（由 `loadDistribution` 折成 unavailable，不画错数）。 */
export function parseRow(r: RawRow): DistRow {
  const status = r.status;
  if (!Array.isArray(status) || status.length !== 30 || !status.every((s) => STATUSES.has(String(s)))) {
    throw new Error(`${String(r.symbol)} 的状态数组不合法`);
  }
  return {
    symbol: String(r.symbol),
    date: String(r.date),
    spec_hash: String(r.spec_hash),
    close_used: r.close_used === null || r.close_used === undefined ? null : Number(r.close_used),
    status: status as Status[],
    q025: numArray(r.q025),
    q10: numArray(r.q10),
    q25: numArray(r.q25),
    q75: numArray(r.q75),
    q90: numArray(r.q90),
    q975: numArray(r.q975),
  };
}

export async function loadDistribution(revalidate: number): Promise<DistributionStatus> {
  if (!distribution.enabled) return { kind: "hidden" };
  try {
    const res = await rest<RawRow>(
      "v_distribution_latest?select=symbol,date,spec_hash,close_used,status,q025,q10,q25,q75,q90,q975",
      revalidate,
    );
    if (!res.ok) return { kind: "unavailable", reason: res.reason };
    if (res.rows.length === 0) return { kind: "unavailable", reason: "视图为空" };
    return { kind: "ok", rows: res.rows.map(parseRow) };
  } catch (e) {
    return { kind: "unavailable", reason: `分布数据处理出错：${(e as Error).message}` };
  }
}
