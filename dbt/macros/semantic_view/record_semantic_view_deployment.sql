{% macro semantic_view_ledger_relation() %}
    {#- デプロイ台帳のテーブル。接続先のデータベースの、var('semantic_view_ledger_schema') のスキーマに置く -#}
    {{ return(target.database ~ '.' ~ var('semantic_view_ledger_schema', 'SEMANTIC_VIEW_OPS') ~ '.SEMANTIC_VIEW_DEPLOYMENTS') }}
{% endmacro %}


{% macro record_semantic_view_deployment() %}
{#
    semantic view を作った直後に、Snowflake が持っている定義（YAML）をデプロイ台帳に1行足す。
    dbt_project.yml の models/semantic/ の post-hook から呼ぶ。

    台帳を持つ理由:
      Semantic Studio の Deploy や SQL で semantic view が置き換えられても、dbt は次に実行するまで気づかない。
      CI/CD で作ったときの定義を残しておけば、いまの定義と突き合わせて「CI/CD の外で変わった」ことを見つけられる
      （scripts/semantic_view/drift.py）。

    記録するのは var('semantic_view_ledger_targets') の target（既定は prod）だけ。
    開発者の手元や PR のビルドで台帳が増えたり、台帳の権限が無くてビルドが落ちたりしないようにする。

    定義は dbt のモデルのファイルではなく SYSTEM$READ_YAML_FROM_SEMANTIC_VIEW で Snowflake から取る。
    drift.py も同じ関数で今の定義を取るので、書式の違いで差分が出ない。

    台帳のスキーマは snowflake_setup/semantic/01_roles_and_schemas.sql で作っておく
    （デプロイ用のロールにスキーマを作る権限を持たせないため、ここでは作らない）。
#}
{%- if execute and target.name in var('semantic_view_ledger_targets', ['prod']) -%}
    {%- set ledger = semantic_view_ledger_relation() -%}
    {%- set view_name = (this.database ~ '.' ~ this.schema ~ '.' ~ this.identifier) | upper -%}
    {%- set run_id = env_var('GITHUB_RUN_ID', '') -%}
    {%- if run_id -%}
        {%- set run_url = env_var('GITHUB_SERVER_URL', 'https://github.com') ~ '/' ~ env_var('GITHUB_REPOSITORY', '') ~ '/actions/runs/' ~ run_id -%}
    {%- else -%}
        {%- set run_url = '' -%}
    {%- endif %}
create table if not exists {{ ledger }} (
    semantic_view   varchar       comment 'semantic view の完全修飾名（大文字）',
    target_name     varchar       comment 'dbt の target 名',
    deployed_at     timestamp_ltz comment '作った日時',
    deployed_by     varchar       comment '作ったユーザー',
    deployed_role   varchar       comment '作ったロール',
    git_sha         varchar       comment '作ったコミット（GitHub Actions の外では local）',
    run_url         varchar       comment '作った GitHub Actions の実行',
    invocation_id   varchar       comment 'dbt の実行ID',
    definition_yaml varchar       comment 'SYSTEM$READ_YAML_FROM_SEMANTIC_VIEW で取った、作った直後の定義',
    definition_hash varchar       comment 'definition_yaml の SHA-256'
)
comment = 'semantic view のデプロイ台帳。CI/CD で作ったときの定義を残し、CI/CD の外での変更（ドリフト）を見つけるために使う';
insert into {{ ledger }}
select
    '{{ view_name }}',
    '{{ target.name }}',
    current_timestamp(),
    current_user(),
    current_role(),
    '{{ env_var("GITHUB_SHA", "local") | replace("'", "''") }}',
    nullif('{{ run_url | replace("'", "''") }}', ''),
    '{{ invocation_id }}',
    definition_yaml,
    sha2(definition_yaml)
from (select system$read_yaml_from_semantic_view('{{ view_name }}') as definition_yaml)
{%- endif -%}
{% endmacro %}
