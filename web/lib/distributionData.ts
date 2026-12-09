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
import { distribution, evidence } from "./config";
import { bandLowers, checkBandBrightness, parseRow, type DistRow, type RawRow } from "./distribution";
import { rest } from "./supabase";

/**
 * 构建期亮度核验（§5.3）：快照是人工照抄的；照抄进来的技能曲线若让 h = 1、2 叠纹后不再是最亮段，
 * 读者会把最亮处读到 h ≈ 3。**在模块加载时抛**，于是 `next build` 收集页面数据时就失败 ——
 * 失败发生在照抄的那个 PR 里，而不是上线之后。
 */
const brightness = checkBandBrightness(bandLowers(evidence.blocks.skill.by_horizon));
if (brightness) throw new Error(brightness);

export type DistributionStatus =
  | { kind: "hidden" }
  | { kind: "unavailable"; reason: string }
  | { kind: "ok"; rows: DistRow[] };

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
