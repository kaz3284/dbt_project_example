"""GET_DDL で取った semantic view の DDL を書き換える。

- sandbox.py: 本番の semantic view をサンドボックスに別名で複製する（自分自身への参照を付け替える）
- pull.py:    サンドボックスで直した semantic view を dbt のモデルに書き戻す
              （テーブルを {{ ref() }} に、自分自身への参照を {{ this }} に戻す）

GET_DDL の書式は Snowflake が決めるので、ここでは書式に依存しないよう、
先頭の CREATE 文の見出しと、識別子（DB.SCHEMA.NAME）だけを書き換える。
"""

from __future__ import annotations

import re
from collections.abc import Callable

# 識別子（引用符付き・なし）
IDENT = r'(?:"(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_$]*)'
QUALIFIED = rf"{IDENT}(?:\s*\.\s*{IDENT}){{0,2}}"

_HEADER = re.compile(
    rf"^\s*create\s+(?:or\s+replace\s+)?(?:secure\s+)?semantic\s+view\s+(?:if\s+not\s+exists\s+)?(?P<name>{QUALIFIED})\s*",
    re.IGNORECASE,
)
# 3 つに区切られた名前（DB.SCHEMA.TABLE）。前後に識別子や . が続くもの（4 つ以上の連なり）は対象にしない
_THREE_PART = re.compile(rf'(?<![\w$."])(?P<db>{IDENT})\.(?P<schema>{IDENT})\.(?P<name>{IDENT})(?![\w$".])')
# SEMANTIC_VIEW( の直後の名前（検証済みの質問の SQL の中で自分自身を指す）
_SEMANTIC_VIEW_CALL = re.compile(rf"(?P<head>semantic_view\s*\(\s*)(?P<name>{QUALIFIED})", re.IGNORECASE)
_JINJA = re.compile(r"\{\{|\{%|\{#")
_CONFIG = re.compile(r"\{\{\s*config\s*\(.*?\)\s*\}\}[^\n]*\n", re.DOTALL)


def unquote(identifier: str) -> str:
    """識別子を Snowflake が保持する形にする（引用符なしは大文字、引用符付きはそのまま）。"""
    identifier = identifier.strip()
    if identifier.startswith('"') and identifier.endswith('"'):
        return identifier[1:-1].replace('""', '"')
    return identifier.upper()


def split_qualified(name: str) -> list[str]:
    return [unquote(p) for p in re.findall(IDENT, name)]


def strip_header(ddl: str) -> tuple[str, str]:
    """CREATE ... SEMANTIC VIEW <名前> を外し、名前と本体を返す。末尾の ; も外す。"""
    match = _HEADER.match(ddl)
    if not match:
        raise ValueError("semantic view の DDL ではありません（CREATE ... SEMANTIC VIEW で始まっていない）")
    body = ddl[match.end():].rstrip()
    if body.endswith(";"):
        body = body[:-1].rstrip()
    return match.group("name"), body


def replace_self_references(body: str, view_name: str, replacement: str) -> str:
    """SEMANTIC_VIEW(<自分の名前> ...) の名前を replacement にする。

    検証済みの質問（AI_VERIFIED_QUERIES）の SQL は自分自身を名前で指すので、
    複製や書き戻しのときに付け替えないと、別の semantic view を問い合わせることになる。
    """
    target = split_qualified(view_name)[-1]

    def _replace(match: re.Match) -> str:
        if split_qualified(match.group("name"))[-1] == target:
            return match.group("head") + replacement
        return match.group(0)

    return _SEMANTIC_VIEW_CALL.sub(_replace, body)


def replace_table_references(body: str, resolve: Callable[[str, str, str], str | None]) -> tuple[str, list[str]]:
    """DB.SCHEMA.TABLE を resolve(db, schema, table) の結果に置き換える。

    resolve が None を返した名前はそのまま残し、一覧で返す。
    """
    unresolved: list[str] = []

    def _replace(match: re.Match) -> str:
        db, schema, name = (unquote(match.group(g)) for g in ("db", "schema", "name"))
        replacement = resolve(db, schema, name)
        if replacement is None:
            unresolved.append(f"{db}.{schema}.{name}")
            return match.group(0)
        return replacement

    return _THREE_PART.sub(_replace, body), sorted(set(unresolved))


def ddl_to_model_body(ddl: str, resolve: Callable[[str, str, str], str | None]) -> tuple[str, list[str]]:
    """GET_DDL の DDL を dbt のモデルの本体（config の後ろ）にする。"""
    if _JINJA.search(ddl):
        raise ValueError("DDL に Jinja の区切り文字（{{ {% {#）が含まれているので、そのままでは dbt のモデルにできません")
    name, body = strip_header(ddl)
    body = replace_self_references(body, name, "{{ this }}")
    body, unresolved = replace_table_references(body, resolve)
    return body.strip() + "\n", unresolved


def retarget_ddl(ddl: str, new_name: str) -> str:
    """semantic view の DDL を、別の名前で作る DDL にする（自分自身への参照も付け替える）。"""
    name, body = strip_header(ddl)
    body = replace_self_references(body, name, new_name)
    return f"create or replace semantic view {new_name}\n{body}"


def split_model_file(text: str) -> tuple[str, str]:
    """dbt のモデルのファイルを、{{ config(...) }} の行までの前置きと、それより後ろの本体に分ける。"""
    match = _CONFIG.search(text)
    if not match:
        raise ValueError("モデルのファイルに {{ config(...) }} の行が見つかりません")
    return text[: match.end()], text[match.end():]


def ref_resolver(model_names: set[str]) -> Callable[[str, str, str], str | None]:
    """テーブル名が dbt のモデル名と同じなら {{ ref('<モデル名>') }} にする。

    サンドボックスの semantic view は本番の marts を指し、開発者の手元の dbt は自分のスキーマに作るので、
    データベース名とスキーマ名は見ずにテーブル名だけで対応づける（このプロジェクトはモデル名＝テーブル名）。
    """
    lower_names = {n.lower() for n in model_names}

    def _resolve(db: str, schema: str, name: str) -> str | None:
        if name.lower() in lower_names:
            return "{{ ref('" + name.lower() + "') }}"
        return None

    return _resolve
