/**
 * 小图 ↔ 表格行的双向定位（docs/add-card-row-link.md，M23）：服务端这一侧的规则与文案。
 *
 * 行为本身在 `public/jump.js`（静态文件，不是 React 客户端组件，见规格 §5）。
 * 两边的约定只有三个名字，改名必须两边一起改（规格 §6「部署切换」）：
 * - `figure[data-c="<代码>"]`：小图卡片，既是「小图 → 行」的入口，也是「行 → 小图」的目标；
 * - `th[data-s="<代码>"]`：行表头，「小图 → 行」的目标（每一行都有，含「数据缺失」行）；
 * - `td.jr`：「10日区间」格，「行 → 小图」的入口，代码从同一行的 `th[data-s]` 读。
 * 键盘入口是 `.jump` 按钮（`<figure>` / `<td>` 的最后一个子元素）。
 *
 * **体积**（规格 §2：首页 HTML 增量 ≤ 250 KB，M23 第一版越线 382 B，收回后余量约 1.9 KB）：服务端输出的每个字节都会在 RSC flight
 * 里再出现一次，所以按钮**不写 `type="button"`**（页面上没有 `<form>`，默认的 submit 无处可交），
 * `position: relative` 写在 CSS 里而不是类名里，可读名称也尽量短。往这几处加字节之前先量。
 */

/** 只有分布 `ok`（阵列在、列在）时才输出入口：目标真实存在（规格 §4.1）。卡片、行表头、格子三处都经过它。 */
export function jumpEnabled(distMode: string | null | undefined): boolean {
  return distMode === "ok";
}

/** 卡片上按钮的可读名称（小图 → 行）。 */
export function toRowLabel(symbol: string): string {
  return `表中定位 ${symbol}`;
}

/** 「10日区间」格里按钮的可读名称（行 → 小图）。 */
export function toCardLabel(symbol: string): string {
  return `${symbol} 的分布小图`;
}

/** 阵列说明的最后一句（规格 §4.2「可发现性」）；默认隐藏，只在 `@media (scripting: enabled)` 里显示。 */
export const JUMP_HINT = "点小图在上表定位；表中「10日区间」可点回小图";

/** 静态脚本的路径（`public/jump.js`）；`middleware.ts` 的 matcher 把它排除在鉴权之外。 */
export const JUMP_SRC = "/jump.js";
