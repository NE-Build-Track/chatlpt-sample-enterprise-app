"""Check who gets in to a ChatLPT that uses a company's sign-in, and what they can see. It spends nothing.

Run by hand against the local Keycloak example (docs/guides/enterprise-sign-in.md#check-it):

    DEMO_PASSWORD=... uv run python scripts/verify_access.py

It signs in as alice, bob and dave as a browser does, through the issuer's own login form; no password grant
is used. Each signs in to the website, and to the MCP endpoint as the client ``claude-code``. Then it compares
what ChatLPT answers with what it must, and writes the table to docs/references/evidence/.

It asks no question and draws no picture, so nothing is paid. It starts one empty conversation as alice and
deletes it again. Exit code: 0 when every check passed, 1 when one did not, 2 when it could not begin.
"""

import argparse
import asyncio
import hashlib
import os
import secrets
import subprocess
import sys
from base64 import urlsafe_b64encode
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from importlib.metadata import version
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
MCP_CLIENT_ID = "claude-code"  # the realm's public client for an MCP app
MCP_CALLBACK = "http://localhost:33418/callback"  # nothing listens: the code is read from the redirect
MCP_SCOPE = "openid discover jobs.run jobs.read costs.read"
OUR_TOOLS = ["chatlpt_ask", "chatlpt_conversations", "chatlpt_usage"]
NETWORK_WORDS = ("wholesale", "network")  # what a user's data must never name (D42)


class CannotContinue(Exception):
    """The run stopped: what it needs is not there, or a sign-in did not go as it does in a browser."""


# -- the table --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    area: str
    what: str
    expected: object
    got: object

    @property
    def passed(self) -> bool:
        return self.expected == self.got


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def check(self, area: str, what: str, expected: object, got: object) -> None:
        self.checks.append(Check(area, what, expected, got))

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(check.passed for check in self.checks)


def render(report: Report, facts: dict[str, str]) -> str:
    """The evidence file. An answer is shown only as it was compared: no token, cookie or password."""
    failed = sum(not check.passed for check in report.checks)
    total = len(report.checks)
    lines = [
        "# Company sign-in: who gets in, and what they see",
        "",
        "Written by `scripts/verify_access.py`. Nothing was paid: it asks no question and draws no picture.",
        "",
        f"**{total - failed} of {total} checks passed.**" + (f" {failed} failed." if failed else ""),
        "",
        "| | |",
        "| --- | --- |",
        *(f"| {_cell(name)} | {_cell(value)} |" for name, value in facts.items()),
        "",
        "| Area | Check | Expected | Got | Result |",
        "| --- | --- | --- | --- | --- |",
    ]
    for check in report.checks:
        cells = (check.area, check.what, check.expected, check.got, "pass" if check.passed else "**FAIL**")
        lines.append("| " + " | ".join(_cell(cell) for cell in cells) + " |")
    return "\n".join(lines) + "\n"


def _cell(value: object) -> str:
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    return (text or "(nothing)").replace("|", "\\|").replace("\n", " ")


# -- a person at a browser --------------------------------------------------------------------------


class _Form(HTMLParser):
    """The first form of a page: where it posts to, and its fields with what they already hold."""

    def __init__(self) -> None:
        super().__init__()
        self.action: str | None = None
        self.fields: dict[str, str] = {}
        self._inside = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "form" and self.action is None:
            self.action, self._inside = values.get("action") or "", True
        elif tag == "input" and self._inside and values.get("name"):
            self.fields[str(values["name"])] = values.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._inside = False


def login_form(page: str) -> tuple[str, dict[str, str]] | None:
    """Where the page's login form posts to, and its fields; None when the page asks for no password."""
    form = _Form()
    form.feed(page)
    if form.action is None or "password" not in form.fields:
        return None
    return form.action, form.fields


def open_browser(base: str) -> httpx.AsyncClient:
    """Cookies as a browser keeps them. On localhost it sends a Secure cookie over http too, and a local
    Keycloak marks its own so; httpx would hold them back, and Keycloak would answer that cookies are off."""

    async def on_localhost(response: httpx.Response) -> None:
        for cookie in browser.cookies.jar:
            if cookie.domain.removesuffix(".local") in ("localhost", "127.0.0.1"):
                cookie.secure = False

    browser = httpx.AsyncClient(
        base_url=base, headers={"x-chatlpt": "1"}, timeout=30, event_hooks={"response": [on_localhost]}
    )
    return browser


