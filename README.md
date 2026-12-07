# dbtのexampleプロジェクト

Snowflakeを利用するdbtプロジェクトのサンプルリポジトリです。VS Codeの Dev Container で開発環境を構築し、`dbt/` 配下がdbtプロジェクト本体になっています。

## リポジトリ構成

```
.
├── .devcontainer/      # VS Code Dev Container定義（dbt-snowflake実行環境）
├── .github/workflows/  # semantic view の CI/CD（PR ごとの検証・評価ゲート、本番へのデプロイ、ドリフトの検知）
├── dbt/                # dbtプロジェクト本体（詳細は dbt/README.md 参照）
├── docs/               # semantic view の運用手順
├── scripts/
│   └── semantic_view/  # semantic view の運用スクリプト（評価・ドリフトの検知・Semantic Studio との行き来）
└── snowflake_setup/    # Snowflake側の環境構築・ロール・タグ・マスキングポリシー定義（事前に一度適用する管理者作業。詳細は snowflake_setup/README.md 参照）
    ├── init/           # ウェアハウス・データベース・DEVELOPERロール・キーペア認証の初回構築（先に実行）
    ├── roles/          # マスキングクリアランスロールの作成
    ├── tags/           # タグ・マスキングポリシーの作成とアタッチ（対象データベースごとに実行）
    └── semantic/       # semantic view の CI/CD 用のロール・スキーマ・ユーザー
```

- dbtプロジェクトのセットアップやモデル構成については [`dbt/README.md`](./dbt/README.md) を参照してください。
- タグベースのマスキングポリシー自動適用の仕組みについては [`dbt/macros/README.md`](./dbt/macros/README.md) を参照してください。
- semantic view を Semantic Studio（画面）と dbt + GitHub Actions（コード）の両方で扱う約束と手順は
  [`docs/semantic_view_ops.md`](./docs/semantic_view_ops.md) を参照してください。
- Snowflake側で事前に用意しておく必要がある環境構築・ロール・タグ・マスキングポリシーのSQLは
  [`snowflake_setup/README.md`](./snowflake_setup/README.md) を参照してください。
  `dbt run` の前に、`snowflake_setup/init/` → `snowflake_setup/roles/` → `snowflake_setup/tags/` の順で
  一度適用しないと、タグ設定用のpost-hookが `Schema 'XXXX_DB.TAGS' does not exist` のようなエラーで失敗します。

## dbtの基本的な使い方

コマンドは `dbt/` ディレクトリ内（`dbt_project.yml` があるディレクトリ）で実行します。

```bash
cd dbt
```

### 依存パッケージのインストール

`packages.yml` に定義したパッケージ（dbt_utilsなど）をインストールします。モデルを実行する前に一度実行してください。

```bash
dbt deps
```

### 接続確認

`profiles.yml` の設定内容でSnowflakeに接続できるか確認します。

```bash
dbt debug
```

### シードデータの投入

`seeds/` 配下のCSVをSnowflake上にテーブルとして投入します。`mp_address` モデルはこのシード（`raw_address`）を参照しているため、`dbt run` の前に一度実行してください。

```bash
dbt seed
```

### モデルのビルド（実行）

`models/` 配下のSQLモデルを実行し、テーブル・ビューとしてSnowflake上に作成します。

```bash
dbt run
```

特定のモデルのみ実行したい場合は `--select` を使います。

```bash
dbt run --select mp_address
```

### テストの実行

`schema.yml` などに定義したテスト（not_null、uniqueなど）を実行します。

```bash
dbt test
```

### ドキュメントの生成・閲覧

モデルやカラムの説明、依存関係（Lineage）をブラウザで確認できます。

```bash
dbt docs generate
dbt docs serve
```

### クリーンアップ

`target/`・`dbt_packages/` など、生成物を削除します。

```bash
dbt clean
```

## 参考リンク

- [dbtドキュメント](https://docs.getdbt.com/docs/introduction)
- [dbt Discourse（よくある質問）](https://discourse.getdbt.com/)
- [dbt Community Slack](https://community.getdbt.com/)
