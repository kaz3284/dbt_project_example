# semantic view の運用（Semantic Studio と CI/CD）

semantic view を、Snowsight の Semantic Studio（画面）と dbt + GitHub Actions（コード）の両方で扱うための約束と手順です。

## なんのためにあるか

Semantic Studio を使うと、semantic view を画面と対話（CoCo）で作り、差分を見て受け入れ、そのまま Deploy できます。
一方で画面の Deploy は、Snowflake 上の定義が自分の開いたあとに変わったかを確かめずに上書きし、
dbt も次の実行で画面の変更を黙って上書きします。どちらか片方を正にしないと、変更が消えたり、レビューされていない定義が本番に入ったりします。

このリポジトリでは次のように分けます。

- **正（source of truth）は dbt のモデル**（[`dbt/models/semantic/`](../dbt/models/semantic/)）。本番には PR のレビューとテストを通ったものだけが入る
- **Semantic Studio は試す場所**。本番の複製をサンドボックスに作って画面で直し、直したものはコードに書き戻して PR を出す
- **防ぐ仕組みと見つける仕組みを両方置く**。権限で人が本番に Deploy できないようにし、それでも起きた変更（管理者の操作など）はドリフトの検知で見つける

```mermaid
flowchart LR
  subgraph Studio["Semantic Studio（画面）"]
    SB["サンドボックスの複製<br/>SEMANTIC_SANDBOX"]
  end
  subgraph Git["GitHub"]
    MODEL["dbt のモデル<br/>dbt/models/semantic/*.sql"]
    PR["PR"]
  end
  subgraph CI["CI（PR ごと）"]
    BUILD["dbt build → PR_番号<br/>semantic_view_matches"]
    EVAL["評価ゲート<br/>Cortex Analyst"]
  end
  subgraph Prod["本番（ANALYTICS）"]
    SV["semantic view<br/>所有者: DBT_DEPLOY"]
    LEDGER["デプロイ台帳"]
  end
  PROD_SV_COPY["sandbox.py で複製"] --> SB
  SV --> PROD_SV_COPY
  SB -- "pull.py で書き戻す" --> MODEL
  MODEL --> PR --> BUILD --> EVAL
  EVAL -- "マージ" --> CD["CD<br/>dbt build → 本番"]
  CD --> SV
  CD --> LEDGER
  DRIFT["ドリフトの検知（毎日）"] -. "突き合わせ" .-> SV
  DRIFT -. "突き合わせ" .-> LEDGER
```

## スキーマとロール

| スキーマ | 置くもの | 書き込めるロール |
|---|---|---|
| `ANALYTICS` | 本番の marts と semantic view、Cortex Agent | `DBT_DEPLOY`（GitHub Actions の CD）だけ |
| `PR_<番号>` | PR ごとの marts と semantic view | `DBT_CI`（GitHub Actions の CI）。PR を閉じたら消す |
| `SEMANTIC_SANDBOX` | Semantic Studio で試す semantic view | `DEVELOPER`（人） |
| `SEMANTIC_VIEW_OPS` | デプロイ台帳 | `DBT_DEPLOY` だけ |

| ロール | 使う人 | マスキングのクリアランス | 理由 |
|---|---|---|---|
| `DEVELOPER` | 開発者 | `SECURE_LEVEL_2` | 手元で dbt を動かし、サンドボックスで試す |
| `DBT_CI` | GitHub Actions（PR） | `SECURE_LEVEL_0` | PR のブランチのコードを動かし、ログが残る。本番に書き込めず、平文の個人情報も読めないようにする |
| `DBT_DEPLOY` | GitHub Actions（main） | `SECURE_LEVEL_2` | 本番の marts を平文から作る。本番の semantic view を所有する |
| `SECURE_LEVEL_0` 以上 | 分析者 | それぞれ | 本番の semantic view と Cortex Agent を使う |

設定の SQL は [`snowflake_setup/semantic/`](../snowflake_setup/semantic/) にあります。

## 変更の流れ

### コードで直す

指標の式を直す、区分を足すなど、何を変えるかが決まっているときの流れです。

1. `dbt/models/semantic/<モデル>.sql` を直し、手元で `dbt build -s <モデル>` を流す
2. 足した指標に `semantic_view_matches` のテストを、AI に聞かれそうな質問を `scripts/semantic_view/evals/` に足す
3. PR を出す。CI が PR のスキーマに作り、テストと評価ゲートを通す
4. マージすると CD が本番に作り、デプロイ台帳に残す

### Semantic Studio で試してから直す

同義語・説明・AI への指示のように、画面で CoCo と対話しながら詰めたいときの流れです。

1. 本番の semantic view をサンドボックスに複製する

   ```bash
   python scripts/semantic_view/sandbox.py --connection dev \
       --source TRIAL_DB.ANALYTICS.SV_SALES --target TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_<自分の名前>
   ```

