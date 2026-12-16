"""``scripts/verify_access.py``: it passes a ChatLPT that keeps people out, and names what one lets through.

The ChatLPT is the real one, its engine included, served on localhost; only the issuer is a stand-in, with a
login page. Nothing is paid: the engine's signer and discovery are addresses where nothing listens.
"""

import asyncio
import hashlib
import importlib.util
import json
import secrets
import socket
import sys
from base64 import urlsafe_b64encode
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlencode

import pytest
import uvicorn
from livepeer_builder import EngineSettings

from chatlpt.config import Settings
from chatlpt.http import create_app
from chatlpt.runtime import Application
from tests.issuer import StubIssuer

ROOT = Path(__file__).resolve().parents[2]
TENANT = "grant-1"
PASSWORD = "the-demo-password"
NOWHERE = "http://127.0.0.1:9"


def load() -> Any:
    spec = importlib.util.spec_from_file_location("verify_access", ROOT / "scripts" / "verify_access.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["verify_access"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


script = load()


class LoginIssuer(StubIssuer):
    """The stand-in issuer with people who sign in on a page, and a public client for an MCP app."""

    people: ClassVar = {"alice": TENANT, "bob": TENANT, "dave": "rival"}
    challenges: ClassVar[dict[str, str]] = {}  # authorization code -> its PKCE challenge
    mcp_url = ""

    def _answer(self, request: BaseHTTPRequestHandler, form: str | None) -> None:
        path, _, query = request.path.removeprefix("/realm").partition("?")
        sent = {name: values[0] for name, values in parse_qs(form or "").items()}
        if path == "/authorize":
            page = f'<form action="/realm/login?{query.replace("&", "&amp;")}" method="post">'
            return self._send(
                request,
                200,
                page + '<input name="username"><input name="password"><input name="on" value="1">',
            )
        if path == "/login":
            if sent.get("password") != PASSWORD:
                return self._send(request, 200, '<form action="/realm/login"><input name="password"></form>')
            asked = {name: values[0] for name, values in parse_qs(query).items()}
            code = secrets.token_hex(8)
            name = sent["username"]
            self.accounts[code] = {
                "sub": name,
                "email": f"{name}@corp.example",
                "tenant": self.people[name],
                "nonce": asked.get("nonce"),
            }
            self.challenges[code] = asked["code_challenge"]
            back = f"{asked['redirect_uri']}?{urlencode({'code': code, 'state': asked['state']})}"
            return self._send(request, 302, "", location=back)
        if path == "/token" and sent.get("client_id") == "claude-code":
            if sent["grant_type"] != "authorization_code":
                return self._send(request, 400, json.dumps({"error": "unauthorized_client"}))
            account = self.accounts.pop(sent["code"])
            digest = hashlib.sha256(sent["code_verifier"].encode()).digest()
            assert urlsafe_b64encode(digest).rstrip(b"=").decode() == self.challenges[sent["code"]]
            token = self.token(account["sub"], self.mcp_url, tenant=account["tenant"])
            tokens = {"access_token": token, "id_token": self.id_token(account | {"aud": "claude-code"})}
            return self._send(request, 200, json.dumps(tokens))
        return super()._answer(request, form)

    def _send(self, request: BaseHTTPRequestHandler, status: int, body: str, *, location: str = "") -> None:
        request.send_response(status)
        if location:
            request.send_header("location", location)
        request.send_header("content-length", str(len(body)))
        request.end_headers()
        request.wfile.write(body.encode())


@pytest.fixture(scope="module")
def idp() -> Iterator[LoginIssuer]:
    issuer = LoginIssuer()
    yield issuer
    issuer.close()


@asynccontextmanager
async def chatlpt(
    tmp_path: Path, idp: LoginIssuer, *, sign_in: str, engine: dict[str, object]
) -> AsyncIterator[str]:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    idp.mcp_url = f"{base}/mcp"
    settings = Settings.model_validate(
        {
            "database_url": f"sqlite+aiosqlite:///{tmp_path}/app.db",
            "static_dir": "/nonexistent",
            "session_secret": "s",
            "public_base_url": base,
            "tenant_id": TENANT,
            "sign_in": sign_in,
            "mcp_enabled": True,
            "issuer_client_id": "chatlpt",
            "issuer_client_secret": "its-secret",
            "pricing_file": str(ROOT / "config/pricing/qwen3.8-27b.json"),
            "image_pricing_file": str(ROOT / "config/pricing/flux-2-klein-4b.json"),
            "voice_pricing_file": str(ROOT / "config/pricing/voice-agent.json"),
        }
    )
    engine_settings = EngineSettings.model_validate(
        {
            "database_url": f"sqlite+aiosqlite:///{tmp_path}/engine.db",
            "log_json": False,
            "signer_url": NOWHERE,
            "discovery_url": f"{NOWHERE}/discovery",
            "auth": ("jwt",),
            "jwt_issuer": idp.url,
            "jwt_audience": ("chatlpt-rest",),
            "jwt_allow_http": True,
            "mcp_resource": idp.mcp_url,
            **engine,
        }
    )
    app = await Application.from_settings(settings, engine_settings)
    server = uvicorn.Server(uvicorn.Config(create_app(app), host="127.0.0.1", port=port, log_config=None))
    serving = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110  (uvicorn has only the flag)
        await asyncio.sleep(0.01)
    try:
        yield base
    finally:
        server.should_exit = True
        await serving


def failed(report: Any) -> set[tuple[str, str]]:
    return {(check.area.split(",")[0], check.what) for check in report.checks if not check.passed}


async def test_a_chatlpt_for_one_company_passes(tmp_path: Path, idp: LoginIssuer) -> None:
    engine: dict[str, object] = {"jwt_tenant_claim": "tenant"}
    async with chatlpt(tmp_path, idp, sign_in="company", engine=engine) as base:
        report, facts = await script.verify(base + "/", PASSWORD)
    assert failed(report) == set() and report.passed and len(report.checks) == 31
    assert facts["Issuer"] == idp.url and base in facts["ChatLPT"]
    written = script.render(report, facts)
    assert "**31 of 31 checks passed.**" in written and PASSWORD not in written and "eyJ" not in written


async def test_one_that_lets_everybody_in_fails_where_it_does(tmp_path: Path, idp: LoginIssuer) -> None:
    engine: dict[str, object] = {"jwt_tenant_id": TENANT}  # whoever the issuer knows is of this tenant
    async with chatlpt(tmp_path, idp, sign_in="both", engine=engine) as base:
        report, _ = await script.verify(base, PASSWORD)
    assert not report.passed
    assert failed(report) == {
        ("Default enrollment is off", "Ways in that the login page is told of"),
        ("Default enrollment is off", "Sign up with a password"),
        ("Default enrollment is off", "Sign in with a password"),
        ("dave", "Website sign-in ends at"),
        ("dave", "A session"),
        ("dave", "The model and its prices"),
        ("dave", "Conversations"),
        ("dave", "Jobs"),
        ("dave", "MCP, with a good token from the issuer"),
    }


async def test_a_run_that_stops_says_why_and_fails(tmp_path: Path, idp: LoginIssuer) -> None:
    engine: dict[str, object] = {"jwt_tenant_claim": "tenant"}
    async with chatlpt(tmp_path, idp, sign_in="company", engine=engine) as base:
        report, _ = await script.verify(base, "wrong")
    assert failed(report) == {("The run", "Reached the end")} and "DEMO_PASSWORD" in report.checks[-1].got


def test_it_cannot_begin_without_a_password_or_a_chatlpt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "evidence.md"
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    assert script.main(["--out", str(out)]) == 2 and "DEMO_PASSWORD" in capsys.readouterr().err
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    assert script.main(["--base-url", NOWHERE, "--out", str(out)]) == 2
    assert "did not answer" in capsys.readouterr().err and not out.exists()


def test_the_file_is_written_and_the_exit_code_says_whether_it_passed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = script.Report()

    async def verify(base: str, password: str) -> Any:
        return report, {"Issuer": "https://login.example"}

    monkeypatch.setattr(script, "verify", verify)
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    out = tmp_path / "evidence.md"
    assert script.main(["--out", str(out)]) == 1  # nothing checked is not a pass
    report.check("a", "b", [], [])
    assert (
        script.main(["--out", str(out), "--note", "by hand"]) == 0 and "| Note | by hand |" in out.read_text()
    )
    report.check("a", "a | pipe", 404, 200)
    assert script.main(["--out", str(out)]) == 1
    assert "| a | a \\| pipe | 404 | 200 | **FAIL** |" in out.read_text()
    assert "expected 404, got 200" in capsys.readouterr().err


def test_the_login_form_is_read_with_its_hidden_fields() -> None:
    page = (
        '<input name="outside"><form action="/go?a=1&amp;b=2"><input type="hidden" name="h" value="x">'
        '<input name="password"></form><form action="/other"><input name="late"></form>'
    )
    assert script.login_form(page) == ("/go?a=1&b=2", {"h": "x", "password": ""})
    assert script.login_form('<form action="/search"><input name="q"></form>') is None
    assert script.login_form("<p>We are sorry</p>") is None


def test_a_field_that_names_the_networks_cost_is_found_wherever_it_is() -> None:
    assert script.names_network({"a": [{"wholesale": {"amount": "1"}}], "network": None}) == ["wholesale"]
    assert script.names_network({"retail": "1", "list": [1, "network"]}) == []


def test_the_local_realm_has_the_people_and_the_claim_the_check_needs() -> None:
    """The realm and the compose file beside it, as the script and the guide describe them."""
    realm = json.loads((ROOT / "deploy/keycloak/realm-chatlpt.json").read_text())
    tenants = {user["username"]: user["attributes"]["tenant"] for user in realm["users"]}
    ours = ["${CHATLPT_TENANT_ID}"]
    assert tenants == {"alice": ours, "bob": ours, "dave": ["rival"]}
    clients = {client["clientId"]: client for client in realm["clients"]}
    assert not any(client["directAccessGrantsEnabled"] for client in clients.values())
    assert all("tenant" in client["defaultClientScopes"] for client in clients.values())
    assert script.MCP_CALLBACK in clients[script.MCP_CLIENT_ID]["redirectUris"]
    compose = (ROOT / "deploy/keycloak/compose.yaml").read_text()
    assert "LPB_JWT_TENANT_CLAIM: tenant" in compose
    [profile] = realm["components"]["org.keycloak.userprofile.UserProfileProvider"]
    attributes = json.loads(profile["config"]["kc.user.profile.config"][0])["attributes"]
    edits = {attribute["name"]: attribute["permissions"]["edit"] for attribute in attributes}
    assert edits["tenant"] == ["admin"]  # or a person could move themselves to another company
