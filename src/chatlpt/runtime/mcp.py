"""What the MCP endpoint needs from the engine, and the settings it must be started with (D39)."""

from dataclasses import dataclass

from livepeer_builder import EngineSettings
from livepeer_builder.api import WorkApi

from chatlpt.config import Settings
from chatlpt.runtime.company import issuer_faults

CONNECT_PATH = "/connect"  # the page where a person links their company account


@dataclass(frozen=True)
class McpHost:
    """The engine ChatLPT mounts MCP over, and the settings that say where and for whom."""

    engine: WorkApi
    settings: EngineSettings


def public_url(settings: Settings, path: str) -> str:
    return settings.public_base_url.rstrip("/") + path


def check_mcp(settings: Settings, engine_settings: EngineSettings | None) -> None:
    """Refuse a half-configured endpoint at start, naming each setting, before anything is opened."""
    if not settings.mcp_enabled:
        return
    if engine_settings is None or not engine_settings.signer_url or settings.tenant_id is None:
        raise ValueError(
            "CHATLPT_MCP_ENABLED needs the engine: "
            "set LPB_DISCOVERY_URL, LPB_SIGNER_URL and CHATLPT_TENANT_ID"
        )
    resource = public_url(settings, engine_settings.mcp_path)
    wrong = issuer_faults(settings, engine_settings)
    if engine_settings.mcp_resource != resource:
        wrong.append(f"LPB_MCP_RESOURCE must be {resource} (CHATLPT_PUBLIC_BASE_URL and LPB_MCP_PATH)")
    if wrong:
        raise ValueError("CHATLPT_MCP_ENABLED: " + "; ".join(wrong))
