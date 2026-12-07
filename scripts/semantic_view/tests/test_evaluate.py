from pathlib import Path

import pytest

import evaluate
from analyst import AnalystAnswer

EVALS_DIR = Path(__file__).resolve().parents[1] / "evals"


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("select 1", True),
        ("SELECT region FROM semantic_view(DB.S.V metrics m)", True),
        ("with t as (select 1) select * from t", True),
        ("-- コメント\n/* 説明 */\nselect 1;", True),
        ("select 1; drop table t", False),
        ("insert into t select 1", False),
        ("delete from t", False),
    ],
)
def test_SELECT_1_文だけを流す(sql, expected):
    assert evaluate.is_single_select(sql) is expected


def test_リポジトリの評価の質問を読める():
    sets = evaluate.load_eval_sets([str(EVALS_DIR)])
    assert {s.semantic_view for s in sets} == {"sv_sales"}
    for s in sets:
        assert any(q.expect == "decline" for q in s.questions), "答えられない質問も入れる"
        for q in s.questions:
            if q.expect == "answer":
                assert "{schema}" in q.sql, f"{q.name}: 期待する SQL は {{schema}} のテーブルから集計する"


def test_評価の質問は検証済みの質問と重ならない():
    model = (Path(__file__).resolve().parents[3] / "dbt" / "models" / "semantic" / "sv_sales.sql").read_text(encoding="utf-8")
    for s in evaluate.load_eval_sets([str(EVALS_DIR)]):
        for q in s.questions:
            assert f"question '{q.question}'" not in model, f"{q.name} は検証済みの質問と同じ"


def test_期待する_SQL_が無い質問はエラー(tmp_path):
    path = tmp_path / "bad.yml"
    path.write_text("semantic_view: sv_sales\nquestions:\n  - name: q\n    question: 売上は？\n", encoding="utf-8")
    with pytest.raises(ValueError, match="期待する SQL"):
        evaluate.load_eval_sets([str(path)])


class _FakeClient:
    def __init__(self, answer):
        self.answer = answer

    def ask(self, semantic_view, question):
        return self.answer


class _FakeCursor:
    def __init__(self, tables):
        self.tables = tables
        self.description = None
        self._rows = []

    def execute(self, sql, params=None):
        for marker, (columns, rows) in self.tables.items():
            if marker in sql:
                if columns is None:
                    raise RuntimeError(rows)
                self.description = [(c,) for c in columns]
                self._rows = rows
                return
        raise AssertionError(f"想定していない SQL: {sql}")

    def fetchmany(self, n):
        return self._rows[:n]

    def close(self):
        pass


class _FakeConn:
    def __init__(self, tables):
        self.tables = tables
        self.executed = []

    def cursor(self):
        return _FakeCursor(self.tables)

    def close(self):
        pass


def _question(**kwargs):
    base = {"name": "q", "question": "1995年の地域別の売上"}
    base.update(kwargs)
    return evaluate.Question(**base)


def test_答えが一致すれば正解():
    conn = _FakeConn(
        {
            "semantic_view(": (["REGION", "NET_SALES"], [("ASIA", 1.0), ("EUROPE", 2.0)]),
            "TRIAL_DB.PR_1.fct_orders": (["REGION_NAME", "NET_SALES"], [("EUROPE", 2), ("ASIA", 1)]),
        }
    )
    client = _FakeClient(AnalystAnswer(sql="select * from semantic_view(TRIAL_DB.PR_1.SV_SALES metrics orders.net_sales)"))
    q = _question(sql="select region_name, sum(net_sales_amount) from {schema}.fct_orders group by 1")
    result = evaluate.evaluate_question(conn, client, "TRIAL_DB.PR_1.SV_SALES", "TRIAL_DB.PR_1", q, 1)
    assert result.passed, result.reason


def test_答えられない質問に_SQL_を作らなければ正解():
    client = _FakeClient(AnalystAnswer(sql=None, text="このデータでは答えられません"))
    result = evaluate.evaluate_question(_FakeConn({}), client, "DB.S.V", "DB.S", _question(expect="decline"), 1)
    assert result.passed


