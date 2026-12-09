/**
 * 方法论页的「收益分布」一节（docs/add-return-distribution.md §6）。主看板上的克制要靠这里兑现：
 * 研究依据全部来自快照（`config/distribution_evidence.yaml`），每条带 low-buy 的提交哈希。
 */
import { distribution as distCfg, evidence } from "@/lib/config";
import { COLORS, DRIFT_NOTES, DRIFT_REMOVED_SPEC } from "@/lib/distribution";

/**
 * 方法论页没有「正在展示的行」，用配置的 spec_hash 代表现在跑的模型（§4.2、§6.1）：
 * 它与开始写 v2 行的是同一个管道 PR，所以前端先上线时这里仍按含漂移的模型说话。
 */
const DRIFT_REMOVED = distCfg.spec_hash === DRIFT_REMOVED_SPEC;

const W = 320;
const H = 150;
const PAD = { left: 40, right: 8, top: 8, bottom: 22 };

function pct(x: number, d = 1): string {
  const body = Math.abs(x * 100).toFixed(d);
  if (Number(body) === 0) return `${body}%`;
  return `${x > 0 ? "+" : "−"}${body}%`;
}

/** 技能曲线小图：√h 刻度 × 相对历史分布的优势，带 95% 区间带（§6.1 第 3 条）。 */
function SkillChart() {
  const pts = evidence.blocks.skill.by_horizon;
  const lo = Math.min(0, ...pts.map((p) => p.lo));
  const hi = Math.max(...pts.map((p) => p.hi));
  const x = (h: number) => PAD.left + ((Math.sqrt(h) - 1) / (Math.sqrt(30) - 1)) * (W - PAD.left - PAD.right);
  const y = (v: number) => PAD.top + ((hi - v) / (hi - lo)) * (H - PAD.top - PAD.bottom);
  const band = [...pts.map((p) => `${x(p.h)},${y(p.hi)}`), ...pts.slice().reverse().map((p) => `${x(p.h)},${y(p.lo)}`)].join(" ");
  const line = pts.map((p) => `${x(p.h)},${y(p.s)}`).join(" ");
  const first = pts[0]!;
  const crosses = pts.find((p) => p.lo <= 0);
  const summary =
    `相对历史分布的优势：1 日约 ${pct(first.s)}` +
    (crosses ? `，约 ${crosses.h} 日起置信区间跨 0` : "") +
    `（开发期 2012–2018，描述性，开盘锚定版本）`;
  return (
    <svg width={W} height={H} role="img" aria-labelledby="dist-skill-title" style={{ display: "block" }} className="mt-3">
      <title id="dist-skill-title">{summary}</title>
      <polygon points={band} fill={COLORS.fill80} />
      <line x1={PAD.left} x2={W - PAD.right} y1={y(0)} y2={y(0)} stroke={COLORS.zinc500} strokeWidth="1" />
      <polyline points={line} fill="none" stroke={COLORS.zinc200} strokeWidth="1.5" />
      {[hi, 0].map((v) => (
        <text key={v} x={PAD.left - 4} y={y(v) + 3.5} textAnchor="end" fontSize="10" fill={COLORS.zinc400}>
          {pct(v, 2)}
        </text>
      ))}
      {[1, 5, 10, 20, 30].map((h) => (
        <text
          key={h}
          x={x(h)}
          y={H - 6}
          textAnchor={h === 1 ? "start" : h === 30 ? "end" : "middle"}
          fontSize="10"
          fill={COLORS.zinc400}
        >
          {h} 日
        </text>
      ))}
    </svg>
  );
}

