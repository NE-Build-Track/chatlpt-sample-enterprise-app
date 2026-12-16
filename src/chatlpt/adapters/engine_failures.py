"""A failed engine job as ChatLPT's own error, with what the engine said of it (builder-core ISS-28, D71)."""

from uuid import UUID

from livepeer_builder import Failure, Job, JobFailed

from chatlpt.contracts import JobFailure
from chatlpt.errors import ChatUnavailable, ReplyFailed

# Why a payment failed (builder-core D58), in the user's words. "signer_unknown" leaves the job
# uncertain, which the reply already says.
_PAYMENT_REASONS = {
    "allowance_exhausted": "Your network allowance is used up. An admin needs to top it up.",
    "not_authorized": "The payment service refused your payment key. An admin needs to check it.",
    "signer_unavailable": "The payment service is unreachable. Try again shortly.",
}
# livepeer/node's orchestrator (v1.0.11 and later) answers 400 with this, before any payment, when its ticket
# limits and the payer's deposit and reserve allow no ticket for the price (ai1, 16 December 2026).
_UNPAYABLE = "quote cannot be paid"


def unpayable(job: Job) -> bool:
    """The orchestrator would not be paid. The engine reads its 400 as the runner refusing the request, so
    this is told by the orchestrator's own words; changing the request or asking again cannot help."""
    failure = job.failure
    if failure is None or failure.status_code != 400 or failure.payment_sent:
        return False
    return _UNPAYABLE in (failure.body or "")


def job_failure(job: Job) -> JobFailure | None:
    """What went wrong with a job, for the job's page."""
    if job.failure is None:
        return None
    if unpayable(job):
        return JobFailure(category="payment", recovery="admin", message=job.failure.message)
    return JobFailure(category=job.category, recovery=job.recovery, message=job.failure.message)


def failure_from(exc: JobFailed) -> ChatUnavailable | ReplyFailed:
    failure = exc.job.failure
    job_id = exc.job.id if isinstance(exc.job.id, UUID) else None
    if failure is None:
        return ReplyFailed(str(exc), payment_sent=False, job_id=job_id)
    error = _error_from(exc, failure, job_id)
    error.failure = job_failure(exc.job)
    return error


def _error_from(exc: JobFailed, failure: Failure, job_id: UUID | None) -> ChatUnavailable | ReplyFailed:
    # What is safe next is the engine's to say (``Job.recovery``, builder-core ISS-28, D71); the kind and
    # reason stay the facts the user's words come from. ``retry`` never reached a runner and paid nothing.
    # ``admin`` is unavailable only when nothing was paid: a job can fail over and still end with its
    # payment refused after paying (builder-core D52), and its reply keeps the job so the cost shows.
    reason = _PAYMENT_REASONS.get(failure.reason or "")
    recovery = exc.job.recovery
    paid = failure.payment_sent or any(attempt.payment_sent for attempt in exc.job.attempts)
    if unpayable(exc.job):
        reason = "The network did not accept the payment. An admin needs to check the payment wallet."
        recovery = "admin"
    if recovery == "retry" or (recovery == "admin" and not paid):
        return ChatUnavailable(reason or failure.message)
    uncertain = recovery == "check"  # the runner may have run it: read the job before asking again
    detail = reason or (failure.message if not failure.body else f"{failure.message}: {failure.body[:300]}")
    return ReplyFailed(detail, payment_sent=failure.payment_sent, uncertain=uncertain, job_id=job_id)