def test_答えられない質問に_SQL_を作ったら不正解():
    client = _FakeClient(AnalystAnswer(sql="select 1"))
    result = evaluate.evaluate_question(_FakeConn({}), client, "DB.S.V", "DB.S", _question(expect="decline"), 1)
    assert not result.passed


def test_AI_の_SQL_がエラーなら不正解():
    conn = _FakeConn({"semantic_view(": (None, "SQL compilation error")})
    client = _FakeClient(AnalystAnswer(sql="select * from semantic_view(DB.S.V metrics x)"))
    result = evaluate.evaluate_question(conn, client, "DB.S.V", "DB.S", _question(sql="select 1 from {schema}.t"), 1)
    assert not result.passed
    assert "エラー" in result.reason


def test_SELECT_でない_SQL_は流さない():
    client = _FakeClient(AnalystAnswer(sql="drop table t"))
    result = evaluate.evaluate_question(_FakeConn({}), client, "DB.S.V", "DB.S", _question(sql="select 1 from {schema}.t"), 1)
    assert not result.passed
    assert "流さなかった" in result.reason


def test_Cortex_Analyst_の失敗は不正解にして続ける():
    class _Broken:
        def ask(self, semantic_view, question):
            raise RuntimeError("HTTP 500")

    result = evaluate.evaluate_question(_FakeConn({}), _Broken(), "DB.S.V", "DB.S", _question(sql="select 1"), 1)
    assert not result.passed
    assert "HTTP 500" in result.reason


def test_サマリーに合否と正答率を書く():
    results = [
        evaluate.Result("DB.S.SV_SALES", "a", "質問A", "answer", 1, True),
        evaluate.Result("DB.S.SV_SALES", "b", "質問B", "decline", 1, False, reason="SQL を作った", verified_query="vq1"),
    ]
    markdown = evaluate.summary_markdown(results, 0.5, 0.8, "DB.S")
    assert "❌ 不合格" in markdown
    assert "正答 1 / 2" in markdown
    assert "vq1" in markdown


def test_サンドボックスの複製を本番の_marts_を正解にして評価できる(monkeypatch, tmp_path):
    evals = tmp_path / "sv_sales.yml"
    evals.write_text(
        "semantic_view: sv_sales\n"
        "questions:\n"
        "  - name: q\n"
        "    question: 注文は何件？\n"
        "    sql: select count(*) as n from {schema}.fct_orders\n",
        encoding="utf-8",
    )
    conn = _FakeConn(
        {
            "alter session": ([], []),
            "semantic_view(": (["ORDER_COUNT"], [(3,)]),
            # 期待する SQL は --marts-schema のテーブルから集計する
            "TRIAL_DB.ANALYTICS.fct_orders": (["N"], [(3,)]),
        }
    )
    asked = []

    class _Client:
        def __init__(self, **kwargs):
            pass

        def ask(self, semantic_view, question):
            asked.append(semantic_view)
            return AnalystAnswer(sql="select * from semantic_view(x metrics orders.order_count)")

    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "ORG-ACCOUNT")
    monkeypatch.setenv("SNOWFLAKE_PAT", "token")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(evaluate, "AnalystClient", _Client)
    monkeypatch.setattr(evaluate._common, "connect", lambda *args, **kwargs: conn)

    code = evaluate.main(
        [
            "--schema", "TRIAL_DB.SEMANTIC_SANDBOX",
            "--semantic-view", "sv_sales_taro",
            "--marts-schema", "TRIAL_DB.ANALYTICS",
            "--evals", str(evals),
        ]
    )
    assert code == 0
    assert asked == ["TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_TARO"]


def test_複製の名前を指定するときは評価の質問のファイルを1つにする(tmp_path):
    for name in ("a.yml", "b.yml"):
        (tmp_path / name).write_text(
            "semantic_view: sv_sales\nquestions:\n  - name: q\n    question: 利益率は？\n    expect: decline\n",
            encoding="utf-8",
        )
    with pytest.raises(SystemExit, match="1つ"):
        evaluate.main(["--schema", "DB.S", "--semantic-view", "SV_X", "--evals", str(tmp_path)])
