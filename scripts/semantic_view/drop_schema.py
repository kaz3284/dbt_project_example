"""PR ごとのスキーマ（PR_<番号>）を消す。PR を閉じたときに GitHub Actions から呼ぶ。

消せるのは PR_<番号> の形のスキーマだけにする（本番やサンドボックスのスキーマを誤って消さないため）。

使い方:
  python scripts/semantic_view/drop_schema.py --schema PR_12
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _common  # noqa: E402

PR_SCHEMA = re.compile(r"^PR_[0-9]+$")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--schema", required=True, help="消すスキーマ（PR_<番号>）")
    parser.add_argument("--database", help="スキーマのあるデータベース。省略すると環境変数 SNOWFLAKE_DATABASE")
    args = parser.parse_args(argv)

    schema = _common.check_identifier(args.schema, "--schema")
    if not PR_SCHEMA.match(schema):
        raise SystemExit(f"PR_<番号> の形のスキーマしか消せません: {args.schema}")
    database = _common.check_identifier(args.database or _common.env("SNOWFLAKE_DATABASE"), "--database")

    conn = _common.connect(query_tag="semantic_view_drop_schema")
    try:
        _common.query(conn, f"drop schema if exists {database}.{schema} cascade")
    finally:
        conn.close()
    print(f"{database}.{schema} を消しました")
    return 0


if __name__ == "__main__":
    sys.exit(main())
