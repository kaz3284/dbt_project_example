import re
from pathlib import Path

import pytest

import ddl
import pull

REPO_ROOT = Path(__file__).resolve().parents[3]
SV_SALES = REPO_ROOT / "dbt" / "models" / "semantic" / "sv_sales.sql"
MODEL_NAMES = {"dim_customers", "fct_orders", "mart_sales_by_region", "sv_sales"}

SAMPLE_DDL = """create or replace semantic view TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_TEST
tables (
    CUSTOMERS as TRIAL_DB.ANALYTICS.DIM_CUSTOMERS primary key (CUSTOMER_KEY),
    ORDERS as TRIAL_DB.ANALYTICS.FCT_ORDERS primary key (ORDER_KEY),
    NATIONS as SNOWFLAKE_SAMPLE_DATA.TPCH_SF1.NATION
)
relationships (ORDERS_TO_CUSTOMERS as ORDERS(CUSTOMER_KEY) references CUSTOMERS)
dimensions (ORDERS.ORDER_DATE as order_date)
metrics (ORDERS.NET_SALES as sum(orders.net_sales_amount_raw))
ai_verified_queries (
    Q1 as (
        question '地域別'
        sql 'select * from semantic_view(trial_db.semantic_sandbox.sv_sales_test metrics orders.net_sales)'
    )
);"""


def test_見出しを外して名前と本体を返す():
    name, body = ddl.strip_header(SAMPLE_DDL)
    assert name == "TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_TEST"
    assert body.startswith("tables (")
    assert not body.endswith(";")


@pytest.mark.parametrize(
    "header",
    [
        "CREATE OR REPLACE SEMANTIC VIEW DB.S.V",
        "create semantic view if not exists DB.S.V",
        'create or replace semantic view "DB"."S"."V"',
        "  create or replace secure semantic view V",
    ],
)
def test_見出しのいろいろな書き方を受け付ける(header):
    name, body = ddl.strip_header(header + "\ntables (t as DB.S.T)")
    assert body == "tables (t as DB.S.T)"
    assert ddl.split_qualified(name)[-1] == "V"


def test_semantic_view_の_DDL_でなければエラー():
    with pytest.raises(ValueError):
        ddl.strip_header("create or replace view DB.S.V as select 1")


def test_テーブルを_ref_に自分自身を_this_にする():
    body, unresolved = ddl.ddl_to_model_body(SAMPLE_DDL, ddl.ref_resolver(MODEL_NAMES))
    assert "customers as {{ ref('dim_customers') }}".upper() in body.upper()
    assert "{{ ref('fct_orders') }}" in body
    assert "semantic_view({{ this }} metrics orders.net_sales)" in body
    # dbt のモデルに無いテーブルは名前のまま残し、知らせる
    assert "SNOWFLAKE_SAMPLE_DATA.TPCH_SF1.NATION" in body
    assert unresolved == ["SNOWFLAKE_SAMPLE_DATA.TPCH_SF1.NATION"]
    # 2 つに区切られた名前（論理テーブル.列）は書き換えない
    assert "ORDERS.ORDER_DATE as order_date" in body
    assert body.endswith(")\n")


def test_引用符付きの識別子も対応づける():
    source = 'create or replace semantic view "DB"."S"."V"\ntables (o as "DB"."ANALYTICS"."FCT_ORDERS")'
    body, _ = ddl.ddl_to_model_body(source, ddl.ref_resolver(MODEL_NAMES))
    assert body == "tables (o as {{ ref('fct_orders') }})\n"


def test_4つ以上に区切られた名前は書き換えない():
    body, unresolved = ddl.replace_table_references("x as A.B.C.D", ddl.ref_resolver({"c", "d"}))
    assert body == "x as A.B.C.D"
    assert unresolved == []


def test_別の_semantic_view_への参照は書き換えない():
    body = ddl.replace_self_references("semantic_view(DB.S.OTHER metrics m)", "DB.S.V", "{{ this }}")
    assert body == "semantic_view(DB.S.OTHER metrics m)"


def test_Jinja_の区切り文字を含む_DDL_はモデルにしない():
    with pytest.raises(ValueError):
        ddl.ddl_to_model_body("create semantic view V\ntables (t as DB.S.T) comment = '{{ x }}'", ddl.ref_resolver(set()))


def test_別名で複製するときは自分自身への参照も付け替える():
    retargeted = ddl.retarget_ddl(SAMPLE_DDL, "TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_OTHER")
    assert retargeted.startswith("create or replace semantic view TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_OTHER\n")
    assert "semantic_view(TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_OTHER metrics orders.net_sales)" in retargeted
    # テーブルは本番の marts のまま
    assert "TRIAL_DB.ANALYTICS.FCT_ORDERS" in retargeted


def test_モデルのファイルを前置きと本体に分ける():
    preamble, body = ddl.split_model_file("{# 説明 #}\n{{ config(materialized='semantic_view') }}\n\ntables (x)\n")
    assert preamble == "{# 説明 #}\n{{ config(materialized='semantic_view') }}\n"
    assert body == "\ntables (x)\n"


def test_config_が無いモデルはエラー():
    with pytest.raises(ValueError):
        ddl.split_model_file("tables (x)\n")


def _render_like_snowflake(model_text: str, view_fqn: str) -> str:
    """dbt のモデルを、Snowflake が持つ定義（ref と this を展開したもの）に見立てる。"""
    _, body = ddl.split_model_file(model_text)
    body = re.sub(r"\{\{\s*ref\('([a-z_]+)'\)\s*\}\}", lambda m: f"TRIAL_DB.ANALYTICS.{m.group(1).upper()}", body)
    body = body.replace("{{ this }}", view_fqn)
    return f"create or replace semantic view {view_fqn}\n{body.strip()};"


def test_sv_sales_を書き戻すと元のモデルと同じになる():
    current = SV_SALES.read_text(encoding="utf-8")
    source_ddl = _render_like_snowflake(current, "TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_TEST")
    new_text, unresolved = pull.build_model_text(current, source_ddl, MODEL_NAMES)
    assert unresolved == []
    assert new_text == current


def test_sv_sales_の複製と書き戻しを続けても元のモデルと同じになる():
    current = SV_SALES.read_text(encoding="utf-8")
    production = _render_like_snowflake(current, "TRIAL_DB.ANALYTICS.SV_SALES")
    sandbox = ddl.retarget_ddl(production, "TRIAL_DB.SEMANTIC_SANDBOX.SV_SALES_TEST")
    new_text, _ = pull.build_model_text(current, sandbox, MODEL_NAMES)
    assert new_text == current
