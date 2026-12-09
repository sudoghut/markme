-- 0005: 收益分布（docs/add-return-distribution.md §8，M18）
--
-- 一张表 + 一个视图：
--   distribution_daily      每个 (标的, 计算日 D, 期限 h) 一行：9 个分位数、σ、四个触及概率、
--                           对账用的 close_used、模型钥匙 spec_hash、状态
--   v_distribution_latest   前端读的打包视图：最新的 D，每个标的一行（§7 的 payload 预算）
--
-- **对旧代码是纯增量的**：不改任何已有的表、列、函数或约束。
--
-- ┌─ 部署顺序 ──────────────────────────────────────────────────────────────┐
-- │ 与 0004 不同，**代码可以先于本迁移合并**：                               │
-- │  · distribution workflow 由仓库变量 DISTRIBUTION_ENABLED 守着，迁移前不跑；│
-- │  · 这张表的不变式在单独的 supabase/invariants_distribution.sql 里，      │
-- │    只由 distribution workflow 跑，keepalive 不碰，所以迁移前不会变红；   │
-- │  · 前端由 config/distribution.yaml 的 enabled 守着（M19）。              │
-- │ 上线：① 本文件 → ② 设变量、手动触发一次 workflow → ③ enabled 改 true。   │
-- │ 回滚：先把变量与 enabled 设回 false、撤代码，再跑 0005_rollback.sql。     │
-- └────────────────────────────────────────────────────────────────────────┘
--
-- 本文件**不是幂等的**（没有 if not exists）：重复执行会在事务里报错并整体回滚，
-- 是安全的失败。执行者是 postgres（与 0001 相同），不含 create role。

begin;

-- ---------------------------------------------------------------------------
-- 1. 表
-- ---------------------------------------------------------------------------

-- 分位数是**对数收益**（ln(C*[D+h] / C*[D])），不是百分数：前端统一用 exp(q) − 1 换成
-- 简单收益再印（§2.1）。存对数是因为它对称、可加，换算只在展示那一步做一次。
create table distribution_daily (
  symbol       text not null references symbols(symbol),
  date         date not null,
  horizon      smallint not null check (horizon between 1 and 30),
  q025         double precision,
  q05          double precision,
  q10          double precision,
  q25          double precision,
  q50          double precision,
  q75          double precision,
  q90          double precision,
  q95          double precision,
  q975         double precision,
  sigma        double precision check (sigma > 0),
  p_touch_up5  double precision check (p_touch_up5  between 0 and 1),
  p_touch_up10 double precision check (p_touch_up10 between 0 and 1),
  p_touch_dn5  double precision check (p_touch_dn5  between 0 and 1),
  p_touch_dn10 double precision check (p_touch_dn10 between 0 and 1),
  -- D 日的原始收盘价（与 prices_daily.close 同精度），invariants_distribution.sql 用它事后对账。
  close_used   numeric(14,4) check (close_used > 0),
  spec_hash    text not null check (spec_hash ~ '^[0-9a-f]{64}$'),
  status       text not null check (status in ('ok', 'insufficient_history', 'missing_session',
                                                'missing_ohlc', 'bad_bar', 'source_mismatch',
                                                'fetch_failed', 'fit_failed')),
  computed_at  timestamptz not null default now(),
  primary key (symbol, date, horizon),
  -- ok ⇔ 全部数值齐全；非 ok ⇔ 数值全空。不变式里还有一条从数据侧复核（含单调性）。
  constraint distribution_ok_ck check (
    (status = 'ok') = (q025 is not null and q05 is not null and q10 is not null and q25 is not null
                       and q50 is not null and q75 is not null and q90 is not null
                       and q95 is not null and q975 is not null and sigma is not null
                       and p_touch_up5 is not null and p_touch_up10 is not null
                       and p_touch_dn5 is not null and p_touch_dn10 is not null)
  ),
  constraint distribution_empty_ck check (
    status = 'ok' or (q025 is null and q05 is null and q10 is null and q25 is null and q50 is null
                      and q75 is null and q90 is null and q95 is null and q975 is null
                      and sigma is null and p_touch_up5 is null and p_touch_up10 is null
                      and p_touch_dn5 is null and p_touch_dn10 is null)
  )
);
create index distribution_daily_date_idx on distribution_daily (date);

