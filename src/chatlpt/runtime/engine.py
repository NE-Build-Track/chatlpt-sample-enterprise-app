"""Build the embedded BuilderEngine from its settings, its discovery filtered for ChatLPT (D8, D14)."""

import dataclasses
import logging
from collections.abc import Callable
from decimal import Decimal

from livepeer_builder import BuilderEngine, EngineParts, EngineSettings
from livepeer_builder.protocols import Authenticator

from chatlpt.adapters.discovery import FilteredDiscovery
from chatlpt.protocols import Clock

_LOG = logging.getLogger(__name__)


def engine_settings_from_env() -> EngineSettings | None:
    """The embedded engine's settings from ``LPB_*`` variables, for the CLI's composition root.

    None when ``LPB_DISCOVERY_URL`` is unset and every other setting is valid. An engine that runs jobs
    requires that URL (builder-core D63); without it ChatLPT runs without an engine, as it does without a
    signer. Any other invalid setting still raises.
    """
    settings = EngineSettings.from_env()
    return settings if settings.discovery_url is not None else None


async def build_engine(
    settings: EngineSettings | None,
    *,
    apps: frozenset[str],
    approved_hosts: frozenset[str],
    clock: Clock,
    resolve: Callable[[Authenticator], Authenticator] | None = None,
    retail: dict[str, Decimal] | None = None,
) -> tuple[BuilderEngine, FilteredDiscovery] | None:
    """None without both a discovery URL (runners; no ``EngineSettings`` without one) and a signer
    (payment): the app runs degraded (chat disabled) rather than failing. The signer only signs; runners
    come from livepeer/node's discovery at ``LPB_DISCOVERY_URL`` (builder-core D63). ``resolve`` wraps the
    engine's own token check (``LPB_AUTH=jwt``), which the engine still owns and closes (D39).

    ``retail`` maps an app to what one request of its work is sold for, for the apps whose price is per
    request; a kept runner of such an app whose advertised fixed price is above it is warned about, once
    (D41). An app is left out when there is nothing to compare against, as chat is sold per token."""
    if settings is None or not settings.signer_url:
        return None
    filters: list[FilteredDiscovery] = []
    retail_per_app = retail or {}

    def decorate(parts: EngineParts) -> EngineParts:
        """Wrap what the engine built from ``LPB_DISCOVERY_URL`` and ``LPB_AUTH``, never re-create it."""
        filtered = FilteredDiscovery(
            parts.discovery_source, apps=apps, hosts=approved_hosts, clock=clock, retail=retail_per_app
        )
        filters.append(filtered)
        authenticators = parts.authenticators
        if resolve is not None:
            authenticators = tuple(resolve(inner) for inner in authenticators)
        return dataclasses.replace(parts, discovery_source=filtered, authenticators=authenticators)

    engine = await BuilderEngine.create(settings, decorate=decorate)
    _LOG.info(
        "engine built",
        extra={
            "event": "engine.built",
            "apps": sorted(apps),
            "hosts": sorted(approved_hosts),
        },
    )
    return engine, filters[0]
