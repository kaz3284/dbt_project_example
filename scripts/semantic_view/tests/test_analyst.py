import base64

import jwt
import pytest

import analyst


@pytest.mark.parametrize(
    ("account", "expected"),
    [
        ("myorg-myaccount", "MYORG-MYACCOUNT"),
        ("xy12345.ap-northeast-1.aws", "XY12345"),
        ("XY12345", "XY12345"),
    ],
)
def test_JWT_に入れるアカウント名(account, expected):
    assert analyst.account_for_jwt(account) == expected


@pytest.mark.parametrize(
    ("account", "expected"),
    [
        ("myorg-my_account", "myorg-my-account.snowflakecomputing.com"),
        ("xy12345.ap-northeast-1.aws", "xy12345.ap-northeast-1.aws.snowflakecomputing.com"),
    ],
)
def test_REST_API_のホスト名(account, expected):
    assert analyst.host_for_account(account) == expected


def test_公開鍵の指紋は_SHA256_の_base64(rsa_key):
    fingerprint = analyst.public_key_fingerprint(rsa_key)
    assert fingerprint.startswith("SHA256:")
    assert len(base64.b64decode(fingerprint.removeprefix("SHA256:"))) == 32


def test_JWT_の中身(rsa_key):
    token = analyst.make_jwt("myorg-myaccount", "ci_user", rsa_key, now=1_700_000_000)
    claims = jwt.decode(token, rsa_key.public_key(), algorithms=["RS256"], options={"verify_exp": False})
    fingerprint = analyst.public_key_fingerprint(rsa_key)
    assert claims["iss"] == f"MYORG-MYACCOUNT.CI_USER.{fingerprint}"
    assert claims["sub"] == "MYORG-MYACCOUNT.CI_USER"
    assert claims["exp"] - claims["iat"] <= 3600


def test_応答を読む():
    body = {
        "request_id": "req-1",
        "message": {
            "role": "analyst",
            "content": [
                {"type": "text", "text": "地域別の純売上として解釈しました"},
                {
                    "type": "sql",
                    "statement": "select 1",
                    "confidence": {"verified_query_used": {"name": "net_sales_by_region_month", "question": "q"}},
                },
            ],
        },
        "warnings": [{"message": "w1"}],
    }
    answer = analyst.parse_response(body)
    assert answer.sql == "select 1"
    assert answer.text == "地域別の純売上として解釈しました"
    assert answer.verified_query == "net_sales_by_region_month"
    assert answer.request_id == "req-1"
    assert answer.warnings == ["w1"]


def test_SQL_を作らなかった応答を読む():
    body = {
        "message": {
            "content": [
                {"type": "text", "text": "このデータでは答えられません"},
                {"type": "suggestions", "suggestions": ["地域別の純売上は？"]},
            ]
        }
    }
    answer = analyst.parse_response(body)
    assert answer.sql is None
    assert answer.verified_query is None
    assert answer.suggestions == ["地域別の純売上は？"]


class _Response:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}
        self.text = str(body)

    def json(self):
        return self._body


def test_キーペアで聞き_一時的なエラーはやり直す(rsa_key, monkeypatch):
    client = analyst.AnalystClient("myorg-myaccount", user="ci_user", private_key=rsa_key)
    calls = []
    responses = [_Response(503), _Response(200, {"message": {"content": [{"type": "sql", "statement": "select 1"}]}})]

    def fake_post(url, json, headers, timeout):
        calls.append((url, json, headers))
        return responses.pop(0)

    monkeypatch.setattr(client.session, "post", fake_post)
    monkeypatch.setattr(analyst.time, "sleep", lambda _: None)
    answer = client.ask("TRIAL_DB.PR_1.SV_SALES", "地域別の売上")

    assert answer.sql == "select 1"
    assert len(calls) == 2
    url, body, headers = calls[0]
    assert url == "https://myorg-myaccount.snowflakecomputing.com/api/v2/cortex/analyst/message"
    assert body["semantic_view"] == "TRIAL_DB.PR_1.SV_SALES"
    assert body["messages"][0]["content"][0]["text"] == "地域別の売上"
    assert headers["X-Snowflake-Authorization-Token-Type"] == "KEYPAIR_JWT"
    assert headers["Authorization"].startswith("Bearer ")


def test_PAT_で聞く(monkeypatch):
    client = analyst.AnalystClient("myorg-myaccount", pat="token-123")
    seen = {}

    def fake_post(url, json, headers, timeout):
        seen.update(headers)
        return _Response(200, {"message": {"content": []}})

    monkeypatch.setattr(client.session, "post", fake_post)
    client.ask("DB.S.V", "q")
    assert seen["Authorization"] == "Bearer token-123"
    assert seen["X-Snowflake-Authorization-Token-Type"] == "PROGRAMMATIC_ACCESS_TOKEN"


def test_エラーの応答は例外にする(monkeypatch):
    client = analyst.AnalystClient("myorg-myaccount", pat="token-123")
    monkeypatch.setattr(client.session, "post", lambda *a, **k: _Response(400, {"message": "bad"}))
    with pytest.raises(RuntimeError, match="HTTP 400"):
        client.ask("DB.S.V", "q")


def test_認証情報が無ければ作れない():
    with pytest.raises(ValueError):
        analyst.AnalystClient("myorg-myaccount")
