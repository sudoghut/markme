"""收盘锚定的 HAR 分布模型 F̃_h（docs/add-return-distribution.md §2.1）。

markme **自己的实现**，不 import low-buy（AGENTS.md「独立性」）。与 low-buy 参考实现
``close_anchor.py`` 是否等价，由 ``pipeline/tests/test_distribution_equivalence.py`` 对着硬拷贝的
夹具证明（§0.2）：分位数、σ 相对误差 ≤ 1e-9，触及概率绝对误差 ≤ 1e-9，状态逐期限相同。

本模块是纯函数：输入一张按交易日排好的 OHLC 表，输出每个期限的分布。不碰网络、不碰库。
数据检查（计算日、对账、缺口、脏数据）在 ``checks.py``，不在这里 —— 这里假定输入已经通过检查。

口径（逐项与 §2.1 一致，改任何一项都要重新导出夹具）：

* 复权：``f = AdjClose / Close``；跨行比较一律用复权价 ``O* H* L* C*``，
  只有同一行的 ``H/L`` 比值用原始价（比值里 f 抵消）。
* ``g[d] = ln(O*[d] / C*[d-1])``；``v[d] = (ln H/L)² / (4 ln 2) + g[d]²``，下限 1e-9。
* 回归变量（截至 t 日收盘）：``x1 = ln v[t]``、``x5 = ln mean v[t-4..t]``、
  ``x22 = ln mean v[t-21..t]``。
* 目标 ``y_h[j] = ln(C*[j+h] / C*[j])``；方差目标 ``RV_h[j] = Σ v[j+1..j+h]``，下限 1e-8；
  路径极值 ``U_h[j] = ln(max H*[j+1..j+h] / C*[j])``、``D_h[j] = ln(min L*[j+1..j+h] / C*[j])``。
* 可用训练行：``j + h ≤ t``，且以上各量全部有限。HAR：最近 750 行 OLS + Duan 涂抹；
  分位数：最近 1,260 行上 ``z = y_h / σ̂`` 的经验分位数（99 个水平，numpy 线性法）× t 日 σ；
  窗口内每行的 ``σ̂`` 都用 **t 日**拟合出的系数与涂抹因子。
* **去漂移（M20，low-buy T-029 的 formula_version 2）**：``m = mean(z)``（只由 ``y_h`` 算）；
  ``y`` 用 ``z − m``；路径极值按路径**逐步**去漂移：``μ_j = m·σ̂_j / h``，
  ``U'_h[j] = max_{k=1..h} [ln(H*[j+k]/C*[j]) − k·μ_j]``、
  ``D'_h[j] = min_{k=1..h} [ln(L*[j+k]/C*[j]) − k·μ_j]``，
  再除以 ``σ̂_j`` 取分位数（不是整段平移 —— 那样触及概率会偏空）。逐行 ``U' ≥ y' ≥ D'``。
* 触及概率：用去漂移后的 ``U'`` / ``D'`` 分位数，分位数之间线性插值 τ；
  阈值在分位数范围之外取 0 或 1。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

__all__ = [
    "DRIFT",
    "FIT_W",
    "FORMULA_VERSION",
    "HORIZONS",
    "MIN_BARS",
    "STORE_LEVELS",
    "TAUS",
    "TOUCH",
    "Z_W",
    "Forecast",
    "Prepared",
    "detrended_extremes",
    "forecast_all",
    "forecast_at",
    "prepare",
    "targets",
]

TAUS = np.round(np.arange(1, 100) / 100.0, 2)
STORE_LEVELS: tuple[float, ...] = (0.025, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.975)
HORIZONS: tuple[int, ...] = tuple(range(1, 31))
#: 规格版本与漂移处理（M20 / low-buy T-029）的**标签**：代码不读它们，测试断言与夹具 ``spec`` 相同，
#: 防止重抄夹具时换了规格而代码没跟上；数值上的保护是等价测试。
FORMULA_VERSION = 2
DRIFT = "demeaned-path-linear"
FIT_W = 750
Z_W = 1260
V_FLOOR = 1e-9
RV_FLOOR = 1e-8
#: 最短可用历史：1,260 行分位数窗口 + 22 行 x22 预热 + 最长 30 行隔离（§2.2）。
MIN_BARS = Z_W + 22 + HORIZONS[-1]
#: (列名后缀, 用哪条路径极值, 阈值的对数, 方向)
TOUCH: tuple[tuple[str, str, float, str], ...] = (
    ("up5", "U", float(np.log(1.05)), "ge"),
    ("up10", "U", float(np.log(1.10)), "ge"),
    ("dn5", "D", float(np.log(0.95)), "le"),
    ("dn10", "D", float(np.log(0.90)), "le"),
)

Status = Literal["ok", "insufficient_history"]


@dataclass(frozen=True)
class Prepared:
    cs: np.ndarray  #: 复权收盘 C*
    hs: np.ndarray  #: 复权最高 H*
    ls: np.ndarray  #: 复权最低 L*
    v: np.ndarray  #: 日方差代理
    X: np.ndarray  #: (n, 4) 设计矩阵：1, x1, x5, x22（第 t 行只用到 t 日收盘为止的数据）


@dataclass(frozen=True)
class Forecast:
    status: Status
    sigma: float | None = None
    #: y / U / D 各 99 个分位数（对数收益）。
    q99: dict[str, np.ndarray] | None = None
    #: 触及概率，键为 ``up5`` / ``up10`` / ``dn5`` / ``dn10``。
    touch: dict[str, float] | None = None

    def stored_quantiles(self, key: str = "y") -> list[float]:
        """§2.1「存什么」：9 个分位数（在 99 个分位数之间线性插值）。"""
        if self.q99 is None:
            raise ValueError("非 ok 的分布没有分位数")
        return [float(np.interp(lv, TAUS, self.q99[key])) for lv in STORE_LEVELS]


def prepare(df: pd.DataFrame) -> Prepared:
    """``df``：列 ``open, high, low, close, adj_close``（原始 O/H/L/C + 复权收盘），
    一行一个交易日。"""
    o, h, low, c, a = (
        df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close", "adj_close")
    )
    f = a / c
    os_, hs, ls, cs = o * f, h * f, low * f, a
    n = len(df)
    g = np.full(n, np.nan)
    g[1:] = np.log(os_[1:] / cs[:-1])
    pk = np.log(h / low) ** 2 / (4.0 * np.log(2.0))
    v = np.maximum(pk + g**2, V_FLOOR)
    v[0] = np.nan
    s = pd.Series(v)
    x5 = np.log(s.rolling(5, min_periods=5).mean().to_numpy())
    x22 = np.log(s.rolling(22, min_periods=22).mean().to_numpy())
    X = np.column_stack([np.ones(n), np.log(v), x5, x22])
    return Prepared(cs=cs, hs=hs, ls=ls, v=v, X=X)


def targets(p: Prepared, h: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """``(y_h, RV_h, U_h, D_h)``，对每个 ``j + h < n`` 的行；其余为 NaN。"""
    n = len(p.cs)
    y, rv, up, dn = (np.full(n, np.nan) for _ in range(4))
    if n > h:
        j = np.arange(n - h)
        y[j] = np.log(p.cs[j + h] / p.cs[j])

        def win(a: np.ndarray) -> np.ndarray:
            return np.lib.stride_tricks.sliding_window_view(a[1:], h)[: n - h]

        rv[j] = np.maximum(win(p.v).sum(axis=1), RV_FLOOR)
        up[j] = np.log(win(p.hs).max(axis=1) / p.cs[j])
        dn[j] = np.log(win(p.ls).min(axis=1) / p.cs[j])
    return y, rv, up, dn


def _p_ge(x: float, q: np.ndarray) -> float:
    if x < q[0]:
        return 1.0
    if x > q[-1]:
        return 0.0
    return float(1.0 - np.interp(x, q, TAUS))


def _p_le(x: float, q: np.ndarray) -> float:
    if x < q[0]:
        return 0.0
    if x > q[-1]:
        return 1.0
    return float(np.interp(x, q, TAUS))


def detrended_extremes(
    p: Prepared, h: int, rows: np.ndarray, mu: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """给定行的 ``U'_h``、``D'_h``：``ln(价 / C*[j])`` 在路径第 k 步减去 ``k·μ_j`` 之后的极值。"""
    k = np.arange(1, h + 1)
    idx = rows[:, None] + k[None, :]
    base = np.log(p.cs[rows])[:, None]
    ramp = mu[:, None] * k[None, :]
    return (
        (np.log(p.hs[idx]) - base - ramp).max(axis=1),
        (np.log(p.ls[idx]) - base - ramp).min(axis=1),
    )


def forecast_at(p: Prepared, t: int, h: int) -> Forecast:
    """t 日收盘起、h 个交易日的收盘对收盘对数收益的分布。"""
    y, rv, up, dn = targets(p, h)
    ok = (
        np.isfinite(y)
        & np.isfinite(rv)
        & np.isfinite(up)
        & np.isfinite(dn)
        & np.all(np.isfinite(p.X), axis=1)
    )
    ok[max(t - h + 1, 0) :] = False  # j + h ≤ t：目标必须已经完整
    usable = np.flatnonzero(ok[: t + 1])
    if len(usable) < Z_W or not np.all(np.isfinite(p.X[t])):
        return Forecast(status="insufficient_history")
    fr, zr = usable[-FIT_W:], usable[-Z_W:]
    yf = np.log(rv[fr])
    beta, *_ = np.linalg.lstsq(p.X[fr], yf, rcond=None)
    smear = float(np.mean(np.exp(yf - p.X[fr] @ beta)))
    sigma = float(np.sqrt(np.exp(p.X[t] @ beta) * smear))
    sz = np.sqrt(np.exp(p.X[zr] @ beta) * smear)
    # 去漂移（M20 / T-029）：收益减去窗口均值 m；路径极值在第 k 步减去 k·m·σ̂/h。
    z = y[zr] / sz
    m = float(np.mean(z))
    ud, dd = detrended_extremes(p, h, zr, m * sz / h)
    q99 = {
        k: sigma * np.quantile(arr, TAUS)
        for k, arr in (("y", z - m), ("U", ud / sz), ("D", dd / sz))
    }
    touch = {
        name: (_p_ge(x, q99[side]) if how == "ge" else _p_le(x, q99[side]))
        for name, side, x, how in TOUCH
    }
    return Forecast(status="ok", sigma=sigma, q99=q99, touch=touch)


def forecast_all(df: pd.DataFrame, t: int | None = None) -> dict[int, Forecast]:
    """全部 30 个期限，锚在第 ``t`` 行（默认最后一行）。"""
    p = prepare(df)
    t = len(df) - 1 if t is None else t
    return {h: forecast_at(p, t, h) for h in HORIZONS}
