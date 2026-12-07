# semantic view の運用スクリプト

## なんのためにあるか

semantic view は dbt のモデル（[`dbt/models/semantic/`](../../dbt/models/semantic/)）を正として CI/CD で作りますが、
Semantic Studio の画面からも作れ、画面の Deploy は Snowflake 上の定義を確かめずに上書きします。
コード（dbt）と画面（Semantic Studio）を両方使いながら、本番の定義を「レビューとテストを通ったもの」に保つためのスクリプトです。

| スクリプト | 使う場面 | 動かす人 |
|---|---|---|
| `evaluate.py` | PR ごとに、AI（Cortex Analyst）が正しく答えられるかを確かめる（評価ゲート）。手元でサンドボックスの複製にも流せる | GitHub Actions（CI）・開発者 |
| `drift.py` | 本番の semantic view が CI/CD の外で変えられていないかを確かめる | GitHub Actions（毎日） |
| `drop_schema.py` | PR を閉じたら、PR ごとのスキーマを消す | GitHub Actions |
| `sandbox.py` | 本番の semantic view をサンドボックスに複製し、Semantic Studio で試せるようにする | 開発者 |
| `pull.py` | Semantic Studio で直した semantic view を dbt のモデルに書き戻す | 開発者 |

全体の流れと GitHub の設定は [`docs/semantic_view_ops.md`](../../docs/semantic_view_ops.md) を参照してください。

## 実装の概要

```
_common.py     接続（GitHub Actions はキーペア、手元は ~/.snowflake/connections.toml）・識別子の検査・ジョブサマリー
analyst.py     Cortex Analyst の REST API の呼び出し（キーペアの JWT か PAT）と応答の読み取り
compare.py     AI の SQL の結果と、期待する結果の突き合わせ
ddl.py         GET_DDL の DDL の書き換え（複製のときの名前の付け替え、dbt のモデルへの書き戻し）
evals/         評価の質問（semantic view ごとに1ファイル）
tests/         単体テスト（Snowflake に接続しない）
```

| 判断 | 理由 |
|---|---|
| 評価の正解は、semantic view を通さずに marts から直接集計する SQL で書く | semantic view の指標の式が誤っていても、正解の側が同じ誤りをしないようにする |
| AI の結果は列の名前ではなく値で突き合わせる | AI が付ける列名・列の並び・添える列は聞くたびに変わる。期待する列ごとに値の集まりが同じ列を探し、そのうえで行を比べる |
| 評価の質問に、検証済みの質問（`ai_verified_queries`）と同じものを入れない | 検証済みの SQL がそのまま返るだけになり、同義語・説明・AI への指示の良し悪しを測れない |
| 答えられない質問（`expect: decline`）も入れる | 近い列から推測して答えてしまうことは、答えの誤りより気づきにくい |
| 合否はしきい値（正答率）で決める | AI の答えは同じ質問でもぶれる。`--repeat` で何回か流してふだんの正答率を見てから、しきい値をそれより下に決める |
| AI の SQL は SELECT 1 文のときだけ流す | CI のロールで流すため。CI のロールは PR のスキーマにしか書き込めないが、念のため |
| ドリフトは定義の YAML のハッシュで比べる | 台帳への記録と同じ `SYSTEM$READ_YAML_FROM_SEMANTIC_VIEW` で読むので、書式の違いで差分が出ない |
| 書き戻し（`pull.py`）は `GET_DDL` の見出しと識別子だけを書き換える | `GET_DDL` の書式は Snowflake が決める。書式に依存しない置き換えにとどめ、残りはそのまま dbt のモデルにする |
| PR のスキーマを消すスクリプトは `PR_<番号>` の形しか消さない | 本番やサンドボックスのスキーマを誤って消さない |

## 手元で使う

```bash
pip install -r scripts/semantic_view/requirements.txt
```

接続は `--connection <名前>` で `~/.snowflake/connections.toml` の接続を使います（Snowflake CLI と同じファイル）。
指定しなければ、環境変数（`SNOWFLAKE_ACCOUNT`・`SNOWFLAKE_USER`・`SNOWFLAKE_PRIVATE_KEY_PATH` など）のキーペアで接続します。

### Semantic Studio で試して dbt に書き戻す

