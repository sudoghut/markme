-- 收益分布的不变式（docs/add-return-distribution.md §8，M18）。
--
-- **为什么单独一个文件**：迁移 0005 执行之前，这些断言会因为表不存在而「执行失败」，
-- 而 invariants.sql 由 keepalive 每天连库跑 —— 放进去会让主不变式在上线前天天红。
-- 所以它们由 distribution workflow 自己跑（`python -m pipeline.check_invariants --file distribution`）。
-- **始终不并进 invariants.sql**（免得主文件任何一条变红都连带分布 workflow 变红）；上线那个 PR（§9 步骤 3）
-- 让 keepalive 也跑这个文件，并把新表与视图加进授权矩阵（含 writer 无 DELETE 的否定式断言）。
--
-- 格式与 invariants.sql 相同：每条以 `-- name:` 开头，**必须返回 0 行**。

-- name: distribution_daily 每行的分位数必须单调不减
select symbol || ' ' || date::text || ' h=' || horizon as violation
from distribution_daily
where status = 'ok'
  and not (q025 <= q05 and q05 <= q10 and q10 <= q25 and q25 <= q50
           and q50 <= q75 and q75 <= q90 and q90 <= q95 and q95 <= q975);

-- name: distribution_daily 的 ok 行必须全部有限，概率在 [0, 1] 内，sigma 为正
--
-- 表上的 CHECK 管住了「ok ⇔ 非空」，但 double precision 允许 'NaN' 与 'Infinity'，
-- 而 Postgres 里 NaN 比任何数都大：q975 = NaN 时单调性那条照样通过 —— 这一条显式查 NaN 与无穷。
select symbol || ' ' || date::text || ' h=' || horizon as violation
from distribution_daily
where status = 'ok'
  and (q025 in ('NaN', 'Infinity', '-Infinity') or q975 in ('NaN', 'Infinity', '-Infinity')
       or q50 in ('NaN', 'Infinity', '-Infinity')
       or sigma in ('NaN', 'Infinity') or sigma <= 0
       or p_touch_up5 not between 0 and 1 or p_touch_up10 not between 0 and 1
       or p_touch_dn5 not between 0 and 1 or p_touch_dn10 not between 0 and 1
       or p_touch_up5 = 'NaN' or p_touch_up10 = 'NaN'
       or p_touch_dn5 = 'NaN' or p_touch_dn10 = 'NaN');

-- name: 同一天的分布只能有一个 spec_hash，且每个 (symbol, date) 恰有 30 行
select 'date ' || date::text || ' 有 ' || count(distinct spec_hash) || ' 个 spec_hash' as violation
from distribution_daily group by date having count(distinct spec_hash) > 1
union all
select symbol || ' ' || date::text || ' 只有 ' || count(*) || ' 行'
from distribution_daily group by symbol, date having count(*) <> 30;

-- name: 最新分布日的 ok 行必须与 prices_daily 同日的定稿 close 对得上
--
-- §2.4 规则 3 的事后核对：分布用的是页面上那个定稿收盘价。相对容差 1e-6，
-- 与管道一致（两边都是 numeric(14,4)，正常情况下应当完全相等）。
-- prices_daily 那一行不存在、close 为 NULL 或仍是临时值，都算违规。
with latest as (select max(date) as d from distribution_daily)
select dd.symbol || ' ' || dd.date::text || ' close_used=' || dd.close_used
         || ' prices=' || coalesce(p.close::text, 'NULL')
         || coalesce(' preliminary=' || p.preliminary::text, '') as violation
from distribution_daily dd
join latest on dd.date = latest.d
left join prices_daily p on p.symbol = dd.symbol and p.date = dd.date
where dd.status = 'ok' and dd.horizon = 1
  and (p.close is null or p.preliminary
       or abs(dd.close_used - p.close) > 0.0001 + 1e-6 * p.close);

-- name: 分布管道不得静默停摆 —— 有定稿价格的日子之后 1 个交易日内必须有分布
--
-- 守卫挂在 prices_daily 上（「有全员定稿的价格日却没有分布」），**不挂在被检查的表自己身上**：
-- invariants.sql 的「管道不得静默停摆」记过这个教训 —— 守卫挂在自己身上，表一空，断言就闭嘴。
-- 「全员定稿的价格日」：那一天没有任何临时行。取倒数第二个这样的日子，给当晚那一跑留 1 个交易日。
with final_days as (
  -- 只看启用标的（同 §2.4 规则 1）：停用标的残留的临时行不该让守卫滞后。
  select p.date from prices_daily p join symbols s on s.symbol = p.symbol and s.enabled
  group by p.date having not bool_or(p.preliminary)
),
target as (
  select date as d from final_days order by date desc offset 1 limit 1
)
select '全员定稿日 ' || target.d::text || ' 之后仍没有分布（最新分布 '
         || coalesce((select max(date) from distribution_daily)::text, '无') || '）' as violation
from target
where not exists (select 1 from distribution_daily where date >= target.d);

-- name: 最新分布日的启用标的不得有可重试状态的行，也不得完全没有行
--
-- 全失败的那一天必须有人看到：行存在不等于分布存在。可重试状态（§2.2）下一跑会重算，
-- 这条在重算成功之前一直红；一直红就说明数据源出了需要人处理的问题。
-- 只看启用标的：停用的标的不再重算，它的旧行不该让这条一直红。
with latest as (select max(date) as d from distribution_daily)
select dd.symbol || ' ' || dd.date::text || ' ' || dd.status as violation
from distribution_daily dd
join latest on dd.date = latest.d
join symbols s on s.symbol = dd.symbol and s.enabled
where dd.horizon = 1
  and dd.status not in ('ok', 'insufficient_history')
union all
select s.symbol || ' 在最新分布日 ' || latest.d::text || ' 没有行'
from symbols s cross join latest
where s.enabled and latest.d is not null
  and not exists (select 1 from distribution_daily dd where dd.symbol = s.symbol and dd.date = latest.d);
