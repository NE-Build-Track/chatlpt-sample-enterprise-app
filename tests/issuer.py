"""A stand-in OpenID provider on localhost: discovery, keys and the code exchange, and it signs the access
tokens an MCP client would send. Real HTTP, because the engine reads its keys with its own client."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

SCOPES = "discover jobs.run jobs.read costs.read"


class StubIssuer:
    def __init__(self) -> None:
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.accounts: dict[str, dict[str, Any]] = {}  # authorization code -> the ID token's claims
        self.exchanges: list[dict[str, str]] = []  # what each token request carried
        issuer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                issuer._answer(self, None)

            def do_POST(self) -> None:
                length = int(self.headers.get("content-length", 0))
                issuer._answer(self, self.rfile.read(length).decode())

            def log_message(self, *_: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}/realm"
        self.discovery: dict[str, Any] = {
            "issuer": self.url,
            "jwks_uri": self.url + "/keys",
            "authorization_endpoint": self.url + "/authorize",
            "token_endpoint": self.url + "/token",
        }
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def token(self, subject: str, audience: str, *, scope: str = SCOPES, **claims: Any) -> str:
        now = int(time.time())
        payload = {
            "iss": self.url,
            "sub": subject,
            "aud": audience,
            "iat": now,
            "exp": now + 300,
            "jti": f"{subject}-{now}",
            "client_id": "claude-code",
            "scope": scope,
            **claims,
        }
        return jwt.encode(payload, self._key, algorithm="RS256", headers={"kid": "k1", "typ": "at+jwt"})

    def id_token(self, claims: dict[str, Any], *, alg: str = "RS256", **header: Any) -> str:
        now = int(time.time())
        payload = {
            "iss": self.url,
            "aud": "chatlpt",
            "azp": "chatlpt",
            "iat": now,
            "exp": now + 300,
            **claims,
        }
        key: Any = self._key if alg == "RS256" else "the-clients-secret-used-as-a-key"
        return jwt.encode(payload, key, algorithm=alg, headers={"kid": "k1", **header})

    def sign_in(self, url: str, account: dict[str, Any]) -> dict[str, str]:
        """A person signs in at the authorization URL; what their browser brings back to the callback."""
        asked = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
        code = f"code-{len(self.accounts)}"
        self.accounts[code] = {"nonce": asked["nonce"], **account}
        return {"code": code, "state": asked["state"]}

    def _answer(self, request: BaseHTTPRequestHandler, form: str | None) -> None:
        path = request.path.removeprefix("/realm")
        status, body = 200, {}
        if path == "/.well-known/openid-configuration":
            body = self.discovery
        elif path == "/keys":
            public = jwt.algorithms.RSAAlgorithm.to_jwk(self._key.public_key(), as_dict=True)
            body = {"keys": [{**public, "kid": "k1", "use": "sig", "alg": "RS256"}]}
        elif path == "/token" and form is not None:
            sent = {name: values[0] for name, values in parse_qs(form).items()}
            self.exchanges.append(sent)
            if sent.get("code") in self.accounts:
                signed = self.id_token(self.accounts[sent["code"]])
                body = {
                    "access_token": "opaque",
                    "token_type": "Bearer",
                    "expires_in": 60,
                    "id_token": signed,
                }
            else:
                status, body = 400, {"error": "invalid_grant"}
        else:
            status = 404
        payload = json.dumps(body).encode()
        request.send_response(status)
        request.send_header("content-type", "application/json")
        request.send_header("content-length", str(len(payload)))
        request.end_headers()
        request.wfile.write(payload)
