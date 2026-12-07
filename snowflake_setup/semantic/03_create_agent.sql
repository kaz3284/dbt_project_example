-- =============================================================================
-- Cortex Agent: TRIAL_DB.ANALYTICS.SALES_AGENT
--
--   本番の semantic view（SV_SALES）を Cortex Analyst のツールとしてつなぐエージェント。
--   分析者は Snowflake Intelligence などから自然言語で聞く。
--
--   - SQL の作り方（どの指標を使うか・どう足すか）は semantic view の AI_SQL_GENERATION に書く。
--     ここには答え方（何を添えるか）と、どのツールを使うかだけを書く
--   - 答えがおかしいときは、エージェントの Monitoring で request ID を取り、Semantic Studio の CoCo に正しい答えと一緒に渡す。
--     直すのはサンドボックスで行い、dbt のモデルに書き戻して PR を出す（docs/semantic_view_ops.md）
--   - エージェントは dbt では作らない。指示を変えたら、このファイルを直して流し直す
--
-- 前提: 01・02 を流し、CD で本番に SV_SALES ができていること
-- 実行: 本番のスキーマの所有者（DBT_DEPLOY）で流す。DBT_DEPLOY は SYSADMIN の下にあるので、SYSADMIN を持つ人が使える
-- =============================================================================

use role DBT_DEPLOY;

create or replace agent trial_db.analytics.sales_agent
    comment = 'TPC-H サンプルデータの販売分析（注文・純売上・顧客）を、地域・国・市場セグメント・注文ステータス・注文日で答える'
    profile = '{"display_name": "販売分析"}'
    from specification
$$
models:
  orchestration: auto

orchestration:
  budget:
    seconds: 60
    tokens: 16000

instructions:
  response: |
    日本語で、簡潔に答える。
    - 金額は TPC-H の仮想の通貨単位で、円ではないことを添える
    - 割合や平均を答えるときは、元になった件数も添える
    - 実行した SQL を示す。分析者が答えを検算できるようにするため
  orchestration: |
    注文・純売上・顧客の数に関する質問は sales ツールで答える。
    利益・原価・仕入先・在庫・配送にかかった日数・返品は、データが無いので答えられないと返す。近い指標から推測しない。
  sample_questions:
    - question: "地域別・月別の純売上の推移"
    - question: "市場セグメント別の、年ごとの注文数・購入顧客数・平均注文単価"

tools:
  - tool_spec:
      type: "cortex_analyst_text_to_sql"
      name: "sales"
      description: >
        TPC-H サンプルデータの販売分析。純売上・注文数・購入顧客数・登録顧客数・数量・平均注文単価を、
        地域・国・市場セグメント・注文ステータス・注文日（年・月）で答える

tool_resources:
  sales:
    semantic_view: "TRIAL_DB.ANALYTICS.SV_SALES"
    execution_environment:
      type: "warehouse"
      warehouse: "DEVELOPER_WH"
$$;

-- 作り直すと個別の grant が消えるので、毎回付け直す
grant usage on agent trial_db.analytics.sales_agent to role SECURE_LEVEL_0;
