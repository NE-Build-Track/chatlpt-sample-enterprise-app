"""Our discovery filter over the engine's own source: our app on approved hosts reaches the engine, and
runner metadata is remembered (D8, D14)."""

import dataclasses
import json
from decimal import Decimal
from pathlib import Path

import pytest
from livepeer_builder import EngineParts, PriceInfo, Runner
from livepeer_builder.testing import make_engine, runner

from chatlpt.adapters.discovery import FilteredDiscovery
from chatlpt.adapters.pricing import FilePriceSource
from chatlpt.adapters.pricing_images import FileImagePriceSource
from chatlpt.adapters.pricing_voice import FileVoicePriceSource
from chatlpt.contracts import LeastCharge
from chatlpt.testing import FixedClock

PRICING = Path(__file__).resolve().parents[2] / "config" / "pricing"
APP = "blueclaw/chat/qwen3.8-27b"
META = json.dumps({"blueclaw": 1, "model_id": "Qwen3.8-27B", "max_context": 131072})
SMALLER = json.dumps({"model_id": "Qwen3.8-27B", "max_context": 40960})
SOLD = {APP: LeastCharge(base=Decimal("0.0003"), per_second=Decimal("0.00005"))}  # what a customer pays
PRICE = PriceInfo(price=Decimal("88332104813"), price_usd=Decimal("0.00012"), currency="wei", unit="fixed")


def chat(
    orchestrator: str, metadata: str | None = META, app: str = APP, *, address: str | None = None
) -> Runner:
    """A runner on ``orchestrator``, as builder-core's reader yields it: ``orchestrator_url`` is the
    entry's address when it has the runner URL's origin (the default), else None (D63)."""
    return runner(
        app,
        url=f"{orchestrator}/apps/runner/app",
        orchestrator_url=orchestrator if address is None else None,
        metadata=metadata,
    ).model_copy(update={"price_info": PRICE})


class Listed:
    """The engine's configured discovery source, as the decorator sees it."""

    def __init__(self, *runners: Runner) -> None:
        self.runners = list(runners)

    async def fetch(self) -> tuple[Runner, ...]:
        return tuple(self.runners)


def filtered(inner: Listed, hosts: frozenset[str]) -> FilteredDiscovery:
    return FilteredDiscovery(inner, apps=SOLD, hosts=hosts, clock=FixedClock())


async def test_filter_keeps_only_the_chat_app_on_approved_hosts_and_remembers_metadata() -> None:
    inner = Listed(
        chat("https://us-central-metrics.speedybird.xyz:28935"),
        chat("https://us-central-metrics.speedybird.xyz:28935", app="comfystream/fal-flux-schnell"),
        chat("https://evil.example:8935"),
        chat("https://hky.eliteencoder.net:8936", app="other/app"),
    )
    discovery = filtered(inner, frozenset({"us-central-metrics.speedybird.xyz", "hky.eliteencoder.net"}))
    runners = await discovery.fetch()
    assert [(r.app, r.orchestrator_url) for r in runners] == [
        (APP, "https://us-central-metrics.speedybird.xyz:28935")
    ]
    assert runners[0] == inner.runners[0]  # passed through untouched: capacity, rate and all
    model = discovery.model_from_discovery(APP)
    assert model is not None and model.max_model_len == 131072 and model.model_id == "Qwen3.8-27B"
    assert discovery.model_from_discovery("other/app") is None


async def test_a_runner_that_left_is_no_longer_the_apps_model() -> None:
    inner = Listed(chat("https://one.example"))
    discovery = filtered(inner, frozenset())
    await discovery.fetch()
    assert discovery.model_from_discovery(APP) is not None
    inner.runners = [chat("https://two.example", metadata=None)]  # the one left says nothing of its model
    await discovery.fetch()
    assert discovery.model_from_discovery(APP) is None


