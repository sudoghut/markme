"""``run_daily._refresh_events`` 的取数与路由（M26）。

CI 里没有真的 Postgres，所以这里用假游标：按 SQL 文本应答，
验证两件 ``should_refresh`` 的单测盖不到的事 ——

1. 「期待财报却没有未来财报行」那句查询的结果，确实把标的送进每日刷新；
2. 读「上次抓取日期」与查未来财报行的 SQL 文本没有写错
   （event_type 字面量、比较方向、按美东取日期）。

SQL 在真库上的语义这里测不到；兜底是 keepalive 里的不变式
（写错的话，报完财报 10 天后照样变红，不会静默）。
"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from pipeline import run_daily
from pipeline.fetch_events import EventFetchOutcome

TODAY = date(2026, 12, 31)  # 周四：已过周刷新日（周三），只剩「7 天内抓过」这一条在挡


class ScriptedCursor:
    def __init__(self, conn: ScriptedConn) -> None:
        self.conn = conn
        self._rows: list[tuple[Any, ...]] = []

    def execute(self, sql: str, params: Any = None) -> None:
        self.conn.sqls.append(sql)
        self.conn.params.append(params)
        s = " ".join(sql.split())
        if "group by symbol" in s:
            self._rows = list(self.conn.nearest.items())
        elif "expects_earnings" in s:
            self._rows = [(sym,) for sym in self.conn.awaiting]
        elif "private.fetch_state" in s:
            self._rows = list(self.conn.last_fetch.items())
        else:
            self._rows = []

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows

    def __enter__(self) -> ScriptedCursor:
        return self

    def __exit__(self, *a: Any) -> None:
        return None


class ScriptedConn:
    def __init__(
        self,
        *,
        nearest: dict[str, date] | None = None,
        awaiting: set[str] | None = None,
        last_fetch: dict[str, date] | None = None,
    ) -> None:
        self.nearest = nearest or {}
        self.awaiting = awaiting or set()
        self.last_fetch = last_fetch or {}
        self.sqls: list[str] = []
        self.params: list[Any] = []

    def cursor(self) -> ScriptedCursor:
        return ScriptedCursor(self)


def _cfg() -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(
            events_refresh_weekday=3,
            events_refresh_within_days=10,
            sessions_start_date=date(2024, 1, 2),
        )
    )


@pytest.fixture
def fetched(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """拦下真正的抓取，只记录被送去抓的标的。返回 ok=False，于是不会走删+插。"""
    calls: list[str] = []

    def fake_fetch(symbol: str, **_: Any) -> EventFetchOutcome:
        calls.append(symbol)
        return EventFetchOutcome(symbol=symbol, ok=False)

    monkeypatch.setattr(run_daily, "fetch_symbol_events", fake_fetch)
    return calls


def _run(conn: ScriptedConn, symbols: list[str]) -> None:
    run_daily._refresh_events(conn, _cfg(), symbols, TODAY, budget=None)  # type: ignore[arg-type]


class TestAwaitingNextEarningsRouting:
    def test_awaiting_symbol_is_fetched_even_if_fetched_yesterday(self, fetched: list[str]) -> None:
        conn = ScriptedConn(
            awaiting={"MU"},
            last_fetch={"MU": TODAY - timedelta(days=1), "AAPL": TODAY - timedelta(days=1)},
        )
        _run(conn, ["MU", "AAPL"])
        assert fetched == ["MU"]

    def test_awaiting_set_is_only_a_membership_check(self, fetched: list[str]) -> None:
        """查询不过滤 enabled：库里的停用标的不会因此被抓，循环只遍历传入的标的。"""
        conn = ScriptedConn(
            awaiting={"MU", "DISABLED"},
            last_fetch={"MU": TODAY - timedelta(days=1)},
        )
        _run(conn, ["MU"])
        assert fetched == ["MU"]

    def test_nothing_awaiting_keeps_the_weekly_cadence(self, fetched: list[str]) -> None:
        """周四、昨天刚抓过 → 只被「7 天内抓过」挡下；7 天前抓的则照常周抓。"""
        conn = ScriptedConn(
            last_fetch={"MU": TODAY - timedelta(days=1), "AAPL": TODAY - timedelta(days=7)}
        )
        _run(conn, ["MU", "AAPL"])
        assert fetched == ["AAPL"]

    def test_awaiting_query_is_bound_to_the_session_date(self, fetched: list[str]) -> None:
        conn = ScriptedConn()
        _run(conn, [])
        (params,) = [
            p for s, p in zip(conn.sqls, conn.params, strict=True) if "expects_earnings" in s
        ]
        assert params == (TODAY,)


@pytest.mark.usefixtures("fetched")
class TestSqlText:
    """假游标测不到 SQL 语义，只能钉住最容易写错、又不会有症状的几处字面量。"""

    def _sqls(self) -> list[str]:
        conn = ScriptedConn()
        _run(conn, [])
        return [" ".join(s.split()) for s in conn.sqls]

    def test_awaiting_query_matches_the_invariant(self) -> None:
        (q,) = [s for s in self._sqls() if "expects_earnings" in s]
        assert "e.event_type = 'earnings'" in q
        assert "e.event_date >= %s" in q
        assert "not exists" in q

    def test_last_fetch_date_is_taken_in_eastern_time(self) -> None:
        """``::date`` 按连接时区（UTC）取，21:45 ET 的定稿跑会记成次日。"""
        (q,) = [s for s in self._sqls() if "private.fetch_state" in s]
        assert "at time zone 'America/New_York'" in q
