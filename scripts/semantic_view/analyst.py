"""Cortex Analyst の REST API（/api/v2/cortex/analyst/message）を呼ぶ。

キーペアで作った JWT で認証する。Cortex Analyst は SQL を作るだけで実行しない。
問い合わせはユーザーの既定のロールとウェアハウスで行われるので、CI のユーザーには
DEFAULT_ROLE と DEFAULT_WAREHOUSE を設定しておく（snowflake_setup/semantic/02_ci_users.sql）。
"""

from __future__ import annotations

import base64
import hashlib
import time
from dataclasses import dataclass, field

import requests

ENDPOINT = "/api/v2/cortex/analyst/message"
# JWT の有効期限の上限は 1 時間。余裕を持って少し短くする
JWT_LIFETIME_SECONDS = 59 * 60
RETRY_STATUS = {429, 500, 502, 503, 504}


def account_for_jwt(account: str) -> str:
    """JWT の iss / sub に入れるアカウント名。

    大文字にし、アカウントロケーターに付いたリージョン（xy12345.ap-northeast-1.aws の .ap-northeast-1.aws）を外す。
    組織名-アカウント名（myorg-myaccount）の形はそのまま大文字にする。
    """
    return account.split(".")[0].upper()


def host_for_account(account: str) -> str:
    """REST API のホスト名。ホスト名に _ は使えないので - にする。"""
    return f"{account.lower().replace('_', '-')}.snowflakecomputing.com"


def public_key_fingerprint(private_key) -> str:
    """Snowflake に登録した公開鍵の指紋（SHA256:...）。DESC USER の RSA_PUBLIC_KEY_FP と同じ値になる。"""
    from cryptography.hazmat.primitives import serialization

    der = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return "SHA256:" + base64.b64encode(hashlib.sha256(der).digest()).decode()


def make_jwt(account: str, user: str, private_key, now: int | None = None) -> str:
    import jwt

    acct = account_for_jwt(account)
    usr = user.upper()
    issued_at = int(now if now is not None else time.time())
    payload = {
        "iss": f"{acct}.{usr}.{public_key_fingerprint(private_key)}",
        "sub": f"{acct}.{usr}",
        "iat": issued_at,
        "exp": issued_at + JWT_LIFETIME_SECONDS,
    }
    return jwt.encode(payload, private_key, algorithm="RS256")


@dataclass
class AnalystAnswer:
    """Cortex Analyst の答え。"""

    sql: str | None = None
    text: str = ""
    suggestions: list[str] = field(default_factory=list)
    # 検証済みの質問（AI_VERIFIED_QUERIES）を使ったときの、その名前
    verified_query: str | None = None
    request_id: str | None = None
    warnings: list[str] = field(default_factory=list)


def parse_response(body: dict) -> AnalystAnswer:
    """REST API の応答を読む。

    message.content は種類（type）ごとの要素の並び:
      text        AI の説明（どの指標・区分として解釈したか）
      sql         生成した SQL（statement）。confidence.verified_query_used に使った検証済みの質問が入る
      suggestions 質問が曖昧で SQL を作れなかったときの言い換えの候補
    """
    answer = AnalystAnswer(request_id=body.get("request_id"))
    for item in (body.get("message") or {}).get("content") or []:
        kind = item.get("type")
        if kind == "text":
            answer.text = "\n".join(filter(None, [answer.text, item.get("text", "")]))
        elif kind == "sql":
            answer.sql = item.get("statement")
            used = (item.get("confidence") or {}).get("verified_query_used")
            if isinstance(used, dict):
                answer.verified_query = used.get("name") or used.get("question") or "（名前なし）"
            elif used:
                answer.verified_query = str(used)
        elif kind == "suggestions":
            answer.suggestions.extend(item.get("suggestions") or [])
    for warning in body.get("warnings") or []:
        answer.warnings.append(warning.get("message", str(warning)) if isinstance(warning, dict) else str(warning))
    return answer


class AnalystClient:
    """Cortex Analyst に1問ずつ聞く。会話の履歴は持たない（評価の質問は1問で完結させる）。

    認証は、キーペア（user と private_key。GitHub Actions）か、
    Programmatic Access Token（pat。開発者の手元）のどちらか。
    """

    def __init__(
        self,
        account: str,
        user: str | None = None,
        private_key=None,
        pat: str | None = None,
        host: str | None = None,
        timeout: int = 120,
    ):
        if not pat and not (user and private_key is not None):
            raise ValueError("キーペア（user と private_key）か PAT のどちらかが要ります")
        self.account = account
        self.user = user
        self.private_key = private_key
        self.pat = pat
        self.url = f"https://{host or host_for_account(account)}{ENDPOINT}"
        self.timeout = timeout
        self._token: str | None = None
        self._token_issued_at = 0.0
        self.session = requests.Session()

    def _auth_headers(self) -> dict[str, str]:
        if self.pat:
            return {
                "Authorization": f"Bearer {self.pat}",
                "X-Snowflake-Authorization-Token-Type": "PROGRAMMATIC_ACCESS_TOKEN",
            }
        # 有効期限の少し前に作り直す
        if self._token is None or time.time() - self._token_issued_at > JWT_LIFETIME_SECONDS - 300:
            self._token_issued_at = time.time()
            self._token = make_jwt(self.account, self.user, self.private_key, now=int(self._token_issued_at))
        return {"Authorization": f"Bearer {self._token}", "X-Snowflake-Authorization-Token-Type": "KEYPAIR_JWT"}

    def ask(self, semantic_view: str, question: str, attempts: int = 3) -> AnalystAnswer:
        body = {
            "messages": [{"role": "user", "content": [{"type": "text", "text": question}]}],
            "semantic_view": semantic_view,
        }
        for attempt in range(1, attempts + 1):
            response = self.session.post(
                self.url,
                json=body,
                headers={
                    **self._auth_headers(),
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                timeout=self.timeout,
            )
            if response.status_code in RETRY_STATUS and attempt < attempts:
                time.sleep(2**attempt)
                continue
            if response.status_code != 200:
                # 本文には Snowflake の request_id とエラーの説明が入る。認証情報は入らない
                raise RuntimeError(f"Cortex Analyst がエラーを返しました（HTTP {response.status_code}）: {response.text[:500]}")
            return parse_response(response.json())
        raise RuntimeError("Cortex Analyst の呼び出しに失敗しました")
