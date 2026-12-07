# semantic view（指標の定義）

## なんのためにあるか

marts は「何を数えるか（足せる量）」を持ちますが、「どう足し合わせてよいか」「何と呼ぶか」は持てません。
平均注文単価を月ごとの値の平均で出す、購入顧客数を地域をまたいで足す、といった誤りはテーブルとコメントだけでは防げず、
AI（Cortex Analyst）に SQL を考えさせると、聞くたびに解釈がぶれます。

そこで、指標の式・区分・結合・同義語・AI への指示・検証済みの質問を Snowflake の **semantic view** に1か所で定義し、
Cortex Analyst・Cortex Agent・Semantic Studio・SQL（`SEMANTIC_VIEW(...)`）のどこから聞いても同じ定義で数字が出るようにします。

| 置き場所 | 持つもの |
|---|---|
| marts（`models/marts/`） | 足せる量（件数・合計）と、区分に使う列 |
| semantic view（このディレクトリ） | 指標の式・足し方・区分の言い換え・結合のしかた・AI への指示。データは持たない |

## 正（source of truth）はこのディレクトリ

- semantic view は dbt のモデルとして作ります（[Snowflake-Labs/dbt_semantic_view](https://github.com/Snowflake-Labs/dbt_semantic_view) の `materialized='semantic_view'`）。
  marts と同じ DAG・同じ PR・同じテストで変更を扱い、marts の列を変えたときに semantic view が壊れることを PR の段階で見つけるためです
- Semantic Studio（Snowsight の Workspaces）は**試す場所**として使います。
  本番の semantic view は CI/CD のロールだけが作れ、画面から本番には Deploy できません（[`snowflake_setup/semantic/`](../../../snowflake_setup/semantic/)）。
  画面で直したいときはサンドボックスに複製して試し、[`scripts/semantic_view/pull.py`](../../../scripts/semantic_view/) でこのディレクトリに書き戻して PR を出します。
  手順は [`docs/semantic_view_ops.md`](../../../docs/semantic_view_ops.md)

## 書き方の約束

| 約束 | 理由 |
|---|---|
| 識別子（論理テーブル・事実・区分・指標の名前）は英語の小文字にし、日本語は `with synonyms` と `comment` に書く | `SEMANTIC_VIEW(...)` の SQL で引用符なしに書けるようにする。AI は同義語と説明から日本語の質問を対応づける |
| 指標の材料にする事実は `private`（`*_raw`）にする | AI が材料の列を直接 `sum` や `avg` で集計できないようにし、定義した指標の式を必ず通させる |
| 指標に、同じ論理テーブルの事実の式で使う列と同じ名前を付けない | 循環参照になり、作成に失敗する |
| 割合・平均は区分ごとに「合計どうしを割る」式で定義する | 行ごとの値の平均にすると、区分を変えたときに数字が合わなくなる |
| `sample_values` に顧客名などの個別の値を入れない | 定義は `GET_DDL` で読め、マスキングポリシーが効かない |
| マスキングは marts の列に付ける（`meta.tag`） | semantic view の属性にはポリシーを付けられない。元のテーブルのポリシーは semantic view 経由の問い合わせにも効く |
| 検証済みの質問（`ai_verified_queries`）の SQL は `{{ this }}` で自分自身を指す | PR ごとのスキーマでも本番でも、同じ定義で作れるようにする |
| `SEMANTIC_VIEW(...)` の中は `metrics` を `dimensions` より先に書く | dbt Fusion（dbt v2）の SQL パーサーが逆の順を解釈できない（Snowflake はどちらの順でも受け付ける） |
| 説明は `.yml` の `description` と、DDL の `comment` の両方に書く | dbt_semantic_view は `persist_docs` に対応していないので、Snowflake 上の説明は DDL の `comment` で付ける |
| モデルで grant しない | dbt は実行のたびに `create or replace` で作り直し、個別の grant は消える。誰が読めるかは `snowflake_setup/semantic/` の future grants で決める |

## テスト

| 確かめること | 道具 | いつ |
|---|---|---|
| 指標の数字が marts から直接集計した値と一致する | `semantic_view_matches`（[`macros/semantic_view/`](../../macros/semantic_view/)）。`.yml` に書く | `dbt build` のたび |
| AI が正しい指標・区分・絞り込みを選べる。答えられない質問を断れる | 評価の質問（[`scripts/semantic_view/evals/`](../../../scripts/semantic_view/evals/)） | PR ごと（CI の評価ゲート） |

`semantic_view_matches` では足せる指標（合計・件数）だけを比べ、割合・平均は比べません。
割り算の丸めで完全には一致しないためで、割合・平均の式の正しさは評価の質問で確かめます。

指標や区分を足したら、対応するテストを `.yml` に、AI に聞かれそうな質問を評価の質問に足します。

```bash
cd dbt
dbt build -s sv_sales   # 作り直して、semantic_view_matches のテストを流す
```

## デプロイ台帳

`dbt_project.yml` で、このディレクトリのモデルに post-hook（`record_semantic_view_deployment`）を付けています。
本番へのデプロイ（target が `prod`）のたびに、作った直後の定義を台帳（`<DB>.SEMANTIC_VIEW_OPS.SEMANTIC_VIEW_DEPLOYMENTS`）に残し、
CI/CD の外で semantic view が変えられたことを見つけるのに使います（[`scripts/semantic_view/drift.py`](../../../scripts/semantic_view/)）。