async def test_empty_host_list_means_any_host_and_bad_metadata_is_ignored() -> None:
    inner = Listed(
        chat("https://anyone.example", metadata="not json"),
        chat("https://anyone.example", metadata=json.dumps({"max_context": "big"})),
    )
    discovery = filtered(inner, frozenset())
    assert len(await discovery.fetch()) == 2
    assert discovery.model_from_discovery(APP) is None
    inner.runners.append(chat("https://two.example", metadata=None))
    assert len(await discovery.fetch()) == 3


async def test_the_smallest_advertised_window_wins_across_approved_runners() -> None:
    inner = Listed(
        chat("https://orch-us-central.xodeapp.xyz:18935"),
        chat("https://us-central-metrics.speedybird.xyz:28935", metadata=SMALLER),
        chat("https://evil.example:8935", metadata=json.dumps({"max_context": 8})),  # dropped host
    )
    discovery = filtered(
        inner, frozenset({"orch-us-central.xodeapp.xyz", "us-central-metrics.speedybird.xyz"})
    )
    assert len(await discovery.fetch()) == 2
    model = discovery.model_from_discovery(APP)
    assert model is not None and model.max_model_len == 40960  # the engine may route to either runner


async def test_a_runner_is_approved_by_the_host_the_engine_calls() -> None:
    """Since D63 ``orchestrator_url`` is None when the entry's address has another origin, and the engine
    then calls and pays the runner URL's host. That host decides, never a claimed address."""
    inner = Listed(
        chat("https://hky.eliteencoder.net:8936", address="https://hky.eliteencoder.net"),  # port differs
        chat("https://evil.example:8935", address="https://hky.eliteencoder.net:8936"),  # claims hky
    )
    runners = await filtered(inner, frozenset({"hky.eliteencoder.net"})).fetch()
    assert [(r.url, r.orchestrator_url) for r in runners] == [
        ("https://hky.eliteencoder.net:8936/apps/runner/app", None)
    ]


def priced(host: str, usd: str | None, unit: str | None = "fixed", *, wei: str | None = "1") -> Runner:
    says_tokens = json.dumps({"unit": "tokens", "model_id": host, "max_context": 8192})
    info = PriceInfo(
        price=None if wei is None else Decimal(wei),
        price_usd=None if usd is None else Decimal(usd),
        currency="wei",
        unit=unit,
    )
    return chat(f"https://{host}", says_tokens).model_copy(update={"price_info": info})


async def kept_hosts(*runners: Runner, sold: LeastCharge = SOLD[APP]) -> list[str]:
    discovery = FilteredDiscovery(Listed(*runners), apps={APP: sold}, hosts=frozenset(), clock=FixedClock())
    return [r.url.split("/")[2] for r in await discovery.fetch()]


async def test_a_runner_priced_per_token_never_reaches_the_engine() -> None:
    """D33: the advertised price decides, not the metadata, which says tokens for each of these."""
    by_token = (
        priced("by-token.example", "0.00000001", "tokens"),
        priced("by-million.example", "0", "1M_Tokens"),
    )
    assert await kept_hosts(*by_token, priced("by-request.example", "0.00012")) == ["by-request.example"]
    fresh = filtered(Listed(*by_token), frozenset())
    assert await fresh.fetch() == () and fresh.model_from_discovery(APP) is None


async def test_a_runner_is_bought_only_below_what_a_customer_pays() -> None:
    """D38: twice the price, for a request that is paid twice (T13), and 5% for the price of ETH."""
    picture = LeastCharge(base=Decimal("0.05"))
    runners = [priced(f"at-{usd}", usd) for usd in ("0.02", "0.0238", "0.0239", "0.05", "0.06")]
    assert await kept_hosts(*runners, sold=picture) == ["at-0.02", "at-0.0238"]


async def test_the_shipped_prices_cover_what_ai1_asked_on_15_december() -> None:
    chat_least = FilePriceSource(PRICING / "qwen3.8-27b.json").table().least_charge
    picture_least = FileImagePriceSource(PRICING / "flux-2-klein-4b.json").table().least_charge
    voice_least = FileVoicePriceSource(PRICING / "voice-agent.json").table().least_charge
    assert await kept_hosts(priced("chat", "0.00012"), sold=chat_least) == ["chat"]
    assert await kept_hosts(priced("qwen", "0.0000138889", "seconds"), sold=chat_least) == ["qwen"]
    assert await kept_hosts(priced("picture", "0.02"), sold=picture_least) == ["picture"]
    assert await kept_hosts(priced("voice", "0.000000000278", "seconds"), sold=voice_least) == ["voice"]