async def through_the_issuer(
    browser: httpx.AsyncClient, url: str, username: str, password: str, *, until: str
) -> str:
    """Follow ``url`` as a browser does, filling in the login form once, to the redirect back to ``until``."""
    answer, filled = await browser.get(url), False
    for _ in range(10):
        if answer.is_redirect:
            url = urljoin(str(answer.url), answer.headers["location"])
            if url.startswith(until):
                return url
            answer = await browser.get(url)
            continue
        form = login_form(answer.text)
        if form is None:
            raise CannotContinue(
                f"the issuer answered {username} with {answer.status_code} and no login form"
            )
        if filled:
            raise CannotContinue(f"the issuer did not take {username}'s password (DEMO_PASSWORD)")
        action, fields = form
        answer = await browser.post(
            urljoin(str(answer.url), action), data={**fields, "username": username, "password": password}
        )
        filled = True
    raise CannotContinue(f"the issuer kept redirecting {username}")


@dataclass
class Site:
    """The ChatLPT under test, and its issuer's endpoints."""

    base: str
    password: str
    issuer: dict[str, Any]


@dataclass
class Person:
    name: str
    web: httpx.AsyncClient  # their browser: ChatLPT's cookies and the issuer's
    landed: str = ""  # where the website sign-in ended
    access_token: str = ""
    id_token: str = ""

    async def status(self, method: str, path: str, **kwargs: Any) -> int:
        return (await self.web.request(method, path, **kwargs)).status_code


async def sign_in(site: Site, person: Person) -> None:
    """To the website with ChatLPT's own client, then as an MCP app does with its own."""
    started = await person.web.get("/api/auth/company/start")
    if not started.is_redirect:
        raise CannotContinue(f"ChatLPT offers no company sign-in: {started.status_code} (CHATLPT_SIGN_IN)")
    location = started.headers["location"]
    back = await through_the_issuer(
        person.web, location, person.name, site.password, until=f"{site.base}/api/auth/company/callback"
    )
    person.landed = (await person.web.get(back)).headers.get("location", "")

    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(48)
    challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    asked = {
        "response_type": "code",
        "client_id": MCP_CLIENT_ID,
        "redirect_uri": MCP_CALLBACK,
        "scope": MCP_SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    url = f"{site.issuer['authorization_endpoint']}?{urlencode(asked)}"
    back = await through_the_issuer(person.web, url, person.name, site.password, until=MCP_CALLBACK)
    brought = {name: values[0] for name, values in parse_qs(urlsplit(back).query).items()}
    if brought.get("state") != state or "code" not in brought:
        raise CannotContinue(f"the issuer gave {person.name} no code for MCP: {brought.get('error')}")
    traded = await person.web.post(
        site.issuer["token_endpoint"],
        data={
            "grant_type": "authorization_code",
            "client_id": MCP_CLIENT_ID,
            "redirect_uri": MCP_CALLBACK,
            "code": brought["code"],
            "code_verifier": verifier,
        },
    )
    if traded.status_code != 200:
        raise CannotContinue(f"the issuer gave {person.name} no token for MCP: {traded.status_code}")
    tokens = traded.json()
    person.access_token, person.id_token = tokens["access_token"], tokens.get("id_token", "")


# -- MCP --------------------------------------------------------------------------------------------


async def mcp_status(site: Site, token: str | None) -> int:
    """What the gate answers one bare request with."""
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=15) as http:
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        return (await http.post(f"{site.base}/mcp", headers=headers, json=ping)).status_code


async def mcp_view(site: Site, token: str) -> tuple[list[str], dict[str, Any], dict[str, Any]]:
    """The tools' names, the person's conversations and their usage, with the MCP SDK's own client."""
    headers = {"Authorization": f"Bearer {token}"}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=15) as http,
        Client(streamable_http_client(f"{site.base}/mcp", http_client=http)) as mcp,
    ):
        tools = sorted(tool.name for tool in (await mcp.list_tools()).tools)
        answers = []
        for free in ("chatlpt_conversations", "chatlpt_usage"):
            result = await mcp.call_tool(free, {})
            answers.append({} if result.is_error else dict(result.structured_content or {}))
    return tools, answers[0], answers[1]


def names_network(data: object) -> list[str]:
    """Every field in ``data`` that names what the network charges, and holds something."""
    if isinstance(data, list):
        return [found for item in data for found in names_network(item)]
    if not isinstance(data, dict):
        return []
    here = [k for k, v in data.items() if v is not None and any(word in k.lower() for word in NETWORK_WORDS)]
    return here + [found for value in data.values() for found in names_network(value)]


