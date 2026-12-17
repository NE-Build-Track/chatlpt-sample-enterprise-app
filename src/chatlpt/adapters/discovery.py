"""ChatLPT's discovery filter, a decorator over the engine's configured source (D8, D14, D33).

The engine builds its default ``DiscoverySource`` from ``LPB_DISCOVERY_URL``: livepeer/node's
``livepeer-discovery``, which collects the listed orchestrators' runners (builder-core D63; the signer
only signs). This wraps that source: only our apps on approved orchestrators reach the engine (D8), and
each runner's ``metadata`` is read as the model's own statement of its context window (D14), kept for
``ContextService`` (``adapters/envelope.py`` reads the formats in use).

A runner is approved by the host of its ``url``, the host the engine calls. Since D63 the engine sets
``orchestrator_url`` only when the entry's ``address`` has the same origin as that URL, and otherwise
leaves it None and pays the URL's host, so the URL's host is also the one paid.

A runner priced per token is dropped (D33), by its advertised price: a chat runner's ``metadata`` may say
``tokens`` while it bills seconds.
"""

import logging
from decimal import Decimal
from urllib.parse import urlparse

from livepeer_builder import Runner
from livepeer_builder.protocols import DiscoverySource

from chatlpt.adapters.envelope import RunnerEnvelope, read_envelope
from chatlpt.contracts import UNKNOWN_MODEL, ModelInfo
from chatlpt.protocols import Clock

_LOG = logging.getLogger(__name__)


def _per_token(runner: Runner) -> bool:
    unit = runner.price_info.unit if runner.price_info is not None else None
    return unit is not None and "token" in unit.lower()


class FilteredDiscovery:
    def __init__(
        self,
        inner: DiscoverySource,
        *,
        apps: frozenset[str],
        hosts: frozenset[str],
        clock: Clock,
        retail: dict[str, Decimal] | None = None,
    ) -> None:
        self._inner = inner
        self._apps = apps
        self._hosts = hosts
        self._clock = clock
        # What one unit of an app's work is sold for, per app, to warn about a runner that costs more than
        # it (D41). Only apps whose price is per request are comparable; an app is left out when there is
        # nothing to compare against (chat is sold per token, so discovery cannot judge it).
        self._retail = retail or {}
        self._models: dict[str, ModelInfo] = {}
        self._without_thinking: frozenset[str] = frozenset()
        self._warned: set[str] = set()

    async def fetch(self) -> tuple[Runner, ...]:
        """The inner source's runners for our apps on approved hosts. Its errors propagate: the engine
        keeps its last good snapshot and reports the error in health."""
        ours = [runner for runner in await self._inner.fetch() if runner.app in self._apps]
        kept = [runner for runner in ours if self._host_ok(runner.url) and not _per_token(runner)]
        self._warn_dear(kept)
        envelopes = [(runner.app, read_envelope(runner.metadata)) for runner in kept]
        advertised: dict[str, list[ModelInfo]] = {}
        for app, envelope in envelopes:
            info = self._model(app, envelope)
            if info is not None:
                advertised.setdefault(app, []).append(info)
        # Orchestrators advertise different limits for the same app (19 October: 40960 vs 131072). The
        # engine may pick any of them, so the smallest window is the one every reply fits in.
        self._models = {app: min(infos, key=lambda m: m.max_model_len) for app, infos in advertised.items()}
        self._without_thinking = frozenset(app for app, e in envelopes if e.reasoning_default == "off")
        if len(kept) < len(ours):
            _LOG.debug(
                "discovery filtered", extra={"event": "discovery.filtered", "dropped": len(ours) - len(kept)}
            )
        return tuple(kept)

    def model_from_discovery(self, app: str) -> ModelInfo | None:
        return self._models.get(app)

    def thinks(self, app: str) -> bool:
        return app not in self._without_thinking

    def _warn_dear(self, kept: list[Runner]) -> None:
        """A kept runner whose advertised fixed price is above what its app's work is sold for loses money
        on every sale (D41): keeping retail above wholesale is the operator's job, and this says when a
        runner broke it. Once per runner, as discovery polls every few seconds."""
        for runner in kept:
            retail = self._retail.get(runner.app)
            info = runner.price_info
            if retail is None or info is None or info.unit != "fixed" or info.price_usd is None:
                continue
            if info.price_usd > retail and runner.url not in self._warned:
                self._warned.add(runner.url)
                _LOG.warning(
                    "a runner costs more than we charge for its work",
                    extra={
                        "event": "discovery.runner_above_retail",
                        "app": runner.app,
                        "url": runner.url,
                        "price_usd": str(info.price_usd),
                        "retail_usd": str(retail),
                    },
                )

    def _host_ok(self, url: str) -> bool:
        if not self._hosts:
            return True
        host = urlparse(url).hostname
        return host is not None and host.lower() in self._hosts

    def _model(self, app: str, envelope: RunnerEnvelope) -> ModelInfo | None:
        if envelope.context_tokens is None:
            return None
        return ModelInfo(
            app=app,
            model_id=envelope.model_name or UNKNOWN_MODEL,
            max_model_len=envelope.context_tokens,
            observed_at=self._clock.now(),
        )
