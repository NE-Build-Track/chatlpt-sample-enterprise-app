"""Why a job failed, from the engine's category and recovery alone (D44)."""

from typing import get_args

import pytest
from livepeer_builder import Job

from chatlpt.contracts import JobFailure
from chatlpt.services import failures
from chatlpt.services.failures import explain


def engine_values(field: str) -> set[str]:
    """What the installed engine can put in ``Job.category`` or ``Job.recovery``."""
    returned = Job.model_computed_fields[field].return_type
    return {value for part in get_args(returned) for value in get_args(part)}


def test_every_category_and_recovery_of_the_installed_engine_has_words() -> None:
    assert engine_values("category") == set(failures._ABOUT)
    assert engine_values("recovery") == set(failures._NEXT)


def test_a_known_failure_is_told_in_our_words_and_not_the_engines() -> None:
    told = explain(JobFailure(category="capacity", recovery="retry", message="no runner advertises app 'x'"))
    assert told.title == "Nothing was free to run it"
    assert told.what == "Nothing ran." and "Ask again" in told.next_step
    admin = explain(
        JobFailure(category="payment", recovery="admin", message="allowance exhausted (HTTP 402)")
    )
    assert "admin" in admin.next_step and "402" not in admin.what


@pytest.mark.parametrize("category", ["capacity", "payment"])
def test_work_that_may_have_run_is_not_said_to_have_been_refused(category: str) -> None:
    told = explain(JobFailure(category=category, recovery="check", message="the signer gave no answer"))
    assert told.title == "It is not clear whether it ran" and told.what.startswith("It may have run")
    assert explain(JobFailure(category="reporting", recovery="check")).title == "The result was lost"


@pytest.mark.parametrize(
    ("category", "recovery", "title", "next_step"),
    [
        ("weather", "retry", "It did not work", "Ask again in a few minutes."),
        ("capacity", "wait_for_rain", "Nothing was free to run it", None),
        (None, None, "It did not work", None),
    ],
)
def test_a_value_we_do_not_know_shows_the_engines_message(
    category: str | None, recovery: str | None, title: str, next_step: str | None
) -> None:
    told = explain(JobFailure(category=category, recovery=recovery, message="it rained on the runner"))
    assert (told.title, told.what) == (title, "it rained on the runner")
    assert (
        told.next_step == next_step if next_step else told.next_step.startswith("Ask again, or tell an admin")
    )


def test_the_engines_message_never_names_a_runners_address() -> None:
    told = explain(JobFailure(message="HTTP 500 from https://ai1.example:8936/app?x=1 after 3 s"))
    assert told.what == "HTTP 500 from a network address after 3 s"
    assert explain(JobFailure()).what == "No reason was given."
