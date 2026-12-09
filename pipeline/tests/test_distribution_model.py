"""``pipeline/distribution/model.py`` 的性质测试（合成数据，不连网、不连库）。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from pipeline.distribution import model as M


def _frame(n: int = 1400, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    lv = np.empty(n)
    lv[0] = np.log(0.015)
    for i in range(1, n):
        lv[i] = lv[i - 1] + 0.05 * (np.log(0.015) - lv[i - 1]) + 0.15 * rng.normal()
    sd = np.exp(lv)
    c = np.empty(n)
    o = np.empty(n)
    hi = np.empty(n)
    lo = np.empty(n)
    prev = 100.0
    for i in range(n):
        o[i] = prev * np.exp(0.3 * sd[i] * rng.normal())
        path = o[i] * np.exp(np.cumsum(0.95 * sd[i] / np.sqrt(20) * rng.normal(size=20)))
        c[i] = path[-1]
        hi[i] = max(o[i], path.max())
        lo[i] = min(o[i], path.min())
        prev = c[i]
    f = np.ones(n)
    for ex in range(63, n, 63):
        f[:ex] *= 0.996
    return pd.DataFrame(
        {"open": o / f, "high": hi / f, "low": lo / f, "close": c / f, "adj_close": c}
    )


def test_well_formed_and_widening() -> None:
    res = M.forecast_all(_frame())
    widths = []
    for h, fc in res.items():
        assert fc.status == "ok", h
        assert fc.sigma is not None and fc.sigma > 0
        assert fc.q99 is not None and fc.touch is not None
        for k in ("y", "U", "D"):
            assert np.all(np.diff(fc.q99[k]) >= 0)
        assert all(0.0 <= p <= 1.0 for p in fc.touch.values())
        q = fc.stored_quantiles("y")
        widths.append(q[6] - q[2])
    assert widths[0] < widths[9] < widths[29]


def test_no_look_ahead() -> None:
    df = _frame()
    t = 1350
    df2 = df.copy()
    df2.loc[t + 1 :, ["open", "high", "low", "close", "adj_close"]] *= 1.7
    p1, p2 = M.prepare(df), M.prepare(df2)
    for h in (1, 10, 30):
        a, b = M.forecast_at(p1, t, h), M.forecast_at(p2, t, h)
        assert a.q99 is not None and b.q99 is not None
        for k in ("y", "U", "D"):
            assert np.array_equal(a.q99[k], b.q99[k]), (h, k)


def test_adjustment_invariance() -> None:
    """原始价 + 复权收盘，与同一序列直接给复权价（因子恒为 1），结果相同。"""
    df = _frame()
    f = df["adj_close"] / df["close"]
    adj = df.copy()
    for k in ("open", "high", "low"):
        adj[k] = df[k] * f
    adj["close"] = df["adj_close"]
    a, b = M.forecast_all(df), M.forecast_all(adj)
    for h in (1, 10, 30):
        qa, qb = a[h].q99, b[h].q99
        assert qa is not None and qb is not None
        for k in ("y", "U", "D"):
            assert np.allclose(qa[k], qb[k], rtol=1e-9, atol=1e-12)


def test_history_boundary() -> None:
    df = _frame()
    ok = M.forecast_all(df.iloc[: M.MIN_BARS].reset_index(drop=True))
    short = M.forecast_all(df.iloc[: M.MIN_BARS - 1].reset_index(drop=True))
    assert ok[30].status == "ok"
    assert short[30].status == "insufficient_history"
    assert short[29].status == "ok"


def test_touch_beyond_range() -> None:
    q = np.linspace(-0.2, 0.2, 99)
    assert M._p_ge(-0.5, q) == 1.0 and M._p_ge(0.5, q) == 0.0
    assert M._p_le(-0.5, q) == 0.0 and M._p_le(0.5, q) == 1.0
