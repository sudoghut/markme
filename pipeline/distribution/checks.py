"""计算日、窗口与对账（docs/add-return-distribution.md §2.4）。纯函数，不连网、不连库。

分布管道自己抓数据，就有「它抓到的和页面显示的不是同一天、同一个收盘价」的风险；
价格管道又每晚先出临时收盘价（M13），次日才定稿。这里的每一条规则都对应 §2.4 的一条，
**按标的**判断：一只不过，不影响另外 16 只。

状态的优先级（先命中先返回）与它们的含义：

==================  ===============================================================
``fetch_failed``     批量请求里没拿到这只（yfinance 对抓不到的 ticker 返回整块 NaN）
``missing_ohlc``     窗口内 O/H/L/C/AdjClose 有空值（AdjClose 为空会让 f 变 NaN，被静默吞掉）
``missing_session``  窗口最后一根不是 D，或日期集合与交易日历不完全相等（缺、多、重复）。
                     例外：在 ``short_history`` 里登记过的标的，抓到的是日历的一段连续**后缀**
                     （上市晚于窗口起点）时窗口照用，由模型判 ``insufficient_history``
``bad_bar``          价格管道的 ``check_sanity`` 或本模块的区间检查不通过（§2.4 规则 5）
``source_mismatch``  D 日的原始收盘价与 ``prices_daily.close`` 对不上
==================  ===============================================================

``insufficient_history`` 不在这里判：那是模型的事（可用训练行不足 1,260）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

import numpy as np
import pandas as pd

from pipeline.fetch import check_sanity

__all__ = ["WindowResult", "anchor_date", "prepare_window", "range_issues"]

WindowStatus = Literal[
    "ok", "fetch_failed", "missing_ohlc", "missing_session", "bad_bar", "source_mismatch"
]

_OHLC = ("open", "high", "low", "close", "adj_close")
#: 与 ``prices_daily.close`` 的列精度一致
#: （numeric(14,4)，``pipeline/store.py`` 的 ``_PRICE_SCALE``）。
_PRICE_SCALE = 4


@dataclass(frozen=True)
class WindowResult:
    status: WindowStatus
    #: 通过检查时是窗口本身（按日期升序、最后一行是 D）；否则为 ``None``。
    frame: pd.DataFrame | None
    #: D 日的原始收盘价（写进 ``close_used``，供不变式事后核对）。
    close_used: float | None
    detail: str = ""


def anchor_date(final_dates: list[date], preliminary_dates: list[date]) -> date | None:
    """§2.4 规则 1：计算日 D = ``prices_daily`` 里**没有任何临时行**的最新日期。

    ``final_dates`` 是至少有一行定稿价格的日期，``preliminary_dates`` 是至少有一行临时价格的日期。
    某一天只要还有一只是临时价，那一天就不算；D 停在之前最近的一个全员定稿日。
    """
    prelim = set(preliminary_dates)
    candidates = [d for d in final_dates if d not in prelim]
    return max(candidates) if candidates else None


#: 同一行 H / L 的上限（§2.4 规则 5）。大型科技股单日振幅超过 50% 的真实情形几乎不存在，
#: 而一根坏的高点或低点很容易超过它。
MAX_HL_RATIO = 1.5
#: 复权后的 L* / H* 与前后两日复权收盘的比较倍数。
MAX_EXTREME_FACTOR = 2.0
#: 相邻两行复权因子 f = AdjClose / Close 的最大变化
#: （分红让更早的行乘上更小的因子，单次远小于 10%）。
MAX_FACTOR_STEP = 0.10
#: 平盘检查覆盖的最近根数：D 与喂给 x22 的前 22 根（§2.4 规则 6）。
RECENT_FLAT_BARS = 23
#: 复权收盘的日间跳变上限（对数比，对称）：
#: ``|ln(C*[d]/C*[d-1])| < MAX_ADJ_LOG_JUMP``（§2.4 规则 5）。
#: 不能更紧：NFLX 2022-04-20 财报日真实的 −35.1%（|ln| = 0.433）必须通过；
#: ln 2 拦得住 3:1 及更大的漏调拆股，拦不住恰好 2:1 / 3:2 的（已知残余风险，BACKLOG）。
MAX_ADJ_LOG_JUMP = float(np.log(2.0))
#: f 「下降」容差的底：供应商的复权价只稳定到 float32（create-project.md §3.0）。
_F_TOL = 1e-6
#: 复权收盘的最小单位（供应商给 6 位小数）。
_ADJ_SCALE = 6


def range_issues(g: pd.DataFrame) -> list[str]:
    """``check_sanity`` 看不到的高低点问题（§2.4 规则 5）：O/H/L/C 为正；``H/L ≤ 1.5``；
    复权 ``L*`` 不低于前后两日复权收盘较小者的一半，``H*`` 不高于较大者的两倍。"""
    out: list[str] = []
    o, h, low, c, a = (g[k].to_numpy(dtype=float) for k in _OHLC)
    d = list(g["date"])
    nonpos = ~((o > 0) & (h > 0) & (low > 0) & (c > 0))
    if bool(nonpos.any()):
        out.append(f"O/H/L/C 非正 {int(nonpos.sum())} 行，首个 {d[int(np.argmax(nonpos))]}")
        return out
    wide = h / low > MAX_HL_RATIO
    if bool(wide.any()):
        out.append(f"H/L > {MAX_HL_RATIO} 共 {int(wide.sum())} 行，首个 {d[int(np.argmax(wide))]}")
    f = a / c
    ls, hs = low * f, h * f
    prev = np.concatenate([[a[0]], a[:-1]])
    nxt = np.concatenate([a[1:], [a[-1]]])
    # 基准把**自己的**复权收盘也算进去（§2.4 规则 5）：真实的单日暴跌、次日反弹不该被拒。
    # 注意：在 check_sanity 的 L ≤ C ≤ H 与上面的 H/L ≤ 1.5 之下，这一层恒不触发
    # （L* ≥ C*/1.5 > C*/2，H* ≤ 1.5·C* < 2·C*）—— 坏低点、坏高点实际由 H/L 与 check_sanity 拦。
    # 保留它是为了与设计稿逐条对应，并在将来放宽 H/L 时仍有一道底线。
    lo_ref = np.minimum.reduce([prev, a, nxt])
    hi_ref = np.maximum.reduce([prev, a, nxt])
    bad_lo = ls < lo_ref / MAX_EXTREME_FACTOR
    bad_hi = hs > hi_ref * MAX_EXTREME_FACTOR
    if bool(bad_lo.any()):
        out.append(f"低点离谱 {int(bad_lo.sum())} 行，首个 {d[int(np.argmax(bad_lo))]}")
    if bool(bad_hi.any()):
        out.append(f"高点离谱 {int(bad_hi.sum())} 行，首个 {d[int(np.argmax(bad_hi))]}")
    # 复权序列本身：f 随时间不减、相邻变化 ≤ 10%；C* 日间跳变 |ln| < ln 2。上面的比较把自己的
    # 复权收盘也算进基准，一根 AdjClose 错了 100 倍的行会同时拉低基准而通过。
    if len(f) > 1:
        step = f[1:] / f[:-1]
        # 「不减」的容差：f 是两个各自舍入过的价格之商（§2.4 规则 5）。
        eps = (
            _F_TOL
            + 10.0**-_PRICE_SCALE / np.minimum(c[1:], c[:-1])
            + 10.0**-_ADJ_SCALE / np.minimum(a[1:], a[:-1])
        )
        bad_f = (step < 1.0 - eps) | (step - 1.0 > MAX_FACTOR_STEP)
        if bool(bad_f.any()):
            out.append(f"复权因子不连续 {int(bad_f.sum())} 处，首个 {d[int(np.argmax(bad_f)) + 1]}")
        # 对称的对数比（§2.4 规则 5）。它与 check_sanity 的 50% 简单收益线几乎重合：
        # Close 与 AdjClose 一起跳（f 不变）时 ln 2 的下沿恰好是 −50%，上沿 +100% 早被 +50% 拦下；
        # 只有 AdjClose 单独跳时 f 检查先拦。所以这一层不独立起作用，
        # 保留它与设计逐条对应（恰好 2:1 的漏调拆股见 BACKLOG）。
        jump = np.abs(np.log(a[1:] / a[:-1])) >= MAX_ADJ_LOG_JUMP
        if bool(jump.any()):
            out.append(f"复权收盘跳变 {int(jump.sum())} 处，首个 {d[int(np.argmax(jump)) + 1]}")
    return out


def prepare_window(
    raw: pd.DataFrame,
    symbol: str,
    *,
    d: date,
    sessions: list[date],
    db_close: float | None,
    close_rtol: float,
    short_history: bool = False,
) -> WindowResult:
    """把一个标的的抓取结果变成模型的输入窗口，或者给出拒收的状态。

    - ``raw``：``pipeline.fetch.yfinance_frame`` 的 tidy 输出（含全部标的）。
    - ``sessions``：交易所日历上截至 D 的最近 N 个交易日（升序，最后一个是 D）。
    - ``db_close``：``prices_daily`` 里这只在 D 日的原始 ``close``；没有这一行则为 ``None``。
    - ``short_history``：这只是否登记在 ``config/distribution.yaml`` 的 ``short_history`` 里
      （§2.4 规则 4）。
    """
    g = raw[raw["symbol"] == symbol]
    if g.empty:
        return WindowResult("fetch_failed", None, None, "批量请求里没有这只")
    g = g.sort_values("date")
    # 规则 2：晚于 D 的行（交易时段里正在成形的当天 bar）一律丢掉。
    g = g[g["date"] <= d]
    first = sessions[0]
    g = g[g["date"] >= first].reset_index(drop=True)

    # 规则 7：任一价格列为空。
    if g.empty or bool(g[list(_OHLC)].isna().any().any()):
        return WindowResult("missing_ohlc", None, None, "窗口内有空的 O/H/L/C/AdjClose")

    # 规则 2 + 4：最后一根必须是 D；日期集合必须与交易日历完全相等（不缺、不多、不重复）。
    got = list(g["date"])
    if got[-1] != d:
        return WindowResult("missing_session", None, None, f"窗口最后一根是 {got[-1]}，不是 {d}")
    if len(set(got)) != len(got):
        return WindowResult("missing_session", None, None, "窗口内有重复日期")
    if got != list(sessions):
        is_suffix = got == list(sessions[-len(got) :])
        if not (is_suffix and short_history):
            missing = sorted(set(sessions) - set(got))
            extra = sorted(set(got) - set(sessions))
            return WindowResult(
                "missing_session",
                None,
                None,
                f"与交易日历不一致：缺 {len(missing)} 天（首个 {missing[:1]}），"
                f"多 {len(extra)} 天（首个 {extra[:1]}）",
            )

    # 规则 5：整窗都过脏数据检查。两层：价格管道的 check_sanity，加本模块的区间检查
    # （check_sanity 拦不住一根坏的 L = 0.01：L ≤ O、L ≤ C 都成立，跳变只看收盘价）。
    issues = [str(i) for i in check_sanity(g)] + range_issues(g)
    # 规则 6：最近 RECENT_FLAT_BARS 根（D 与喂给 x1/x5/x22 的前 22 根）不得有平盘 bar。
    # 停牌或占位/陈旧末根给出 O=H=L=C，v 被钳到下限、区间被悄悄压窄约一半而仍是 ok。
    tail = g.tail(RECENT_FLAT_BARS)
    flat = tail["high"].to_numpy(dtype=float) <= tail["low"].to_numpy(dtype=float)
    if bool(flat.any()):
        first_flat = list(tail["date"])[int(np.argmax(flat))]
        issues.append(
            f"最近 {RECENT_FLAT_BARS} 根里有 {int(flat.sum())} 根平盘 bar，首个 {first_flat}"
        )
    if issues:
        return WindowResult("bad_bar", None, None, "；".join(issues))

    # 规则 3：D 日的收盘价必须与页面上那个定稿收盘价对得上。
    # prices_daily.close 是 numeric(14,4)：允许一个最小价格单位的差（两边舍入规则不同），
    # 再加相对容差。
    close_d = round(float(g["close"].iloc[-1]), _PRICE_SCALE)
    tol = 10.0**-_PRICE_SCALE + close_rtol * abs(db_close or 0.0)
    if db_close is None or abs(close_d - db_close) > tol:
        return WindowResult(
            "source_mismatch",
            None,
            close_d,
            f"D 日收盘 抓到 {close_d} 库里 {db_close}",
        )
    # 不拿 D 日的 O/H/L 与 prices_daily 对账（§2.4 规则 6）：daily 可能在供应商结算前
    # 就用未结算的 bar 定了稿，库里那份反而可能是旧的。
    # 结算时差由 run_distribution 的时间条件拦（规则 1）。
    return WindowResult("ok", g[list(_OHLC)].reset_index(drop=True), close_d)