export function DistributionMethodology() {
  const b = evidence.blocks;
  // 快照缺键时响亮地失败（构建期），不印一个恰好与结论同形的 0.00%。
  const skillOf = (sym: string): number => {
    const v = b.direction.brier_skill[sym];
    if (typeof v !== "number") throw new Error(`distribution_evidence.yaml 的 direction.brier_skill 缺 ${sym}`);
    return v;
  };
  const src = (s: { commit: string; file: string }) => (
    <span className="num text-zinc-400">
      （low-buy <code>{s.commit}</code> · <code>{s.file}</code>）
    </span>
  );
  return (
    <>
      <h2 id="distribution" className="mt-8 scroll-mt-4 text-base font-medium text-zinc-200">
        未来 1–30 日的收益分布
      </h2>
      <p className="mt-2">
        这是<strong>按最近一个全员定稿收盘日的波动状态推出的范围</strong>：每只标的各自的 50% / 80% / 95% 区间，
        期限 1 到 30 个交易日。它<strong>不是</strong>方向预测、<strong>不是</strong>交易信号、<strong>不是</strong>
        对历史的回测。
        {DRIFT_REMOVED ? (
          <>
            {DRIFT_NOTES[DRIFT_REMOVED_SPEC]}。分位数是最近 1,260 行标准化收益<strong>减去其均值</strong>后的经验分位数；
          </>
        ) : (
          <>
            分位数是最近 1,260 行标准化收益的经验分位数，含过去五年的平均漂移，强趋势股的区间会整体偏上（去漂移版本见下）；
          </>
        )}
        <span className="num">+35%</span> 与 <span className="num">−26%</span> 在对数上一样大，所以在上下对称的百分比尺子上，
        上沿通常长一些。表格与小图用线性百分比刻度，是为了刻度标签上下对称。
        方向上，留出期 10 日 P(上涨) 的 Brier 技能约为 0（QQQ {pct(skillOf("QQQ"), 2)}、MU {pct(skillOf("MU"), 2)}）
        {src(b.direction.source)}，所以页面不印中位数、不印上下触及概率。
      </p>

      <h3 className="mt-4 text-sm font-medium text-zinc-300">和历史波动率是什么关系</h3>
      <p className="mt-2">
        区间宽度与 20 日、60 日历史波动率<strong>高度相关</strong>：它主要是把「当下的波动」换成「两周后大概率落在哪」的价格范围，
        不是另一个独立的信号。它比「历史波动率 × 正态分布」多出的部分有三处：波动的均值回归（波动刚冲高的标的，区间可以比
        近 20 日的波动率所暗示的窄，平静的标的反过来）；厚尾与偏度（区间来自经验分布，不假设正态）；以及 1–30 日的期限结构（小图的扇面）。
      </p>

      <h3 className="mt-4 text-sm font-medium text-zinc-300">为什么去掉漂移</h3>
      <p className="mt-2">
        经验分位数原本带着过去五年的平均涨幅，强趋势股的区间会整体偏上，读起来像看涨；而留出期上没有测到方向预测力。
        {DRIFT_REMOVED ? "所以现在的模型" : "所以去漂移版本（low-buy T-029）上线后，模型将"}
        在取分位数之前减去窗口内标准化收益的均值，路径最高、最低价按路径逐步减去同样的漂移（low-buy T-029）。
        代价：去漂移后模型隐含的上涨概率约为一半，不再与历史上涨的比例一致，下文开盘锚定版本的校准结论不能直接沿用到它。
        主看板上的漂移说明按正在展示的那天的数据选：按新口径重算之前的日期，仍印含漂移的说明。
      </p>

      <h3 className="mt-4 text-sm font-medium text-zinc-300">怎么算的</h3>
      <ul className="mt-2 list-disc space-y-1 pl-5">
        <li>
          收盘锚定：每晚自抓 1,400 根日线（复权价跨行、同一行的高低点用原始价），用 HAR 回归预测未来 h 日的已实现方差，
          把过去 1,260 行的收益按预测的 σ 标准化，再按今天的 σ 放回去；目标是从今天收盘到 h 日后收盘的对数收益。
        </li>
        <li>
          只在全员定稿的收盘日计算，D 当晚 22:30 ET 之后才算，次日上午（供应商早已结算）再复核一次；收盘价与页面上的定稿收盘价对账，
          窗口必须与交易所日历逐日相等，坏 bar、平盘占位 bar、复权序列异常一律拒收，不画。
        </li>
        <li>
          与研究版本（low-buy）逐项等价：同一份合成夹具上，分位数逐项误差 ≤ 1e-9（相对）或极小的绝对误差；模型指纹 <code className="num">{distCfg.spec_hash.slice(0, 12)}</code>…
        </li>
        <li>美元数按「复权收益 × 当日原始收盘」换算，是<strong>总回报的美元等价</strong>，不是未来的原始股价区间：复权收益含持有期间的分红，期限内若有除息，未来原始价会比它低一个股息率（单次约 0–40bp）。</li>
      </ul>

      <h3 className="mt-4 text-sm font-medium text-zinc-300">与研究版本（low-buy）的口径差异</h3>
      <div role="region" aria-label="与研究版本的口径差异" tabIndex={0} className="mt-2 overflow-auto">
        <table className="border-collapse text-xs">
          <caption className="sr-only">与研究版本（low-buy）的口径差异</caption>
          <thead>
            <tr className="text-zinc-400">
              <th scope="col" className="px-2 py-1 text-left">维度</th>
              <th scope="col" className="px-2 py-1 text-left">研究版本</th>
              <th scope="col" className="px-2 py-1 text-left">本站</th>
              <th scope="col" className="px-2 py-1 text-left">影响</th>
            </tr>
          </thead>
          <tbody>
            <tr className="border-t border-ink-800 align-top">
              <th scope="row" className="px-2 py-1 text-left font-normal">锚点</th>
              <td className="px-2 py-1">今日开盘</td>
              <td className="px-2 py-1">最近一个全员定稿日的收盘</td>
              <td className="px-2 py-1">不是同一个量：研究结论（色带）来自开盘锚定版本，1 日上差别最大，所以 1–2 日只作示意</td>
            </tr>
            <tr className="border-t border-ink-800 align-top">
              <th scope="row" className="px-2 py-1 text-left font-normal">价格</th>
              <td className="px-2 py-1">拆股调整后的供应商价格，分红调整存疑</td>
              <td className="px-2 py-1">yfinance 的完整复权价</td>
              <td className="px-2 py-1">
                含除息日的窗口差一个股息率（单次约 0–40bp），远小于区间宽度；除息日恰好是计算日、而供应商当晚尚未调整更早的行时，
                当天会多出一个股息率大小的假跳空（0.5% 股息约让当日方差增大 10%），量级小
              </td>
            </tr>
            <tr className="border-t border-ink-800 align-top">
              <th scope="row" className="px-2 py-1 text-left font-normal">数据源</th>
              <td className="px-2 py-1">离线的日线 CSV</td>
              <td className="px-2 py-1">每晚直接从 yfinance 抓最近 1,400 个交易日</td>
              <td className="px-2 py-1">两边的模型规格逐项相同，由同一份合成夹具上的等价测试守着</td>
            </tr>
          </tbody>
        </table>
      </div>

      <h3 className="mt-4 text-sm font-medium text-zinc-300">研究依据</h3>
      <p className="mt-2">
        小图底部色带的来源：相对「直接用过去 5 年的历史分布」的改进（qCRPS 技能），开发期 2012–2018，描述性，
        <strong>开盘锚定版本</strong>，样本是 G10（这里 17 只中的 10 只；NVDA、META、TSLA、NFLX、AVGO、MU、QQQ 不在其中）{src(b.skill.source)}。
        收盘锚定在 1 日上与它差别最大，所以色带的 1–2 日只作示意。
      </p>
      <SkillChart />
      <details className="mt-2">
        <summary className="cursor-pointer py-1 text-xs text-zinc-400">技能曲线的数字</summary>
        <div role="region" aria-label="各期限相对历史分布的优势（完整）" tabIndex={0} className="overflow-auto">
          <table className="num border-collapse text-xs">
            <caption className="py-1 text-left text-zinc-400">
              各期限的点估计 S 与 95% 置信区间（开发期，描述性，开盘锚定版本）
            </caption>
            <thead>
              <tr>
                <th scope="col" className="px-2 py-1 text-right">期限</th>
                <th scope="col" className="px-2 py-1 text-right">S</th>
                <th scope="col" className="px-2 py-1 text-right">下限</th>
                <th scope="col" className="px-2 py-1 text-right">上限</th>
                <th scope="col" className="px-2 py-1 text-left">是否跨 0</th>
              </tr>
            </thead>
            <tbody>
              {b.skill.by_horizon.map((p) => (
                <tr key={p.h} className="border-t border-ink-800">
                  <th scope="row" className="px-2 py-1 text-right font-normal">{p.h} 日</th>
                  <td className="px-2 py-1 text-right">{pct(p.s, 2)}</td>
                  <td className="px-2 py-1 text-right">{pct(p.lo, 2)}</td>
                  <td className="px-2 py-1 text-right">{pct(p.hi, 2)}</td>
                  <td className="px-2 py-1 text-left">{p.lo > 0 ? "否" : "是"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
      <ul className="mt-3 list-disc space-y-1 pl-5">
        <li>
          <strong>未检验</strong>：按事先登记的规则，现有样本太小，测不出文献预期的效应（每个期限都是如此）。
          这表示<strong>测不出</strong>，不表示<strong>没有</strong>{src(b.gate.source)}。
        </li>
        <li>
          <strong>未验证</strong>：区间还没有在历史上检验过「实际落在区间里的比例」（覆盖率）。收盘锚定、去漂移的版本由
          low-buy T-028 单独检验；检验之前，小图的区间外缘一律画虚线，主看板的表头不另作标注。
          检验完成后，「没有发现明显偏差」的期限改成实线。
        </li>
      </ul>

      <h3 className="mt-4 text-sm font-medium text-zinc-300">已知局限</h3>
      <ul className="mt-2 list-disc space-y-1 pl-5">
        <li>QQQ、MU 上长期限区间的覆盖率在 2019–2026 描述性地低于名义值（开盘锚定版本，未做检验；收盘锚定尚未检验）。</li>
        <li>MU 的上尾略厚（开盘锚定版本，未达显著）。</li>
        <li>样本只覆盖大型科技股；收盘锚定在 1 日上与开盘锚定差别最大。</li>
      </ul>
    </>
  );
}
