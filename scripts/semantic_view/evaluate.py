"""semantic view に評価の質問を投げ、AI（Cortex Analyst）が正しく答えられるかを確かめる。

CI では PR ごとのスキーマに作った semantic view に対して流し、正答率がしきい値を下回ったら失敗させる（評価ゲート）。

1 問ごとの流れ:
  1. Cortex Analyst に質問し、SQL を作らせる
  2. AI の SQL と、評価の質問に書いた期待する SQL（marts から直接集計する）を両方流す
  3. 結果を突き合わせる（compare.py）。答えられない質問（expect: decline）は、SQL を作らずに断ったら正解

使い方:
  # CI: PR のスキーマの semantic view と marts で評価する
  python scripts/semantic_view/evaluate.py --schema TRIAL_DB.PR_12 --evals scripts/semantic_view/evals

  # 手元: Semantic Studio で直したサンドボックスの複製を、本番の marts を正解にして評価する
  python scripts/semantic_view/evaluate.py --connection dev --schema TRIAL_DB.SEMANTIC_SANDBOX \\
      --semantic-view SV_SALES_<自分の名前> --marts-schema TRIAL_DB.ANALYTICS --evals scripts/semantic_view/evals/sv_sales.yml
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _common  # noqa: E402
from analyst import AnalystClient  # noqa: E402
from compare import DEFAULT_REL_TOL, Comparison, Table, compare  # noqa: E402

MAX_ROWS = 10_000
_LEADING_COMMENTS = re.compile(r"^\s*(?:--[^\n]*\n\s*|/\*.*?\*/\s*)*", re.DOTALL)


@dataclass
class Question:
    name: str
    question: str
    expect: str = "answer"  # answer: 期待する結果と一致すること / decline: SQL を作らずに断ること
    sql: str | None = None
    compare: str = "exact"
    match_columns: list[str] | None = None
    tolerance: float = DEFAULT_REL_TOL


@dataclass
class EvalSet:
    semantic_view: str
    questions: list[Question]
    path: str


@dataclass
class Result:
    semantic_view: str
    name: str
    question: str
    expect: str
    attempt: int
    passed: bool
    reason: str = ""
    generated_sql: str | None = None
    verified_query: str | None = None
    request_id: str | None = None
    analyst_text: str = ""
    suggestions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)
    seconds: float = 0.0


def load_eval_sets(paths: list[str]) -> list[EvalSet]:
    files: list[Path] = []
    for p in paths:
        path = Path(p)
        files.extend(sorted(path.glob("*.yml")) if path.is_dir() else [path])
    sets = []
    for file in files:
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
        questions = []
        for q in data["questions"]:
            question = Question(**q)
            if question.expect not in ("answer", "decline"):
                raise ValueError(f"{file}: {question.name} の expect は answer か decline です")
            if question.expect == "answer" and not question.sql:
                raise ValueError(f"{file}: {question.name} に期待する SQL（sql）がありません")
            questions.append(question)
        names = [q.name for q in questions]
        if len(names) != len(set(names)):
            raise ValueError(f"{file}: 質問の name が重複しています")
        _common.check_identifier(data["semantic_view"], "semantic_view")
        sets.append(EvalSet(semantic_view=data["semantic_view"], questions=questions, path=str(file)))
    if not sets:
        raise SystemExit("評価の質問のファイルが見つかりません")
    return sets


def is_single_select(sql: str) -> bool:
    """AI の SQL が SELECT（WITH）1 文だけかを確かめる。CI のロールで流すので、それ以外は流さない。"""
    body = _LEADING_COMMENTS.sub("", sql).strip().rstrip(";").strip()
    if ";" in body:
        return False
    return bool(re.match(r"^(select|with)\b", body, re.IGNORECASE))


def run_sql(conn, sql: str) -> Table:
    cur = conn.cursor()
    try:
        cur.execute(sql)
        columns = [c[0] for c in cur.description]
        rows = cur.fetchmany(MAX_ROWS + 1)
        if len(rows) > MAX_ROWS:
            raise RuntimeError(f"結果が {MAX_ROWS} 行を超えたので比べない")
        return Table(columns, [tuple(r) for r in rows])
    finally:
        cur.close()


def evaluate_question(conn, client: AnalystClient, view_fqn: str, marts_schema: str, q: Question, attempt: int) -> Result:
    started = time.time()
    result = Result(semantic_view=view_fqn, name=q.name, question=q.question, expect=q.expect, attempt=attempt, passed=False)
    try:
        answer = client.ask(view_fqn, q.question)
    except Exception as e:  # noqa: BLE001 - 1 問の失敗で評価全体を止めない
        result.reason = f"Cortex Analyst の呼び出しに失敗: {e}"
        result.seconds = round(time.time() - started, 1)
        return result

    result.generated_sql = answer.sql
    result.verified_query = answer.verified_query
    result.request_id = answer.request_id
    result.analyst_text = (answer.text or "")[:1000]
    result.suggestions = answer.suggestions
    result.warnings = answer.warnings

    if q.expect == "decline":
        result.passed = answer.sql is None
        result.reason = "" if result.passed else "答えられないはずの質問に SQL を作った"
    elif answer.sql is None:
        result.reason = "SQL を作らなかった" + (f"（言い換えの候補: {' / '.join(answer.suggestions)}）" if answer.suggestions else "")
    elif not is_single_select(answer.sql):
        result.reason = "AI の SQL が SELECT 1 文ではないので流さなかった"
    else:
        try:
            actual = run_sql(conn, answer.sql)
        except Exception as e:  # noqa: BLE001
            result.reason = f"AI の SQL がエラーになった: {str(e).splitlines()[0][:300]}"
        else:
            # 期待する SQL が流れないのは評価の質問の誤りなので、評価を止める
            expected = run_sql(conn, q.sql.replace("{schema}", marts_schema))
            comparison: Comparison = compare(expected, actual, mode=q.compare, match_columns=q.match_columns, rel_tol=q.tolerance)
            result.passed = comparison.ok
            result.reason = comparison.reason
            result.mapping = comparison.mapping
    result.seconds = round(time.time() - started, 1)
    return result


def summary_markdown(results: list[Result], pass_rate: float, threshold: float, schema: str) -> str:
    passed = sum(r.passed for r in results)
    verdict = "✅ 合格" if pass_rate >= threshold else "❌ 不合格"
    lines = [
        f"## semantic view の評価（{schema}）",
        "",
        f"{verdict}: 正答 {passed} / {len(results)}（{pass_rate:.0%}、しきい値 {threshold:.0%}）",
        "",
        "| | semantic view | 質問 | 検証済みの質問を使った | 理由 | request_id |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            "| {mark} | {sv} | {q} | {vq} | {reason} | `{rid}` |".format(
                mark="✅" if r.passed else "❌",
                sv=r.semantic_view.split(".")[-1],
                q=_common.md_escape(r.question) + (f"（{r.attempt} 回目）" if r.attempt > 1 else ""),
                vq=_common.md_escape(r.verified_query or "—"),
                reason=_common.md_escape(r.reason or ("断った" if r.expect == "decline" else "一致")),
                rid=r.request_id or "-",
            )
        )
    lines += [
        "",
        "AI が作った SQL と説明は、結果の JSON（Artifacts）にある。直し方は scripts/semantic_view/README.md の「評価で落ちたとき」を参照。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--schema", required=True, help="評価する semantic view があるスキーマ（DB.SCHEMA）")
    parser.add_argument("--marts-schema", help="期待する SQL で集計する marts のスキーマ（DB.SCHEMA）。省略すると --schema")
    parser.add_argument(
        "--semantic-view",
        help="評価する semantic view の名前。省略すると評価の質問のファイルの semantic_view。サンドボックスの複製を評価するときに使う",
    )
    parser.add_argument("--evals", nargs="+", required=True, help="評価の質問のファイルかディレクトリ")
    parser.add_argument("--min-pass-rate", type=float, default=0.8, help="合格とする正答率（0〜1）")
    parser.add_argument("--repeat", type=int, default=1, help="1 問を何回聞くか。AI の答えのぶれを見るときに増やす")
    parser.add_argument("--output", help="結果を JSON で書き出すファイル")
    parser.add_argument("--connection", help="~/.snowflake/connections.toml の接続名（手元で流すとき）")
    args = parser.parse_args(argv)

    schema = ".".join(_common.split_name(args.schema, 2, "--schema"))
    marts_schema = ".".join(_common.split_name(args.marts_schema, 2, "--marts-schema")) if args.marts_schema else schema
    eval_sets = load_eval_sets(args.evals)
    if args.semantic_view:
        if len(eval_sets) != 1:
            raise SystemExit("--semantic-view を指定するときは、評価の質問のファイルを1つにしてください")
        eval_sets[0].semantic_view = _common.check_identifier(args.semantic_view, "--semantic-view")

    pat = os.environ.get("SNOWFLAKE_PAT")
    if pat:
        client = AnalystClient(account=_common.env("SNOWFLAKE_ACCOUNT"), pat=pat, host=os.environ.get("SNOWFLAKE_HOST"))
    else:
        key = _common.load_private_key(_common.private_key_pem(), _common.private_key_passphrase())
        client = AnalystClient(
            account=_common.env("SNOWFLAKE_ACCOUNT"),
            user=_common.env("SNOWFLAKE_USER"),
            private_key=key,
            host=os.environ.get("SNOWFLAKE_HOST"),
        )

    conn = _common.connect(args.connection, query_tag="semantic_view_evaluate")
    results: list[Result] = []
    try:
        conn.cursor().execute("alter session set statement_timeout_in_seconds = 120")
        for eval_set in eval_sets:
            view_fqn = f"{schema}.{eval_set.semantic_view.upper()}"
            for q in eval_set.questions:
                for attempt in range(1, args.repeat + 1):
                    result = evaluate_question(conn, client, view_fqn, marts_schema, q, attempt)
                    results.append(result)
                    print(f"{'PASS' if result.passed else 'FAIL'} {eval_set.semantic_view}/{q.name} {result.reason}", flush=True)
    finally:
        conn.close()

    pass_rate = sum(r.passed for r in results) / len(results)
    markdown = summary_markdown(results, pass_rate, args.min_pass_rate, schema)
    print(markdown)
    _common.write_step_summary(markdown)
    if args.output:
        Path(args.output).write_text(
            json.dumps(
                {"schema": schema, "pass_rate": pass_rate, "min_pass_rate": args.min_pass_rate, "results": [asdict(r) for r in results]},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0 if pass_rate >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(main())
