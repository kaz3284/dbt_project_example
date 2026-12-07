"""本番の semantic view を、サンドボックスのスキーマに別名で複製する。

本番の semantic view は CI/CD（デプロイ用のロール）が所有していて、Semantic Studio から直接は Deploy できない。
画面で試したいときは、この複製を Semantic Studio で開いて編集・Deploy し、Cortex Analyst で確かめる。
直し終わったら pull.py で dbt のモデルに書き戻し、PR を出す。

複製は GET_DDL で取った定義から作るので、指標・区分・AI への指示・検証済みの質問がそのまま写る。
参照するテーブルは本番の marts のまま（サンドボックスにはデータを複製しない）。

使い方（開発者の手元。自分のユーザーで動かす）:
  python scripts/semantic_view/sandbox.py --connection dev \\
      --source TRIAL_DB.ANALYTICS.SV_SALES --target TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_<自分の名前>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _common  # noqa: E402
import ddl  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", required=True, help="複製元の semantic view（DB.SCHEMA.NAME）")
    parser.add_argument("--target", required=True, help="複製先（DB.SCHEMA.NAME）。サンドボックスのスキーマを指定する")
    parser.add_argument("--connection", help="~/.snowflake/connections.toml の接続名。省略すると環境変数のキーペアで接続する")
    parser.add_argument("--dry-run", action="store_true", help="作らずに DDL を表示するだけ")
    args = parser.parse_args(argv)

    source = ".".join(_common.split_name(args.source, 3, "--source"))
    target = ".".join(_common.split_name(args.target, 3, "--target"))
    if source.rsplit(".", 1)[0] == target.rsplit(".", 1)[0]:
        raise SystemExit("複製先は複製元と別のスキーマ（サンドボックス）にしてください")

    conn = _common.connect(args.connection, query_tag="semantic_view_sandbox")
    try:
        _, rows = _common.query(conn, "select get_ddl('semantic_view', %s, true)", (source,))
        new_ddl = ddl.retarget_ddl(rows[0][0], target)
        if args.dry_run:
            print(new_ddl)
            return 0
        _common.query(conn, new_ddl)
    finally:
        conn.close()

    print(f"{source} を {target} に複製しました。")
    print("Snowsight の AI & ML » Cortex Analyst から開くと、Semantic Studio で編集・Deploy・確認ができます。")
    print("Deploy の前に、差分のプレビューで宛先が複製先（サンドボックス）になっていることを確かめてください。")
    print(f"直し終わったら: python scripts/semantic_view/pull.py --source {target} --model dbt/models/semantic/<モデル>.sql")
    return 0


if __name__ == "__main__":
    sys.exit(main())
