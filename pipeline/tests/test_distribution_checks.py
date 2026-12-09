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


def test_unadjusted_three_for_one_split_caught() -> None:
    """供应商漏调的 3:1 拆股：Close 与 AdjClose 同时变成 1/3（f 不变），|ln| ≈ 1.1 ≥ ln 2。"""
    s = _sessions(60)
    raw = _raw(s)
    cols = ["open", "high", "low", "close", "adj_close"]
    raw.loc[40:, cols] = raw.loc[40:, cols] / 3.0
    assert _call(raw, s).status == "bad_bar"


def test_real_earnings_crash_passes() -> None:
    """NFLX 2022-04-20 那样的真实财报日 −35%（|ln| ≈ 0.43）不得被拒收（M17 第 14 轮）。"""
    s = _sessions(60)
    raw = _raw(s)
    cols = ["open", "high", "low", "close", "adj_close"]
    k = 0.649 * float(raw["close"].iloc[39]) / float(raw["close"].iloc[40])
    raw.loc[40:, cols] = raw.loc[40:, cols] * k
    # 当天的 H/L 跟着收盘一起跳，L* 不低于前后两日复权收盘较小者的一半。
    assert _call(raw, s).status == "ok"


def _jump(raw: pd.DataFrame, at: int, ratio: float) -> None:
    """让第 ``at`` 行起整体乘一个常数，使 ``C*[at] / C*[at-1]`` 恰好等于 ``ratio``。"""
    cols = ["open", "high", "low", "close", "adj_close"]
    k = ratio * float(raw["adj_close"].iloc[at - 1]) / float(raw["adj_close"].iloc[at])
    raw.loc[at:, cols] = raw.loc[at:, cols] * k


def test_jump_threshold_boundary() -> None:
    """规则 5 的跳变边界（整窗通过 / 拒收）：−49% 与 +49% 过，−51% 与 +51% 拒。

    实际拦下 ±51% 的是价格管道 ``check_sanity`` 的 50% 简单收益线：Close 与 AdjClose 一起跳时
    ``|ln| < ln 2`` 的边界恰好落在 −50%，这一层不独立起作用（见 checks.py 的注释）。这条测试守的是
    「真实的 −35%（NFLX）一类会通过、超过 50% 的会被拒」这一整体行为，不是 ln 2 那一行本身。"""
    s = _sessions(60)
    for ratio, want in ((1 / 1.96, "ok"), (1 / 2.04, "bad_bar"), (1.49, "ok"), (1.51, "bad_bar")):
        raw = _raw(s)
        _jump(raw, 40, ratio)
        assert _call(raw, s).status == want, ratio


def test_extreme_reference_includes_own_close() -> None:
    """规则 5 的极值基准把自己的复权收盘也算进去：前后两日 100、当日收 60、低点 45 ——
    低于前后两日的一半，但不低于自己收盘的一半，不该判离谱（直接测 ``range_issues``）。"""
    g = pd.DataFrame(
        {
            "date": [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7)],
            "open": [100.0, 60.0, 100.0],
            "high": [101.0, 60.0, 101.0],
            "low": [99.0, 45.0, 99.0],
            "close": [100.0, 60.0, 100.0],
            "adj_close": [100.0, 60.0, 100.0],
        }
    )
    assert not any("低点离谱" in x for x in C.range_issues(g))