-- computed_at 每次 upsert 都要更新：它说的是「这一行是什么时候算的」。
-- 用 0001 的 touch_computed_at，**不是** touch_updated_at（这张表没有 updated_at 列，
-- 用错会让第一次 upsert 就失败；0001 对 metrics_daily 记过同一个坑）。
create trigger t_distribution_touch before update on distribution_daily
  for each row execute function touch_computed_at();

-- ---------------------------------------------------------------------------
-- 2. 前端读的视图：最新的 D，每个标的一行，数组按期限 1..30 排好、取 4 位小数
-- ---------------------------------------------------------------------------
-- 画图只要 6 个分位数（q025 q10 q25 q75 q90 q975）；表格列另外要 10 日的全部 9 个与触及概率，
-- 由前端按 config/distribution.yaml 的 table_horizon 从数组里取，所以这里不写死 10。
-- security_invoker：视图按**调用者**的权限读底表（0001 §9.3.1 的同一条理由）。
create view v_distribution_latest with (security_invoker = true) as
with latest as (select max(date) as d from distribution_daily)
select dd.symbol,
       dd.date,
       array_agg(dd.status order by dd.horizon)                   as status,
       array_agg(round(dd.q025::numeric, 4) order by dd.horizon)  as q025,
       array_agg(round(dd.q10::numeric, 4)  order by dd.horizon)  as q10,
       array_agg(round(dd.q25::numeric, 4)  order by dd.horizon)  as q25,
       array_agg(round(dd.q75::numeric, 4)  order by dd.horizon)  as q75,
       array_agg(round(dd.q90::numeric, 4)  order by dd.horizon)  as q90,
       array_agg(round(dd.q975::numeric, 4) order by dd.horizon)  as q975,
       -- 10 日（config/distribution.yaml 的 table_horizon）的标量；改 table_horizon 要跟一个迁移。
       max(round(dd.q05::numeric, 4))          filter (where dd.horizon = 10) as q05_10,
       max(round(dd.q50::numeric, 4))          filter (where dd.horizon = 10) as q50_10,
       max(round(dd.q95::numeric, 4))          filter (where dd.horizon = 10) as q95_10,
       max(round(dd.p_touch_up5::numeric, 4))  filter (where dd.horizon = 10) as p_touch_up5_10,
       max(round(dd.p_touch_up10::numeric, 4)) filter (where dd.horizon = 10) as p_touch_up10_10,
       max(round(dd.p_touch_dn5::numeric, 4))  filter (where dd.horizon = 10) as p_touch_dn5_10,
       max(round(dd.p_touch_dn10::numeric, 4)) filter (where dd.horizon = 10) as p_touch_dn10_10,
       min(dd.close_used)                                          as close_used,
       min(dd.spec_hash)                                           as spec_hash
from distribution_daily dd, latest
where dd.date = latest.d
group by dd.symbol, dd.date;

-- ---------------------------------------------------------------------------
-- 3. 访问控制：与 0001 §4 / §5 同一套 —— GRANT 与 RLS 是两道
-- ---------------------------------------------------------------------------
revoke all on distribution_daily, v_distribution_latest from anon, authenticated;
grant select on distribution_daily, v_distribution_latest to anon;

alter table distribution_daily enable row level security;
create policy "public read" on distribution_daily for select to anon using (true);

-- 写入角色：整日 upsert，**不给 DELETE**（每一跑都写 D 日的全部行，upsert 就能整日覆盖）。
grant select, insert, update on distribution_daily to pipeline_writer;
grant select on v_distribution_latest to pipeline_writer;
create policy "writer sel" on distribution_daily for select to pipeline_writer using (true);
create policy "writer ins" on distribution_daily for insert to pipeline_writer with check (true);
create policy "writer upd" on distribution_daily for update to pipeline_writer using (true);

notify pgrst, 'reload schema';

commit;
