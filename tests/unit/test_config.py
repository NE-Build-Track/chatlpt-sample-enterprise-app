"""Settings come from CHATLPT_* variables and derive the approved hosts."""

import logging
from decimal import Decimal

import pytest
from pydantic import ValidationError

from chatlpt.config import Settings


def test_from_env_reads_prefixed_variables_and_keeps_defaults() -> None:
    settings = Settings.from_env(
        {
            "CHATLPT_HTTP_PORT": "4000",
            "CHATLPT_ADMIN_EMAILS": "A@x.io",  # removed (D26): ignored, never an admin source
            "CHATLPT_TEMPERATURE": "0.2",
            "OTHER": "1",
        }
    )
    assert settings.http_port == 4000 and settings.temperature == Decimal("0.2")
    assert "admin_emails" not in settings.model_dump()
    assert settings.chat_app == "blueclaw/chat/qwen3.8-27b"
    assert settings.image_app == "text-to-image"


def test_approved_hosts_are_parsed_from_urls() -> None:
    assert Settings().approved_orchestrator_hosts == frozenset(
        {
            "orch-us-central.xodeapp.xyz",
            "us-central-metrics.speedybird.xyz",
            "orch-eu-central.open-pool.com",
            "hky.eliteencoder.net",
            "ai1.eliteencoder.net",
            "ai3.eliteencoder.net",
        }
    )


def test_a_leftover_admin_emails_variable_is_named_in_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        Settings.from_env({"CHATLPT_ADMIN_EMAILS": "A@x.io"})
    assert [r.event for r in caplog.records] == ["config.admin_emails_ignored"]  # type: ignore[attr-defined]
    caplog.clear()
    Settings.from_env({})
    assert not caplog.records


def test_the_image_api_names_the_runner_s_profile() -> None:
    assert Settings().image_api == "openai"  # the default app's (D37)
    assert Settings.from_env({"CHATLPT_IMAGE_API": "fal"}).image_api == "fal"
    with pytest.raises(ValidationError, match="image_api"):
        Settings.from_env({"CHATLPT_IMAGE_API": "other"})


def test_the_number_of_proxies_is_at_least_one() -> None:
    assert Settings().trusted_proxy_hops == 1
    assert Settings.from_env({"CHATLPT_TRUSTED_PROXY_HOPS": "2"}).trusted_proxy_hops == 2
    for wrong in ("0", "-1", "many", "11"):
        with pytest.raises(ValidationError, match="trusted_proxy_hops"):
            Settings.from_env({"CHATLPT_TRUSTED_PROXY_HOPS": wrong})
