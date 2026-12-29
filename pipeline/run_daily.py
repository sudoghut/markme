"""每日管道：闸门 → 同步日历 → 抓取 → 计算 → 三事务写入（§7.2 / §9.1.2）。

顺序是 §9.1.4 第 1 条写死的：**同步日历 → 闸门判定 → 抓取 → 计算**。

退出语义（§7.2 的那张表）决定告警不告警，所以它在代码里必须是**一处**：

===========================  ====================  =========  ========
情形                          ``runs.status``       exit code  告警
===========================  ====================  =========  ========
正常写入                      ``ok``                0          否
非交易日                      ``skipped_holiday``   0          否
未到收盘 + settle_minutes     ``skipped_too_early`` 0          否
本日已有 ok（条件重试跳过）    ``skipped_already_done`` 0       否
仅事件抓取失败（§3.5(4)）     ``ok_events_stale``   **0**      **否**
任一 bar 落后（早于 ``vendor_deadline_et``）``stale_vendor``  **0**  **否**
全员/基准落后（已到截止）     ``stale_vendor``      1          是
非基准落后（已到截止）/ 脏数据 / 降级 ``partial``     1          是
只有当天那根日线行内不一致（早于截止，M14） 丢那一行、按「还没给出」处理 0  否
计算 / 写库异常               ``failed``            1          是
===========================  ====================  =========  ========

**``ok_events_stale`` 那一行是整张表里最容易写错的。** 把事件抓取失败记成
``partial`` 会让 §7.1 的条件重试「本 session 已有 ok 就跳过」**不跳过**，
于是放行的那几跑会全部执行完整管道 —— 而其中任一跑若撞上限流降级到 Stooq，
**好数据会被更粗的源静默覆盖**。一个可选的装饰性指标，就这样获得了
静默污染核心价格序列的能力。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

import pandas as pd
from psycopg import sql

from pipeline.calendar_gate import (
    ET,
    gate_opens_at,
    interior_gaps,
    last_settled_session,
    stale_symbols,
    when_to_run,
)
from pipeline.compute import build_windows, compute_metrics, compute_strength
from pipeline.config import load_config
from pipeline.fetch import check_sanity, fetch_window, intraday_frame, restrict_to_sessions
from pipeline.fetch_events import distances_for, fetch_symbol_events, should_refresh
from pipeline.sessions import lookback_window
from pipeline.store import (
    connect,
    data_transaction,
    delete_events_window,
    diff_prices,
    finish_run,
    insert_events,
    replace_strength,
    start_run,
    touch_fetch_state,
    upsert_metrics,
    upsert_prices,
)
from pipeline.store import (
    sync_symbols as write_symbols,
)
from pipeline.sync_sessions import plan_sessions, write_sessions
from pipeline.sync_symbols import symbol_rows
from pipeline.throttle import BudgetExceeded, RequestBudget, RetryAfterTooLong

if TYPE_CHECKING:  # pragma: no cover - 仅类型
    from collections.abc import Sequence
    from datetime import date

    import psycopg

    from pipeline.config import Config
    from pipeline.fetch import FetchOutcome
    from pipeline.sessions import Session
    from pipeline.store import RunStatus

__all__ = ["RunReport", "main", "revalidate_site", "run_once"]


@dataclass
class RunReport:
    status: RunStatus
    messages: list[str] = field(default_factory=list)
    rows_prices: int = 0
    rows_metrics: int = 0
    #: 这一跑实际使用的 session 日期。``main`` 用它把 ``runs`` 那一行对齐。
    session_date: date | None = None

    #: `stale_vendor` 且**当天还有后续跑**。见下面 `exit_code` 与 §7.2。
    vendor_retry_pending: bool = False

    @property
    def exit_code(self) -> int:
        """§7.2 的退出语义。**只有这一处决定告警不告警。**

        唯一的例外写在这里而不是散在别处：``stale_vendor`` 在当天还有后续跑时
        **不告警**。「供应商还没出数」与「供应商坏了」在闸门看来现象一模一样，
        区分它们的是**当天还有没有补救机会** —— 实测 Yahoo 要到 22:15 ET
        前后才结算完收盘价，而排期里早于它的那几跑每天都会撞上这个现象。
        每天都响的告警等于没有告警（M12）。
        到 ``vendor_deadline_et`` 之后仍然空手，当天就真的没有了，那才 exit 1。
        """
        if self.status == "stale_vendor" and self.vendor_retry_pending:
            return 0
        return 0 if self.status.startswith(("ok", "skipped")) else 1

    def note(self, text: str) -> None:
        self.messages.append(text)

    def escalate(self, status: RunStatus) -> None:
        """只往「更坏」的方向改，且不覆盖已经是失败类的状态。

        散在各处的 ``report.status = ...`` 很容易互相覆盖 ——
        一个 partial 被后面一句写回 ok，或者反过来把 stale_vendor 降成 partial。
        统一走这里。

        **``partial`` 排在 ``stale_vendor`` 之上，这一条是 M12 用一个 bug 换来的。**
        两者曾经同为 rank 2（那时无所谓：都 exit 1）。M12 让 ``stale_vendor``
        在截止时刻之前 exit 0 之后，同 rank 就变成了一个**静音器**：
        「有标的落后」那一支不 return、会继续往下走，一旦它先把状态锁成
        ``stale_vendor``，下游四处 ``escalate("partial")``（窗口内有空洞 /
        事件预算耗尽 / 非预热区算不出横截面 / 重验证失败）全部变成空操作，
        **而那一跑照样写库、照样 revalidate 把结果推上线**。
        于是 §7.2 表里「partial → exit 1 → 告警」那一行，在每天都会出现的
        「基准还没结算完」状态下被整体撤销。

        语义上也该如此：``stale_vendor`` 可能是良性的（在等供应商），
        ``partial`` 从来不是。两者同时成立时，**该响的是 partial**。
        """
        # ``ok_preliminary`` 压过 ``ok_events_stale``：两者同时成立时，这一跑**不能**
        # 被 ``_already_done`` 当成「做完了」—— 否则当晚的定稿跑会被跳过，
        # 临时值就这样留成历史。
        rank = {
            "ok": 0,
            "ok_events_stale": 1,
            "ok_preliminary": 2,
            "stale_vendor": 3,
            "partial": 4,
            "failed": 5,
        }
        if rank.get(status, 0) > rank.get(self.status, 0):
            self.status = status

    @property
    def message(self) -> str:
        return "；".join(self.messages)


def _existing_prices(
    conn: psycopg.Connection[Any], symbols: list[str], start: date, end: date
) -> dict[tuple[str, date], dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            "select symbol, date, close, adj_close, source, preliminary from prices_daily "
            "where symbol = any(%s) and date between %s and %s",
            (symbols, start, end),
        )
        return {
            (r[0], r[1]): {
                "close": r[2],
                "adj_close": r[3],
                "source": r[4],
                "preliminary": r[5],
            }
            for r in cur.fetchall()
        }


def _carried_scores(
    conn: psycopg.Connection[Any],
    symbols: list[str],
    start: date,
    end: date,
    column: str,
) -> list[dict[str, Any]]:
    """把**本跑没算出来**的那些 (symbol, date) 的排名分从库里取回来。

    排名是**横截面**的，而 ``compute_strength`` 的输入是本跑内存里的
    ``metrics`` 列表 —— 不是库。于是任何在本跑里整窗缺席的标的，
    都会被从 ``rerank_days`` 覆盖的**每一天**的榜单里抹掉，其余名次集体上移，
    而它在 ``metrics_daily`` 里那些天的分数**还好端端地在库里**。

    整窗缺席有三条路，都不罕见：

    - ``rejected``：跨源比对没过 / 拿不到第二意见（``fetch.py`` 把它从 frame 里剔除）
    - ``missing``：yfinance 漏了一只而 Stooq 也失败
    - 闸门 3 的落后标的（现在不再丢弃历史，但它仍可能缺最近几天）

    损害是**永久**的：rerank 窗口每天右移一天，所以某标的在 D 那跑缺席时，
    ``[D-400, D]`` 全被重写成「没有它」，而 ``D-400`` 在 D+1 的窗口之外 ——
    再也不会被重排。一次日历修复把窗口左移几百天的话，一次性永久损坏几百天。

    而所有涉及榜单的不变式都只对 ``max(date)`` 对账，历史那些天没有探测器。

    取回来的行**只参与排名，不写库**（它们不在 ``metrics`` 里），
    所以这不会把旧值重新发布一遍。
    """
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("select symbol, date, {col} from metrics_daily ").format(
                col=sql.Identifier(column)
            )
            + sql.SQL("where symbol = any(%s) and date between %s and %s"),
            (symbols, start, end),
        )
        return [{"symbol": r[0], "date": r[1], column: r[2]} for r in cur.fetchall()]


def _final_rows(conn: psycopg.Connection[Any], symbols: list[str], day: date) -> int:
    """``day`` 那天库里有几只标的已经是**定稿**行。少于全池 = 还有事要做。"""
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from prices_daily "
            "where date = %s and symbol = any(%s) and not preliminary",
            (day, symbols),
        )
        row = cur.fetchone()
    return int(row[0]) if row else 0


def _preliminary_rows(
    conn: psycopg.Connection[Any], symbols: list[str], start: date, end: date
) -> list[dict[str, Any]]:
    """库里 ``[start, end]`` 之间**还是临时值**的价格行（整行，供保留时原样带回）。"""
    with conn.cursor() as cur:
        cur.execute(
            "select symbol, date, open, high, low, close, adj_close, volume, source "
            "from prices_daily where preliminary and symbol = any(%s) "
            "and date between %s and %s",
            (symbols, start, end),
        )
        cols = ("symbol", "date", "open", "high", "low", "close", "adj_close", "volume", "source")
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _already_done(conn: psycopg.Connection[Any], session_date: date) -> bool:
    """§7.1 的条件重试：本 session 已有 ``ok`` 就跳过。

    夏令时那几跑靠这一条从 4 跑降到 1 跑 —— 它同时把供应商负载砍掉 3/4。
    """
    with conn.cursor() as cur:
        cur.execute(
            "select 1 from private.runs where session_date = %s "
            "and status in ('ok', 'ok_events_stale') limit 1",
            (session_date,),
        )
        return cur.fetchone() is not None


def _refresh_events(
    conn: psycopg.Connection[Any],
    cfg: Config,
    symbols: list[str],
    session_date: date,
    budget: RequestBudget,
) -> tuple[dict[str, Any], bool]:
    """按 §3.5(4) 的节奏刷新事件，并把库里已有的事件算成四个距离。

    **抓取失败不记 partial。** ``partial`` 是 exit 1 且不写 ``ok`` 行，
    于是 §7.1 的条件重试「本 session 已有 ok 就跳过」不会跳过 ——
    放行的那几跑会全部执行完整管道，而其中任一跑若撞上限流降级到 Stooq，
    **好数据会被更粗的源静默覆盖**。一个可选的装饰性指标，
    就这样获得了静默污染核心价格序列的能力。
    """
    import yfinance as yf

    with conn.cursor() as cur:
        cur.execute(
            "select symbol, min(event_date) from symbol_events "
            "where event_date >= %s group by symbol",
            (session_date,),
        )
        nearest = dict(cur.fetchall())
        # 期待财报、却没有未来财报行的标的 → 每天刷新（见 should_refresh 的第三行）。
        # 判据与 invariants.sql 那条「必须有未来财报行」用同一张 symbols 表的
        # expects_earnings，于是 ETF 不会被每天白抓。
        cur.execute(
            "select s.symbol from symbols s where s.expects_earnings "
            "and not exists (select 1 from symbol_events e "
            "where e.symbol = s.symbol and e.event_type = 'earnings' "
            "and e.event_date >= %s)",
            (session_date,),
        )
        awaiting_earnings = {row[0] for row in cur.fetchall()}
        # **按美东取日期，不用 `::date`。** 后者按连接时区（Supabase 默认 UTC）取，
        # 而 21:45 ET 的定稿跑已是 UTC 次日 —— 记下的日期比 session 晚一天，
        # 「7 天内抓过就跳过」于是把下一次周抓推迟整整一周（MU：12-17 报完记成 12-18，
        # 12-24 被跳过，要到 12-30）。与 session_date 同一时区比较，才是同一种「天」。
        # 只覆盖常态（抓取发生在美东当天）：美东午夜之后的补跑仍会记成次日，见 BACKLOG M25。
        cur.execute(
            "select symbol, (last_event_fetch_at at time zone 'America/New_York')::date "
            "from private.fetch_state"
        )
        last_fetch = dict(cur.fetchall())

    ok = True
    fetched: list[str] = []
    for sym in symbols:
        if not should_refresh(
            today=session_date,
            is_trading_day=True,
            last_fetch_at=last_fetch.get(sym),
            nearest_event=nearest.get(sym),
            refresh_weekday=cfg.app.events_refresh_weekday,
            within_days=cfg.app.events_refresh_within_days,
            awaiting_next_earnings=sym in awaiting_earnings,
        ):
            continue
        ticker = yf.Ticker(sym)

        def _cal(_s: str, t: Any = ticker) -> Any:
            return t.calendar

        def _earn(_s: str, t: Any = ticker) -> Any:
            return t.earnings_dates

        def _divs(_s: str, t: Any = ticker) -> Any:
            return t.dividends

        outcome = fetch_symbol_events(
            sym,
            today=session_date,
            sessions_start=cfg.app.sessions_start_date,
            budget=budget,
            calendar_fn=_cal,
            earnings_dates_fn=_earn,
            dividends_fn=_divs,
        )
        if not outcome.ok:
            ok = False
            continue
        # 删+插在**同一个事务**里，且仅当抓取成功（§3.5(1)）。
        with data_transaction(conn):
            for etype, start in outcome.coverage.items():
                delete_events_window(conn, sym, etype, start)
            insert_events(
                conn,
                [
                    {
                        "symbol": e.symbol,
                        "event_type": e.event_type,
                        "event_date": e.event_date,
                        "is_estimated": e.is_estimated,
                        "amount": e.amount,
                        "source": e.source,
                    }
                    for e in outcome.events
                ],
            )
            touch_fetch_state(conn, [sym])
        fetched.append(sym)

    # 距离一律**从库里**算 —— 这一跑没刷新的标的也要有值。
    from pipeline.fetch_events import SymbolEvent

    with conn.cursor() as cur:
        cur.execute(
            "select symbol, event_type, event_date, is_estimated from symbol_events "
            "where symbol = any(%s)",
            (symbols,),
        )
        rows = cur.fetchall()
    by_symbol: dict[str, list[SymbolEvent]] = {}
    for sym, etype, edate, est in rows:
        by_symbol.setdefault(sym, []).append(
            SymbolEvent(symbol=sym, event_type=etype, event_date=edate, is_estimated=est)
        )
    return (
        {s: distances_for(evs, session_date) for s, evs in by_symbol.items()},
        ok,
    )


def revalidate_site(report: RunReport) -> None:
    """写库成功后请前端重新生成页面（§10.1）。

    **必须断言响应是 200，非 200 升为 partial。**
    middleware 的 matcher 若漏掉 `/api/*`，这个没有 cookie 的请求会拿到
    **307 跳转到 /login** 而不是错误；把它当成功，就会出现：
    管道报 ok、重验证从未发生、`REVALIDATE_TOKEN` 成了死重量、
    页面退回 `revalidate = 3600` —— 恰好是 §10.1 特意设计掉的那个延迟，
    **而且无从得知**。

    没配 URL/token 时静默跳过：它是可选的，缺它不该让管道变红。
    """
    import urllib.error
    import urllib.request

    base = os.environ.get("SITE_URL", "").rstrip("/")
    token = os.environ.get("REVALIDATE_TOKEN", "")
    bypass = os.environ.get("VERCEL_AUTOMATION_BYPASS_SECRET", "")
    if not base or not token:
        return
    url = f"{base}/api/revalidate?token={token}"
    try:
        headers = {"x-vercel-protection-bypass": bypass} if bypass else {}
        req = urllib.request.Request(url, data=b"", headers=headers, method="POST")  # noqa: S310
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            status = resp.status
    except urllib.error.HTTPError as e:
        status = e.code
    except Exception as exc:
        report.escalate("partial")
        report.note(f"重验证请求失败：{exc}")
        return

    if status != 200:
        # **从任何「成功类」状态升级，不只是从 ok。**
        # 只认 ok 时，一次事件抓取失败（ok_events_stale）叠加一次重验证失败
        # 会保持 exit 0 —— 而页面可能整整一小时停在旧内容上，无人知晓。
        report.escalate("partial")
        hint = {
            307: "middleware 的 matcher 没排除 /api/*，请求被 307 到了 /login",
            302: "多半是 Vercel 的 Deployment Protection 挡住了（它会跳到 vercel.com/sso-api）",
            401: "Vercel 的 Deployment Protection，或 REVALIDATE_TOKEN 与 Vercel 上的不一致",
            403: "Vercel 的 Deployment Protection",
        }.get(status, "检查 SITE_URL 指向的部署是否开着 Deployment Protection")
        report.note(f"重验证返回 {status}（不是 200）—— {hint}")


def _grace_note(cfg: Config, grace: bool) -> str:
    """`stale_vendor` 消息里那半句：这一跑到底算不算告警，写给看日志的人。"""
    d = cfg.app.vendor_deadline_et
    if grace:
        return f"；还没到 {d:%H:%M} ET，当天仍有后续跑，不告警"
    return f"；已过 {d:%H:%M} ET，当天没有补救机会了"


def _structural_blanks(sessions: Sequence[Session], start: date, cfg: Config) -> set[date] | None:
    """窗口最左端那些「按定义排不出横截面」的日子。

    排序分有 §3.3 的硬闸门：``min_bars`` 之前的行一律 NULL，不出值。
    于是本窗口最早的 ``min_bars - 1`` 个交易日上，池内**每一只**的排序分都是
    NULL，``compute_strength`` 只能返回空表 —— 这不是失败，是定义。
    它每一跑都存在，而且随窗口右移每天换一批日期。

    **为什么要把它和真正的失败分开**：无差别 ``escalate("partial")`` 会让
    ``daily`` **每一次成功的跑也 exit 1**，于是告警永远是红的 ——
    而 ``invariants.sql`` 里写了三遍的那条原则正是「长期飘红的断言会把
    整套补偿策略训练成『反正它总是红的』」。事故经过见 ``docs/reviews/M12.md``。

    返回 ``None`` = **说不准**（排序分不是 metrics.yaml 里的指标，例如
    ``composite``；或它没声明 ``min_bars``）。此时不认领任何一天是结构性的，
    调用方照旧全部升级 —— 宁可多告警，不可少告警。
    """
    spec = cfg.metrics.by_id(cfg.strength.score_metric)
    if spec is None or spec.min_bars is None:
        return None
    # 窗口短于闸门时，切片自然给出「全都是」—— 不需要另开一个分支。
    window = [s.date for s in sessions if s.date >= start]
    return set(window[: spec.min_bars - 1])


def _settle_prices(
    prices: pd.DataFrame,
    outcome: FetchOutcome,
    pending: list[dict[str, Any]],
    reuse: list[dict[str, Any]],
    session: Session,
    session_dates: set[date],
    now_et: datetime,
    symbols: list[str],
    cfg: Config,
    budget: RequestBudget,
    report: RunReport,
) -> pd.DataFrame:
    """给整窗价格打上 ``preliminary``，并补上当天缺的、保留还没定稿的。

    三件事，顺序有讲究：

    1. **当天的日线在 ``final_settle_minutes`` 之前一律算临时。** M12 实测日线的
       ``Open`` 在 21:05→22:09 ET 之间还在变 —— ``Close`` 不是 NaN 不等于定稿。
    2. **当天缺日线的，用 1 分钟线补一行临时值**（``intraday_frame``）。
       只补窗口来自 yfinance 的标的：降级到 Stooq 的窗口复权基准不同，
       拼一行 Yahoo 进去正是规则 1 禁止的接缝；被闸门 4 剔除的不该被这条后门放回来。
    3. **过去的日子拿不到正式价的，保留库里的临时值，并告警**（``partial``）。
       不保留的话那天在窗口里是个空洞：指标悄悄少一根，而那一行的临时值
       还在库里、被当成历史。这正是用户说的「整整第二天收盘后的一个小时也拿不到」。
    """
    prices = prices.assign(preliminary=False)
    final_at = gate_opens_at(session, cfg.app.final_settle_minutes)
    if now_et < final_at:
        prices.loc[prices["date"] == session.date, "preliminary"] = True

    have_today = set(prices.loc[prices["date"] == session.date, "symbol"])
    need = [
        s for s in symbols if s not in have_today and outcome.per_symbol_source.get(s) == "yfinance"
    ]
    if need and now_et >= gate_opens_at(session, cfg.app.settle_minutes):
        try:
            intra = budget.request(
                lambda: intraday_frame(need, session),
                what=f"yfinance 分钟线 {len(need)} 标的",
            )
        except (BudgetExceeded, RetryAfterTooLong):
            raise  # 全局护栏，不是「分钟线失败」—— 调用方放弃这一跑（§7.3.1）
        except Exception as exc:  # 分钟线自己失败：当天就按落后处理（闸门 3）
            report.note(f"分钟线抓取失败：{exc}")
            intra = prices.iloc[0:0]
        if not intra.empty:
            # 闸门 4 同样适用：一根坏的分钟线收盘价和一根坏的日线一样是毒数据。
            #
            # **只拿「前一根日线 + 这一根」去比**，不是整窗。整窗里若有一次真实的
            # >50% 波动（跨源比对已经放行过的那种），整窗一起比会让这只标的在那次
            # 波动滚出窗口之前**永远**拿不到分钟线临时值 —— 要判的只是这一根像不像真的。
            prev = (
                prices[prices["symbol"].isin(intra["symbol"]) & (prices["date"] < session.date)]
                .sort_values("date")
                .groupby("symbol")
                .tail(1)
            )
            trial = pd.concat([prev, intra.assign(preliminary=True)], ignore_index=True)
            bad = {i.symbol for i in check_sanity(trial)}
            if bad:
                report.note(f"分钟线未过合理性闸门、不采用：{', '.join(sorted(bad))}")
            intra = intra[~intra["symbol"].isin(bad)]
            prices = pd.concat([prices, intra.assign(preliminary=True)], ignore_index=True)

    have = set(zip(prices["symbol"], prices["date"], strict=True))
    reused = [
        r
        for r in reuse
        if (r["symbol"], r["date"]) not in have
        and outcome.per_symbol_source.get(str(r["symbol"])) == "yfinance"
        and r.get("source") == "yfinance"
    ]
    if reused:
        prices = pd.concat(
            [prices, pd.DataFrame(reused).assign(preliminary=True)], ignore_index=True
        )
        have |= {(r["symbol"], r["date"]) for r in reused}
        report.note(
            f"{session.date} 的日线与分钟线都还没来，沿用库里的临时值："
            + ", ".join(str(r["symbol"]) for r in reused[:10])
        )

    kept = [
        r
        for r in pending
        if (r["symbol"], r["date"]) not in have
        # 降级到 Stooq 的窗口里拼一行 Yahoo 进去就是规则 1 的接缝
        and outcome.per_symbol_source.get(str(r["symbol"])) == "yfinance"
        and r.get("source") == "yfinance"
        # 日历里已经没有的日子（历史修订删掉的）不带回来 —— 指标的输入必须按
        # trading_sessions 过滤（§9.1.4 第 4 条），保留行同样不例外。
        and r["date"] in session_dates
    ]
    if kept:
        prices = pd.concat([prices, pd.DataFrame(kept).assign(preliminary=True)], ignore_index=True)
        report.escalate("partial")
        report.note(
            "正式收盘价仍未拿到（yfinance 与 Stooq 都没有），保留临时值："
            + ", ".join(f"{r['symbol']}@{r['date']}" for r in kept[:10])
        )

    prices = prices.sort_values(["symbol", "date"]).reset_index(drop=True)
    today_pre = sorted(
        set(prices.loc[(prices["date"] == session.date) & prices["preliminary"], "symbol"])
    )
    if today_pre:
        report.escalate("ok_preliminary")
        report.note(
            f"{session.date} 有 {len(today_pre)} 只为临时值（定稿时刻 {final_at:%H:%M} ET 之前，"
            "或日线还没给出、改用分钟线）"
        )
    return prices


def _null_rows(symbols: Sequence[str], day: date, cfg: Config) -> list[dict[str, Any]]:
    """给闸门 3 排除掉的标的补一行**全 NULL** 的最新行（§7.2 闸门 3）。"""
    from pipeline.compute import EVENT_COLUMNS
    from pipeline.store import METRICS_WRITE_COLUMNS

    rows: list[dict[str, Any]] = []
    for sym in symbols:
        row: dict[str, Any] = dict.fromkeys(METRICS_WRITE_COLUMNS)
        row |= {
            "symbol": sym,
            "date": day,
            "extra": {},
            # 整行没有值，所以每个有软闸门的指标都算「信不过」。
            "provisional_metrics": sorted(
                m.id for m in cfg.metrics.metrics if m.provisional_below is not None
            ),
        }
        for col in EVENT_COLUMNS:
            row[col] = None
        rows.append(row)
    return rows


def run_once(
    conn: psycopg.Connection[Any],
    cfg: Config,
    *,
    now: datetime,
    force: bool = False,
    backfill: bool = False,
) -> RunReport:
    """跑一次。``now`` 可注入 —— §11 M5 的冻结时钟测试押在这上面。"""
    report = RunReport(status="ok")

    # 1. 同步日历（必须在闸门之前 —— 闸门读的就是这张表）。
    #
    # **不在这里 commit。** 闸门读的是下面返回的内存列表，不是那张表，
    # 所以没有任何东西需要它先落地；而提前提交的代价是真实的：
    # 一次以 failed 收场的运行，也已经永久改写了 trading_sessions 的
    # ordinal —— 包括在一次历史修订里**删掉**某些 strength_daily 还在
    # 引用的日期，于是那些行从 v_strength_enriched 的 INNER join 里
    # 无声消失、days_in_top_n 从头数起（§9.1.4 那段加框的警告）。
    # trading_sessions 是 T2 所写指标的输入，它属于同一个原子单元。
    sessions, revision = plan_sessions(conn, cfg, now.astimezone(ET).date())
    # 只读算完就把事务放掉 —— 下面的抓取要跑 5–10 分钟。
    conn.rollback()
    if revision.needs_repair:
        # §9.1.4 第 5 条：「变更触发的重算记为 partial **而非静默进行**」。
        # 静默的后果很具体：ordinal 刚在这些标的脚下整体变过，而
        # strength_daily 的历史日期不在每日重写范围内 —— 没人被告知。
        report.escalate("partial")
        report.note(
            f"日历历史修订：{revision.describe()}；自 {revision.repair_from} 起，"
            "metrics/strength 需要一次有界重算（§9.1.4 第 3 条），请手动跑 backfill"
        )
    elif revision.added_future:
        report.note(revision.describe())

    now_et = now.astimezone(ET)
    symbols = [s.symbol for s in cfg.universe.symbols if s.enabled]

    # 2. 闸门 1 + 2
    gate = when_to_run(sessions, now, cfg.app.settle_minutes)
    if gate.should_run and gate.session is not None:  # should_run 蕴含 session 存在
        session = gate.session
    else:
        # **闸门没放行，不等于没事可做。** 今天还早 / 今天不开盘时，三种情况仍要跑，
        # 而三种都必须**钳到上一个已过 settle_minutes 的 session**，不能用今天：
        #
        # - 日历修复（revision.needs_repair）；
        # - 手动 --force / backfill；
        # - **定稿跑**：上一个 session 在库里还不是全员定稿（docs/provisional-close.md）。
        #   周五的临时值由周六这一跑定稿，假日前一天的由假日当天定稿 ——
        #   于是「跑过 ET 午夜就挑到第二天、当天数据永久丢失」那条 M12 的硬约束，
        #   在定稿这一侧不再成立。
        #
        # `when_to_run` 在 skipped_too_early 分支里返回的 gate.session 是**今天**。
        # 拿它去跑，抓的就是一根还没收盘的 bar；而手动 dispatch 去「补昨天」，
        # 实际挑到的是今天，只会再报一次全员落后、什么都不写（M12 记进 BACKLOG 的那条）。
        try:
            candidate: Session | None = last_settled_session(sessions, now, cfg.app.settle_minutes)
        except ValueError:
            candidate = None
        finalize = (
            candidate is not None
            and not force
            and not revision.needs_repair
            and _final_rows(conn, symbols, candidate.date) < len(symbols)
        )
        if not (force or revision.needs_repair or finalize):
            report.status = gate.decision  # type: ignore[assignment]  # 跳过类，直接赋值
            report.note(gate.reason)
            conn.rollback()
            return report
        if candidate is None:
            # 与旧行为一致：没有任何已收盘的 session 时，force / 修复无从下手。
            raise ValueError(f"{now_et.date()} 之前没有任何已收盘的 session")
        session = candidate
        why = "定稿跑" if finalize else ("日历修复" if revision.needs_repair else "手动 --force")
        report.note(f"{why}绕过闸门（{gate.decision}），session 钳到已收盘的 {session.date}")

    # 「供应商还没出数」与「供应商坏了」在闸门看来现象一模一样，
    # 区分它们的是**当天还有没有补救机会**（§7.2）。判据是**时刻**不是跑次序号 ——
    # 后者要把 cron 抄进管道，而 cron 会变，抄两份必然漂移。
    # 两处 `stale_vendor` 共用这一个值：只装一处的话，另一处会把噪音原样漏回来。
    #
    # **只对「session 就是今天」成立。** 定稿跑 / force 拿的是过去的 session，
    # 那一天的后续跑早就没有了 —— 上午 10 点「还没到 22:30」不是宽限的理由。
    vendor_grace = session.date == now_et.date() and now_et.time() < cfg.app.vendor_deadline_et

    report.session_date = session.date
    # **日历修订不能被「本日已做过」吞掉。**
    #
    # 修订是在同一个 session 的后续重试里才被发现的 —— 那时本日往往已经有一条
    # ok 记录。若照常跳过，ordinal 已经改了（write_sessions 在 T2 里），
    # 而 metrics/strength 不会重算、也不会告警（exit 0）。
    # 一次真实的、需要修复的状态变更，就此变成一次绿色的「跳过」。
    must_repair = revision.needs_repair
    if not force and not must_repair and _already_done(conn, session.date):
        report.status = "skipped_already_done"
        report.note(f"{session.date} 已有成功记录，跳过（§7.1 条件重试）")
        conn.rollback()  # 连 sessions 的写一起丢掉：这一跑什么都不做
        return report
    # **把这次读打开的事务放掉。** 下面的整窗抓取按 §7.3.1 设计就要跑
    # 5–10 分钟，挂着一个 idle-in-transaction 的连接会挡住 vacuum，
    # 而且正是 pooler 的空闲事务杀手最爱的形状 —— 被杀的表现是
    # 一次健康运行报 failed。
    #
    # 这行 rollback 曾经**只有注释没有代码**：`_already_done` 那条 SELECT
    # 会开一个事务，然后一路挂到整窗抓取结束 —— 正是注释自己描述的形状。
    # （连接是 autocommit=False，见 store.py。）
    conn.rollback()

    # 3. 抓取整窗（§3.0 规则 2）
    start, n_bars = lookback_window(sessions, session.date, cfg.app.lookback_bars)
    if n_bars < cfg.app.lookback_bars:
        report.note(f"窗口只有 {n_bars} 根（要 {cfg.app.lookback_bars}）")

    # §9.1.4 第 3 条的**有界修复**：历史日发生增减时，从最早变化点起重算。
    #
    # 只记 partial 然后让人「跑一次 backfill」是**无效的建议** ——
    # backfill 走的是同一个 run_once，窗口同样被 lookback_bars 封顶。
    # 修订点若早于那个窗口，trading_sessions 已经改了，而 metrics/strength
    # 会无限期停在旧的 ordinal 上。所以这里真的把左端点前移。
    repair_from = revision.repair_from if revision.needs_repair else None

    # `write_from` 是**要写入**的最早一天；`start` 是**要抓取**的最早一天。
    # 两者不同，因为指标需要预热。
    write_from = min(start, repair_from) if repair_from is not None else start
    if write_from < start:
        # **修复点之前还要再取一整个 lookback 的历史。**
        #
        # 直接把 start 设成 repair_from 会让 EMA/RSI/alpha 在修复点上
        # 从**冷启动**开始算 —— 于是一批本来正确的行被 NULL 或冷启动值覆盖，
        # 然后还照这个结果重排了名次。预热不是可选项：
        # §12 #5 整节在论证 EMA(60) 需要 6×N 的喂入量。
        start, _ = lookback_window(sessions, write_from, cfg.app.lookback_bars)
        report.note(f"修复：写入自 {write_from} 起，抓取自 {start} 起（含预热）")

    budget = RequestBudget(
        max_requests=cfg.app.max_requests_per_run,
        interval_seconds=(
            cfg.app.backfill_interval_seconds if backfill else cfg.app.request_interval_seconds
        ),
        retry_max_attempts=cfg.app.retry_max_attempts,
    )
    # **库里还挂着临时值、而 session 已经翻过去的那些天，这一跑必须给它们定稿。**
    # 把它们交给 fetch_window 当作「必须拿到」：yfinance 缺了就整窗问 Stooq。
    prelim = _preliminary_rows(conn, symbols, start, session.date)
    pending = [r for r in prelim if r["date"] < session.date]
    # 定稿跑（session 已经不是今天）而这一天在库里还挂着临时值：日线与分钟线若都还没来，
    # 就**沿用**它 —— 否则那只标的这一天被写成 NULL、这一天的榜单把它剔掉，
    # 比前一晚的临时结果还差。告警留给下一个交易日的临时跑（见 _settle_prices 第 3 条）。
    reuse = [r for r in prelim if r["date"] == session.date] if session.date < now_et.date() else []
    conn.rollback()  # 同上：别挂着读事务去做整窗抓取
    require: dict[str, set[date]] = {}
    for r in pending:
        require.setdefault(str(r["symbol"]), set()).add(r["date"])
    try:
        outcome = fetch_window(
            symbols,
            start,
            session.date,
            budget,
            require=require,
            # 和 `stale_vendor` 的宽限**同一个布尔值**（M14）：「当天日线还在成形」与
            # 「当天日线还没来」是同一件事的两个样子，宽限的边界不该是两条。
            provisional_day=session.date if vendor_grace else None,
        )
    except (BudgetExceeded, RetryAfterTooLong) as exc:
        # §7.3.1 对这两件事的处置都是 **partial**，不是 failed：
        # 「超出即中止并记 partial」「放弃这一跑记 partial」。
        # 记 failed 会让它看起来像代码坏了，而它其实是一次礼让。
        report.escalate("partial")
        report.note(f"抓取中止：{exc}")
        conn.rollback()
        return report
    if outcome.degraded:
        report.escalate("partial")
        report.note(f"整窗降级到 Stooq：{', '.join(outcome.degraded)}")
    if outcome.missing:
        report.escalate("partial")
        report.note(f"两个源都没拿到：{', '.join(outcome.missing)}")
    if outcome.half_bars:
        # 不升级状态：在这一跑看来它们只是「日线还没给出」，下面由分钟线补临时值。
        report.note(
            f"{session.date} 的日线还在成形、未过闸门 4，先丢掉这一根、改用分钟线："
            + ", ".join(outcome.half_bars)
        )
    if outcome.issues:
        report.escalate("partial")
        report.note("脏数据：" + "；".join(str(i) for i in outcome.issues[:5]))
    if outcome.rejected:
        # §7.2 闸门 4 的最后一句：「违反 → 该标的 partial，**不写毒数据**」。
        # fetch_window 已经把它们从 frame 里剔除了；这里只是把原因记下来。
        report.escalate("partial")
        diffs = ", ".join(
            f"{s}={outcome.cross_source_max_diff.get(s, float('nan')):.1%}"
            for s in outcome.rejected
        )
        report.note(f"跨源比对未通过、已剔除：{diffs}")

    prices = restrict_to_sessions(outcome.frame, sessions)
    if prices.empty:
        # **这里是唯一一次「一行都没有」的检查，而这一点是有意的。**
        #
        # 闸门 3 之后曾经还有第二次同样的检查，因为那时落后标的会被
        # 整窗过滤掉、`prices` 可能在闸门 3 之后才变空。现在闸门 3 不再丢
        # 任何行（见下面那段），于是第二次检查成了死代码 —— mypy --strict
        # 当场指出 unreachable，删掉比留一段永不执行的「保护」诚实。
        #
        # 它要防的东西仍然由这一次挡住：供应商全线故障时若让 T2 照常执行，
        # `replace_strength` 会先 `delete from strength_daily where date = ?`
        # 再插 0 行 —— **当天的榜单被静默删掉**，
        # 而 §7.2 承诺的是「重跑、补跑…结果都一样」。
        report.status = "failed"
        report.note("窗口内没有任何价格行")
        conn.rollback()
        return report

    # 3b. 临时与定稿（docs/provisional-close.md）
    try:
        prices = _settle_prices(
            prices,
            outcome,
            pending,
            reuse,
            session,
            {s.date for s in sessions},
            now_et,
            symbols,
            cfg,
            budget,
            report,
        )
    except (BudgetExceeded, RetryAfterTooLong) as exc:
        report.escalate("partial")
        report.note(f"分钟线抓取中止：{exc}")
        conn.rollback()
        return report

    # 4. 闸门 3：**逐标的**最新 bar 日期 == 当日 session
    latest = {str(sym): max(g["date"]) for sym, g in prices.groupby("symbol", sort=False)}
    lagging = stale_symbols({s: latest.get(s) for s in symbols}, session.date)
    if len(lagging) == len(symbols):
        # **「供应商全线故障」的另一半。**
        #
        # 删掉闸门 3 之后那次 `prices.empty` 检查时，我以为它只覆盖
        # 「一行都没有」—— 那一半确实仍由上面的检查挡着。但它还覆盖着
        # **所有标的都返回了陈旧 bar** 这一半：过滤之后 prices 会变空，
        # 旧代码在那里 return，一个字都不写。现在不过滤了，prices 非空，
        # 于是会一路走到底：
        #
        #   16 行全 NULL 的 metrics 写进 session.date
        #     → 前端的 asOf 前进到今天 → 榜单查出 0 行而 ranks.ok 为真
        #     → **HTTP 200、「数据截至 今天」、整页空白**（不是白屏，是看起来没事）
        #   compute_strength 对那天返回 []
        #     → replace_strength 无条件 delete 再插 0 行
        #     → **那天已发布的榜单被删空**，而重跑时窗口已右移，再也不会被重排
        #
        # 判据从 `prices.empty` 换成「是不是全员落后」—— 那才是这一半的本名。
        report.escalate("stale_vendor")
        report.vendor_retry_pending = vendor_grace
        report.note(
            f"全部 {len(symbols)} 只标的的最新 bar 都落后于 {session.date}，"
            "跳过写入（不动已有数据）" + _grace_note(cfg, report.vendor_retry_pending)
        )
        conn.rollback()
        return report
    if lagging:
        bench = cfg.universe.benchmark
        # **这一支同样要宽限 —— 而且不只是基准。** 结算不是 17 只同时翻的：
        # `fetch.py` 丢掉 `adj_close` 为 NaN 的半根 bar，于是「16 只已结算、
        # 基准还没有」与它的镜像「基准已结算、某只还没有」都是结算过程中
        # 最正常的中间态。新排期下多数情形的第一跑落在 22:00 ET，正好卡在
        # 放行与结算之间；只给基准装宽限的话，M12 要消灭的那种每天都响的
        # 噪音会从非基准那一侧原样漏回来（闸门 A 第 5 轮 S1）。
        #
        # 截止之前：任何一只落后都是「在等供应商」→ `stale_vendor` + 宽限。
        # 截止之后：基准落后仍是 `stale_vendor`（exit 1）；
        # 只有非基准落后则是 `partial` —— 其余照常入库，照样告警。
        waiting = bench in lagging or vendor_grace
        # 已经是 partial 的话不要被覆盖回去（消息要留全）。
        report.escalate("stale_vendor" if waiting else "partial")
        if waiting:
            report.vendor_retry_pending = vendor_grace
        # **消息和退出码必须出自同一个布尔值。** 各写各的条件，变异测试里
        # 当场出现过「日志写着不告警、exit_code 却是 1」——
        # 一条说反的日志比没有日志更费事。
        report.note(
            f"bar 落后：{', '.join(lagging)}"
            + (_grace_note(cfg, report.vendor_retry_pending) if waiting else "")
        )
        # **只是尾部缺了一根，不是整窗都不可信 —— 所以这里什么都不丢。**
        #
        # 曾经这里是 `prices = prices[~prices["symbol"].isin(lagging)]`，
        # 把落后标的的**整个窗口**丢掉，而下面只用 `_null_rows` 补回
        # `session.date` 那**一行**。于是 compute_metrics 对它一行都不产出，
        # compute_strength 直接把它排除出 scores（不是给末位，是不进榜），
        # 而 replace_strength 是按日 delete+insert ——
        # 一次日历修复会把 rerank 窗口左移几百天，于是那几百天的榜单
        # **每一天**都被重写成「没有这个标的」，其余名次集体上移。
        # 修复跑结束后 rerank 窗口缩回滚动 400 根，比它更老的那些天
        # **再也不会被重排**，错名次就是最终状态 ——
        # 而 days_in_top_n / rank_delta_1d 正是从这些行导出的。
        #
        # 闸门 3 判的是**新鲜度**，不是可信度：历史那些 bar 本来就是对的。
        # 要挡住的只有「拿昨天那行当最新行」，而 `_null_rows` 已经在
        # session.date 上补了一行全 NULL，它自然成为最新行。
        #
        # 也不会和 interior_gaps 重复报：那边的 expected 上界是标的自己的
        # max(have)，尾部缺失不算空洞。

    # 闸门 3 的另一半：窗口**中间**的空洞。
    #
    # 上面只比了最新一根。一个内部空洞（某天限流、薄票、供应商单日故障）
    # 会完整地过掉闸门，而后果是安静的 —— 收益样本被悄悄缩短，
    # alpha/beta 按日期对齐会丢掉空洞两侧那两天，却仍可能满足 min_obs
    # 并给出一个看起来完全合理的数。
    if not prices.empty:
        bars = {str(sym): list(g["date"]) for sym, g in prices.groupby("symbol", sort=False)}
        window_dates = [s.date for s in sessions if start <= s.date <= session.date]
        gaps = interior_gaps(bars, window_dates)
        if gaps:
            report.escalate("partial")
            report.note(
                "窗口内有空洞：" + ", ".join(f"{s}缺{n}根" for s, n in sorted(gaps.items()))
            )

    # 4b. 事件（§3.5）。**失败不得惊动主管道** —— 见下面的 ok_events_stale。
    try:
        events_by_symbol, events_ok = _refresh_events(conn, cfg, symbols, session.date, budget)
    except (BudgetExceeded, RetryAfterTooLong) as exc:
        # 全局护栏，不是「事件失败」。§7.3.1 对这两种的处置是
        # **放弃这一跑**并记 partial —— 和价格阶段完全一样。
        #
        # 初版在这里 `events_by_symbol = {}` 然后继续跑完：那会把**每一个**
        # 标的最新行的八个事件列写成 NULL，包括那些库里本来就有、
        # 而且完全有效的事件 —— 用一次限流换掉了一批好数据。
        # 「中止」和「把事件清空之后照常发布」不是一回事。
        conn.rollback()
        report.escalate("partial")
        report.note(f"事件阶段中止（预算/限流），本跑不写入：{exc}")
        return report
    if not events_ok:
        report.escalate("ok_events_stale")
        # §3.5(4) 的原文：「核心价格与四个核心指标照常写入，**事件列写 NULL**」。
        #
        # **不能把库里的旧事件再发布一遍。** 抓取失败的时候，库里那条
        # 「下一次财报」恰恰最可能是已经被改期、已经作废的那一条 ——
        # 而改期正是我们每周要去抓一次的全部理由。
        # 拿它算出来的倒计时会走向一个不存在的日子，到期后翻成
        # 「财报后 1 天」，**播报一场从未发生的财报**（§3.5(1)）。
        #
        # 而 §9.3.2 那条「倒计时必须与 symbol_events 一致」抓不到它：
        # 它比的正是同一条陈旧的行，于是完全自洽。
        events_by_symbol = {}
        report.note("事件抓取失败：核心指标照常写入，事件列写 NULL（§3.5(4)）")

    # 5. 计算（三层一起，§3.0 规则 2）
    ordinal_by_date = {s.date: s.ordinal for s in sessions}
    windows = build_windows(prices, ordinal_by_date)
    metrics = compute_metrics(
        cfg, windows, event_distances=events_by_symbol, latest_date=session.date
    )
    # §7.2 闸门 3 的原话是「该标的**指标写 NULL**」—— 不是「不写」。
    # 不写的话，昨天那一行会成为这个标的的最新行，而它带着昨天的
    # alpha/beta **和八个事件列**；于是 §3.5(3) 的「历史行事件列必须全为 NULL」
    # 那条不变式会在任何一个标的落后的当天变红。
    # 落后的与被剔除的，都要有一行**全 NULL** 的最新行 ——
    # 否则昨天那行会成为它们的最新行，带着昨天的 alpha/beta 与八个事件列。
    metrics += _null_rows(sorted({*lagging, *outcome.rejected}), session.date, cfg)
    # 预热区只用于**计算**，不写库 —— 它自己的预热是不足的，
    # 写回去会把更早那些本来正确的行覆盖成冷启动值。
    metrics = [r for r in metrics if r["date"] >= write_from]
    pool = {s.symbol: s.type for s in cfg.universe.symbols}
    # **整个窗口都要重排，不是只排当天。**
    #
    # §3.0 规则 2 的那张表写得很直白：价格层、指标层、榜单层**三层一起**，
    # 范围相同 ——「`strength_daily` | 同样日期范围，按日期删+插，全池重排」。
    #
    # 只排当天时：一次除息会让供应商追溯改写全部历史复权因子，于是历史
    # `mom_20` 变了，而 `strength_daily` 还留着旧名次、旧 top-N 成员，
    # 以及由它们派生的 `days_in_top_n`。代码甚至**检测到了**因子变化，
    # 却只是记了一笔 —— 那正是「探测器响了但没人动手」。
    rerank_days = [s.date for s in sessions if write_from <= s.date <= session.date]
    # **横截面要完整，否则重排等于把缺席者从历史里抹掉。** 见 _carried_scores。
    computed = {(r["symbol"], r["date"]) for r in metrics}
    carried = [
        r
        for r in _carried_scores(conn, symbols, write_from, session.date, cfg.strength.score_metric)
        if (r["symbol"], r["date"]) not in computed
    ]
    if carried:
        report.note(f"排名时从库里补回 {len(carried)} 个本跑未算出的横截面格子")
    rank_input = [*metrics, *carried]
    strength_by_day = {d: compute_strength(cfg, rank_input, day=d, pool=pool) for d in rerank_days}

    # 6. T2：一个原子单元
    existing = _existing_prices(conn, symbols, start, session.date)
    price_rows = prices.to_dict("records")
    d = diff_prices(price_rows, existing)  # type: ignore[arg-type]
    if d.factor_changed:
        report.note(f"复权因子变化：{', '.join(d.factor_changed)}（§3.0 规则 2）")

    with data_transaction(conn):
        # trading_sessions 是 T2 所写指标的**输入**，它属于同一个原子单元。
        write_sessions(conn, sessions)
        # 日历里消失的历史日，它的榜单行会变成**孤儿**：
        # 基表里还在（于是 §9.3.2 的「每个 strength_daily.date 都必须在
        # trading_sessions 里存在」会变红），而 v_strength_enriched 的
        # INNER join 里已经没有它 —— 一行公开的、永远对不上的历史数据。
        # 价格行按 §9.1.4 第 3 条第 2 步可以留着不管（计算侧已按 sessions 过滤），
        # 但榜单行必须删。
        for gone in revision.removed_historical:
            replace_strength(conn, gone, [])
        write_symbols(conn, symbol_rows(cfg))
        report.rows_prices = upsert_prices(conn, list(d.changed))
        report.rows_metrics = upsert_metrics(conn, metrics)
        blanked: list[date] = []
        for day, rows in strength_by_day.items():
            if not rows:
                # `replace_strength` 是**无条件** delete 再插，所以拿 [] 调它
                # 等于「删掉这一天已发布的榜单」。算不出横截面时该做的是
                # **不动它**，而不是把它清空 —— §7.2 承诺「重跑、补跑…结果都一样」，
                # 而「这一跑算不出来」不是「这一天本来就没有名次」。
                # （预热区那些天本来就没有行，跳过它们是无操作。）
                blanked.append(day)
                continue
            replace_strength(conn, day, rows)
        if blanked:
            # **只有意外的那部分才该告警**（见 `_structural_blanks`）。
            warm = _structural_blanks(sessions, start, cfg)
            structural = [d for d in blanked if warm is not None and d in warm]
            unexpected = [d for d in blanked if warm is None or d not in warm]
            if structural:
                report.note(
                    f"窗口最左端 {len(structural)} 天按定义排不出横截面"
                    f"（排序分 {cfg.strength.score_metric} 的 min_bars 闸门），已跳过"
                )
            if unexpected:
                report.escalate("partial")
                report.note(
                    f"{len(unexpected)} 天算不出横截面，已跳过而非清空："
                    f"{unexpected[0]}…{unexpected[-1]}"
                )

    report.note(
        f"价格 {report.rows_prices} 行（{d.unchanged} 行未变）、指标 {report.rows_metrics} 行"
    )
    report.note(f"请求 {budget.used}/{cfg.app.max_requests_per_run}")

    # 写完了才重验证 —— 页面在管道写完几秒内更新，
    # 而不是「什么都没发生之后一小时」。
    revalidate_site(report)
    return report


def main(argv: list[str] | None = None) -> int:
    dsn = os.environ.get("MARKME_DB_URL")
    if not dsn:
        sys.stderr.write("缺少 MARKME_DB_URL\n")
        return 1
    args = argv if argv is not None else sys.argv[1:]
    force = "--force" in args
    backfill = "--backfill" in args

    cfg = load_config()
    now = datetime.now(tz=ET)
    with connect(dsn) as conn:
        # **runs.session_date 必须和数据用的是同一天。**
        # 先用 now.date() 开 run、再让 run_once 自己去挑 session，两者在
        # 任何 --force / 周末 dispatch（以及每一次 backfill）下都会分叉，
        # 而 _already_done 查的是后者 —— 它去找的那一行不是 start_run 写的那行。
        run_id = start_run(conn, now.date(), os.environ.get("GITHUB_SHA"))
        try:
            report = run_once(conn, cfg, now=now, force=force, backfill=backfill)
        except Exception as exc:
            conn.rollback()
            finish_run(conn, run_id, "failed", message=f"{type(exc).__name__}: {exc}")
            sys.stderr.write(f"failed: {exc}\n")
            return 1
        finish_run(
            conn,
            run_id,
            report.status,
            session_date=report.session_date,
            rows_prices=report.rows_prices,
            rows_metrics=report.rows_metrics,
            message=report.message,
        )
        sys.stdout.write(f"{report.status}: {report.message}\n")
        return report.exit_code


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
