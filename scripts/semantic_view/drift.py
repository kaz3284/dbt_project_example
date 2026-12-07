"""本番の semantic view が、CI/CD の外で変えられていないか（ドリフト）を確かめる。

デプロイ台帳（dbt の post-hook が本番へのデプロイのたびに書く）の最新の定義と、いまの定義を突き合わせる。
Semantic Studio の Deploy は、Snowflake 上の定義が自分の開いたあとに変わったかを確かめずに上書きする。
dbt も次の実行で黙って上書きする。どちらの上書きも、ここで見つける。

見つけるもの:
  DRIFTED    定義が台帳と違う（CI/CD の外で置き換えられた）
  UNTRACKED  台帳に無い semantic view がある（CI/CD の外で作られた）
  MISSING    台帳にあるのに semantic view が無い（CI/CD の外で消された）
  OWNER      所有者のロールが想定と違う（人のロールで作り直された）

使い方:
  python scripts/semantic_view/drift.py --schema TRIAL_DB.ANALYTICS --expected-owner DBT_DEPLOY
"""

from __future__ import annotations

import argparse
import difflib
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _common  # noqa: E402


@dataclass
class Deployed:
    """台帳の、ある semantic view の最新の1行。"""

    definition_yaml: str
    definition_hash: str
    deployed_at: str
    git_sha: str
    run_url: str | None


@dataclass
class Current:
    """いまの semantic view。"""

    definition_yaml: str
    definition_hash: str
    owner: str


@dataclass
class Finding:
    semantic_view: str
    kind: str  # DRIFTED / UNTRACKED / MISSING / OWNER
    detail: str
    diff: str = ""


def detect(current: dict[str, Current], deployed: dict[str, Deployed], expected_owner: str | None = None) -> list[Finding]:
    findings: list[Finding] = []
    for name in sorted(set(current) | set(deployed)):
        now, last = current.get(name), deployed.get(name)
        if now is None:
            findings.append(Finding(name, "MISSING", f"台帳では {last.deployed_at} に {last.git_sha} でデプロイされているが、いまは無い"))
            continue
        if last is None:
            findings.append(Finding(name, "UNTRACKED", "台帳に無い（CI/CD の外で作られた）"))
        elif now.definition_hash != last.definition_hash:
            diff = "".join(
                difflib.unified_diff(
                    last.definition_yaml.splitlines(keepends=True),
                    now.definition_yaml.splitlines(keepends=True),
                    fromfile=f"台帳（{last.deployed_at} {last.git_sha}）",
                    tofile="いまの定義",
                )
            )
            findings.append(Finding(name, "DRIFTED", f"{last.deployed_at} に {last.git_sha} でデプロイしたあとに定義が変わった", diff))
        if expected_owner and now.owner.upper() != expected_owner.upper():
            findings.append(Finding(name, "OWNER", f"所有者が {now.owner}（想定は {expected_owner.upper()}）"))
    return findings


def load_current(conn, schema: str) -> dict[str, Current]:
    columns, rows = _common.query(conn, f"show semantic views in schema {schema}")
    index = {c.lower(): i for i, c in enumerate(columns)}
    current: dict[str, Current] = {}
    for row in rows:
        fqn = f"{row[index['database_name']]}.{row[index['schema_name']]}.{row[index['name']]}".upper()
        _, definition = _common.query(
            conn,
            "select y, sha2(y) from (select system$read_yaml_from_semantic_view(%s) as y)",
            (fqn,),
        )
        yaml_text, yaml_hash = definition[0]
        current[fqn] = Current(definition_yaml=yaml_text, definition_hash=yaml_hash, owner=row[index["owner"]] or "")
    return current


def load_deployed(conn, ledger: str, schema: str, target_name: str) -> dict[str, Deployed]:
    _, rows = _common.query(
        conn,
        f"""
        select semantic_view, definition_yaml, definition_hash, to_varchar(deployed_at, 'YYYY-MM-DD HH24:MI:SS TZH:TZM'), git_sha, run_url
        from {ledger}
        where target_name = %s and startswith(semantic_view, %s)
        qualify row_number() over (partition by semantic_view order by deployed_at desc) = 1
        """,
        (target_name, schema + "."),
    )
    return {r[0]: Deployed(definition_yaml=r[1], definition_hash=r[2], deployed_at=r[3], git_sha=r[4], run_url=r[5]) for r in rows}


def report_markdown(schema: str, findings: list[Finding], checked: int) -> str:
    if not findings:
        return f"## semantic view のドリフト（{schema}）\n\n✅ {checked} 件すべて、CI/CD でデプロイしたときの定義のまま\n"
    lines = [
        f"## semantic view のドリフト（{schema}）",
        "",
        "❌ CI/CD の外での変更が見つかった",
        "",
        "| semantic view | 種類 | 内容 |",
        "|---|---|---|",
    ]
    lines += [f"| {f.semantic_view} | {f.kind} | {_common.md_escape(f.detail)} |" for f in findings]
    for f in findings:
        if f.diff:
            lines += ["", f"<details><summary>{f.semantic_view} の差分</summary>", "", "```diff", f.diff.rstrip(), "```", "", "</details>"]
    lines += [
        "",
        "直し方は scripts/semantic_view/README.md の「ドリフトが見つかったとき」を参照。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--schema", required=True, help="本番の semantic view があるスキーマ（DB.SCHEMA）")
    parser.add_argument("--ledger", help="デプロイ台帳（DB.SCHEMA.TABLE）。省略すると <DB>.SEMANTIC_VIEW_OPS.SEMANTIC_VIEW_DEPLOYMENTS")
    parser.add_argument("--target-name", default="prod", help="台帳の target_name（dbt の target 名）")
    parser.add_argument("--expected-owner", help="semantic view を所有しているはずのロール（デプロイ用のロール）")
    parser.add_argument("--connection", help="~/.snowflake/connections.toml の接続名（手元で流すとき）")
    args = parser.parse_args(argv)

    database, schema_name = _common.split_name(args.schema, 2, "--schema")
    schema = f"{database}.{schema_name}"
    ledger = ".".join(_common.split_name(args.ledger, 3, "--ledger")) if args.ledger else f"{database}.SEMANTIC_VIEW_OPS.SEMANTIC_VIEW_DEPLOYMENTS"

    conn = _common.connect(args.connection, query_tag="semantic_view_drift")
    try:
        current = load_current(conn, schema)
        deployed = load_deployed(conn, ledger, schema, args.target_name)
    finally:
        conn.close()

    findings = detect(current, deployed, args.expected_owner)
    markdown = report_markdown(schema, findings, len(current))
    print(markdown)
    _common.write_step_summary(markdown)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
