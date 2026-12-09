"""分布 workflow 的时刻表。

docs/add-return-distribution.md §2.4 规则 1、§8；BACKLOG「M17 留下的」排期测试。
分布管道有两个时间条件：D 当晚 ``vendor_deadline_et``（22:30 ET）之前不算 D；
D 之后的日历次日 09:00 ET 之后复核一次。
这份测试把 ``distribution.yml`` 的 cron 与这两个时刻绑在一起：
**夏令时 / 冬令时 × GitHub cron 迟到 0–4 小时（15 分钟粒度）**，每一格都必须

1. 至少有一跑落在「D 当晚 22:30 ET」与「D+1 09:00 ET」之间（晚间首算）；
2. 至少有一跑落在「D+1 09:00 ET」之后、D+1 当天之内（上午复核）。

（粗网格上的最小值不是最小值 —— ``test_schedule_dst.py`` 记过同一个教训。）
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from pipeline.calendar_gate import ET
from pipeline.run_distribution import RECHECK_AT

UTC = ZoneInfo("UTC")
ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "distribution.yml"

#: 一个夏令时、一个冬令时的周二（D）；D+1 是周三。
DAYS = {
    "EDT": date(2026, 7, 14),
    "EST": date(2026, 1, 13),
    # 周五的 D：晚间首算落在周五晚 / 周六凌晨（`2-6` 的槽），复核落在周六上午（`*` 的槽）。
    "EDT-Fri": date(2026, 7, 17),
    "EST-Fri": date(2026, 1, 16),
}
DELAYS = tuple(i / 4 for i in range(17))  # 0..4h


def _crons() -> list[tuple[str, str, str]]:
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    on = wf.get("on") or wf.get(True)  # PyYAML 把裸 `on` 读成 True
    out = []
    for item in on["schedule"]:
        minute, hour, _dom, _mon, dow = item["cron"].split()
        out.append((minute, hour, dow))
    return out


def _dow_ok(dow: str, d: date) -> bool:
    if dow == "*":
        return True
    wd = (d.weekday() + 1) % 7  # cron: 0 = 周日
    m = re.fullmatch(r"(\d)-(\d)", dow)
    assert m, dow
    return int(m.group(1)) <= wd <= int(m.group(2))


def _fires(around: date, delay_h: float) -> list[datetime]:
    """``around`` 前后两天里所有 cron 的触发时刻（ET，含迟到）。"""
    out = []
    for k in range(-1, 3):
        d = around + timedelta(days=k)
        for minute, hour, dow in _crons():
            if not _dow_ok(dow, d):
                continue
            t = datetime.combine(d, time(int(hour), int(minute)), tzinfo=UTC) + timedelta(
                hours=delay_h
            )
            out.append(t.astimezone(ET))
    return sorted(out)


def _deadline() -> time:
    raw = yaml.safe_load((ROOT / "config" / "app.yaml").read_text(encoding="utf-8"))[
        "vendor_deadline_et"
    ]
    hh, mm = str(raw).split(":")[:2]
    return time(int(hh), int(mm))


@pytest.mark.parametrize("zone", list(DAYS))
def test_evening_first_computation_has_a_slot(zone: str) -> None:
    d = DAYS[zone]
    start = datetime.combine(d, _deadline(), tzinfo=ET)
    end = datetime.combine(d + timedelta(days=1), RECHECK_AT, tzinfo=ET)
    for delay in DELAYS:
        hits = [t for t in _fires(d, delay) if start <= t < end]
        assert hits, (
            f"{zone} 迟到 {delay}h：D 当晚 {start:%H:%M} 到次日 {end:%H:%M} ET 之间一跑都没有"
        )


@pytest.mark.parametrize("zone", list(DAYS))
def test_morning_recheck_has_a_slot(zone: str) -> None:
    d = DAYS[zone]
    start = datetime.combine(d + timedelta(days=1), RECHECK_AT, tzinfo=ET)
    end = datetime.combine(d + timedelta(days=1), time(23, 59), tzinfo=ET)
    for delay in DELAYS:
        hits = [t for t in _fires(d, delay) if start <= t <= end]
        assert hits, f"{zone} 迟到 {delay}h：D+1 {start:%H:%M} ET 之后当天一跑都没有（复核落空）"


def test_workflow_uses_only_schedule_and_dispatch() -> None:
    """create-project.md §8.3：触发器只用 schedule / workflow_dispatch（不用 workflow_run）。"""
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    on = wf.get("on") or wf.get(True)
    assert set(on) == {"schedule", "workflow_dispatch"}