2. Snowsight の **AI & ML » Cortex Analyst** から複製を開き、Semantic Studio で直す。
   CoCo に頼むと変更が差分で示されるので、採るものだけを受け入れる
3. **Deploy** で複製を更新する。差分のプレビューで、宛先が複製（サンドボックス）になっていることを確かめる
4. PR の評価ゲートと同じ評価の質問を、手元から複製に流して確かめる

   ```bash
   python scripts/semantic_view/evaluate.py --connection dev \
       --schema TRIAL_DB.SEMANTIC_SANDBOX --semantic-view SV_SALES_<自分の名前> \
       --marts-schema TRIAL_DB.ANALYTICS --evals scripts/semantic_view/evals/sv_sales.yml
   ```

5. dbt のモデルに書き戻し、差分を読んで意図した変更だけが入っていることを確かめる

   ```bash
   python scripts/semantic_view/pull.py --connection dev \
       --source TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_<自分の名前> --model dbt/models/semantic/sv_sales.sql
   ```

6. 以降は「コードで直す」の 1 から同じ。試し終わった複製は消す

### AI の答えがおかしいと言われたとき

1. Cortex Agent の Monitoring で、その問い合わせの request ID を取る
2. サンドボックスの複製を Semantic Studio で開き、CoCo に request ID と正しい答えを渡して原因と直し方を出させる
3. 直したら、その質問を評価の質問（`scripts/semantic_view/evals/`）に足して「Semantic Studio で試してから直す」の 5 から進める。
   同じ誤りが戻ってきたら CI で止まるようにするため

## 画面とコードの使い分け

| やること | 画面（Semantic Studio） | コード（dbt + GitHub Actions） |
|---|---|---|
| 最初の叩き台を作る（テーブル・SQL・BI のファイルから） | ◎ Autopilot | — |
| 同義語・説明・AI への指示を詰める | ◎ サンドボックスで（CoCo と対話して直す） | — |
| 誤答の原因を調べる（request ID） | ◎ CoCo | — |
| 指標の式・結合を変える | ○ 試すのはよい | ◎ PR で変える（テストで数字を守る） |
| 本番に入れる | ✕（権限で止める） | ◎ CD だけが入れる |
| 数字が marts と合っているかを確かめる | — | ◎ `semantic_view_matches` |
| AI の答えの質が落ちていないかを確かめる | △ 手で聞く（サンドボックスには `evaluate.py` も流せる） | ◎ 評価ゲート（PR ごと） |
| 誰が読めるかを決める | ✕（Share の grant は次のデプロイで消える） | ◎ future grants（`snowflake_setup/semantic/`） |
| 本番が CI/CD の外で変わっていないかを確かめる | — | ◎ ドリフトの検知（毎日） |

## GitHub の設定

### Variables と Secrets

| 置き場所 | 名前 | 値 |
|---|---|---|
| リポジトリの Variables | `SNOWFLAKE_ACCOUNT` | アカウント識別子（`<組織名>-<アカウント名>`） |
| | `SNOWFLAKE_WAREHOUSE` | `DEVELOPER_WH` |
| | `SNOWFLAKE_DATABASE` | `TRIAL_DB` |
| | `SNOWFLAKE_PROD_SCHEMA` | `ANALYTICS` |
| | `SNOWFLAKE_DEPLOY_ROLE` | `DBT_DEPLOY`（ドリフトの検知で、本番の所有者を確かめる） |
| | `SNOWFLAKE_USER` | `DBT_CI_USER` |
| | `SNOWFLAKE_ROLE` | `DBT_CI` |
| | `SEMANTIC_VIEW_EVAL_MIN_PASS_RATE` | 評価ゲートのしきい値（任意。既定 `0.8`） |
| リポジトリの Secrets | `SNOWFLAKE_PRIVATE_KEY` | `DBT_CI_USER` の秘密鍵（PEM の中身） |
| `production` 環境の Variables | `SNOWFLAKE_USER` | `DBT_DEPLOY_USER` |
| | `SNOWFLAKE_ROLE` | `DBT_DEPLOY` |
| `production` 環境の Secrets | `SNOWFLAKE_PRIVATE_KEY` | `DBT_DEPLOY_USER` の秘密鍵 |

`production` 環境の値は、同じ名前のリポジトリの値を上書きします。CD のジョブだけが `production` 環境を使うので、
デプロイ用の鍵は CD でしか使われません。

### 環境とブランチの保護

- `production` 環境の **Deployment branches** を `main` だけにする。PR のワークフローからデプロイ用の鍵を使えないようにするため
- 必要なら `production` 環境に **Required reviewers** を付け、本番へのデプロイを承認制にする
- `main` のブランチ保護で、CI のジョブ（`PR のスキーマに作って評価する`）を必須にする。
  CI は `dbt/`・`scripts/semantic_view/` などを変えた PR でだけ動くので、必須にするのはそれらを変える PR が多い場合に限る

## ワークフロー

