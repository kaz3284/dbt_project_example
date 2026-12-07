# semantic view のテストとデプロイ台帳のマクロ

semantic view は Semantic Studio の画面からも書き換えられます。
「指標の数字が正しいこと」と「本番の定義が CI/CD で入れたものであること」を、画面の操作に頼らずにコードで守るためのマクロです。

## 構成

| ファイル | 種類 | 役割 |
|---|---|---|
| `semantic_view_matches.sql` | generic test | semantic view の指標が、marts から直接集計した値と一致することを確かめる |
| `record_semantic_view_deployment.sql` | post-hook | 本番に semantic view を作った直後の定義を、デプロイ台帳に1行足す |

## semantic_view_matches

semantic view のモデルの `.yml` に書きます。

```yaml
data_tests:
  - semantic_view_matches:
      arguments:
        metric: orders.net_sales                            # 確かめる指標
        dimensions: [orders.order_month, customers.region]  # semantic view の区分（省略すると全体の値）
        to: ref('mart_sales_by_region')                     # 比べる marts
        to_column: net_sales_amount                         # 比べる列（sum で集計する）
        to_dimensions: [order_month, region_name]           # dimensions と同じ順に対応する列
        to_where: "..."                                     # 比べる側の絞り込み（任意）
```

- `SEMANTIC_VIEW(...)` で取った指標と、`to` の `to_column` を `to_dimensions` ごとに `sum` した値を、区分の値で完全外部結合して比べます。
  片方にしか無い組み合わせは 0 として比べ、一致しない組み合わせを返します（返った行がテストの失敗）
- 区分の列名は、`dimensions` の名前から論理テーブル名（`orders.` など）を外したものになります。`SEMANTIC_VIEW(...)` が返す列名と同じです
- 指標の式（`sum` / `count(distinct ...)`）と結合（`relationships`）が marts の定義と食い違っていないかを見るためのテストです。
  足せる指標（合計・件数）に使い、割合・平均には使いません（割り算の丸めで完全には一致しないため）

## record_semantic_view_deployment

`dbt_project.yml` で `models/semantic/` に post-hook として付けています。

```yaml
models:
  dbt_example:
    semantic:
      +materialized: semantic_view
      +post-hook:
        - "{{ record_semantic_view_deployment() }}"
```

- semantic view を作った直後に `SYSTEM$READ_YAML_FROM_SEMANTIC_VIEW` で定義を読み、
  作ったコミット（`GITHUB_SHA`）・GitHub Actions の実行・dbt の実行 ID と一緒にデプロイ台帳に足します
- 記録するのは `var('semantic_view_ledger_targets')` の target（既定は `prod`）だけです。
  手元や PR のビルドでは何もしません。PR のロールに台帳を書かせると、台帳を書き換えてドリフトを隠せてしまうためです
- 定義を dbt のモデルのファイルではなく Snowflake から読むのは、ドリフトの検知（`scripts/semantic_view/drift.py`）が
  同じ関数で今の定義を読むためです。書式の違いで差分が出ません
- 台帳のスキーマ（`var('semantic_view_ledger_schema')`、既定は `SEMANTIC_VIEW_OPS`）は
  `snowflake_setup/semantic/01_roles_and_schemas.sql` で作っておきます。台帳のテーブルは最初のデプロイで作られます
