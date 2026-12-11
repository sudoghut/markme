/**
 * `lib/rates.ts` 的测试（`npm test`；Node 内置的 `node:test`，不引测试框架）。
 *
 * 前端此前没有任何自动化测试 —— 窄条的判断逻辑（陈旧、加息/降息文案、倒计时、利差）
 * 若只放在组件里，就只能靠肉眼验收。所以逻辑全在 `rates.ts` 里，这里逐条断言。
 */
import assert from "node:assert/strict";
import { describe, test } from "node:test";
import {
  buildModel,
  changeText,
  isEmptyStrip,
  isStale,
  lastMeetingOutcome,
  meetingText,
  rangeText,
  signedBp,
  splitMeetings,
  spread2s10s,
  yieldCells,
  type ChangeRow,
  type MeetingRow,
  type RatePolicyRow,
  type RatesInput,
  type YieldRow,
} from "./rates.ts";

const TODAY = "2026-11-23";
const TENORS = [
  { key: "3m", label: "3M" },
  { key: "2y", label: "2Y" },
  { key: "10y", label: "10Y" },
];
const STALE = { target_range: 7, yields: 7, fomc: 14 };

const LATEST: RatePolicyRow = {
  date: "2026-11-19",
  target_lower: 3.75,
  target_upper: 4.0,
  effr: 3.88,
  change_kind: null,
  change_bp: null,
};
const MEETING: MeetingRow = {
  start_date: "2026-12-08",
  end_date: "2026-12-09",
  fetched_at: "2026-11-23T14:35:00+00:00",
};
const Y = (date: string, tenor: string, v: number): YieldRow => ({ date, tenor, yield_pct: v });

function input(over: Partial<RatesInput> = {}): RatesInput {
  return {
    latest: LATEST,
    earliest: "2022-01-03",
    lastChange: { date: "2026-09-17", change_kind: "up", change_bp: 25 },
    yields: [
      Y("2026-11-20", "3m", 4.32),
      Y("2026-11-20", "2y", 4.63),
      Y("2026-11-20", "10y", 4.92),
      Y("2026-11-19", "3m", 4.34),
      Y("2026-11-19", "2y", 4.76),
      Y("2026-11-19", "10y", 5.04),
    ],
    meetings: [MEETING],
    recent: [],
    ...over,
  };
}

describe("isStale", () => {
  test("no data at all is stale", () => assert.equal(isStale(null, TODAY, 7), true));
  test("exactly at the threshold is not stale; one day past is", () => {
    assert.equal(isStale("2026-11-16", TODAY, 7), false); // 7 天
    assert.equal(isStale("2026-11-15", TODAY, 7), true); // 8 天
  });
  test("a long weekend (Fri → Tue, 4 days) never trips the 7-day rule", () => {
    assert.equal(isStale("2026-11-20", "2026-11-24", 7), false);
  });
});

describe("changeText", () => {
  test("a hike and a cut read as such, with unsigned magnitude", () => {
    assert.equal(changeText("up", 25), "加息 25bp");
    assert.equal(changeText("down", -50), "降息 50bp");
  });
  test("mixed guesses neither direction nor size", () => {
    const t = changeText("mixed", null);
    assert.match(t, /方向未知/);
    assert.doesNotMatch(t, /加息|降息|bp/);
  });
  test("a direction with a missing magnitude falls back to unknown rather than printing 'NaNbp'", () => {
    assert.match(changeText("up", null), /方向未知/);
  });
});

describe("meetingText", () => {
  test("same-month range", () => assert.equal(meetingText(MEETING), "12-08 ~ 12-09"));
  test("cross-month range", () => {
    assert.equal(
      meetingText({ start_date: "2023-01-31", end_date: "2023-02-01", fetched_at: "" }),
      "01-31 ~ 02-01",
    );
  });
  test("a one-day meeting prints one date", () => {
    assert.equal(
      meetingText({ start_date: "2026-12-09", end_date: "2026-12-09", fetched_at: "" }),
      "12-09",
    );
  });
});

