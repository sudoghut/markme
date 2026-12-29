"""收益分布管道入口（docs/add-return-distribution.md §2、§8，M18）。

**与 ``run_daily`` 完全独立** —— 不同进程、不同 workflow、不写 ``private.runs``、不写任何价格。
它的任何故障都不该有办法（哪怕间接地）改变价格与指标的状态码、重试或告警。

一跑的步骤：

1. 定计算日 D（§2.4 规则 1）：``prices_daily`` 里**启用标的**没有任何临时行的最新日期；
   D 当晚 ``vendor_deadline_et`` 之前不算 D。都不满足 → 正常退出。
2. 幂等（§2.2）：每个启用标的在 D 上都有齐 30 行、``spec_hash`` 相同、全部是终态；已过 D+1 日
   ``RECHECK_AT`` 时还要求这些行算于复核时刻之后 → 正常退出，不抓取。
3. 只对**非终态**（或待复核）的标的：交易所日历上截至 D 的最近 ``lookback_bars`` 个交易日，
   **一次批量请求**从 yfinance 抓。
4. 逐个标的：``checks.prepare_window``（对账、缺口、脏数据）→ 模型 → 30 行。复核中的标的若得到
   可重试结果，不覆盖晚间的终态行。
5. 本跑有任何终态结果才写：这些标的的行**一个事务** upsert；然后按需重验证首页。

退出码：有标的落在需要人看一眼的状态（``fetch_failed`` / ``missing_ohlc`` / ``missing_session`` /
``bad_bar`` / ``source_mismatch`` / ``fit_failed``）→ 1；``ok`` 与 ``insufficient_history`` → 0。
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np

from pipeline.calendar_gate import ET
from pipeline.config import load_config
from pipeline.distribution.checks import anchor_date, prepare_window
from pipeline.distribution.config import DistributionConfig, load_distribution_config
from pipeline.distribution.model import HORIZONS, forecast_all
from pipeline.fetch import yfinance_frame
from pipeline.sessions import build_sessions, load_calendar
from pipeline.store import (
    closes_on,
    connect,
    data_transaction,
    price_date_flags,
    terminal_symbols_for,
    upsert_distribution,
)
from pipeline.throttle import RequestBudget

if TYPE_CHECKING:  # pragma: no cover - 仅类型
    from collections.abc import Callable, Mapping

    import pandas as pd
    import psycopg

__all__ = ["DistributionReport", "main", "rows_for_symbol", "run_distribution", "sessions_until"]

_Q_COLS = ("q025", "q05", "q10", "q25", "q50", "q75", "q90", "q95", "q975")
_OK_STATUSES = frozenset({"ok", "insufficient_history"})
#: 往回看多少个日历日去凑够交易日（1,400 个交易日 ≈ 2,030 个日历日，留余量）。
_CALENDAR_SPAN_FACTOR = 1.6
#: 次日上午复核的时刻（ET，D+1 日）：那时供应商早已结算完 D 的 O/H/L（§2.4 规则 1）。
RECHECK_AT = time(9, 0)


@dataclass
class DistributionReport:
    day: date | None = None
    skipped: str | None = None
    statuses: dict[str, str] = field(default_factory=dict)
    details: dict[str, str] = field(default_factory=dict)
    rows: int = 0
    #: 本跑决定不写行时的说明（整批抓取失败）。
    skipped_write: str | None = None
    #: 写库后的按需重验证失败时的说明（非空 → 非零退出）。
    revalidate_error: str | None = None

    @property
    def exit_code(self) -> int:
        bad = [s for s in self.statuses.values() if s not in _OK_STATUSES]
        return 1 if bad or self.revalidate_error else 0

    def describe(self) -> str:
        if self.skipped:
            return f"跳过：{self.skipped}"
        parts = [f"D={self.day}，写入 {self.rows} 行"]
        if self.skipped_write:
            parts.append(self.skipped_write)
        if self.revalidate_error:
            parts.append(f"重验证失败：{self.revalidate_error}")
        parts += [
            f"{s}: {st}" + (f"（{self.details[s]}）" if s in self.details else "")
            for s, st in sorted(self.statuses.items())
            if st != "ok"
        ]
        return "；".join(parts)


def sessions_until(calendar: Any, d: date, n: int) -> list[date]:
    """交易所日历上截至 ``d``（含）的最近 ``n`` 个交易日，升序。"""
    start = d - timedelta(days=int(n * _CALENDAR_SPAN_FACTOR) + 30)
    days = [s.date for s in build_sessions(calendar, start, d)]
    if len(days) < n or days[-1] != d:
        raise RuntimeError(
            f"交易日历在 {start}..{d} 只给出 {len(days)} 个交易日，或最后一天不是 {d}"
        )
    return days[-n:]


def rows_for_symbol(
    symbol: str,
    d: date,
    status: str,
    *,
    window: pd.DataFrame | None,
    close_used: float | None,
    spec_hash: str,
) -> tuple[list[dict[str, Any]], str]:
    """一个标的在 D 日的 30 行。非 ok 时分位数、σ、概率全为 NULL。返回 (行, 最终状态)。"""
    base = {"symbol": symbol, "date": d, "close_used": close_used, "spec_hash": spec_hash}
    forecasts: dict[int, Any] = {}
    if status == "ok" and window is not None:
        try:
            forecasts = forecast_all(window)
        except (np.linalg.LinAlgError, FloatingPointError, ValueError):
            status = "fit_failed"
            forecasts = {}
        # 任何一个期限拟合出非有限值，这个标的的 30 个期限一律 fit_failed（§5.5 的三种形态）。
        for fc in forecasts.values():
            if fc.status == "ok":
                vals = [*fc.stored_quantiles("y"), fc.sigma, *(fc.touch or {}).values()]
                if not all(v is not None and np.isfinite(v) for v in vals):
                    status = "fit_failed"
                    forecasts = {}
                    break
    rows: list[dict[str, Any]] = []
    for h in HORIZONS:
        fc = forecasts.get(h)
        row: dict[str, Any] = {
            **base,
            "horizon": h,
            **{c: None for c in _Q_COLS},
            "sigma": None,
            "p_touch_up5": None,
            "p_touch_up10": None,
            "p_touch_dn5": None,
            "p_touch_dn10": None,
        }
        if fc is None:
            row["status"] = status
        elif fc.status != "ok":
            row["status"] = fc.status
        else:
            # 非有限值已经在上面让整个标的变成 fit_failed，走到这里的都是有限值。
            row.update(dict(zip(_Q_COLS, fc.stored_quantiles("y"), strict=True)))
            row["sigma"] = fc.sigma
            for name, p in (fc.touch or {}).items():
                row[f"p_touch_{name}"] = p
            row["status"] = "ok"
        rows.append(row)
    final = (
        status
        if status != "ok"
        else ("ok" if all(r["status"] in _OK_STATUSES for r in rows) else "fit_failed")
    )
    return rows, final


def run_distribution(
    conn: psycopg.Connection[Any],
    cfg: DistributionConfig,
    symbols: list[str],
    *,
    today: date,
    calendar: Any,
    fetch: Callable[[list[str], date, date], pd.DataFrame],
    budget: RequestBudget | None = None,
    revalidate: Callable[[], str | None] | None = None,
    now: datetime | None = None,
    vendor_deadline: time | None = None,
    fixed_date: date | None = None,
) -> DistributionReport:
    """跑一次。``fetch``、``calendar``、``today`` 可注入 —— 测试不连网、不看真实时钟。

    ``fixed_date``（M20，§0.4 #7）：手动触发时把 D 固定为那一天，用来按新口径重算旧日期。
    它必须是近 30 天里的**全员定稿日**、且不晚于规则 1 的 D；否则抛 ``ValueError``（进程非零退出）。
    其余规则（供应商结算时刻、次日复核、终态幂等、收盘对账）照旧。
    """
    report = DistributionReport()
    flags = price_date_flags(conn, today - timedelta(days=30))
    prelim = {dt for dt, p in flags if p}
    d = anchor_date([dt for dt, _ in flags], list(prelim))
    if d is None:
        if fixed_date is not None:
            raise ValueError(f"指定的日期 {fixed_date}：近 30 天没有全员定稿的价格日期")
        report.skipped = "近 30 天没有全员定稿的价格日期"
        return report
    if fixed_date is not None:
        finals = {dt for dt, _ in flags} - prelim
        if fixed_date not in finals or fixed_date > d:
            raise ValueError(f"指定的日期 {fixed_date} 不是近 30 天里不晚于 {d} 的全员定稿日")
        d = fixed_date
    report.day = d
    # §2.4 规则 1 的时间条件：D 当晚供应商结算完（vendor_deadline_et）之前不算 D。
    # daily 在收盘后 final_settle_minutes 就定稿，而 Yahoo 约 22:15 ET 才结算完 O/H；在那之前抓到的
    # 未结算 bar 会让 σ 偏窄，且结果是终态、不再重算。
    if now is not None and vendor_deadline is not None:
        cutoff = datetime.combine(d, vendor_deadline, tzinfo=ET)
        if now < cutoff:
            report.skipped = f"{d} 的供应商结算时刻 {vendor_deadline} ET 还没到"
            return report
    # 次日上午复核（§2.4 规则 1）：D+1 日 RECHECK_AT 之后，晚间算出的行要再算一次才是终态。
    recheck_at = datetime.combine(d + timedelta(days=1), RECHECK_AT, tzinfo=ET)
    after = recheck_at if now is not None and now >= recheck_at else None
    done = terminal_symbols_for(conn, d, cfg.spec_hash, symbols, computed_after=after)
    pending = [s for s in symbols if s not in done]
    if not pending:
        report.skipped = f"{d} 的分布已经写过，且全部是终态（spec_hash 相同）"
        return report
    # 复核中的标的（晚间已有终态行）：新结果若是可重试状态，不覆盖晚间的行。
    rechecking = (
        terminal_symbols_for(conn, d, cfg.spec_hash, pending) if after is not None else set()
    )

    sessions = sessions_until(calendar, d, cfg.lookback_bars)
    bud = budget or RequestBudget(
        max_requests=cfg.max_requests_per_run,
        interval_seconds=cfg.request_interval_seconds,
        retry_max_attempts=cfg.retry_max_attempts,
    )
    # 只抓、只重算非终态的标的：一次局部失败的重抓不能把早先 ok 的行改写成失败（§2.2）。
    raw = bud.request(lambda: fetch(pending, sessions[0], d), what="yfinance 日线（分布窗口）")
    db = closes_on(conn, d)

    all_rows: list[dict[str, Any]] = []
    for sym in pending:
        w = prepare_window(
            raw,
            sym,
            d=d,
            sessions=sessions,
            db_close=db.get(sym),
            close_rtol=cfg.close_rtol,
            short_history=sym in cfg.short_history,
        )
        rows, final = rows_for_symbol(
            sym, d, w.status, window=w.frame, close_used=w.close_used, spec_hash=cfg.spec_hash
        )
        report.statuses[sym] = final
        if w.detail:
            report.details[sym] = w.detail
        if sym in rechecking and final not in _OK_STATUSES:
            report.details[sym] = (
                report.details.get(sym, "") + "（复核失败，保留晚间的行）"
            ).lstrip()
            continue
        all_rows += rows

    # 本跑没有任何标的产出终态（整批请求瞬时失败、供应商窗口全都止于 D−1 等）：
    # 不写任何行、非零退出，视图停在上一个 D，而不是切到一个全灰的新 D（§8「写入」）。
    if report.statuses and not any(st in _OK_STATUSES for st in report.statuses.values()):
        report.skipped_write = "本跑没有任何标的产出终态，不写行"
        return report
    if not all_rows:
        report.skipped_write = "复核全部失败，保留晚间的行"
        return report
    with data_transaction(conn):
        report.rows = upsert_distribution(conn, all_rows)
    # 事务提交之后才请前端重新生成（§8）：daily 那次重验证发生在本管道之前。
    # ``revalidate`` 为 None 时不重验证（测试）；``main`` 总是传 ``_revalidate_site``。
    if revalidate is not None:
        report.revalidate_error = revalidate()
    return report


def _revalidate_site() -> str | None:
    """复用价格管道的 ``revalidate_site``（非 200 记为失败）；成功时返回 ``None``。

    与 daily 不同，``SITE_URL`` / ``REVALIDATE_TOKEN`` 缺失**算失败**（§8）：漏配不会报错，
    只会让「以下为 {D} 收盘」天天出现。
    """
    from pipeline.run_daily import RunReport, revalidate_site

    if not os.environ.get("SITE_URL") or not os.environ.get("REVALIDATE_TOKEN"):
        return "未配置 SITE_URL / REVALIDATE_TOKEN，页面不会按需刷新"

    rr = RunReport(status="ok")
    revalidate_site(rr)
    return None if rr.status == "ok" else ("；".join(rr.messages) or str(rr.status))


def dry_run(
    symbols: list[str], cfg: DistributionConfig, *, d: date, db: Mapping[str, float | None] | None
) -> dict[str, str]:
    """§9 上线步骤 2 的前置条件：对 ``symbols`` 的真实 1,400 根窗口跑一遍 §2.4 的窗口检查。

    **只读、不写任何东西**。给了 ``db``（``prices_daily`` 在 D 的原始收盘，只读查询得来）时，
    规则 3 照常对账；没给时只能拿抓到的收盘价自己对自己（这一条恒通过，输出里写明）。
    返回 ``{symbol: status（含说明）}``。
    """
    sessions = sessions_until(load_calendar(), d, cfg.lookback_bars)
    raw = yfinance_frame(symbols, sessions[0], d)
    out: dict[str, str] = {}
    for sym in symbols:
        if db is not None:
            ref = db.get(sym)
        else:
            g = raw[(raw["symbol"] == sym) & (raw["date"] == d)]
            ref = round(float(g["close"].iloc[0]), 4) if not g.empty else None
        w = prepare_window(
            raw,
            sym,
            d=d,
            sessions=sessions,
            db_close=ref,
            close_rtol=cfg.close_rtol,
            short_history=sym in cfg.short_history,
        )
        out[sym] = w.status + (f"（{w.detail}）" if w.detail else "")
    return out


def _last_session_on_or_before(day: date) -> date:
    days = [s.date for s in build_sessions(load_calendar(), day - timedelta(days=14), day)]
    if not days:
        raise RuntimeError(f"{day} 之前 14 天里没有交易日")
    return days[-1]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--dry-run"]:
        # 用法：python -m pipeline.run_distribution --dry-run [YYYY-MM-DD]
        cfg = load_distribution_config()
        symbols = [s.symbol for s in load_config().universe.symbols if s.enabled]
        dsn = os.environ.get("MARKME_DB_URL")
        db: Mapping[str, float | None] | None = None
        if len(args) > 1:
            d = date.fromisoformat(args[1])
        elif dsn:
            # 有库时按规则 1 定 D（只读查询）。
            with connect(dsn) as conn:
                # dry-run 只读：连接用的可能是写入凭证。
                conn.execute("set transaction read only")
                flags = price_date_flags(conn, datetime.now(tz=ET).date() - timedelta(days=30))
                anchored = anchor_date([x for x, _ in flags], [x for x, p in flags if p])
            if anchored is None:
                sys.stderr.write("近 30 天没有全员定稿的价格日期\n")
                return 1
            d = anchored
        else:
            d = _last_session_on_or_before(datetime.now(tz=ET).date() - timedelta(days=1))
        if dsn:
            with connect(dsn) as conn:
                conn.execute("set transaction read only")
                db = closes_on(conn, d)
        else:
            sys.stdout.write(
                "（没有 MARKME_DB_URL：规则 3 的收盘对账用抓到的收盘自己对自己，恒通过）\n"
            )
        sys.stdout.write(f"D = {d}\n")
        deadline = datetime.combine(d, load_config().app.vendor_deadline_et, tzinfo=ET)
        if datetime.now(tz=ET) < deadline:
            sys.stdout.write(
                f"（注意：现在早于 D 当晚 {deadline:%H:%M} ET，供应商可能还没结算完 D 的 O/H/L）\n"
            )
        result = dry_run(symbols, cfg, d=d, db=db)
        for sym, st in result.items():
            sys.stdout.write(f"{sym}: {st}\n")
        return (
            0 if all(v.startswith(("ok", "insufficient_history")) for v in result.values()) else 1
        )
    dsn = os.environ.get("MARKME_DB_URL")
    if not dsn:
        sys.stderr.write("缺少 MARKME_DB_URL\n")
        return 1
    cfg = load_distribution_config()
    symbols = [s.symbol for s in load_config().universe.symbols if s.enabled]
    # M20（§0.4 #7）：workflow_dispatch 的可选输入 date 经 env 传入（§8.3：不在 run: 里内插）。
    raw_date = os.environ.get("DISTRIBUTION_DATE", "").strip()
    fixed: date | None = None
    if raw_date:
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
                raise ValueError(raw_date)
            fixed = date.fromisoformat(raw_date)
        except ValueError:
            sys.stderr.write(f"DISTRIBUTION_DATE 不是 YYYY-MM-DD：{raw_date!r}\n")
            return 1
    now = datetime.now(tz=ET)
    try:
        report = _run_main(dsn, cfg, symbols, now, fixed)
    except ValueError as e:
        # 手动指定的日期不合规（不是近 30 天里的全员定稿日）：干净地报一行、非零退出。
        sys.stderr.write(f"{e}\n")
        return 1
    sys.stdout.write(f"{'ok' if report.exit_code == 0 else 'failed'}: {report.describe()}\n")
    return report.exit_code


def _run_main(
    dsn: str, cfg: DistributionConfig, symbols: list[str], now: datetime, fixed: date | None
) -> DistributionReport:
    today = now.date()
    with connect(dsn) as conn:
        return run_distribution(
            conn,
            cfg,
            symbols,
            today=today,
            calendar=load_calendar(),
            fetch=lambda syms, start, end: yfinance_frame(syms, start, end),
            revalidate=_revalidate_site,
            now=now,
            vendor_deadline=load_config().app.vendor_deadline_et,
            fixed_date=fixed,
        )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
