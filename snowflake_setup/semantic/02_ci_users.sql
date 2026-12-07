-- =============================================================================
-- GitHub Actions が使うユーザー（初回だけ）
--
--   DBT_CI_USER      CI（PR）・ドリフトの検知・PR のスキーマの削除。
--                    GitHub のリポジトリの Variables（SNOWFLAKE_USER / SNOWFLAKE_ROLE）と Secrets（SNOWFLAKE_PRIVATE_KEY）に設定する
--   DBT_DEPLOY_USER  CD（本番）。
--                    GitHub の production 環境の Variables / Secrets に、同じ名前で設定する（リポジトリの値を上書きする）
--
-- - TYPE = SERVICE にする。パスワードでも Snowsight でもログインできず、キーペアでだけ入れる
-- - Cortex Analyst の REST API は、ユーザーの既定のロールとウェアハウスで動く。
--   CI の評価が PR のスキーマの semantic view を使えるよう、DEFAULT_ROLE と DEFAULT_WAREHOUSE を設定する
-- - 鍵はユーザーごとに別に作る（init/03_setup_keypair_auth.sql と同じ手順）。秘密鍵の PEM の中身をそのまま Secrets に入れる
--
-- 前提: 01_roles_and_schemas.sql を流してあること
-- =============================================================================

use role useradmin;

create user if not exists DBT_CI_USER
    type = service
    default_role = DBT_CI
    default_warehouse = DEVELOPER_WH
    default_namespace = TRIAL_DB
    comment = 'GitHub Actions の CI（PR ごとのスキーマ・評価・ドリフトの検知）';

create user if not exists DBT_DEPLOY_USER
    type = service
    default_role = DBT_DEPLOY
    default_warehouse = DEVELOPER_WH
    default_namespace = TRIAL_DB
    comment = 'GitHub Actions の CD（本番のスキーマへのデプロイ）';

use role securityadmin;

grant role DBT_CI to user DBT_CI_USER;
grant role DBT_DEPLOY to user DBT_DEPLOY_USER;

-- 公開鍵を登録する（-----BEGIN/END PUBLIC KEY----- の行を除いた本体）
alter user DBT_CI_USER set rsa_public_key = '<CI 用の公開鍵>';
alter user DBT_DEPLOY_USER set rsa_public_key = '<デプロイ用の公開鍵>';

-- 鍵を入れ替えるときは rsa_public_key_2 に新しい鍵を登録し、Secrets を差し替えてから古い鍵を消す
-- alter user DBT_CI_USER set rsa_public_key_2 = '<新しい公開鍵>';
-- alter user DBT_CI_USER unset rsa_public_key;