describe("yieldCells", () => {
  test("latest value, and the change against that tenor's own previous point", () => {
    const cells = yieldCells(input().yields, TENORS);
    const two = cells.find((c) => c.key === "2y");
    assert.equal(two?.value, 4.63);
    assert.equal(two?.changeBp, -13); // 4.63 − 4.76
  });
  test("a tenor missing on the newest day uses its own last point, not another tenor's date", () => {
    const rows = [
      Y("2026-11-20", "2y", 4.63),
      Y("2026-11-20", "10y", 4.92),
      Y("2026-11-19", "3m", 4.34),
      Y("2026-11-18", "3m", 4.3),
    ];
    const three = yieldCells(rows, TENORS).find((c) => c.key === "3m");
    assert.deepEqual([three?.date, three?.value, three?.changeBp], ["2026-11-19", 4.34, 4]);
  });
  test("a tenor with no rows is omitted, never drawn as zero", () => {
    const cells = yieldCells([Y("2026-11-20", "2y", 4.63)], TENORS);
    assert.deepEqual(
      cells.map((c) => c.key),
      ["2y"],
    );
  });
  test("a single point has no change", () => {
    assert.equal(yieldCells([Y("2026-11-20", "2y", 4.63)], TENORS)[0]?.changeBp, null);
  });
  test("a change that rounds to zero is 0, not null", () => {
    const rows = [Y("2026-11-20", "2y", 4.63), Y("2026-11-19", "2y", 4.63)];
    assert.equal(yieldCells(rows, TENORS)[0]?.changeBp, 0);
  });
  test("bp rounding is exact despite float subtraction (4.35 − 4.10)", () => {
    const rows = [Y("2026-11-20", "2y", 4.35), Y("2026-11-19", "2y", 4.1)];
    assert.equal(yieldCells(rows, TENORS)[0]?.changeBp, 25);
  });
});

describe("spread2s10s", () => {
  test("10Y − 2Y in bp when both are from the same day", () => {
    assert.equal(spread2s10s(yieldCells(input().yields, TENORS)), 29); // 4.92 − 4.63
  });
  test("is null when the two tenors are from different days", () => {
    const cells = yieldCells([Y("2026-11-20", "10y", 4.92), Y("2026-11-19", "2y", 4.76)], TENORS);
    assert.equal(spread2s10s(cells), null);
  });
  test("is null when either tenor is missing", () => {
    assert.equal(spread2s10s(yieldCells([Y("2026-11-20", "10y", 4.92)], TENORS)), null);
  });
  test("an inverted curve is negative", () => {
    const cells = yieldCells([Y("2026-11-20", "10y", 4.0), Y("2026-11-20", "2y", 4.5)], TENORS);
    assert.equal(spread2s10s(cells), -50);
  });
});

describe("buildModel", () => {
  test("a healthy day", () => {
    const m = buildModel(input(), TENORS, STALE, TODAY);
    assert.deepEqual(m.range, { lower: 3.75, upper: 4.0, date: "2026-11-19", stale: false });
    assert.deepEqual(m.lastChange, {
      text: "加息 25bp",
      kind: "up",
      date: "2026-09-17",
      daysAgo: 67,
    });
    assert.equal(m.meeting?.text, "12-08 ~ 12-09");
    assert.equal(m.meeting?.daysUntil, 15); // 11-23 → 开始日 12-08，与设计文档 §3 的例子一致
    assert.equal(m.meeting?.inProgress, false);
    assert.equal(m.meeting?.stale, false);
    assert.equal(m.noChangeSince, null); // 有变动时不写「无变动」
    assert.equal(m.yields?.stale, false);
    assert.equal(m.yields?.spread2s10sBp, 29);
  });

  test("no change ever recorded: says 'since <earliest stored date>', not the configured start", () => {
    const m = buildModel(input({ lastChange: null }), TENORS, STALE, TODAY);
    assert.equal(m.lastChange, null);
    assert.equal(m.noChangeSince, "2022-01-03");
  });

  test("with no target-range data it must NOT claim 'no change' — that would be inventing a fact", () => {
    // 宏观管道首次回填时 nyfed 失败、而 treasury / fomc 成功：目标区间表为空。
    const m = buildModel(input({ latest: null, lastChange: null, earliest: null }), TENORS, STALE, TODAY);
    assert.equal(m.range, null);
    assert.equal(m.noChangeSince, null);
  });

  test("a table with a single row says 'since that row', never an earlier date", () => {
    const m = buildModel(input({ lastChange: null, earliest: LATEST.date }), TENORS, STALE, TODAY);
    assert.equal(m.noChangeSince, LATEST.date);
  });

  test("no upcoming meeting: null, not a large number", () => {
    assert.equal(buildModel(input({ meetings: [] }), TENORS, STALE, TODAY).meeting, null);
  });

  test("each part goes stale on its own clock", () => {
    const m = buildModel(
      input({
        latest: { ...LATEST, date: "2026-11-10" }, // 13 天前 > 7
        yields: [Y("2026-11-20", "2y", 4.63)], // 3 天前
        meetings: [{ ...MEETING, fetched_at: "2026-11-01T00:00:00+00:00" }], // 22 天前 > 14
      }),
      TENORS,
      STALE,
      TODAY,
    );
    assert.equal(m.range?.stale, true);
    assert.equal(m.yields?.stale, false);
    assert.equal(m.meeting?.stale, true);
  });

  test("the countdown runs to the START date; on day one the meeting is 'in progress', not '1 day away'", () => {
    const at = (today: string) => buildModel(input(), TENORS, STALE, today).meeting;
    assert.equal(at("2026-12-07")?.daysUntil, 1);
    assert.equal(at("2026-12-07")?.inProgress, false);
    assert.equal(at("2026-12-08")?.inProgress, true); // 会议第一天
    assert.equal(at("2026-12-08")?.daysUntil, 0);
  });

  test("an empty yields table yields no yields block", () => {
    assert.equal(buildModel(input({ yields: [] }), TENORS, STALE, TODAY).yields, null);
  });

  test("an empty rates table yields no range block", () => {
    assert.equal(buildModel(input({ latest: null }), TENORS, STALE, TODAY).range, null);
  });

  test("a mixed change is reported as such and keeps its date", () => {
    const m = buildModel(
      input({ lastChange: { date: "2026-10-01", change_kind: "mixed", change_bp: null } }),
      TENORS,
      STALE,
      TODAY,
    );
    assert.equal(m.lastChange?.kind, "mixed");
    assert.match(m.lastChange?.text ?? "", /方向未知/);
  });
});