| ワークフロー | いつ | すること | 使う接続 |
|---|---|---|---|
| `semantic-view-ci.yml` | PR | 単体テスト、`PR_<番号>` に dbt build、評価ゲート | リポジトリ（CI） |
| `semantic-view-cd.yml` | main への push、手動 | 本番に dbt build、デプロイ台帳に記録 | `production` 環境（デプロイ） |
| `semantic-view-drift.yml` | 毎日、手動 | デプロイ台帳といまの定義を突き合わせる | リポジトリ（CI。読むだけ） |
| `semantic-view-cleanup.yml` | PR を閉じたとき | `PR_<番号>` を消す | リポジトリ（CI） |

評価ゲートやドリフトで落ちたときの見方は [`scripts/semantic_view/README.md`](../scripts/semantic_view/README.md) にあります。

## 初回の準備

1. [`snowflake_setup/README.md`](../snowflake_setup/README.md) の `init/`・`roles/`・`tags/` を流す
2. `snowflake_setup/semantic/01_roles_and_schemas.sql`・`02_ci_users.sql` を流す（鍵はユーザーごとに作る）
3. GitHub の Variables・Secrets・`production` 環境を設定する
4. Actions の `semantic view CD` を手で実行し、本番に marts と semantic view を作る
5. `snowflake_setup/semantic/03_create_agent.sql` で Cortex Agent を作る
6. `snowflake_setup/semantic/04_verify.sql` で、人のロールから本番に作れないことなどを確かめる

## 制約と回避策

Snowflake の機能の更新で変わることがあるので、出典を見て確かめてください。

| 制約 | 起きること | 回避策 | 出典 |
|---|---|---|---|
| Semantic Studio の Deploy は、Snowflake 上の定義が開いたあとに変わったかを確かめずに上書きする | 他の人の変更や CD の結果を消す | 本番は `DBT_DEPLOY` の所有にし、人はサンドボックスにだけ Deploy できるようにする。ドリフトの検知で見つける | [Semantic Studio](https://docs.snowflake.com/en/user-guide/views-semantic/semantic-studio) |
| `ALTER SEMANTIC VIEW` で変えられるのはコメントなどに限られ、定義の変更は置き換え（`create or replace`）か `create or alter` になる。Semantic Studio の Deploy は置き換えで、dbt_semantic_view も既定では置き換え | 置き換えると、個別の grant（Share で付けたものを含む）が消える | future grants で付ける。dbt 側で `copy_grants` は使わない | [ALTER SEMANTIC VIEW](https://docs.snowflake.com/en/sql-reference/sql/alter-semantic-view)・[CREATE SEMANTIC VIEW](https://docs.snowflake.com/en/sql-reference/sql/create-semantic-view) |
| dbt_semantic_view は `persist_docs` に対応していない | `.yml` の description が Snowflake に載らない | 説明は DDL の `comment` に書く | [dbt_semantic_view](https://github.com/Snowflake-Labs/dbt_semantic_view) |
| `sample_values` はマスキングされず、`GET_DDL` で読める | 個人情報を入れると漏れる | 個別の値を入れない。マスキングは元のテーブルの列に付ける（semantic view 経由の問い合わせにも効く） | [Best practices](https://docs.snowflake.com/en/user-guide/views-semantic/best-practices-dev) |
| YAML でしか書けない項目がある（`time_dimensions` など） | Semantic Studio で使うと DDL（dbt のモデル）に書き戻せないことがある | サンドボックスでは DDL で書ける項目だけを使う。`pull.py` の差分で確かめる | [YAML と DDL](https://docs.snowflake.com/en/user-guide/views-semantic/yaml-vs-ddl) |
| `GET_DDL` の書式は手で書いた書式と違う | 書き戻すと書式の差分が出る | 差分を読んで意図した変更だけかを確かめる。モデルの書式を `GET_DDL` に寄せると差分が減る | — |
| AI の答えは同じ質問でもぶれる | 評価ゲートがたまに落ちる | `--repeat` でふだんの正答率を見て、しきい値をそれより下にする | [Agent CI/CD with dbt](https://docs.snowflake.com/en/developer-guide/cortex-ai-cookbook/agent-ci-cd-with-dbt) |
| `dbt build` は semantic view を作ってからテストを流す | CD でテストが落ちたときには、本番はもう置き換わっている | 同じテストを PR の CI で通してからマージする。戻すときは revert して CD を流し直す | — |
| Cortex Analyst の REST API は、ユーザーの既定のロールとウェアハウスで動く | CI のユーザーの既定が違うと、PR の semantic view を読めない | CI のユーザーに `DEFAULT_ROLE`・`DEFAULT_WAREHOUSE` を設定する | — |
| サービスユーザー（`TYPE = SERVICE`）は Snowsight にログインできない | CI のユーザーで Semantic Studio は開けない | 画面の作業は人のユーザーで、サンドボックスで行う | [Best practices](https://docs.snowflake.com/en/user-guide/views-semantic/best-practices-dev) |
