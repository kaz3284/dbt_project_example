-- =============================================================================
-- semantic view を CI/CD で運用するためのロールとスキーマ（初回だけ。再実行できる）
--
--   TRIAL_DB.ANALYTICS          本番。CD のロール（DBT_DEPLOY）が所有し、人は読むだけ
--   TRIAL_DB.PR_<番号>          PR ごと。CI のロール（DBT_CI）が作り、PR を閉じたら消す
--   TRIAL_DB.SEMANTIC_SANDBOX   人が Semantic Studio で試す場所。DEVELOPER が semantic view を作れる
--   TRIAL_DB.SEMANTIC_VIEW_OPS  デプロイ台帳。CD のロール（DBT_DEPLOY）だけが書き込む
--
-- 本番の semantic view は DBT_DEPLOY が所有する。Semantic Studio の Deploy は既存の semantic view を置き換え、
-- 置き換えにはスキーマの CREATE SEMANTIC VIEW が要る（CREATE OR ALTER なら semantic view の OWNERSHIP も要る）。
-- 人のロール（DEVELOPER）には本番のスキーマの CREATE SEMANTIC VIEW を付けないので、本番に Deploy できない。
-- 画面で試すのはサンドボックスで行い、直したものは scripts/semantic_view/pull.py で dbt のモデルに書き戻す。
--
-- CI と CD でロール（とユーザー）を分けるのは、PR のブランチのコードを動かす CI から本番を変えられないようにするため。
--
-- 前提: snowflake_setup/init/・roles/・tags/ を流してあること
-- 実行: USERADMIN・SYSADMIN・SECURITYADMIN を使う（ACCOUNTADMIN を持つ人が流す）
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 1. ロール
-- ---------------------------------------------------------------------------
use role useradmin;

create role if not exists DBT_CI comment = 'PR ごとのスキーマに dbt で作って確かめる（GitHub Actions の CI）。本番には書き込めない';
create role if not exists DBT_DEPLOY comment = '本番のスキーマに dbt で作る（GitHub Actions の CD）。本番の semantic view を所有する';

use role securityadmin;

-- SYSADMIN の下に置き、作られたものを管理者が管理できるようにする
grant role DBT_CI to role sysadmin;
grant role DBT_DEPLOY to role sysadmin;

-- マスキングのクリアランス（roles/01_create_masking_clearance_roles.sql）
--
-- DBT_DEPLOY は本番の marts を平文から作るので、dbt を動かす DEVELOPER と同じ SECURE_LEVEL_2 を持つ。
-- 持たないと、タグを付けた dim_customers から作る fct_orders に、ハッシュ化された顧客名が入ってしまう。
--
-- DBT_CI は SECURE_LEVEL_0（マスクされた値だけを読める）にとどめる。CI は PR のブランチのコードを動かし、
-- AI が作った SQL の結果や失敗の理由が GitHub Actions のログに残るため、平文の個人情報を読ませない。
-- PR のスキーマの fct_orders の顧客名はハッシュ値になるが、テストと評価は件数・金額で比べるので困らない。
-- SECURE_LEVEL_0 の SELECT で、ドリフトの検知に使う本番の semantic view と台帳も読める
grant role SECURE_LEVEL_0 to role DBT_CI;
grant role SECURE_LEVEL_2 to role DBT_DEPLOY;

grant usage on warehouse developer_wh to role DBT_CI;
grant usage on warehouse developer_wh to role DBT_DEPLOY;

grant usage on database trial_db to role DBT_CI;
grant usage on database trial_db to role DBT_DEPLOY;
-- CI は PR ごとのスキーマを作る（作ったスキーマは DBT_CI が所有する）
grant create schema on database trial_db to role DBT_CI;

-- dbt の post-hook（apply_tag_setting）がマスキングのタグを列に付ける
grant usage on schema trial_db.tags to role DBT_CI;
grant usage on schema trial_db.tags to role DBT_DEPLOY;
grant apply on tag trial_db.tags.masking_policy_security_level_1 to role DBT_CI;
grant apply on tag trial_db.tags.masking_policy_security_level_2 to role DBT_CI;
grant apply on tag trial_db.tags.masking_policy_security_level_1 to role DBT_DEPLOY;
grant apply on tag trial_db.tags.masking_policy_security_level_2 to role DBT_DEPLOY;

-- TPC-H のサンプルデータ（dbt の source）を読む。PUBLIC に付いていれば要らない
-- grant imported privileges on database snowflake_sample_data to role DBT_CI;
-- grant imported privileges on database snowflake_sample_data to role DBT_DEPLOY;

-- CI の評価（scripts/semantic_view/evaluate.py）が Cortex Analyst を使う。
-- SNOWFLAKE.CORTEX_USER は既定で PUBLIC に付いている。PUBLIC から外しているときだけ要る
-- grant database role snowflake.cortex_user to role DBT_CI;

-- ---------------------------------------------------------------------------
-- 2. スキーマ
-- ---------------------------------------------------------------------------
use role sysadmin;

create schema if not exists trial_db.analytics
    comment = '本番。GitHub Actions の CD（DBT_DEPLOY）だけが書き込む。semantic view を直すときは SEMANTIC_SANDBOX で試して PR を出す';
create schema if not exists trial_db.semantic_view_ops
    comment = 'semantic view のデプロイ台帳。GitHub Actions の CD（DBT_DEPLOY）だけが書き込む';
create schema if not exists trial_db.semantic_sandbox
    comment = 'Semantic Studio で試す場所。直したものは scripts/semantic_view/pull.py で dbt のモデルに書き戻して PR を出す';

use role securityadmin;

-- 本番と台帳は DBT_DEPLOY が所有する（既にある grant は引き継ぐ）
grant ownership on schema trial_db.analytics to role DBT_DEPLOY copy current grants;
grant ownership on schema trial_db.semantic_view_ops to role DBT_DEPLOY copy current grants;

-- サンドボックスでは、人が semantic view を作って試せる（本番の marts を参照する。データは複製しない）
grant usage on schema trial_db.semantic_sandbox to role DEVELOPER;
grant create semantic view on schema trial_db.semantic_sandbox to role DEVELOPER;

-- ---------------------------------------------------------------------------
-- 3. 本番の semantic view を読む権限
-- ---------------------------------------------------------------------------
-- dbt は実行のたびに create or replace で作り直し、個別の grant は消える（dbt 側で copy grants は使わない）。
-- 誰が読めるかをここ（コード）だけで決めるため、future grants で付ける。
-- Semantic Studio の Share で付けた grant も次のデプロイで消えるので、権限はここに足す。
--
-- SECURE_LEVEL_0 以上（SECURE_LEVEL_1 / 2、それを持つ DEVELOPER・DBT_CI・DBT_DEPLOY）が読める。
-- 顧客名などのマスキングは marts の列のポリシーが semantic view 経由の問い合わせにも効き、クリアランスの無いロールにはハッシュ値で見える。
-- CI のロールはこれで本番の定義を読み、ドリフトを確かめる（scripts/semantic_view/drift.py）。
-- marts のテーブルと台帳の SELECT は roles/01_create_masking_clearance_roles.sql の future grants で付いている
grant select on all semantic views in schema trial_db.analytics to role SECURE_LEVEL_0;
grant select on future semantic views in schema trial_db.analytics to role SECURE_LEVEL_0;