describe("number formatting", () => {
  test("signedBp uses the true minus sign U+2212, like lib/format.ts", () => {
    assert.equal(signedBp(25), "+25bp");
    assert.equal(signedBp(-13), "−13bp");
    assert.equal(signedBp(0), "0bp");
  });
  test("rangeText always shows two decimals and an en dash", () => {
    assert.equal(rangeText(3.75, 4), "3.75–4.00%");
    assert.equal(rangeText(0, 0.25), "0.00–0.25%"); // 零利率时期
  });
});

// ── 上次 FOMC（docs/add-fomc-outcome.md §3.1）──────────────────────────────

const OCT: MeetingRow = { start_date: "2026-10-27", end_date: "2026-10-28", fetched_at: "2026-12-11T14:35:00+00:00" };
const DEC: MeetingRow = { start_date: "2026-12-08", end_date: "2026-12-09", fetched_at: "2026-12-11T14:35:00+00:00" };
const JAN: MeetingRow = { start_date: "2027-01-26", end_date: "2027-01-27", fetched_at: "2026-12-11T14:35:00+00:00" };
const SCHEDULE = [JAN, DEC, OCT]; // 降序，同调用方的取法
const R = (date: string, kind: ChangeRow["change_kind"] = null, bp: number | null = null): ChangeRow => ({
  date,
  change_kind: kind,
  change_bp: bp,
});
const outcome = (recent: ChangeRow[], today: string, m: MeetingRow | null = DEC) =>
  lastMeetingOutcome(m, recent, today, STALE.fomc);

describe("splitMeetings", () => {
  test("on the meeting's last day it is the LAST meeting, and the next one is the one after", () => {
    const s = splitMeetings(SCHEDULE, "2026-12-09");
    assert.equal(s.last, DEC);
    assert.equal(s.next, JAN);
  });
  test("the day before the last day, it is still the NEXT meeting (in progress) and the last is the one before", () => {
    const s = splitMeetings(SCHEDULE, "2026-12-08");
    assert.equal(s.last, OCT);
    assert.equal(s.next, DEC);
    const m = buildModel(input({ meetings: SCHEDULE }), TENORS, STALE, "2026-12-08");
    assert.equal(m.meeting?.inProgress, true);
  });
  test("input order does not matter", () => {
    for (const order of [[OCT, DEC, JAN], [DEC, JAN, OCT], [JAN, OCT, DEC]]) {
      const s = splitMeetings(order, "2026-12-11");
      assert.equal(s.last, DEC);
      assert.equal(s.next, JAN);
    }
  });
  test("only past meetings: no next meeting, but the last one is still reported", () => {
    const m = buildModel(
      input({ meetings: [DEC, OCT], recent: [R("2026-12-10", "up", 25), R("2026-12-09")] }),
      TENORS,
      STALE,
      "2026-12-11",
    );
    assert.equal(m.meeting, null);
    assert.equal(m.lastMeeting?.state, "decided");
  });
  test("an empty schedule draws no last-meeting item", () => {
    assert.equal(buildModel(input({ meetings: [] }), TENORS, STALE, TODAY).lastMeeting, null);
  });
});

