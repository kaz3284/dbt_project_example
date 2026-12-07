import pytest

import _common
import drop_schema


def test_識別子は大文字にして通す():
    assert _common.check_identifier("pr_12") == "PR_12"
    assert _common.check_identifier("SV$SALES") == "SV$SALES"


@pytest.mark.parametrize("value", ["", "1ABC", "A-B", 'A"B', "A;DROP", "A B"])
def test_SQL_に埋め込めない識別子は通さない(value):
    with pytest.raises(ValueError):
        _common.check_identifier(value)


def test_修飾名を分ける():
    assert _common.split_name("trial_db.pr_12", 2) == ["TRIAL_DB", "PR_12"]
    with pytest.raises(ValueError):
        _common.split_name("trial_db", 2)


def test_鍵を読み込める(rsa_key_pem):
    key = _common.load_private_key(rsa_key_pem)
    assert _common.private_key_der(key)[:1] == b"\x30"  # DER の SEQUENCE


@pytest.mark.parametrize("schema", ["ANALYTICS", "SEMANTIC_SANDBOX", "PR_", "PR_1X"])
def test_PR_のスキーマ以外は消さない(schema, monkeypatch):
    monkeypatch.setenv("SNOWFLAKE_DATABASE", "TRIAL_DB")

    def _no_connect(*args, **kwargs):
        raise AssertionError("接続してはいけない")

    monkeypatch.setattr(_common, "connect", _no_connect)
    with pytest.raises(SystemExit):
        drop_schema.main(["--schema", schema])