# -- the checks -------------------------------------------------------------------------------------


async def check_enrollment(report: Report, site: Site, nobody: Person) -> None:
    area = "Default enrollment is off"
    ways = (await nobody.web.get("/api/auth/providers")).json()
    offered = [name for name in ("password", "allow_signup", "company") if ways.get(name)]
    report.check(area, "Ways in that the login page is told of", ["company"], offered + ways["providers"])
    eve = {"email": f"eve-{secrets.token_hex(4)}@example.com", "password": secrets.token_urlsafe(16)}
    report.check(
        area, "Sign up with a password", 404, await nobody.status("POST", "/api/auth/signup", json=eve)
    )
    report.check(
        area, "Sign in with a password", 404, await nobody.status("POST", "/api/auth/login", json=eve)
    )
    for provider in ("google", "github"):
        status = await nobody.status("GET", f"/api/auth/oauth/{provider}/start")
        report.check(area, f"Sign in with {provider}", 404, status)
    grant = {
        "grant_type": "password",
        "client_id": MCP_CLIENT_ID,
        "username": "alice",
        "password": site.password,
    }
    refused = (await nobody.web.post(site.issuer["token_endpoint"], data=grant)).json()
    report.check(area, "The issuer's password grant", "unauthorized_client", refused.get("error", "a token"))


async def check_signed_out(report: Report, site: Site, nobody: Person) -> None:
    area = "Not signed in"
    report.check(area, "The model and its prices", 401, await nobody.status("GET", "/api/model"))
    report.check(area, "Conversations", 401, await nobody.status("GET", "/api/conversations"))
    report.check(area, "MCP with no token", 401, await mcp_status(site, None))


async def check_member(report: Report, site: Site, alice: Person) -> dict[str, Any]:
    """Alice's own view. Returns who she is on the website."""
    area = "alice, of this company"
    report.check(area, "Website sign-in ends at", "/", alice.landed)
    me = (await alice.web.get("/api/auth/me")).json()
    report.check(area, "Is an admin by signing in", False, me.get("is_admin"))
    model = (await alice.web.get("/api/model")).json()
    prices = model.get("prices") or {}
    price = f"{prices.get('input_per_m')} in, {prices.get('output_per_m')} out"
    priced = bool(prices.get("input_per_m") and prices.get("output_per_m"))
    report.check(
        area, f"Sees the chat app {model.get('app')} with its price per million ({price})", True, priced
    )
    mine = (await alice.web.get("/api/usage/me")).json()
    tools, _, usage = await mcp_view(site, alice.access_token)
    charged = "retail" in mine and "cost_usd" in usage
    report.check(area, "Sees what she was charged this month, on the website and over MCP", True, charged)
    jobs, offer = await alice.web.get("/api/jobs"), await alice.web.get("/api/jobs/pictures")
    report.check(
        area, "Her jobs page, and its picture form", [200, 200], [jobs.status_code, offer.status_code]
    )
    named = names_network([me, model, mine, usage, jobs.json(), offer.json()])
    report.check(area, "Fields that name a network cost, on the website and over MCP", [], named)
    report.check(area, "MCP tools", OUR_TOOLS, tools)
    report.check(area, "Admin page", 403, await alice.status("GET", "/api/admin/users"))
    report.check(area, "An ID token used as an MCP token", 401, await mcp_status(site, alice.id_token or "-"))
    return dict(me)


async def check_isolation(report: Report, site: Site, alice: Person, bob: Person, me: dict[str, Any]) -> None:
    area = "bob, of this company"
    report.check(area, "Website sign-in ends at", "/", bob.landed)
    him = (await bob.web.get("/api/auth/me")).json()
    report.check(
        area, "Is another user than alice", True, bool(him.get("id")) and him.get("id") != me.get("id")
    )
    made = await alice.web.post("/api/conversations")
    if made.status_code != 201:
        raise CannotContinue(f"alice could not start a conversation: {made.status_code}")
    hers = made.json()["id"]
    try:
        _, over_mcp, _ = await mcp_view(site, alice.access_token)
        seen = [row["conversation_id"] for row in over_mcp.get("conversations", [])]
        report.check(
            "alice, of this company",
            "The conversation she began on the website is hers over MCP",
            True,
            hers in seen,
        )
        path = f"/api/conversations/{hers}"
        report.check(
            "alice, of this company", "Reads it on the website", 200, await alice.status("GET", path)
        )
        report.check(area, "Reads alice's conversation", 404, await bob.status("GET", path))
        report.check(area, "Deletes alice's conversation", 404, await bob.status("DELETE", path))
        listed = [row["id"] for row in (await bob.web.get("/api/conversations")).json()]
        _, over_mcp, _ = await mcp_view(site, bob.access_token)
        listed += [row["conversation_id"] for row in over_mcp.get("conversations", [])]
        report.check(area, "Finds it in his own list, on the website or over MCP", False, hers in listed)
    finally:
        await alice.web.delete(f"/api/conversations/{hers}")


