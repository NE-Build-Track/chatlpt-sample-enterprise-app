"""Config layer: application settings from ``CHATLPT_*`` variables (docs/RELIABILITY.md#configuration).

The embedded engine has its own ``LPB_*`` settings (``EngineSettings``); this module does not duplicate
them. This is the only module that reads the environment (tests/structure/test_settings.py).
"""

import logging
import os
from collections.abc import Mapping
from decimal import Decimal
from typing import Literal

from pydantic import Field, SecretStr

from chatlpt.contracts import Contract, ImageApi

_LOG = logging.getLogger(__name__)
ENV_PREFIX = "CHATLPT_"
DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./chatlpt.db"
DEFAULT_SYSTEM_PROMPT = (
    "You are ChatLPT, a helpful assistant running on the Livepeer network. "
    "Answer clearly and concisely. Use Markdown when it helps."
)


class Settings(Contract):
    # persistence
    database_url: str = DEFAULT_DATABASE_URL
    auto_migrate: bool = True

    # http
    public_base_url: str = "http://localhost:3050"  # OAuth callbacks are built from this (D18)
    http_host: str = "127.0.0.1"
    http_port: int = Field(default=3050, ge=1, le=65535)
    static_dir: str = "web/dist"
    session_secret: SecretStr | None = None  # required to serve; `chatlpt gen-secret` prints one
    session_ttl_hours: int = Field(default=24 * 14, ge=1)
    secure_cookies: bool = False  # set true behind TLS
    trust_forwarded_for: bool = False  # behind a reverse proxy: rate-limit by X-Forwarded-For (D26)
    trusted_proxy_hops: int = Field(default=1, ge=1, le=10)  # our own proxies, each adding one entry to it

    # identity. Who may sign in to the website (plan 13, D43): "local" is email and password, with Google and
    # GitHub when configured; "company" is accounts of the company's issuer and no others; "both" is both. The
    # issuer is the engine's (LPB_JWT_*) and ChatLPT's client there is issuer_client_*, as for MCP below.
    sign_in: Literal["local", "company", "both"] = "local"
    allow_signup: bool = True  # D5; open by default; close it for a public deployment (docs/RELIABILITY.md)
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None

    # MCP (plan 11, D39): Claude Code, ChatGPT and other MCP clients use ChatLPT as the person signed in. The
    # tokens' issuer and the endpoint are the engine's settings (LPB_AUTH, LPB_JWT_*, LPB_MCP_RESOURCE); these
    # are ChatLPT's own client at that issuer, with which a person proves their company account.
    mcp_enabled: bool = False
    issuer_client_id: str | None = None
    issuer_client_secret: SecretStr | None = None

    # the model
    chat_app: str = "blueclaw/chat/qwen3.8-27b"  # D40
    # D8: only runners on these orchestrators are offered to the engine (comma-separated URLs)
    approved_orchestrators: str = (
        "https://orch-us-central.xodeapp.xyz:18935,https://us-central-metrics.speedybird.xyz:28935,"
        "https://orch-eu-central.open-pool.com:443,https://hky.eliteencoder.net:8936,"
        "https://ai1.eliteencoder.net:8936,https://ai3.eliteencoder.net:8936"
    )
    # D31: ChatLPT's tenant at the embedded engine, which is its grant's id (builder-core D83), and what each
    # user is allotted from that grant before their first paid call. Without a tenant the app cannot pay.
    tenant_id: str | None = Field(default=None, min_length=1, max_length=200)
    user_allotment_usd: Decimal = Field(default=Decimal("0.25"), ge=0, le=100)
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    temperature: Decimal = Field(default=Decimal("0.7"), ge=0, le=2)
    max_output_tokens: int = Field(default=32_768, ge=1)  # answer + thinking; the network bills per second
    # False for a chat model that cannot think: its runner may refuse to be asked (D35). Only this says so.
    chat_thinking: bool = True
    default_thinking: Literal["off", "low", "medium", "high"] = "medium"  # per conversation (D24)
    thinking_budget_low: int = Field(default=1024, ge=1)  # chain-of-thought caps per level (vLLM/Qwen)
    thinking_budget_medium: int = Field(default=4096, ge=1)
    thinking_budget_high: int = Field(default=16_384, ge=1)
    reply_timeout_s: float = Field(default=300.0, gt=0, le=3600)
    reply_idle_timeout_s: float = Field(
        default=60.0, gt=0, le=3600
    )  # longest silence inside a streamed reply
    context_window_override: int | None = Field(default=None, ge=1)  # last resort (D14)
    model_info_ttl_hours: int = Field(default=24, ge=1)
    history_turn_limit: int = Field(default=60, ge=1)

    # images (D25): the assistant draws through a tool call; the app runs the image app and keeps the file
    image_app: str = "text-to-image"  # D37
    # The format the image app speaks (D30): "openai" is OpenAI's image request, as the default app takes;
    # "fal" is the fal FLUX app, comfystream/fal-flux-schnell.
    image_api: ImageApi = "openai"
    # The model an "openai" request names (D45): the one the app's runner serves. The runner may refuse any
    # other name after the request is paid.
    image_model: str = Field(default="black-forest-labs/FLUX.2-klein-4B", min_length=1)
    tools_enabled: bool = True
    images_dir: str = "./.local/images"
    image_retention_days: int = Field(default=30, ge=1)
    image_pricing_file: str = "config/pricing/flux-2-klein-4b.json"

    # voice (plan 09, D32): a spoken call with the network's persistent voice runner, relayed by ChatLPT
    voice_enabled: bool = False  # the operator's flag; off until a funded account is chosen for rollout
    voice_users: str = ""  # comma-separated emails allowed to call; empty allows every signed-in user
    voice_app: str = "live/voice-agent"
    voice_name: str = Field(default="alloy", min_length=1, max_length=64)  # the runner's default
    voice_max_call_s: int = Field(default=120, ge=15, le=1800)  # one call's wall-clock cap
    voice_daily_seconds: int = Field(default=600, ge=0, le=86_400)  # each user's spoken time per UTC day
    voice_pricing_file: str = "config/pricing/voice-agent.json"

    # billing
    pricing_file: str = "config/pricing/qwen3.8-27b.json"

    # operations
    log_json: bool = True

    @property
    def local_sign_in(self) -> bool:
        return self.sign_in != "company"

    @property
    def company_sign_in(self) -> bool:
        return self.sign_in != "local"

    @property
    def approved_orchestrator_hosts(self) -> frozenset[str]:
        from urllib.parse import urlparse

        hosts = (urlparse(u.strip()).hostname for u in self.approved_orchestrators.split(",") if u.strip())
        return frozenset(h.lower() for h in hosts if h)

    @property
    def voice_user_emails(self) -> frozenset[str]:
        return frozenset(e.strip().lower() for e in self.voice_users.split(",") if e.strip())

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        """Build settings from ``CHATLPT_<FIELD>`` variables; unset variables keep their defaults."""
        source = os.environ if env is None else env
        values: dict[str, str] = {}
        for name in cls.model_fields:
            raw = source.get(ENV_PREFIX + name.upper())
            if raw is not None and raw != "":
                values[name] = raw
        if source.get(ENV_PREFIX + "ADMIN_EMAILS"):
            _LOG.warning(
                "CHATLPT_ADMIN_EMAILS is no longer read; grant admin with `chatlpt make-admin EMAIL` (D26)",
                extra={"event": "config.admin_emails_ignored"},
            )
        return cls.model_validate(values)