```bash
# 1. 本番の semantic view をサンドボックスに複製する
python scripts/semantic_view/sandbox.py --connection dev \
    --source TRIAL_DB.ANALYTICS.SV_SALES --target TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_<自分の名前>

# 2. Snowsight の AI & ML » Cortex Analyst から複製を開き、Semantic Studio で直して Deploy、Cortex Analyst で確かめる

# 3. 評価の質問をまとめて流す（正解は本番の marts から集計する。認証は「評価を手元で流す」を参照）
python scripts/semantic_view/evaluate.py --connection dev \
    --schema TRIAL_DB.SEMANTIC_SANDBOX --semantic-view SV_SALES_<自分の名前> \
    --marts-schema TRIAL_DB.ANALYTICS --evals scripts/semantic_view/evals/sv_sales.yml

# 4. dbt のモデルに書き戻す（差分が表示される）
python scripts/semantic_view/pull.py --connection dev \
    --source TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_<自分の名前> --model dbt/models/semantic/sv_sales.sql

# 5. 手元の dbt で確かめて PR を出す
cd dbt && dbt build -s sv_sales
```

3 で PR の評価ゲートと同じ質問を先に流しておくと、PR を出してから評価で落ちる往復を減らせます。

`pull.py` が書く書式は `GET_DDL` のものなので、手で書いた書式との差分も出ます。
差分を読んで、意図した変更だけが入っていることを確かめてから PR を出してください。

### 評価を手元で流す

```bash
# PAT（Programmatic Access Token）で Cortex Analyst を呼ぶ。キーペアなら SNOWFLAKE_USER と SNOWFLAKE_PRIVATE_KEY_PATH
export SNOWFLAKE_ACCOUNT=<組織名>-<アカウント名> SNOWFLAKE_PAT=<トークン>
python scripts/semantic_view/evaluate.py --connection dev --schema TRIAL_DB.<自分のスキーマ> --evals scripts/semantic_view/evals --repeat 3
```

| 引数 | 意味 |
|---|---|
| `--schema` | 評価する semantic view があるスキーマ |
| `--semantic-view` | 評価する semantic view の名前。省略すると評価の質問のファイルの `semantic_view`。サンドボックスの複製のように名前が違うときに使う |
| `--marts-schema` | 期待する SQL（正解）で集計する marts のスキーマ。省略すると `--schema`。サンドボックスの複製は本番の marts を参照するので、本番のスキーマを指定する |

Cortex Analyst はユーザーの既定のロールとウェアハウスで動きます。既定のロールで、評価する semantic view と marts が読める必要があります。

### 単体テスト

```bash
python -m pytest scripts/semantic_view/tests
```

## 評価で落ちたとき

ジョブのサマリーに質問ごとの合否と理由が、Artifacts の `eval_results.json` に AI が作った SQL・説明・request_id が出ます。

| 理由 | 見直すところ |
|---|---|
| 列 X と同じ値を持つ列が無い | 指標を取り違えている（顧客数と購入顧客数など）。指標の `comment` と `with synonyms`、`ai_sql_generation` で違いを書き分ける |
| 行数が違う | 区分や絞り込みが違う（年ごとに聞いたのに月ごとに出したなど）。`ai_sql_generation` に区分の選び方を書く |
| SQL を作らなかった | 質問が semantic view の同義語・説明と結びつかなかった。言い換えの候補（suggestions）を見て `with synonyms` を足す |
| 答えられないはずの質問に SQL を作った | `ai_question_categorization` に、答えられない質問の種類と「近い列から推測しない」ことを書く |
| AI の SQL がエラーになった | 区分と指標の組み合わせが関係（`relationships`）で結べない。関係か、`ai_sql_generation` の指示を見直す |

直したら Semantic Studio のサンドボックスで同じ質問を試し、`evaluate.py` をサンドボックスの複製に流してから `pull.py` で書き戻すと速く回せます。
同じ質問でも AI の答えはぶれるので、1 回の失敗で判断せず `--repeat` で何回か流して確かめてください。

## ドリフトが見つかったとき

毎日のジョブが失敗し、ジョブのサマリーに種類と差分が出ます。

| 種類 | 意味 | 直し方 |
|---|---|---|
| DRIFTED | 定義が、最後に CI/CD でデプロイしたときと違う | 差分を読む。残したい変更なら `pull.py` で dbt のモデルに書き戻して PR を出す。要らない変更なら CD を流し直して（Actions の `semantic view CD` を手で実行）本番を戻す |
| UNTRACKED | 台帳に無い semantic view が本番のスキーマにある | CI/CD の外で作られた。dbt のモデルにするか、消す |
| MISSING | 台帳にある semantic view が無い | CI/CD の外で消された。CD を流し直す。dbt のモデルから消したものなら、台帳の行も消す |
| OWNER | 所有者がデプロイ用のロールでない | 人のロール（SYSADMIN など）で作り直された。CD を流し直すと所有者が戻る |

Snowflake のリリースで `SYSTEM$READ_YAML_FROM_SEMANTIC_VIEW` の出力が変わると、定義を変えていなくても DRIFTED になります。
差分が書式や項目の増減だけなら、CD を流し直して台帳を新しい出力にそろえてください。
