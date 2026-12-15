"""ChatLPT's discovery filter, a decorator over the engine's configured source (D8, D14, D33, D38).

The engine builds its default ``DiscoverySource`` from ``LPB_DISCOVERY_URL``: livepeer/node's
``livepeer-discovery``, which collects the listed orchestrators' runners (builder-core D63; the signer
only signs). This wraps that source: only our apps on approved orchestrators reach the engine (D8), and
each runner's ``metadata`` is read as the model's own statement of its context window (D14), kept for
``ContextService`` (``adapters/envelope.py`` reads the formats in use).

A runner is approved by the host of its ``url``, the host the engine calls. Since D63 the engine sets
``orchestrator_url`` only when the entry's ``address`` has the same origin as that URL, and otherwise
leaves it None and pays the URL's host, so the URL's host is also the one paid.

A runner is bought only below what a customer pays (D38), judged by its advertised price: a chat runner's
``metadata`` may say ``tokens`` while it bills seconds. One billed per second is held against what we charge
for the time (D40). Any other unit, such as tokens (D33), cannot be compared, so it is dropped too.
"""

import logging
from collections.abc import Mapping
from decimal import Decimal
from urllib.parse import urlparse

from livepeer_builder import Runner
from livepeer_builder.protocols import DiscoverySource

from chatlpt.adapters.envelope import RunnerEnvelope, read_envelope
from chatlpt.contracts import LeastCharge, ModelInfo
from chatlpt.protocols import Clock

_LOG = logging.getLogger(__name__)


# One sale may take two paid requests: the engine's paid failover (LPB_MAX_PAID_ATTEMPTS, 2), or a picture
# the runner refuses once (T13). The other 5% is for ETH's price moving between the quote and the bill, and
# the 1.2% the engine lets the signer pay above the quote.
COVER = Decimal("2.1")

# What a runner billed per second is paid for (D40). The signer's first payment is for 10 seconds, however
# short the reply. Then the engine pays every 3 seconds or so for the time since the last payment, rounded up
# to a whole second: at most 4 seconds paid for 3 that passed.
OPENING_SECONDS = 10
PAID_PER_SECOND = Decimal("1.34")


def _covered(runner: Runner, least: LeastCharge) -> bool:
    """What a customer pays at least is more than this runner can cost. A runner with no price, or a price
    of 0, costs nothing: the engine never signs a payment for it."""
    info = runner.price_info
    if info is None or info.unit is None:
        return True
    unit = info.unit.strip().lower()
    if unit not in ("fixed", "seconds"):
        return False
    if not info.price:
        return True
    if info.price_usd is None or info.price_usd <= 0:
        return False
    cost = info.price_usd * COVER
    if unit == "fixed":
        return cost < least.base
    return cost * OPENING_SECONDS < least.base and cost * PAID_PER_SECOND < least.per_second


def _priced(runner: Runner) -> str:
    info = runner.price_info
    usd = "no USD price" if info is None or info.price_usd is None else f"${info.price_usd}"
    return f"{runner.app} at {runner.url}: {usd} per {None if info is None else info.unit}"


class FilteredDiscovery:
    def __init__(
        self, inner: DiscoverySource, *, apps: Mapping[str, LeastCharge], hosts: frozenset[str], clock: Clock
    ) -> None:
        self._inner = inner
        self._apps = apps
        self._hosts = hosts
        self._clock = clock
        self._models: dict[str, ModelInfo] = {}
        self._without_thinking: frozenset[str] = frozenset()
        self._refused: list[str] = []

    async def fetch(self) -> tuple[Runner, ...]:
        """The inner source's runners for our apps on approved hosts. Its errors propagate: the engine
        keeps its last good snapshot and reports the error in health."""
        ours = [runner for runner in await self._inner.fetch() if runner.app in self._apps]
        approved = [runner for runner in ours if self._host_ok(runner.url)]
        kept = [runner for runner in approved if _covered(runner, self._apps[runner.app])]
        self._report_refused([_priced(runner) for runner in approved if runner not in kept])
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

    def _report_refused(self, refused: list[str]) -> None:
        """An app may have no runner left because of our price, so say so; once, as discovery polls."""
        if refused and refused != self._refused:
            _LOG.warning(
                "runners not used: their price is not safely below ours",
                extra={"event": "discovery.price_not_covered", "refused": refused},
            )
        self._refused = refused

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
            model_id=envelope.model_name or "unknown",
            max_model_len=envelope.context_tokens,
            observed_at=self._clock.now(),
        )
