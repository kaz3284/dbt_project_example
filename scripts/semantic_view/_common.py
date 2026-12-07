"""semantic view の運用スクリプトに共通の処理。

- Snowflake への接続（GitHub Actions ではキーペア、手元では ~/.snowflake/connections.toml）
- SQL に埋め込む識別子の検査
- GitHub Actions のジョブサマリーへの書き出し
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# 引用符なしで書ける識別子だけを通す。SQL に文字列として埋め込むため、それ以外は受け付けない
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")

REPO_ROOT = Path(__file__).resolve().parents[2]


def check_identifier(value: str, what: str = "識別子") -> str:
    """引用符なしの識別子なら大文字にして返す。そうでなければ ValueError。"""
    if not value or not _IDENTIFIER.match(value):
        raise ValueError(f"{what}に使えない文字が含まれています: {value!r}")
    return value.upper()


def split_name(name: str, parts: int, what: str = "名前") -> list[str]:
    """DB.SCHEMA.NAME のような修飾名を分けて、それぞれを検査する。"""
    pieces = name.split(".")
    if len(pieces) != parts:
        example = {1: "NAME", 2: "DB.SCHEMA", 3: "DB.SCHEMA.NAME"}[parts]
        raise ValueError(f"{what}は {example} の形で指定してください: {name!r}")
    return [check_identifier(p, what) for p in pieces]


def env(name: str, default: str | None = None) -> str:
    """環境変数を読む。無ければ default、default も無ければエラー。"""
    value = os.environ.get(name, default)
    if value is None or value == "":
        raise SystemExit(f"環境変数 {name} が設定されていません")
    return value


def private_key_pem() -> str:
    """秘密鍵（PEM）を環境変数から読む。

    GitHub Actions では dbt と同じ DBT_ENV_SECRET_SNOWFLAKE_PRIVATE_KEY を使う
    （dbt は DBT_ENV_SECRET_ で始まる環境変数の値をログに出さない）。
    """
    for name in ("SNOWFLAKE_PRIVATE_KEY", "DBT_ENV_SECRET_SNOWFLAKE_PRIVATE_KEY"):
        if os.environ.get(name):
            return os.environ[name]
    path = os.environ.get("SNOWFLAKE_PRIVATE_KEY_PATH")
    if path:
        return Path(path).expanduser().read_text()
    raise SystemExit(
        "秘密鍵が見つかりません。SNOWFLAKE_PRIVATE_KEY（PEM の中身）か SNOWFLAKE_PRIVATE_KEY_PATH を設定してください"
    )


def private_key_passphrase() -> bytes | None:
    for name in ("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", "DBT_ENV_SECRET_SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"):
        if os.environ.get(name):
            return os.environ[name].encode()
    return None


def load_private_key(pem: str, passphrase: bytes | None = None):
    """PEM の秘密鍵を読み込む（cryptography の秘密鍵オブジェクト）。"""
    from cryptography.hazmat.primitives import serialization

    return serialization.load_pem_private_key(pem.strip().encode(), password=passphrase)


def private_key_der(private_key) -> bytes:
    """Snowflake の Python コネクタに渡す形（PKCS#8 の DER）にする。"""
    from cryptography.hazmat.primitives import serialization

    return private_key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def connect(connection_name: str | None = None, query_tag: str = "semantic_view_ops"):
    """Snowflake に接続する。

    connection_name を指定したら ~/.snowflake/connections.toml の接続を使う（開発者の手元）。
    指定しなければ環境変数のキーペアで接続する（GitHub Actions）。
    """
    import snowflake.connector

    session_parameters = {"QUERY_TAG": query_tag}
    if connection_name:
        return snowflake.connector.connect(connection_name=connection_name, session_parameters=session_parameters)

    key = load_private_key(private_key_pem(), private_key_passphrase())
    return snowflake.connector.connect(
        account=env("SNOWFLAKE_ACCOUNT"),
        user=env("SNOWFLAKE_USER"),
        private_key=private_key_der(key),
        role=os.environ.get("SNOWFLAKE_ROLE") or None,
        warehouse=os.environ.get("SNOWFLAKE_WAREHOUSE") or None,
        database=os.environ.get("SNOWFLAKE_DATABASE") or None,
        session_parameters=session_parameters,
        login_timeout=60,
    )


def query(conn, sql: str, params: tuple | None = None) -> tuple[list[str], list[tuple]]:
    """SQL を流して、列名と行を返す。"""
    cur = conn.cursor()
    try:
        cur.execute(sql, params)
        columns = [c[0] for c in cur.description] if cur.description else []
        return columns, [tuple(r) for r in cur.fetchall()]
    finally:
        cur.close()


def write_step_summary(markdown: str) -> None:
    """GitHub Actions のジョブサマリーに書く（GitHub Actions の外では何もしない）。"""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown)
            if not markdown.endswith("\n"):
                f.write("\n")


def md_escape(text: str) -> str:
    """Markdown の表のセルに入れられるようにする。"""
    return (text or "").replace("|", "\\|").replace("\n", " ")