async def test_a_price_that_cannot_be_compared_is_not_bought() -> None:
    unknown = priced("no-usd.example", None)  # go-livepeer orchestrators advertise wei alone
    misstated = priced("zero-usd.example", "0")  # $0, and still a price in wei
    assert await kept_hosts(unknown, misstated) == []
    by_second = [priced("no-usd.example", None, "seconds"), priced("zero-usd.example", "0", "seconds")]
    assert await kept_hosts(*by_second) == []


async def test_a_runner_billed_by_the_second_is_held_against_both_parts_of_the_charge() -> None:
    """D40. The first payment covers 10 seconds, so it must fit the base twice over; after that at most 4
    seconds are paid for 3 that passed, so a second must fit what we charge for one."""
    opening = LeastCharge(base=Decimal("0.0003"), per_second=Decimal(1))  # time is dear: the base decides
    runners = [priced(f"at-{usd}", usd, "seconds") for usd in ("0.0000142", "0.0000143")]
    assert await kept_hosts(*runners, sold=opening) == ["at-0.0000142"]
    running = LeastCharge(base=Decimal(1), per_second=Decimal("0.00005"))  # and here the second does
    runners = [priced(f"at-{usd}", usd, "seconds") for usd in ("0.0000177", "0.0000178")]
    assert await kept_hosts(*runners, sold=running) == ["at-0.0000177"]


async def test_a_runner_billed_by_the_second_is_not_bought_where_time_is_not_sold() -> None:
    picture = LeastCharge(base=Decimal("0.05"))  # one price, however long it takes to draw
    assert await kept_hosts(priced("by-second.example", "0.0000001", "seconds"), sold=picture) == []


async def test_a_runner_the_engine_never_pays_is_kept() -> None:
    free = priced("free.example", None, wei="0")
    unpriced = priced("unpriced.example", None, None, wei=None)  # an off-chain node
    none = chat("https://none.example").model_copy(update={"price_info": None})
    assert await kept_hosts(free, unpriced, none) == ["free.example", "unpriced.example", "none.example"]


async def test_a_runner_refused_for_its_price_is_named_once(caplog: pytest.LogCaptureFixture) -> None:
    inner = Listed(priced("dear.example", "0.02"), priced("fair.example", "0.00012"))
    discovery = filtered(inner, frozenset())
    for _ in range(3):  # discovery polls every few seconds
        await discovery.fetch()
    (warning,) = [r for r in caplog.records if r.levelname == "WARNING"]
    assert warning.event == "discovery.price_not_covered"  # type: ignore[attr-defined]
    assert warning.refused == [f"{APP} at https://dear.example/apps/runner/app: $0.02 per fixed"]  # type: ignore[attr-defined]


async def test_the_runner_standards_envelope_names_the_model_and_its_window() -> None:
    """``runner_contract`` 1, as the standard's tool writes it for a chat runner: no ``max_context`` key."""
    envelope = {
        "runner_contract": 1,
        "model": {"name": "qwen2.5-7b-instruct", "source": "hf:Qwen/Qwen2.5-7B-Instruct-AWQ"},
        "endpoints": {"chat_completions": {"profile": "openai.chat.v2"}},
        "limits": {"context_tokens": 16384},
        "reasoning": {"default": "off"},
    }
    discovery = filtered(Listed(chat("https://one.example", json.dumps(envelope))), frozenset())
    await discovery.fetch()
    model = discovery.model_from_discovery(APP)
    assert model is not None and (model.model_id, model.max_model_len) == ("qwen2.5-7b-instruct", 16384)
    no_limit = {**envelope, "limits": {}}
    silent = filtered(Listed(chat("https://one.example", json.dumps(no_limit))), frozenset())
    await silent.fetch()
    assert silent.model_from_discovery(APP) is None