async def check_other_tenant(report: Report, site: Site, dave: Person) -> None:
    area = "dave, of another company"
    report.check(area, "Website sign-in ends at", "/login?error=wrong_company", dave.landed)
    for what, path in (
        ("A session", "/api/auth/me"),
        ("The model and its prices", "/api/model"),
        ("Conversations", "/api/conversations"),
        ("Jobs", "/api/jobs"),
    ):
        report.check(area, what, 401, await dave.status("GET", path))
    report.check(
        area, "MCP, with a good token from the issuer", 403, await mcp_status(site, dave.access_token)
    )


async def verify(base: str, password: str) -> tuple[Report, dict[str, str]]:
    """Every check against the ChatLPT at ``base``, and what it ran against."""
    base, report = base.rstrip("/"), Report()
    async with httpx.AsyncClient(timeout=15) as http:
        try:
            health = (await http.get(f"{base}/readyz")).json()
            resource = await http.get(f"{base}/.well-known/oauth-protected-resource/mcp")
            if resource.status_code != 200:
                raise CannotContinue("ChatLPT serves no MCP (CHATLPT_MCP_ENABLED)")
            issuer = resource.json()["authorization_servers"][0]
            found = await http.get(issuer.rstrip("/") + "/.well-known/openid-configuration")
            site = Site(base=base, password=password, issuer=found.raise_for_status().json())
        except (httpx.HTTPError, ValueError) as error:
            raise CannotContinue(f"ChatLPT or its issuer did not answer: {error}") from error
    facts = {"ChatLPT": f"{health['version']} at {base}", "Issuer": issuer}
    nobody, alice, bob, dave = (
        Person(name, open_browser(base)) for name in ("nobody", "alice", "bob", "dave")
    )
    try:
        await check_signed_out(report, site, nobody)  # first: a sign-up that works leaves nobody signed in
        await check_enrollment(report, site, nobody)
        for person in (alice, bob, dave):
            await sign_in(site, person)
        me = await check_member(report, site, alice)
        await check_isolation(report, site, alice, bob, me)
        await check_other_tenant(report, site, dave)
    except Exception as error:  # what was checked so far is still worth reading
        report.check("The run", "Reached the end", "yes", f"no: {error}")
    finally:
        for person in (nobody, alice, bob, dave):
            await person.web.aclose()
    return report, facts


def _commit() -> str:
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603, S607
        return done.stdout.strip()

    return (git("rev-parse", "--short", "HEAD") or "unknown") + (
        ", with changes not committed" if git("status", "--porcelain", "--untracked-files=no") else ""
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a company sign-in: who gets in, and what they see")
    parser.add_argument("--base-url", default="http://localhost:3050", help="ChatLPT's public base URL")
    parser.add_argument(
        "--out", type=Path, help="the evidence file (default: under docs/references/evidence)"
    )
    parser.add_argument("--note", help="what else to record, for example how the stack was started")
    args = parser.parse_args(argv)
    password = os.environ.get("DEMO_PASSWORD")
    if not password:
        print("set DEMO_PASSWORD: the password of the realm's users", file=sys.stderr)
        return 2
    now = datetime.now(UTC)
    try:
        report, facts = asyncio.run(verify(args.base_url, password))
    except CannotContinue as error:
        print(f"cannot begin: {error}", file=sys.stderr)
        return 2
    facts = {
        "When": f"{now:%Y-%m-%d %H:%M} UTC",
        **facts,
        "This repository": _commit(),
        "builder-core": version("livepeer-builder"),
        **({"Note": args.note} if args.note else {}),
    }
    out = args.out or ROOT / "docs" / "references" / "evidence" / f"{now:%Y-%m-%d}-company-sign-in.md"
    out.write_text(render(report, facts))
    for check in report.checks:
        if not check.passed:
            print(
                f"FAIL {check.area}: {check.what}: expected {check.expected}, got {check.got}",
                file=sys.stderr,
            )
    print(f"{sum(c.passed for c in report.checks)} of {len(report.checks)} checks passed; wrote {out}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
