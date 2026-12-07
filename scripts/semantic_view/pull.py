"""Semantic Studio で直した semantic view を、dbt のモデル（.sql）に書き戻す。

正（source of truth）は dbt のモデルなので、画面で直したものは PR にして CI を通してから本番に入れる。
そのために、サンドボックスの semantic view の定義を GET_DDL で取り、dbt のモデルの形に直して書く。

  - CREATE ... SEMANTIC VIEW <名前> の見出しを外す（dbt_semantic_view のマテリアライゼーションが付ける）
  - テーブル（DB.SCHEMA.TABLE）を、同じ名前の dbt のモデルの {{ ref('...') }} にする
  - 検証済みの質問の SQL の中の自分自身（SEMANTIC_VIEW(<名前> ...)）を {{ this }} にする
  - モデルのファイルの {{ config(...) }} までの前置き（説明のコメントなど）は残す

書式は GET_DDL のものになるので、手で書いた書式とは差分が出る。書き戻したら差分を読み、
意図した変更だけが入っていることを確かめてから PR を出す。

使い方（開発者の手元）:
  python scripts/semantic_view/pull.py --connection dev \\
      --source TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_<自分の名前> --model dbt/models/semantic/sv_sales.sql
"""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _common  # noqa: E402
import ddl  # noqa: E402


def dbt_model_names(models_dir: Path) -> set[str]:
    return {p.stem for p in models_dir.rglob("*.sql")}


def build_model_text(current_text: str, source_ddl: str, model_names: set[str]) -> tuple[str, list[str]]:
    preamble, _ = ddl.split_model_file(current_text)
    body, unresolved = ddl.ddl_to_model_body(source_ddl, ddl.ref_resolver(model_names))
    return preamble + "\n" + body, unresolved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", required=True, help="書き戻す semantic view（DB.SCHEMA.NAME）。サンドボックスのもの")
    parser.add_argument("--model", required=True, help="書き戻す先の dbt のモデル（.sql）")
    parser.add_argument("--models-dir", default=str(_common.REPO_ROOT / "dbt" / "models"), help="ref() にするモデルを探すディレクトリ")
    parser.add_argument("--connection", help="~/.snowflake/connections.toml の接続名。省略すると環境変数のキーペアで接続する")
    parser.add_argument("--check", action="store_true", help="書き込まずに差分だけ表示し、差分があれば終了コード 1")
    args = parser.parse_args(argv)

    source = ".".join(_common.split_name(args.source, 3, "--source"))
    model_path = Path(args.model)
    current_text = model_path.read_text(encoding="utf-8")

    conn = _common.connect(args.connection, query_tag="semantic_view_pull")
    try:
        _, rows = _common.query(conn, "select get_ddl('semantic_view', %s, true)", (source,))
    finally:
        conn.close()

    new_text, unresolved = build_model_text(current_text, rows[0][0], dbt_model_names(Path(args.models_dir)))
    diff = "".join(
        difflib.unified_diff(
            current_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=str(model_path),
            tofile=f"{source}（GET_DDL）",
        )
    )
    print(diff or "差分はありません")
    for name in unresolved:
        print(f"注意: {name} は dbt のモデルに対応づけられなかったので、名前のまま残しました（source() にするなら手で直す）", file=sys.stderr)

    if args.check:
        return 1 if diff else 0
    if diff:
        model_path.write_text(new_text, encoding="utf-8")
        print(f"\n{model_path} に書き戻しました。dbt build -s {model_path.stem} で確かめてから PR を出してください。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
