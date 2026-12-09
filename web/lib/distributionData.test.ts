/**
 * 照抄进来的快照（config/distribution_evidence.yaml）与视图行解析的测试。
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { distribution, evidence } from "./config.ts";
import { TABLE_HORIZON, bandLowers, checkBandBrightness, parseRow } from "./distribution.ts";

describe("证据快照（§3）", () => {
  test("技能曲线 30 个期限齐全、来自开盘锚定、每块带出处提交", () => {
    const b = evidence.blocks;
    assert.equal(b.skill.by_horizon.length, 30);
    assert.equal(b.skill.anchor, "open");
    for (const blk of [b.skill, b.gate, b.direction]) assert.match(blk.source.commit, /^[0-9a-f]{7,40}$/);
    assert.equal(b.coverage, undefined, "T-028 之前不应有覆盖率块");
  });

  test("构建期亮度核验对真实快照通过", () => {
    assert.equal(checkBandBrightness(bandLowers(evidence.blocks.skill.by_horizon)), null);
  });
});

describe("视图行解析", () => {
  const base = {
    symbol: "AAA",
    date: "2026-12-08",
    spec_hash: "a".repeat(64),
    close_used: "182.4",
    status: Array(30).fill("ok"),
    q025: Array(30).fill("-0.1"),
    q10: Array(30).fill("-0.05"),
    q25: Array(30).fill("-0.02"),
    q75: Array(30).fill("0.02"),
    q90: Array(30).fill("0.05"),
    q975: Array(30).fill("0.1"),
  };
  test("数值字符串转成数字（PostgREST 的 numeric）", () => {
    const r = parseRow(base);
    assert.equal(r.close_used, 182.4);
    assert.equal(r.q90[0], 0.05);
  });
  test("形状不对就抛（不画错数）", () => {
    assert.throws(() => parseRow({ ...base, status: Array(29).fill("ok") }));
    assert.throws(() => parseRow({ ...base, status: Array(30).fill("weird") }));
    assert.throws(() => parseRow({ ...base, q10: Array(10).fill(0) }));
  });
});

describe("配置与代码一致", () => {
  test("前端写死的 TABLE_HORIZON 等于 config/distribution.yaml 的 table_horizon（改一处要改两处）", () => {
    assert.equal(TABLE_HORIZON, distribution.table_horizon);
  });
  test("close_used 解析：空串、非数都当成缺失，不印 NaN", () => {
    const base = parseRow({
      symbol: "AAA", date: "2026-12-08", spec_hash: "a".repeat(64), close_used: "abc",
      status: Array(30).fill("ok"),
      q025: Array(30).fill(-0.1), q10: Array(30).fill(-0.05), q25: Array(30).fill(-0.02),
      q75: Array(30).fill(0.02), q90: Array(30).fill(0.05), q975: Array(30).fill(0.1),
    });
    assert.equal(base.close_used, null);
  });
});