describe("lastMeetingOutcome", () => {
  test("no meeting → not drawn", () => {
    assert.equal(outcome([R("2026-12-10")], "2026-12-11", null), null);
  });
  test("no row on or before E (meeting predates the stored history, or the window is empty) → not drawn", () => {
    // 窗口首行的 change_kind 为空只因为没有前值 —— 读成「维持」就是编造。
    assert.equal(outcome([R("2026-12-10"), R("2026-12-11")], "2026-12-11"), null);
    assert.equal(outcome([], "2026-12-11"), null);
  });
  test("the oldest row being exactly E is enough to judge", () => {
    assert.equal(outcome([R("2026-12-10", "up", 25), R("2026-12-09")], "2026-12-11")?.state, "decided");
  });
  test("A is strictly after E: a quiet row ON E must not be read as the outcome", () => {
    const o = outcome([R("2026-12-09"), R("2026-12-10", "up", 25)], "2026-12-11");
    assert.equal(o?.state, "decided");
    assert.deepEqual(o?.change, { kind: "up", text: "加息 25bp" });
  });
  test("A is the EARLIEST row after E, even when rows arrive newest-first (the 12-14 shape)", () => {
    const o = outcome(
      [R("2026-12-14"), R("2026-12-11"), R("2026-12-10", "up", 25), R("2026-12-09"), R("2026-12-08")],
      "2026-12-14",
    );
    assert.equal(o?.state, "decided");
    assert.equal(o?.change?.kind, "up");
  });
  test("a cut and a mixed change", () => {
    assert.deepEqual(outcome([R("2026-12-10", "down", -50), R("2026-12-09")], "2026-12-11")?.change, {
      kind: "down",
      text: "降息 50bp",
    });
    const mixed = outcome([R("2026-12-10", "mixed", null), R("2026-12-09")], "2026-12-11");
    assert.equal(mixed?.change?.kind, "mixed");
    assert.match(mixed?.change?.text ?? "", /方向未知/);
  });
  test("no change on the first row after E → held (a fact derived from data)", () => {
    const o = outcome([R("2026-12-11"), R("2026-12-10"), R("2026-12-09")], "2026-12-11");
    assert.equal(o?.state, "held");
    assert.equal(o?.change, null);
  });
  test("the first row after E need not be E+1 (2025-06-18 → 06-20, Juneteenth in between)", () => {
    const june: MeetingRow = { start_date: "2025-06-17", end_date: "2025-06-18", fetched_at: "2025-06-23T14:35:00+00:00" };
    const o = lastMeetingOutcome(june, [R("2025-06-23"), R("2025-06-20", "down", -25), R("2025-06-18")], "2025-06-23", 14);
    assert.equal(o?.state, "decided");
  });
  test("on E itself with nothing after it → 'today'", () => {
    assert.equal(outcome([R("2026-12-09"), R("2026-12-08")], "2026-12-09")?.state, "today");
  });
  test("after E with nothing after it yet → 'pending' (the 12-11 morning this milestone came from)", () => {
    const o = outcome([R("2026-12-09"), R("2026-12-08")], "2026-12-11");
    assert.equal(o?.state, "pending");
    assert.equal(o?.text, "12-08 ~ 12-09");
    assert.equal(o?.stale, false);
  });
  test("a stale schedule marks this item stale too; exactly 14 days is not stale", () => {
    const at = (fetched: string) => outcome([R("2026-12-10"), R("2026-12-09")], "2026-12-25", { ...DEC, fetched_at: fetched })?.stale;
    assert.equal(at("2026-12-11T00:00:00+00:00"), false); // 14 天
    assert.equal(at("2026-12-10T00:00:00+00:00"), true); // 15 天
  });
  test("buildModel wires it through from the schedule", () => {
    const m = buildModel(
      input({ meetings: SCHEDULE, recent: [R("2026-12-09"), R("2026-12-08")] }),
      TENORS,
      STALE,
      "2026-12-11",
    );
    assert.equal(m.lastMeeting?.state, "pending");
    assert.equal(m.meeting?.text, "01-26 ~ 01-27");
  });
});

describe("isEmptyStrip", () => {
  test("only when all three are empty", () => {
    assert.equal(isEmptyStrip(null, [], [], TODAY), true);
    assert.equal(isEmptyStrip(LATEST, [], [], TODAY), false);
    assert.equal(isEmptyStrip(null, [Y("2026-11-20", "2y", 4.63)], [], TODAY), false);
    assert.equal(isEmptyStrip(null, [], [MEETING], TODAY), false);
  });
  test("a schedule with only past meetings still counts as empty (same as before M24)", () => {
    assert.equal(isEmptyStrip(null, [], [OCT], "2026-12-11"), true);
  });
});
