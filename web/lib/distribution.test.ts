/**
 * `lib/distribution.ts` 的测试（`npm test`，Node 内置 `node:test`）。
 * 数字都对着 docs/add-return-distribution.md §4、§5、§7 里写明的值。
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";
import {
  CARD,
  COLORS,
  axisSet,
  bandParts,
  innerEdgeGaps,
  xTicks,
  bandColor,
  bandGroups,
  bandParam,
  bandPolygon,
  bandSegment,
  cardState,
  cellNum,
  checkBandBrightness,
  composite,
  coverageUsable,
  DRIFT_INCLUDED_SPEC,
  DRIFT_NOTE_NEUTRAL,
  DRIFT_NOTES,
  DRIFT_REMOVED_SPEC,
  driftNote,
  dotCoverage,
  esc,
  fanSvg,
  drawnHorizons,
  edgeLine,
  innerEdgeSegments,
  okPrefix,
  pctFromLog,
  quantilesAt,
  rulerHalfWidth,
  rulerPos,
  symLabel,
  width80,
  xAt,
  yAt,
  yRange,
  yTicks,
  type DistRow,
  type Status,
} from "./distribution.ts";

function row(symbol: string, sigma: number, statuses?: Status[]): DistRow {
  const s = (z: number) => Array.from({ length: 30 }, (_, i) => z * sigma * Math.sqrt(i + 1));
  return {
    symbol,
    date: "2026-12-08",
    spec_hash: "a".repeat(64),
    close_used: 100,
    status: statuses ?? Array<Status>(30).fill("ok"),
    q025: s(-1.96),
    q10: s(-1.2816),
    q25: s(-0.6745),
    q75: s(0.6745),
    q90: s(1.2816),
    q975: s(1.96),
  };
}

describe("几何（§5.2、§7）", () => {
  test("版面加起来是 136 × 112", () => {
    assert.equal(CARD.left + CARD.plotW + CARD.right, CARD.w);
    assert.equal(CARD.top + CARD.plotH + 6 + 1 + CARD.bandH + 12, 110);
  });

  test("√h 刻度：1 日在左缘、30 日在右缘、1–5 日约占 28%、10 日约在 48%", () => {
    assert.equal(xAt(1), CARD.left);
    assert.equal(xAt(30), CARD.left + CARD.plotW);
    const frac = (h: number) => (xAt(h) - CARD.left) / CARD.plotW;
    assert.ok(Math.abs(frac(5) - 0.276) < 0.005);
    assert.ok(Math.abs(frac(10) - 0.483) < 0.005);
  });

  test("色带 30 段首尾相接、铺满绘图区；h = 1、2 两段合宽约 12.3px", () => {
    let prev: number = CARD.left;
    for (let h = 1; h <= 30; h++) {
      const [a, b] = bandSegment(h);
      assert.ok(Math.abs(a - prev) < 1e-9);
      assert.ok(b > a);
      prev = b;
    }
    assert.ok(Math.abs(prev - (CARD.left + CARD.plotW)) < 1e-9);
    const w12 = bandSegment(2)[1] - bandSegment(1)[0];
    assert.ok(Math.abs(w12 - 12.3) < 0.2, String(w12));
  });

  test("纵轴（M20）：简单收益线性刻度，M = 最远一端 × 1.1 向上取整到 10%；0 在正中；标签上下对称", () => {
    const rows = [row("AAA", 0.02), row("BBB", 0.04)];
    const M = yRange(rows)!;
    // BBB 30 日 q975 = 1.96·0.04·√30 ≈ 0.429（对数）→ +53.6%；×1.1 ≈ 59% → 60%
    assert.ok(Math.abs(M - 0.6) < 1e-12, String(M));
    assert.equal(yAt(0, M), CARD.top + CARD.plotH / 2);
    assert.ok(Math.abs(yAt(Math.log(1.6), M) - CARD.top) < 1e-9);
    assert.ok(Math.abs(yAt(Math.log(0.4), M) - (CARD.top + CARD.plotH)) < 1e-9);
    assert.deepEqual(
      yTicks(M).map((t) => t.label),
      ["+60%", "+30%", "0%", "−30%", "−60%"],
    );
  });

  test("纵轴：超过 100% 时取整到 20%，M/2 仍是整数百分比", () => {
    const M = yRange([row("WIDE", 0.08)])!; // q975 30 日 ≈ 0.859 → +136%；×1.1 ≈ 150% → 160%
    assert.ok(Math.abs(M - 1.6) < 1e-9, String(M));
    for (const t of yTicks(M)) assert.match(t.label, /^([+−]\d+|0)%$/);
    assert.deepEqual(yTicks(M).map((t) => t.label), ["+160%", "+80%", "0%", "−80%", "−160%"]);
  });

  test("没有任何 ok 行时不印量程", () => {
    assert.equal(yRange([row("AAA", 0.02, Array<Status>(30).fill("bad_bar"))]), null);
  });

  test("带子多边形：上沿从左到右、下沿从右到左，闭合", () => {
    const r = row("AAA", 0.02);
    const M = yRange([r])!;
    const pts = bandPolygon(r, 30, "q10", "q90", M).split(" ");
    assert.equal(pts.length, 36); // 降级后 18 个期限（§7）
    assert.equal(pts[0]!.split(",")[0], pts[35]!.split(",")[0]);
  });
});

describe("状态（§5.5）", () => {
  test("短历史：在第一个非 ok 期限处截断", () => {
    const st = Array<Status>(30).fill("ok");
    for (let i = 22; i < 30; i++) st[i] = "insufficient_history";
    const r = row("AAA", 0.02, st);
    assert.equal(okPrefix(r), 22);
    assert.deepEqual(cardState(r, false), { kind: "ok", upTo: 22 });
  });

  test("每种拒收状态都有可见短句与表格短句", () => {
    const cases: [Status, string, string][] = [
      ["insufficient_history", "历史不足（满 30 日需 1,312 根）", "历史不足"],
      ["bad_bar", "数据有缺口或异常，今日不出分布", "数据异常"],
      ["missing_session", "数据有缺口或异常，今日不出分布", "数据异常"],
      ["missing_ohlc", "数据有缺口或异常，今日不出分布", "数据异常"],
      ["source_mismatch", "收盘价对不上，今日不出分布", "对账失败"],
      ["fetch_failed", "今日计算失败", "计算失败"],
      ["fit_failed", "今日计算失败", "计算失败"],
    ];
    for (const [s, text, cell] of cases) {
      assert.deepEqual(cardState(row("AAA", 0.02, Array<Status>(30).fill(s)), false), {
        kind: "gray",
        text,
        cell,
      });
    }
    assert.deepEqual(cardState(undefined, false), { kind: "gray", text: "分布未更新", cell: "未更新" });
    assert.deepEqual(cardState(row("AAA", 0.02), true), { kind: "gray", text: "数据缺失", cell: "数据缺失" });
  });

  test("ok 却有空值的期限不画（不画错数）", () => {
    const r = row("AAA", 0.02);
    r.q90[0] = null;
    assert.equal(quantilesAt(r, 1), null);
    assert.equal(cardState(r, false).kind, "gray");
  });
});

describe("数字（§4.2）", () => {
  test("真减号、常驻正号", () => {
    assert.equal(pctFromLog(Math.log(1.15)), "+15%");
    assert.equal(pctFromLog(Math.log(0.88)), "−12%");
    assert.equal(pctFromLog(0), "0%");
  });

  test("排序用的宽度是简单收益 exp(q90) − exp(q10)", () => {
    const q = quantilesAt(row("AAA", 0.02), 10)!;
    assert.ok(Math.abs(width80(q) - (Math.exp(q.q90) - Math.exp(q.q10))) < 1e-15);
  });

  test("单元格数字（M20）：简单收益、80% 一位小数、95% 取整、常驻符号、真减号、不带 %", () => {
    assert.equal(cellNum(Math.log(1.056)), "+5.6");
    assert.equal(cellNum(Math.log(0.947)), "−5.3");
    assert.equal(cellNum(Math.log(1.351)), "+35.1");
    assert.equal(cellNum(0), "0.0");
    assert.equal(cellNum(Math.log(1.351), 0), "+35");
    assert.equal(cellNum(Math.log(0.734), 0), "−27");
  });

  test("尺子（M20）：简单收益的对称线性尺，半宽 = 池内 10 日最远一端向上取整到 5%；没有 ok 行时为 null", () => {
    const q = quantilesAt(row("AAA", 0.05), 10)!; // q975 ≈ 0.31（对数）→ +36.3%；q025 → −26.7%
    assert.ok(Math.abs(rulerHalfWidth([q, null])! - 0.4) < 1e-12);
    assert.equal(symLabel(0.4), "±40%");
    assert.equal(rulerHalfWidth([null, null]), null);
    assert.equal(rulerPos(0, 0.4), 0.5);
    assert.ok(Math.abs(rulerPos(Math.log(1.2), 0.4) - 0.75) < 1e-12);
    assert.ok(Math.abs(rulerPos(Math.log(0.8), 0.4) - 0.25) < 1e-12, "±20% 落在离中点相同的距离上");
    assert.equal(rulerPos(-1, 0.4), 0);
  });

  test("最远一端在下沿（负偏）时也按简单收益算：1 − exp(q025)", () => {
    const q = { q025: Math.log(0.6), q10: -0.1, q25: -0.05, q75: 0.05, q90: 0.1, q975: Math.log(1.3) };
    assert.ok(Math.abs(rulerHalfWidth([q])! - 0.4) < 1e-12); // 40% > 30%
  });
});

describe("漂移句（§4.2 M20：按正在展示的行整体选）", () => {
  test("全部 v2 → 去漂移句；全部 M19 → 旧句；混合或未知 → 中性句", () => {
    assert.equal(driftNote([DRIFT_REMOVED_SPEC, DRIFT_REMOVED_SPEC]), DRIFT_NOTES[DRIFT_REMOVED_SPEC]);
    assert.match(driftNote([DRIFT_REMOVED_SPEC]), /^已去除平均漂移/);
    assert.match(driftNote([DRIFT_INCLUDED_SPEC]), /^区间含过去五年的平均漂移/);
    assert.equal(driftNote([DRIFT_REMOVED_SPEC, DRIFT_INCLUDED_SPEC]), DRIFT_NOTE_NEUTRAL);
    assert.equal(driftNote(["f".repeat(64)]), DRIFT_NOTE_NEUTRAL);
    assert.equal(driftNote([]), DRIFT_NOTE_NEUTRAL);
  });

  test("句子里固定的 −26% / +35% 是对数 ±0.30 的换算", () => {
    assert.equal(Math.round(Math.expm1(-0.3) * 100), -26);
    assert.equal(Math.round(Math.expm1(0.3) * 100), 35);
    assert.ok(DRIFT_NOTES[DRIFT_REMOVED_SPEC]!.includes("−26% / +35%"));
  });
});

describe("配色（§7）", () => {
  test("三层填充是 zinc-400 以 0.05 / 0.10 / 0.16 合成到 ink-950 上", () => {
    // 每个通道差不超过 1（x.5 的舍入方向不同，文档写的是「≈」）。
    const near = (a: string, b: string) => {
      for (let i = 1; i < 7; i += 2) {
        assert.ok(Math.abs(parseInt(a.slice(i, i + 2), 16) - parseInt(b.slice(i, i + 2), 16)) <= 1, `${a} vs ${b}`);
      }
    };
    near(composite(COLORS.zinc400, 0.05, COLORS.ink950), COLORS.fill95);
    near(composite(COLORS.zinc400, 0.1, COLORS.ink950), COLORS.fill80);
    near(composite(COLORS.zinc400, 0.16, COLORS.ink950), COLORS.fill50);
  });

  test("色带：下限 ≤ 0 最暗，≥ 2.5% 最亮", () => {
    assert.equal(bandParam(-0.001), 0);
    assert.equal(bandParam(0.05), 1);
    assert.equal(bandColor(0), COLORS.ink700);
    assert.equal(bandColor(1), COLORS.zinc300);
  });

  test("点纹覆盖率按实际点数算（窄段在 7–15% 之间，不是固定 1/9）", () => {
    const [a, b] = bandSegment(1);
    const c = dotCoverage(a, b);
    assert.ok(c > 0.05 && c < 0.2, String(c));
  });

  test("构建期亮度核验：G10 实际下限能通过；把 h = 3 抬到最亮就失败", () => {
    // T-026 gate.json descriptive_D.G10 的 95% 下限（h = 1..10；之后全 ≤ 0）
    const g10 = [0.0144, 0.0091, 0.0056, 0.0045, 0.0032, 0.0021, 0.0013, 0.0006, -0.0001, -0.0003];
    const lowers = [...g10, ...Array(20).fill(-0.001)];
    assert.equal(checkBandBrightness(lowers), null);
    const bad = lowers.slice();
    bad[2] = 0.03;
    assert.match(checkBandBrightness(bad) ?? "", /h=1/);
  });
});

describe("快照钥匙（§3.2）", () => {
  const h = "a".repeat(64);
  test("三个 spec_hash 相等且 anchor = close 才印覆盖率", () => {
    assert.equal(coverageUsable({ anchor: "close", spec_hash: h }, h, [h, h]), true);
    assert.equal(coverageUsable({ anchor: "open", spec_hash: h }, h, [h]), false);
    assert.equal(coverageUsable({ anchor: "close", spec_hash: "b".repeat(64) }, h, [h]), false);
    assert.equal(coverageUsable({ anchor: "close", spec_hash: h }, h, [h, "c".repeat(64)]), false);
    assert.equal(coverageUsable(undefined, h, [h]), false);
  });
});

describe("内侧外缘按段拆开（§5.2）", () => {
  test("间距足够时一整条；极短期限贴得太近的那几段断开", () => {
    const r = row("QQQ", 0.02);
    const M = yRange([r])!;
    assert.equal(innerEdgeSegments(r, 30, "q90", "q975", M).length, 1);
    // 量程 1.6（简单收益）：QQQ 的 q90 与 q975 在极短期限上贴得太近
    const tight = yRange([row("WIDE", 0.08)])!;
    const segs = innerEdgeSegments(r, 30, "q90", "q975", tight);
    assert.ok(segs.length >= 1);
    assert.ok(!segs[0]!.startsWith(`${CARD.left},`), "1 日那一点应被断开");
  });
});

describe("降级（§7）", () => {
  test("18 个画图期限，截断时在最后一个可用期限收尾", () => {
    assert.equal(drawnHorizons(30).length, 18);
    assert.deepEqual(drawnHorizons(22).slice(-2), [21, 22]);
  });
  test("色带 10 段，h=1、2 独立，合并段取最小下限", () => {
    const lowers = Array.from({ length: 30 }, (_, i) => 0.02 - i * 0.001);
    const g = bandGroups(lowers);
    assert.equal(g.length, 10);
    assert.equal(g[0]![2], lowers[0]);
    assert.equal(g[5]![2], lowers[10]); // 9–11 取 h=11 的（最小）
    assert.equal(g[0]![0], CARD.left);
    assert.ok(Math.abs(g[9]![1] - (CARD.left + CARD.plotW)) < 1e-9);
  });
});

describe("小图 SVG 字符串（§7 体积）", () => {
  test("结构完整、摘要被转义、外缘是虚线、色带 10 段", () => {
    const r = row("A<B", 0.02);
    const M = yRange([r])!;
    const svg = fanSvg(r, 30, M, Array(30).fill(0.01), "A<B & \"x\"");
    assert.ok(svg.startsWith("<svg") && svg.endsWith("</svg>"));
    assert.ok(svg.includes(">A&lt;B &amp; &quot;x&quot;</title>"));
    assert.ok(svg.includes("aria-labelledby='dist-t-A_60_B'") && svg.includes("<title id='dist-t-A_60_B'>"));
    assert.ok(!svg.includes("<title>A<B"));
    assert.ok(svg.includes("class='de'"), "外缘用虚线类（globals.css 的 .de）");
    assert.ok(!svg.includes('="'), "属性一律单引号");
    assert.equal((svg.match(/<rect /g) ?? []).length, 10 + 2); // 10 段色带 + h=1、2 的点纹
  });
  test("esc 转义五个字符", () => {
    assert.equal(esc(`<a href="x" t='y'>&</a>`), "&lt;a href=&quot;x&quot; t=&#39;y&#39;&gt;&amp;&lt;/a&gt;");
  });
});

describe("SVG id 唯一", () => {
  test("BRK.B 与 BRK-B 得到不同的 id", () => {
    const M = 0.5;
    const a = fanSvg(row("BRK.B", 0.02), 30, M, Array(30).fill(0.01), "x");
    const b = fanSvg(row("BRK-B", 0.02), 30, M, Array(30).fill(0.01), "x");
    const id = (s: string) => /aria-labelledby='([^']+)'/.exec(s)![1];
    assert.notEqual(id(a), id(b));
  });
});


describe("小图分层开关（§0.5 M21）", () => {
  test("三个量程：分位数嵌套所以 M95 ≥ M80 ≥ M50；与只看那一层的 yRange 相同", () => {
    const rows = [row("AAA", 0.02), row("BBB", 0.04)];
    const a = axisSet(rows)!;
    assert.equal(a[95], yRange(rows));
    // BBB 30 日 q90 = 1.2816·0.04·√30 ≈ 0.281 → +32.4%；×1.1 ≈ 35.7% → 40%
    assert.ok(Math.abs(a[80] - 0.4) < 1e-12, String(a[80]));
    assert.ok(Math.abs(a[50] - 0.2) < 1e-12, String(a[50]));
    assert.ok(a[95] >= a[80] && a[80] >= a[50]);
    assert.equal(axisSet([row("AAA", 0.02, Array<Status>(30).fill("bad_bar"))]), null);
  });

  test("补线与断开的段合起来正好覆盖整条折线（每条相邻两点的边恰好出现一次）", () => {
    const r = row("QQQ", 0.02);
    const tight = yRange([row("WIDE", 0.08)])!; // 量程大，极短期限上贴得近，会断开
    const edges = (lines: string[]) =>
      lines.flatMap((l) => {
        const p = l.split(" ");
        return p.slice(1).map((q, i) => `${p[i]}>${q}`);
      });
    const seg = edges(innerEdgeSegments(r, 30, "q90", "q975", tight));
    const gap = edges(innerEdgeGaps(r, 30, "q90", "q975", tight));
    assert.ok(gap.length > 0, "这个量程下应当有断开的段");
    const whole = edges([edgeLine(r, 30, "q90", tight)]);
    assert.deepEqual([...seg, ...gap].sort(), whole.sort());
  });

  test("带 axes 时的结构：裁剪在外层、放大在内层、层的类、共享 <use>；不带时与 M20 结构相同", () => {
    const r = row("AAA", 0.02);
    const axes = axisSet([r])!;
    const lows = Array(30).fill(0.01);
    const svg = fanSvg(r, 30, axes[95], lows, "s", axes);
    assert.equal((svg.match(/<g clip-path='url\(#dist-clip\)'><g class='pl'>/g) ?? []).length, 2);
    for (const c of ["b95", "b80", "b50"]) assert.ok(svg.includes(`class='${c}'`) || svg.includes(` ${c}`), c);
    for (const id of ["dist-tk95", "dist-tk80", "dist-tk50", "dist-xt", "dist-band"]) assert.ok(svg.includes(`href='#${id}'`), id);
    assert.ok(!svg.includes("<rect "), "色带与分隔线走共享 symbol");
    const plain = fanSvg(r, 30, axes[95], lows, "s");
    assert.ok(!plain.includes("clip-path") && !plain.includes("<use"));
    assert.equal((plain.match(/<rect /g) ?? []).length, bandParts(lows).filter((x) => x.startsWith("<rect")).length);
    assert.deepEqual(xTicks().map((t) => t.h), [1, 5, 10, 20, 30]);
  });
});
