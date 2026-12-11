"""``web/vercel.json`` 的时刻表 vs 闸门（docs/add-vercel-schedule-trigger.md §3.3，M22）。

Vercel Schedules 按 ``America/New_York`` 写，夏令时由 Vercel 处理 —— 所以这里不像
``test_schedule_dst.py`` 那样扫 UTC × 时区 × 迟到小时数，而是扫 **jitter**：
Hobby 固定 15 分钟，一次运行在预定时刻**之后** 0–15 分钟内开始。每条断言都对窗口里的
**每一分钟**成立，不只对预定时刻成立（粗网格上的最小值不是最小值 —— M12 的教训）。

每条槽的职责按名字绑定（§3.3 那张表）。改 ``settle_minutes`` / ``final_settle_minutes`` /
``vendor_deadline_et``，或改 ``vercel.json``，落点不再成立时这里变红。
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest

from pipeline.calendar_gate import ET, when_to_run
from pipeline.config import load_config
from pipeline.run_distribution import RECHECK_AT
from pipeline.sessions import Session

VERCEL_JSON = Path(__file__).resolve().parents[2] / "web" / "vercel.json"

#: Hobby 的 jitter 窗口（Vercel 文档：Hobby 固定 15 分钟；Pro 默认 1 分钟，更窄，被这里覆盖）。
JITTER_MINUTES = 15

#: 给「上一槽那一跑」留的时长。实测 daily 完整一跑最长约 2 分钟，按设计最长 5–10 分钟（§3.3）：
#: 跑超了只是下一槽空转、再下一槽或 GitHub cron 补上，不会错数。
RUN_MARGIN = timedelta(minutes=5)

#: EDT 与 EST 各一个周三；半日市取感恩节次日（13:00 收盘）。
EDT_DAY = date(2026, 6, 10)
EST_DAY = date(2026, 12, 9)
HALF_DAY = date(2026, 11, 27)

EXPECTED = {
    "daily-provisional": "/api/dispatch/daily",
    "daily-final": "/api/dispatch/daily",
    "daily-late": "/api/dispatch/daily",
    "daily-morning": "/api/dispatch/daily",
    "distribution-evening": "/api/dispatch/distribution",
    "distribution-late": "/api/dispatch/distribution",
    "distribution-morning": "/api/dispatch/distribution",
}

EVENING = (
    "daily-provisional",
    "daily-final",
    "daily-late",
    "distribution-evening",
    "distribution-late",
)
MORNING = ("daily-morning", "distribution-morning")


def _schedules() -> dict[str, dict[str, Any]]:
    data = json.loads(VERCEL_JSON.read_text(encoding="utf-8"))
    assert "crons" not in data, "旧版 crons 与 schedules 并存会让每个槽触发两次（Vercel 迁移文档）"
    return dict(data["schedules"])


def _parse(expr: str) -> tuple[time, str]:
    """只认本仓库用到的形状：``M H * * <dow>``，dow 为 ``*`` 或 ``1-5``。别的形状直接失败，不猜。"""
    fields = expr.split()
    assert len(fields) == 5, expr
    minute, hour, dom, month, dow = fields
    assert minute.isdigit() and hour.isdigit(), f"分钟与小时必须是单个数字：{expr}"
    assert (dom, month) == ("*", "*"), expr
    assert dow in ("*", "1-5"), expr
    return time(int(hour), int(minute)), dow


def _slot(name: str) -> tuple[time, str]:
    return _parse(_schedules()[name]["schedule"])


def _landings(day: date, name: str) -> list[datetime]:
    """这一槽在 ``day`` 那天的全部可能开始时刻（ET，逐分钟）。"""
    at, _ = _slot(name)
    start = datetime.combine(day, at, tzinfo=ET)
    return [start + timedelta(minutes=j) for j in range(JITTER_MINUTES + 1)]


def _session(d: date, *, half: bool = False) -> Session:
    return Session(
        date=d, ordinal=1, close_et=time(13, 0) if half else time(16, 0), is_half_day=half
    )


def _midnight_after(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=ET)


CFG = load_config().app
DAYS = [(EDT_DAY, False), (EST_DAY, False), (HALF_DAY, True)]


class TestShape:
    def test_exactly_the_planned_slots(self) -> None:
        assert {k: v["path"] for k, v in _schedules().items()} == EXPECTED

    @pytest.mark.parametrize("name", list(EXPECTED))
    def test_new_york_time_post_no_jitter_override(self, name: str) -> None:
        s = _schedules()[name]
        assert s["timezone"] == "America/New_York"
        # 默认 POST，与 route 只导出 POST 对齐；Hobby 上写别的 jitter 会被拒。
        assert "requestMethod" not in s
        assert "jitter" not in s

    @pytest.mark.parametrize("name", EVENING)
    def test_evening_slots_are_weekdays(self, name: str) -> None:
        assert _slot(name)[1] == "1-5"

    @pytest.mark.parametrize("name", MORNING)
    def test_morning_slots_run_every_day(self, name: str) -> None:
        # 周五的临时值由周六早上定稿，假日前一天的由假日当天定稿（provisional-close.md §4）。
        assert _slot(name)[1] == "*"


@pytest.mark.parametrize(("day", "half"), DAYS)
class TestDailyLandings:
    def test_provisional_slot_opens_gate_two(self, day: date, half: bool) -> None:
        sessions = [_session(day, half=half)]
        for at in _landings(day, "daily-provisional"):
            assert when_to_run(sessions, at, CFG.settle_minutes).should_run, at

    def test_final_slot_lands_after_final_settle(self, day: date, half: bool) -> None:
        s = _session(day, half=half)
        final_at = datetime.combine(day, s.close_et, tzinfo=ET) + timedelta(
            minutes=CFG.final_settle_minutes
        )
        for at in _landings(day, "daily-final"):
            assert final_at <= at < _midnight_after(day), at
            assert when_to_run([s], at, CFG.settle_minutes).should_run, at

    def test_late_slot_lands_after_vendor_deadline_before_midnight(
        self, day: date, half: bool
    ) -> None:
        # 晚于 vendor_deadline_et，`vendor_grace` 才为假，供应商整天不出数时这一跑才会告警；
        # 跨过 ET 午夜就不再属于当天（calendar_gate 用 now_et.date() 找会话）。
        s = _session(day, half=half)
        deadline = datetime.combine(day, CFG.vendor_deadline_et, tzinfo=ET)
        for at in _landings(day, "daily-late"):
            assert deadline <= at < _midnight_after(day), at
            assert when_to_run([s], at, CFG.settle_minutes).should_run, at

    def test_morning_slot_is_a_finalize_run_not_a_provisional_one(
        self, day: date, half: bool
    ) -> None:
        # 早上那一跑必须落在当天闸门放行之前：闸门没放行时 run_daily 才会钳到上一个 session 去定稿。
        sessions = [_session(day, half=half)]
        for at in _landings(day, "daily-morning"):
            assert not when_to_run(sessions, at, CFG.settle_minutes).should_run, at


class TestDistributionLandings:
    @staticmethod
    def _latest(name: str, day: date) -> datetime:
        return _landings(day, name)[-1]

    @pytest.mark.parametrize("day", [EDT_DAY, EST_DAY, HALF_DAY])
    def test_evening_slot_after_vendor_deadline_and_daily_final(self, day: date) -> None:
        # run_distribution 在 D 当日 vendor_deadline_et 之前不算 D
        # （add-return-distribution.md §2.4 规则 1）。
        deadline = datetime.combine(day, CFG.vendor_deadline_et, tzinfo=ET)
        landings = _landings(day, "distribution-evening")
        assert landings[0] >= deadline
        assert landings[0] >= self._latest("daily-final", day) + RUN_MARGIN
        assert landings[-1] < _midnight_after(day)

    @pytest.mark.parametrize("day", [EDT_DAY, EST_DAY, HALF_DAY])
    def test_late_slot_after_daily_late(self, day: date) -> None:
        landings = _landings(day, "distribution-late")
        assert landings[0] >= self._latest("daily-late", day) + RUN_MARGIN
        assert landings[0] >= datetime.combine(day, CFG.vendor_deadline_et, tzinfo=ET)
        assert landings[-1] < _midnight_after(day)

    @pytest.mark.parametrize("day", [EDT_DAY, EST_DAY, HALF_DAY])
    def test_morning_slot_after_recheck_and_daily_morning(self, day: date) -> None:
        landings = _landings(day, "distribution-morning")
        assert landings[0] >= datetime.combine(day, RECHECK_AT, tzinfo=ET)
        assert landings[0] >= self._latest("daily-morning", day) + RUN_MARGIN


def test_parser_refuses_unknown_shapes() -> None:
    for bad in ("*/15 17 * * 1-5", "5 17 * * MON-FRI", "5 17 1 * *", "5 17 * *"):
        with pytest.raises(AssertionError):
            _parse(bad)
