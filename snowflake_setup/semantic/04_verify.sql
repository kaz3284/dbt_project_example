-- =============================================================================
-- 権限のガードレールが効いているかを確かめる（設定を変えたあとに、1 文ずつ流す）
--
-- エラーになるべき問い合わせを含むので、まとめて流さない。
-- =============================================================================

-- 1. 本番の semantic view を DBT_DEPLOY が所有していること（owner 列）
use role sysadmin;
show semantic views in schema trial_db.analytics;
show grants on semantic view trial_db.analytics.sv_sales;   -- SECURE_LEVEL_0 の SELECT があること

-- 2. 人のロールでは本番に semantic view を作れないこと
--    ✗ Insufficient privileges になるのが正しい（Semantic Studio から本番に Deploy しても同じエラーになる）
use role developer;
create or replace semantic view trial_db.analytics.sv_guardrail_check
    tables (orders as trial_db.analytics.fct_orders primary key (order_key))
    metrics (orders.order_count as count(orders.order_key));

-- 3. サンドボックスには作れること
create or replace semantic view trial_db.semantic_sandbox.sv_guardrail_check
    tables (orders as trial_db.analytics.fct_orders primary key (order_key))
    metrics (orders.order_count as count(orders.order_key));
select * from semantic_view(trial_db.semantic_sandbox.sv_guardrail_check metrics orders.order_count);
drop semantic view trial_db.semantic_sandbox.sv_guardrail_check;

-- 4. 分析者のロールで本番の semantic view を問い合わせられること。顧客名はハッシュ値で見える
use role secure_level_0;
use warehouse developer_wh;
select * from semantic_view(trial_db.analytics.sv_sales metrics orders.net_sales dimensions customers.region);
select * from semantic_view(trial_db.analytics.sv_sales metrics orders.order_count dimensions customers.customer_name) limit 5;

-- 5. デプロイ台帳に CD の記録が残っていること
use role sysadmin;
select semantic_view, deployed_at, deployed_by, deployed_role, git_sha, run_url, definition_hash
from trial_db.semantic_view_ops.semantic_view_deployments
order by deployed_at desc
limit 10;