async def test_the_standards_earlier_envelope_names_the_model_beside_its_limits() -> None:
    """``inference_contract`` 1, as the Qwen3.8 runner on open-pool advertised it on 15 December 2026."""
    envelope = {
        "inference_contract": 1,
        "model_name": "qwen3.8-27b",
        "endpoints": {"chat_completions": {"profile": "openai.chat.v1"}},
        "limits": {"context_tokens": 262144},
    }
    discovery = filtered(Listed(chat("https://one.example", json.dumps(envelope))), frozenset())
    await discovery.fetch()
    model = discovery.model_from_discovery(APP)
    assert model is not None and (model.model_id, model.max_model_len) == ("qwen3.8-27b", 262144)


async def test_a_model_thinks_unless_one_of_its_runners_declares_reasoning_off() -> None:
    """The engine may pick any runner of the app, so one that answers without reasoning decides for all."""

    def runner_saying(default: str | None, host: str) -> Runner:
        reasoning = {} if default is None else {"reasoning": {"default": default}}
        return chat(f"https://{host}", json.dumps({"runner_contract": 1, **reasoning}))

    for declared, thinks in (((None,), True), (("on",), True), (("off",), False), (("on", "off"), False)):
        runners = [runner_saying(default, f"r{i}.example") for i, default in enumerate(declared)]
        discovery = filtered(Listed(*runners), frozenset())
        await discovery.fetch()
        assert discovery.thinks(APP) is thinks, declared
    assert filtered(Listed(), frozenset()).thinks(APP) is True  # nothing read yet


async def test_the_engines_own_reader_feeds_the_filter() -> None:
    """The real engine: builder-core's reader over a livepeer/node-format document, decorated as
    ``build_engine`` decorates it. The address-origin rule (D63) comes from the engine, not a fake."""
    same = runner(
        APP,
        url="https://hky.eliteencoder.net:8936/apps/runner_mcm5lute/app",
        orchestrator_url="https://hky.eliteencoder.net:8936",
        metadata=META,
    ).model_copy(update={"price_info": PRICE})
    other_origin = runner(
        APP,
        url="https://ai1.eliteencoder.net:8936/apps/qwen/app",
        orchestrator_url="https://ai1.eliteencoder.net",  # the entry's address: no port, another origin
        metadata=SMALLER,
    ).model_copy(update={"price_info": PRICE})
    claimed = runner(
        APP, url="https://evil.example:8935/app", orchestrator_url="https://hky.eliteencoder.net:8936"
    )
    elsewhere = runner(APP, url="https://evil.example:8935/x", orchestrator_url="https://evil.example:8935")
    filters: list[FilteredDiscovery] = []

    def decorate(parts: EngineParts) -> EngineParts:
        hosts = frozenset({"hky.eliteencoder.net", "ai1.eliteencoder.net"})
        filters.append(FilteredDiscovery(parts.discovery_source, apps=SOLD, hosts=hosts, clock=FixedClock()))
        return dataclasses.replace(parts, discovery_source=filters[0])

    async with make_engine(runners=(same, other_origin, claimed, elsewhere), decorate=decorate) as engine:
        kept = {r.url: r.orchestrator_url for r in engine.discovery.candidates(APP)}
    assert kept == {same.url: "https://hky.eliteencoder.net:8936", other_origin.url: None}
    model = filters[0].model_from_discovery(APP)
    assert model is not None and model.max_model_len == 40960


async def test_a_failing_default_source_fails_the_fetch() -> None:
    class Down:
        async def fetch(self) -> tuple[Runner, ...]:
            raise ConnectionError("signer down")

    discovery = FilteredDiscovery(Down(), apps=SOLD, hosts=frozenset(), clock=FixedClock())
    with pytest.raises(ConnectionError):  # the engine keeps its last good snapshot and reports the error
        await discovery.fetch()
