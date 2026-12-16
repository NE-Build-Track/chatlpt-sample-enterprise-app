"""Why a job gave no result, in the user's words (D44).

One pure function reads the engine's ``category`` (what the failure is about) and ``recovery`` (what is safe
next), builder-core ISS-28. There is no list of the engine's failure kinds here: a new kind already has both.
A category or recovery this ChatLPT does not know shows the engine's own message instead.
"""

import re

from chatlpt.contracts import JobFailure, JobProblem

_ABOUT = {
    "validation": "The request was refused",
    "access": "This is not allowed for your account",
    "capacity": "Nothing was free to run it",
    "execution": "It did not finish",
    "payment": "It could not be paid for",
    "reporting": "The result was lost",
}
_NEXT = {
    "retry": ("Nothing ran.", "Ask again in a few minutes."),
    "resume": ("It is still waiting its turn.", "You do not need to do anything."),
    "check": (
        "It may have run, but its result did not reach ChatLPT.",
        "You can ask again. That is new work, with its own price.",
    ),
    "fix_request": ("The model did not accept what was asked.", "Change the request, then ask again."),
    "admin": ("It needs an admin of your company.", "Tell your admin, then ask again."),
    "final": ("It ran, or was given up, without a result.", "You can ask again."),
}
# A payment nobody answered for, or a refusal after an attempt that may have run: "It could not be paid for"
# and "Nothing was free to run it" would contradict the line below them.
_UNSURE = "It is not clear whether it ran"
_ADDRESS = re.compile(r"https?://\S+")


def explain(failure: JobFailure) -> JobProblem:
    title = _ABOUT.get(failure.category or "")
    known = _NEXT.get(failure.recovery or "")
    if failure.recovery == "check" and failure.category in ("capacity", "payment"):
        title = _UNSURE
    what, next_step = known or ("", "Ask again, or tell an admin if it keeps happening.")
    if title is None or known is None:
        said = _ADDRESS.sub("a network address", failure.message).strip()  # never a runner's address
        what = said or "No reason was given."
    return JobProblem(title=title or "It did not work", what=what, next_step=next_step)
