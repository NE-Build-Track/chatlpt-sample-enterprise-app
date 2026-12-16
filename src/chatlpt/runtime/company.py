"""The company's issuer: the settings MCP (D39) and website sign-in (D43) share, and ChatLPT's client there.

The issuer is described once, by the engine's own settings (``LPB_AUTH=jwt`` and ``LPB_JWT_*``, builder-core's
access contract), which the engine checks. ChatLPT adds only its client, and these rules.
"""

from livepeer_builder import EngineSettings

from chatlpt.adapters.oauth import IssuerAccounts, TenantClaim
from chatlpt.config import Settings


def issuer_faults(settings: Settings, engine_settings: EngineSettings) -> list[str]:
    """What is wrong, each naming its setting."""
    ours = engine_settings.jwt_tenant_claim is not None or engine_settings.jwt_tenant_id == settings.tenant_id
    rules = (
        # an engine key would act as its own actor, and could spend with no charge in our books
        ("LPB_AUTH must be jwt alone", engine_settings.auth == ("jwt",)),
        ("LPB_JWT_ACTOR_CLAIM must be sub", engine_settings.jwt_actor_claim == "sub"),
        (
            f"LPB_JWT_TENANT_ID must be CHATLPT_TENANT_ID ({settings.tenant_id}), "
            "or set LPB_JWT_TENANT_CLAIM in its place",
            ours,
        ),
        (
            "CHATLPT_ISSUER_CLIENT_ID and CHATLPT_ISSUER_CLIENT_SECRET are required",
            bool(settings.issuer_client_id and settings.issuer_client_secret),
        ),
    )
    return [rule for rule, holds in rules if not holds]


def check_sign_in(settings: Settings, engine_settings: EngineSettings | None) -> None:
    """Refuse a half-configured company sign-in at start, before anything is opened."""
    if not settings.company_sign_in:
        return
    asked = f"CHATLPT_SIGN_IN={settings.sign_in}"
    if engine_settings is None or settings.tenant_id is None:
        raise ValueError(
            f"{asked} reads the company's issuer from the engine's settings: "
            "set LPB_DISCOVERY_URL, LPB_JWT_ISSUER and CHATLPT_TENANT_ID"
        )
    if faults := issuer_faults(settings, engine_settings):
        raise ValueError(f"{asked}: " + "; ".join(faults))


def issuer_client(settings: Settings, engine_settings: EngineSettings | None) -> IssuerAccounts | None:
    """ChatLPT's own client at the issuer, for what is turned on; None when nothing asks for it."""
    if not (settings.mcp_enabled or settings.company_sign_in):
        return None
    issuer = engine_settings.jwt_issuer if engine_settings is not None else None
    client_id, secret, tenant_id = (
        settings.issuer_client_id,
        settings.issuer_client_secret,
        settings.tenant_id,
    )
    if engine_settings is None or not (issuer and client_id and secret and tenant_id):
        raise ValueError("the company's issuer is not configured")  # the checks above refuse it first
    claim = engine_settings.jwt_tenant_claim
    return IssuerAccounts(
        issuer,
        client_id,
        secret.get_secret_value(),
        tenant=None if claim is None else TenantClaim(claim, tenant_id),
        algorithms=engine_settings.jwt_algorithms,
        leeway_s=engine_settings.jwt_leeway_s,
        allow_http=engine_settings.jwt_allow_http,
    )
