"""``pipeline/distribution/checks.py``：计算日与窗口检查（§2.4）。合成数据，不连网。"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from pipeline.distribution import checks as C


def _sessions(n: int, end: date = date(2026, 12, 4)) -> list[date]:
    days: list[date] = []
    d = end
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    return days[::-1]


def _raw(sessions: list[date], symbol: str = "AAA", seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    n = len(sessions)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    o = c * np.exp(rng.normal(0, 0.003, n))
    h = np.maximum(o, c) * 1.005
    lo = np.minimum(o, c) * 0.995
    f = np.ones(n)
    f[: n // 2] = 0.99
    return pd.DataFrame(
        {
            "symbol": symbol,
            "date": sessions,
            "open": o,
            "high": h,
            "low": lo,
            "close": c,
            "adj_close": c * f,
            "volume": 1000,
            "source": "yfinance",
        }
    )


def _call(raw: pd.DataFrame, sessions: list[date], db_close: float | None = None) -> C.WindowResult:
    d = sessions[-1]
    if db_close is None:
        db_close = round(float(raw.loc[raw["date"] == d, "close"].iloc[0]), 4)
    return C.prepare_window(raw, "AAA", d=d, sessions=sessions, db_close=db_close, close_rtol=1e-6)


def test_anchor_date_skips_days_with_any_preliminary_row() -> None:
    d1, d2, d3 = date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)
    assert C.anchor_date([d1, d2, d3], [d3]) == d2
    assert C.anchor_date([d1, d2, d3], []) == d3
    assert C.anchor_date([d1], [d1]) is None


def test_ok_window() -> None:
    s = _sessions(60)
    r = _call(_raw(s), s)
    assert r.status == "ok"
    assert r.frame is not None and len(r.frame) == 60
    assert list(r.frame.columns) == ["open", "high", "low", "close", "adj_close"]


def test_rows_after_d_are_dropped() -> None:
    """交易时段里正在成形的当天 bar 晚于 D，丢掉，不当成 D。"""
    s = _sessions(60)
    raw = _raw(_sessions(61, end=s[-1] + timedelta(days=3)))
    raw = raw[raw["date"] >= s[0]]
    r = _call(raw, s)
    assert r.status == "ok" and r.frame is not None and len(r.frame) == 60


def test_missing_d_bar() -> None:
    s = _sessions(60)
    raw = _raw(s)
    raw = raw[raw["date"] < s[-1]]
    assert _call(raw, s, db_close=100.0).status == "missing_session"


def test_gap_in_window() -> None:
    s = _sessions(60)
    raw = _raw(s).drop(index=30)
    assert _call(raw, s).status == "missing_session"


def test_short_suffix_needs_registration() -> None:
    """抓到的是日历的一段连续后缀：没登记的按缺口（可重试），登记过的窗口照用、交给模型判历史不足。"""
    s = _sessions(60)
    raw = _raw(s).iloc[20:].reset_index(drop=True)
    assert _call(raw, s).status == "missing_session"
    d = s[-1]
    db = round(float(raw["close"].iloc[-1]), 4)
    r = C.prepare_window(
        raw, "AAA", d=d, sessions=s, db_close=db, close_rtol=1e-6, short_history=True
    )
    assert r.status == "ok" and r.frame is not None and len(r.frame) == 40


def test_duplicate_and_extra_dates() -> None:
    s = _sessions(60)
    raw = _raw(s)
    dup = pd.concat([raw, raw.iloc[[-1]]], ignore_index=True)
    assert _call(dup, s).status == "missing_session"
    extra = raw.copy()
    extra.loc[30, "date"] = s[30] + timedelta(days=1) if s[30].weekday() < 4 else s[30]
    if extra["date"].iloc[30] != s[30]:
        assert _call(extra, s).status == "missing_session"


def test_missing_ohlc() -> None:
    s = _sessions(60)
    raw = _raw(s)
    raw.loc[10, "high"] = np.nan
    assert _call(raw, s).status == "missing_ohlc"


def test_bad_low_caught_by_range_check() -> None:
    """check_sanity 拦不住的那根坏 L = 0.01（L ≤ O、L ≤ C 都成立）。"""
    s = _sessions(60)
    raw = _raw(s)
    raw.loc[25, "low"] = 0.01
    r = _call(raw, s)
    assert r.status == "bad_bar"
    assert "H/L" in r.detail or "低点" in r.detail


def test_bad_high_caught() -> None:
    s = _sessions(60)
    raw = _raw(s)
    raw.loc[25, "high"] = float(raw["close"].iloc[25]) * 3
    assert _call(raw, s).status == "bad_bar"


def test_source_mismatch_and_null_close() -> None:
    s = _sessions(60)
    raw = _raw(s)
    assert _call(raw, s, db_close=123.4567).status == "source_mismatch"
    r = C.prepare_window(raw, "AAA", d=s[-1], sessions=s, db_close=None, close_rtol=1e-6)
    assert r.status == "source_mismatch"


def test_close_compared_at_db_precision() -> None:
    """低价股：库里 close 只有 4 位小数，抓到的值要先取整再比。"""
    s = _sessions(60)
    raw = _raw(s)
    raw["close"] = raw["close"] / 50.0
    raw["adj_close"] = raw["adj_close"] / 50.0
    for k in ("open", "high", "low"):
        raw[k] = raw[k] / 50.0
    last = float(raw["close"].iloc[-1])
    db = round(last, 4)
    assert abs(last - db) / db > 1e-6 or abs(last - db) == 0  # 低价时末位取整就超过相对容差
    assert _call(raw, s, db_close=db).status == "ok"


def test_fetch_failed() -> None:
    s = _sessions(60)
    raw = _raw(s, symbol="BBB")
    assert _call(raw, s, db_close=1.0).status == "fetch_failed"


def test_bad_adjclose_caught() -> None:
    """一根 AdjClose 错了 100 倍：区间检查把自己的复权收盘算进基准会放过它，复权序列检查要拦住。"""
    s = _sessions(60)
    raw = _raw(s)
    raw.loc[30, "adj_close"] = float(raw["adj_close"].iloc[30]) / 100.0
    r = _call(raw, s)
    assert r.status == "bad_bar"
    assert "复权" in r.detail


def test_dividend_step_within_tolerance_is_fine() -> None:
    s = _sessions(60)
    assert _call(_raw(s), s).status == "ok"  # _raw 里有一次 1% 的除息


def test_wrong_dividend_step_caught() -> None:
    s = _sessions(60)
    raw = _raw(s)
    raw.loc[:20, "adj_close"] = raw.loc[:20, "adj_close"] * 0.85  # 一次凭空的 15% 阶跃
    assert _call(raw, s).status == "bad_bar"


def test_fixture_input_passes_range_checks() -> None:
    """§2.4 规则 5 的「f 不减」容差：low-buy 夹具（4 位原始价、6 位复权价）里 f 在两次除息之间
    来回微抖（约一半的步是微降），照字面 ``diff(f) >= 0`` 会把它判成 bad_bar。"""
    from pathlib import Path

    p = Path(__file__).resolve().parent / "fixtures" / "close_anchor" / "input.csv"
    df = pd.read_csv(p)
    g = pd.DataFrame(
        {
            "date": df["Date"],
            "open": df["O"],
            "high": df["H"],
            "low": df["L"],
            "close": df["C"],
            "adj_close": df["AdjClose"],
        }
    )
    f = (g["adj_close"] / g["close"]).to_numpy()
    assert (f[1:] < f[:-1]).sum() > 100  # 夹具里确实有微降，这条测试才有意义
    assert C.range_issues(g) == []


def test_flat_last_bar_rejected() -> None:
    """D 日一根 O=H=L=C 的占位 bar：v 被钳到下限，区间被悄悄压窄 —— 必须拒收。"""
    s = _sessions(60)
    raw = _raw(s)
    i = len(raw) - 1
    c = float(raw["close"].iloc[i - 1])
    f = float(raw["adj_close"].iloc[i]) / float(raw["close"].iloc[i])
    raw.loc[i, ["open", "high", "low", "close"]] = c
    raw.loc[i, "adj_close"] = c * f
    r = _call(raw, s)
    assert r.status == "bad_bar" and "平盘" in r.detail


def test_flat_bar_older_than_recent_window_is_accepted() -> None:
    s = _sessions(60)
    raw = _raw(s)
    i = len(raw) - 1 - C.RECENT_FLAT_BARS  # 刚好在最近 23 根之外
    c = float(raw["close"].iloc[i])
    raw.loc[i, ["open", "high", "low"]] = c
    assert _call(raw, s).status == "ok"


def test_d_day_ohl_reconciled() -> None:
    s = _sessions(60)
    raw = _raw(s)
    d = s[-1]
    last = raw[raw["date"] == d].iloc[0]
    db_close = round(float(last["close"]), 4)
    o, h, lo = (round(float(last[k]), 4) for k in ("open", "high", "low"))
    good: tuple[float | None, float | None, float | None] = (o, h, lo)
    ok = C.prepare_window(
        raw, "AAA", d=d, sessions=s, db_close=db_close, close_rtol=1e-6, db_ohl=good
    )
    assert ok.status == "ok"
    bad: tuple[float | None, float | None, float | None] = (o, h * 1.01, lo)
    r = C.prepare_window(
        raw, "AAA", d=d, sessions=s, db_close=db_close, close_rtol=1e-6, db_ohl=bad
    )
    assert r.status == "source_mismatch" and "high" in r.detail
    # 库里为空的分量（Stooq 行）不比。
    none_ohl = (None, None, None)
    r2 = C.prepare_window(
        raw, "AAA", d=d, sessions=s, db_close=db_close, close_rtol=1e-6, db_ohl=none_ohl
    )
    assert r2.status == "ok"


def test_unadjusted_two_for_one_split_caught() -> None:
    """供应商漏调的 2:1 拆股：Close 与 AdjClose 同时减半（f 不变），简单收益恰好 −50%。"""
    s = _sessions(60)
    raw = _raw(s)
    cols = ["open", "high", "low", "close", "adj_close"]
    # 拆股那天本身 +1%：简单收益 −49.5%，在「≤ 50%」之内；对数比 |ln 0.505| ≈ 0.68 > ln 1.5。
    k = 0.505 * float(raw["close"].iloc[39]) / float(raw["close"].iloc[40])
    raw.loc[40:, cols] = raw.loc[40:, cols] * k
    r = _call(raw, s)
    assert r.status == "bad_bar"
