"""``pipeline/run_distribution.py``：用假连接与假抓取跑整条流程（不连网、不连库）。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Any

import pandas as pd

from pipeline import run_distribution as R
from pipeline.calendar_gate import ET
from pipeline.distribution.config import load_distribution_config
from pipeline.distribution.model import HORIZONS
from pipeline.tests.test_distribution_checks import _raw, _sessions

#: 测试里传假连接、假抓取、假预算；用 Any 绕开 mypy 对这些替身的类型检查。
_run: Any = R.run_distribution


class _Budget:
    def __init__(self) -> None:
        self.calls = 0

    def request(self, fn: Any, *, what: str) -> Any:
        del what
        self.calls += 1
        return fn()


class _Calendar:
    def __init__(self, sessions: list[date]) -> None:
        self.sessions = sessions


def _patch(
    monkeypatch: Any,
    *,
    flags: list[tuple[date, bool]],
    closes: Mapping[str, float | None],
    done: set[str],
    sessions: list[date],
) -> list[list[dict[str, Any]]]:
    written: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(R, "price_date_flags", lambda conn, since: flags)
    monkeypatch.setattr(R, "closes_on", lambda conn, d: closes)
    monkeypatch.setattr(
        R, "terminal_symbols_for", lambda conn, d, h, syms, computed_after=None: done & set(syms)
    )
    monkeypatch.setattr(R, "sessions_until", lambda cal, d, n: sessions[-n:])

    def upsert(conn: Any, rows: list[dict[str, Any]]) -> int:
        written.append(rows)
        return len(rows)

    monkeypatch.setattr(R, "upsert_distribution", upsert)

    class _Tx:
        def __enter__(self) -> None:
            return None

        def __exit__(self, *a: object) -> None:
            return None

    monkeypatch.setattr(R, "data_transaction", lambda conn: _Tx())
    return written


def _only_bbb(syms: list[str], raw: pd.DataFrame) -> pd.DataFrame:
    assert syms == ["BBB"], syms
    return raw


def _cfg(n: int) -> Any:
    cfg = load_distribution_config()
    return cfg.model_copy(update={"lookback_bars": n})


def test_full_run_writes_all_rows(monkeypatch: Any) -> None:
    s = _sessions(1400)
    raw = pd.concat([_raw(s, "AAA", 1), _raw(s, "BBB", 2)], ignore_index=True)
    d = s[-1]
    closes = {
        sym: round(float(raw[(raw.symbol == sym) & (raw.date == d)]["close"].iloc[0]), 4)
        for sym in ("AAA", "BBB")
    }
    written = _patch(monkeypatch, flags=[(d, False)], closes=closes, done=set(), sessions=s)
    bud = _Budget()
    rep = _run(
        None,
        _cfg(1400),
        ["AAA", "BBB"],
        today=d,
        calendar=None,
        fetch=lambda syms, a, b: raw,
        budget=bud,
    )
    assert bud.calls == 1  # 一次批量请求
    assert rep.exit_code == 0 and rep.statuses == {"AAA": "ok", "BBB": "ok"}
    rows = written[0]
    assert len(rows) == 2 * len(HORIZONS)
    assert all(r["status"] == "ok" and r["date"] == d for r in rows)
    r10 = next(r for r in rows if r["symbol"] == "AAA" and r["horizon"] == 10)
    assert r10["q025"] < r10["q50"] < r10["q975"] and r10["close_used"] == closes["AAA"]


def test_failed_symbol_writes_null_rows_and_exits_nonzero(monkeypatch: Any) -> None:
    s = _sessions(1400)
    # CCC 产出终态，所以这一跑写行；AAA / BBB 的 30 行写成全 NULL。
    raw = pd.concat([_raw(s, "AAA", 1), _raw(s, "CCC", 3)], ignore_index=True)
    d = s[-1]
    ccc = round(float(raw[(raw.symbol == "CCC") & (raw.date == d)]["close"].iloc[0]), 4)
    written = _patch(
        monkeypatch, flags=[(d, False)], closes={"AAA": 1.0, "CCC": ccc}, done=set(), sessions=s
    )
    rep = _run(
        None,
        _cfg(1400),
        ["AAA", "BBB", "CCC"],
        today=d,
        calendar=None,
        fetch=lambda syms, a, b: raw,
        budget=_Budget(),
    )
    assert rep.statuses == {"AAA": "source_mismatch", "BBB": "fetch_failed", "CCC": "ok"}
    assert rep.exit_code == 1
    failed = [r for r in written[0] if r["symbol"] in ("AAA", "BBB")]
    assert len(failed) == 60
    assert all(r["q50"] is None and r["sigma"] is None for r in failed)


def test_idempotent_only_on_terminal_statuses(monkeypatch: Any) -> None:
    s = _sessions(1400)
    d = s[-1]
    _patch(monkeypatch, flags=[(d, False)], closes={}, done={"AAA", "BBB"}, sessions=s)
    rep = _run(
        None,
        _cfg(1400),
        ["AAA", "BBB"],
        today=d,
        calendar=None,
        fetch=lambda *a: (_ for _ in ()).throw(AssertionError("不该抓取")),
        budget=_Budget(),
    )
    assert rep.skipped and rep.exit_code == 0

    # 有可重试状态：整日重算，不跳过。
    raw = pd.concat([_raw(s, "AAA", 1), _raw(s, "BBB", 2)], ignore_index=True)
    closes = {
        sym: round(float(raw[(raw.symbol == sym) & (raw.date == d)]["close"].iloc[0]), 4)
        for sym in ("AAA", "BBB")
    }
    written = _patch(
        monkeypatch,
        flags=[(d, False)],
        closes=closes,
        done={"AAA"},
        sessions=s,
    )
    rep = _run(
        None,
        _cfg(1400),
        ["AAA", "BBB"],
        today=d,
        calendar=None,
        fetch=lambda syms, a, b: _only_bbb(syms, raw),
        budget=_Budget(),
    )
    # 只重算非终态的 BBB；AAA 的终态行不动。
    assert not rep.skipped and set(rep.statuses) == {"BBB"}
    assert {r["symbol"] for r in written[0]} == {"BBB"}


def test_no_final_day(monkeypatch: Any) -> None:
    s = _sessions(1400)
    d = s[-1]
    _patch(monkeypatch, flags=[(d, True)], closes={}, done=set(), sessions=s)
    rep = _run(
        None,
        _cfg(1400),
        ["AAA"],
        today=d,
        calendar=None,
        fetch=lambda *a: None,
        budget=_Budget(),
    )
    assert rep.skipped and rep.exit_code == 0


def test_any_nonfinite_horizon_fails_all_30(monkeypatch: Any) -> None:
    """任何一个期限拟合出非有限值，30 个期限一律 fit_failed，且全为 NULL。"""
    import numpy as np

    from pipeline.distribution.model import TAUS, Forecast

    good = {k: np.linspace(-0.1, 0.1, len(TAUS)) for k in ("y", "U", "D")}
    touch = {"up5": 0.3, "up10": 0.1, "dn5": 0.3, "dn10": 0.1}

    def fake_all(_w: Any) -> dict[int, Forecast]:
        out = {h: Forecast("ok", 0.02, good, touch) for h in HORIZONS}
        out[17] = Forecast("ok", float("nan"), good, touch)
        return out

    monkeypatch.setattr(R, "forecast_all", fake_all)
    rows, status = R.rows_for_symbol(
        "AAPL", date(2026, 12, 8), "ok", window=pd.DataFrame(), close_used=1.0, spec_hash="0" * 64
    )
    assert status == "fit_failed"
    assert len(rows) == 30
    assert all(r["status"] == "fit_failed" and r["q50"] is None for r in rows)


def test_revalidate_failure_exits_nonzero(monkeypatch: Any) -> None:
    s = _sessions(1400)
    raw = _raw(s, "AAA", 1)
    d = s[-1]
    closes = {"AAA": round(float(raw[raw.date == d]["close"].iloc[0]), 4)}
    written = _patch(monkeypatch, flags=[(d, False)], closes=closes, done=set(), sessions=s)
    calls: list[int] = []

    def reval() -> str | None:
        calls.append(len(written))  # 必须在写库之后
        return "重验证返回 307"

    rep = _run(
        None,
        _cfg(1400),
        ["AAA"],
        today=d,
        calendar=None,
        fetch=lambda syms, a, b: raw,
        budget=_Budget(),
        revalidate=reval,
    )
    assert calls == [1]
    assert rep.statuses == {"AAA": "ok"} and rep.exit_code == 1
    assert "307" in rep.describe()


def test_revalidate_missing_env_is_failure(monkeypatch: Any) -> None:
    monkeypatch.delenv("SITE_URL", raising=False)
    monkeypatch.delenv("REVALIDATE_TOKEN", raising=False)
    assert R._revalidate_site() is not None


def test_all_fetch_failed_writes_nothing(monkeypatch: Any) -> None:
    s = _sessions(1400)
    d = s[-1]
    empty = _raw(s, "ZZZ", 1)  # 批量请求里没有 AAA / BBB
    written = _patch(monkeypatch, flags=[(d, False)], closes={}, done=set(), sessions=s)
    rep = _run(
        None,
        _cfg(1400),
        ["AAA", "BBB"],
        today=d,
        calendar=None,
        fetch=lambda syms, a, b: empty,
        budget=_Budget(),
    )
    assert rep.statuses == {"AAA": "fetch_failed", "BBB": "fetch_failed"}
    assert written == [] and rep.exit_code == 1


def test_no_d_before_vendor_deadline(monkeypatch: Any) -> None:
    """§2.4 规则 1：D 当晚 22:30 ET 之前不算 D（Yahoo 还没结算完 O/H）。"""
    from datetime import datetime, time

    from pipeline.calendar_gate import ET

    s = _sessions(1400)
    d = s[-1]
    raw = _raw(s, "AAA", 1)
    closes = {"AAA": round(float(raw[raw.date == d]["close"].iloc[0]), 4)}
    written = _patch(monkeypatch, flags=[(d, False)], closes=closes, done=set(), sessions=s)
    kw: dict[str, Any] = dict(
        today=d,
        calendar=None,
        fetch=lambda syms, a, b: raw,
        budget=_Budget(),
        vendor_deadline=time(22, 30),
    )
    early = _run(None, _cfg(1400), ["AAA"], now=datetime.combine(d, time(21, 40), tzinfo=ET), **kw)
    assert early.skipped and early.exit_code == 0 and written == []
    late = _run(None, _cfg(1400), ["AAA"], now=datetime.combine(d, time(22, 31), tzinfo=ET), **kw)
    assert not late.skipped and late.statuses == {"AAA": "ok"} and len(written) == 1


def test_morning_recheck(monkeypatch: Any) -> None:
    """§2.4 规则 1：D+1 日 09:00 ET 之后，晚间算出的行要复核一次；复核失败不覆盖晚间的行。"""
    from datetime import datetime, time, timedelta

    from pipeline.calendar_gate import ET

    s = _sessions(1400)
    d = s[-1]
    raw = pd.concat([_raw(s, "AAA", 1), _raw(s, "BBB", 2)], ignore_index=True)
    closes = {
        sym: round(float(raw[(raw.symbol == sym) & (raw.date == d)]["close"].iloc[0]), 4)
        for sym in ("AAA", "BBB")
    }
    written = _patch(monkeypatch, flags=[(d, False)], closes=closes, done=set(), sessions=s)
    evening_done = {"AAA", "BBB"}  # 晚间都已是终态

    def terminal(conn: Any, dd: Any, h: Any, syms: Any, computed_after: Any = None) -> set[str]:
        # 晚间算的行早于复核时刻：带 computed_after 时都不算终态。
        return set() if computed_after is not None else evening_done & set(syms)

    monkeypatch.setattr(R, "terminal_symbols_for", terminal)
    kw: dict[str, Any] = dict(
        today=d + timedelta(days=1), calendar=None, budget=_Budget(), vendor_deadline=time(22, 30)
    )
    # 夜里（复核时刻之前）：晚间行就是终态，不重算。
    night = _run(
        None,
        _cfg(1400),
        ["AAA", "BBB"],
        now=datetime.combine(d, time(23, 0), tzinfo=ET),
        fetch=lambda *a: (_ for _ in ()).throw(AssertionError("不该抓取")),
        **kw,
    )
    assert night.skipped and written == []
    # 次日上午：复核；BBB 这次抓不到 —— 不覆盖它的晚间行，AAA 照常写。
    only_aaa = raw[raw.symbol == "AAA"]
    morning = _run(
        None,
        _cfg(1400),
        ["AAA", "BBB"],
        now=datetime.combine(d + timedelta(days=1), time(9, 30), tzinfo=ET),
        fetch=lambda syms, a, b: only_aaa,
        **kw,
    )
    assert morning.statuses == {"AAA": "ok", "BBB": "fetch_failed"}
    assert {r["symbol"] for r in written[0]} == {"AAA"}
    assert morning.exit_code == 1


def test_no_terminal_result_writes_nothing(monkeypatch: Any) -> None:
    """供应商这一跑给的窗口全都止于 D−1：全员 missing_session，也不写行（§8）。"""
    s = _sessions(1400)
    d = s[-1]
    stale = pd.concat([_raw(s[:-1], "AAA", 1), _raw(s[:-1], "BBB", 2)], ignore_index=True)
    written = _patch(monkeypatch, flags=[(d, False)], closes={}, done=set(), sessions=s)
    rep = _run(
        None,
        _cfg(1400),
        ["AAA", "BBB"],
        today=d,
        calendar=None,
        fetch=lambda syms, a, b: stale,
        budget=_Budget(),
    )
    assert set(rep.statuses.values()) == {"missing_session"}
    assert written == [] and rep.exit_code == 1


# ---------------------------------------------------------------------------
# M20（§0.4 #7）：手动触发把 D 固定为某个旧日期，按新口径重算
# ---------------------------------------------------------------------------


def test_fixed_date_recomputes_that_day(monkeypatch: Any) -> None:
    s = _sessions(1401)
    raw = _raw(s, "AAA", 1)
    old, latest = s[-2], s[-1]
    closes = {
        "AAA": round(float(raw[(raw.symbol == "AAA") & (raw.date == old)]["close"].iloc[0]), 4)
    }
    written = _patch(
        monkeypatch, flags=[(latest, False), (old, False)], closes=closes, done=set(), sessions=s
    )
    monkeypatch.setattr(R, "sessions_until", lambda cal, d, n: [x for x in s if x <= d][-n:])
    # 幂等判定与收盘对账也必须用固定的那一天，不是规则 1 的 D。
    seen: list[date] = []

    def done_for(
        conn: Any, d: date, h: str, syms: list[str], computed_after: Any = None
    ) -> set[str]:
        seen.append(d)
        return set()

    def closes_for(conn: Any, d: date) -> Mapping[str, float | None]:
        seen.append(d)
        return closes

    monkeypatch.setattr(R, "terminal_symbols_for", done_for)
    monkeypatch.setattr(R, "closes_on", closes_for)
    ends: list[date] = []

    def fetch(syms: list[str], a: date, b: date) -> pd.DataFrame:
        ends.append(b)
        return raw[raw.date <= b]

    rep = _run(
        None,
        _cfg(1400),
        ["AAA"],
        today=latest,
        calendar=None,
        fetch=fetch,
        budget=_Budget(),
        fixed_date=old,
        # 生产里重算旧日期总是在次日复核之后、供应商结算之后：走那条路径。
        now=datetime.combine(latest + timedelta(days=1), time(12, 0), tzinfo=ET),
        vendor_deadline=time(22, 30),
    )
    assert rep.day == old and ends == [old]
    assert seen and all(x == old for x in seen)
    assert rep.exit_code == 0 and rep.statuses == {"AAA": "ok"}
    assert {r["date"] for r in written[0]} == {old}


def test_fixed_date_must_be_a_final_day_not_after_d(monkeypatch: Any) -> None:
    import pytest

    s = _sessions(1400)
    latest, prelim_day = s[-2], s[-1]
    _patch(
        monkeypatch,
        flags=[(prelim_day, True), (latest, False), (s[-3], False)],
        closes={},
        done=set(),
        sessions=s,
    )
    for bad in (prelim_day, s[-10]):  # 临时价那天、近 30 天的标志里没有的那天
        with pytest.raises(ValueError):
            _run(
                None,
                _cfg(1400),
                ["AAA"],
                today=prelim_day,
                calendar=None,
                fetch=lambda *a: None,
                budget=_Budget(),
                fixed_date=bad,
            )


def test_main_rejects_malformed_date(monkeypatch: Any) -> None:
    monkeypatch.setenv("MARKME_DB_URL", "postgresql://invalid")
    for bad in ("2026-12-8", "2026/12/08", "yesterday", "2026-13-01"):
        monkeypatch.setenv("DISTRIBUTION_DATE", bad)
        assert R.main([]) == 1


def test_fixed_date_without_any_final_day_is_an_error(monkeypatch: Any) -> None:
    import pytest

    s = _sessions(1400)
    _patch(monkeypatch, flags=[(s[-1], True)], closes={}, done=set(), sessions=s)
    with pytest.raises(ValueError):
        _run(
            None,
            _cfg(1400),
            ["AAA"],
            today=s[-1],
            calendar=None,
            fetch=lambda *a: None,
            budget=_Budget(),
            fixed_date=s[-1],
        )


def test_main_rejects_iso_week_form_and_reports_bad_date_cleanly(monkeypatch: Any) -> None:
    monkeypatch.setenv("MARKME_DB_URL", "postgresql://invalid")
    monkeypatch.setenv("DISTRIBUTION_DATE", "2026-W50-1")
    assert R.main([]) == 1

    def boom(*a: Any) -> Any:
        raise ValueError("指定的日期 2026-12-01 不是近 30 天里不晚于 D 的全员定稿日")

    monkeypatch.setattr(R, "_run_main", boom)
    monkeypatch.setenv("DISTRIBUTION_DATE", "2026-12-01")
    assert R.main([]) == 1


def test_spec_change_partial_failure_rewrites_every_symbol_under_new_hash(monkeypatch: Any) -> None:
    """M20 闸门 B 第 1 跑的疑问：spec_hash 变了、整日重算时部分标的失败，会不会留下旧 spec 的行？
    不会：旧行在新 spec 下都不是终态（``terminal_symbols_for`` 按新哈希筛），
    所以没有「复核中」的标的，
    失败的标的也按新哈希写 30 行（分位数 NULL），同一天不会出现两个 spec_hash（不变式 3）。
    次日复核之后（``now`` 晚于 D+1 09:00）也一样。"""
    s = _sessions(1400)
    raw = pd.concat([_raw(s, "AAA", 1), _raw(s, "CCC", 3)], ignore_index=True)
    d = s[-1]
    ccc = round(float(raw[(raw.symbol == "CCC") & (raw.date == d)]["close"].iloc[0]), 4)
    written = _patch(
        monkeypatch, flags=[(d, False)], closes={"AAA": 1.0, "CCC": ccc}, done=set(), sessions=s
    )
    cfg = _cfg(1400)
    rep = _run(
        None,
        cfg,
        ["AAA", "BBB", "CCC"],
        today=d,
        calendar=None,
        fetch=lambda syms, a, b: raw,
        budget=_Budget(),
        now=datetime.combine(d + timedelta(days=2), time(12, 0), tzinfo=ET),
        vendor_deadline=time(22, 30),
    )
    assert rep.statuses == {"AAA": "source_mismatch", "BBB": "fetch_failed", "CCC": "ok"}
    rows = written[0]
    assert {r["symbol"] for r in rows} == {"AAA", "BBB", "CCC"}
    assert len(rows) == 3 * len(HORIZONS)
    assert {r["spec_hash"] for r in rows} == {cfg.spec_hash}
