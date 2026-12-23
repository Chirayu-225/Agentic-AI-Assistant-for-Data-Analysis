"""
gate.py - every text for an AI provider passes here, at the one place where a provider is called (llm_provider._call).

    says(text, QUESTION, COLUMNS)     the text together with what it contains. Only such a text is sent
    use(policy, mask, note)           set once when the app starts (jobs/ai_calls.py)
    passed(prompt)                    the text as it may be sent, and the policy it is sent under. Raises NotSent
    allowed(prompt)                   the same question for a kept reply, where nothing is sent

A text that does not say what it contains is refused, so a new feature cannot go round the policy by mistake. The declaration is part
of the text: whatever is added to it afterwards gives a plain text again, which has to be declared anew.

The policy is read at each call, not when a job was queued. If it cannot be read, nothing is sent.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from llm.resilience import UserFacingError

QUESTION = "question"           # what a person typed, masked
COLUMNS = "columns"             # names, types and counts of columns
VALUES = "values"               # values from cells, such as sample rows, the spellings in a column, or its smallest and largest value
RESULTS = "results"             # what was calculated from the data
DOCUMENT = "document"           # text of a document
METRICS = "metrics"             # names and definitions of saved metrics. The values in their filters are left out at Strict
NOTE = "note"                   # a note that a person saved for the workspace
KINDS = (QUESTION, COLUMNS, VALUES, RESULTS, DOCUMENT, METRICS, NOTE)

STANDARD, STRICT, NO_AI = "standard", "strict", "no_ai"
LEVELS = {STANDARD: frozenset(KINDS), STRICT: frozenset((QUESTION, COLUMNS, METRICS)), NO_AI: frozenset()}


class NotSent(UserFacingError):
    """str(e) is written for the user."""


UNDECLARED = "This was not sent to the AI, because the app could not tell what it contains."
UNREADABLE = "Your privacy settings could not be read, so nothing was sent to the AI. Please try again in a moment."
TOO_MUCH = {STRICT: "The privacy level of this workspace is Strict, so values from your data and text from documents are not sent to the AI. This step needs them.",
            NO_AI: "The privacy level of this workspace is No AI, so nothing is sent to the AI."}


class Declared(str):
    """A text for the AI that says what it contains."""
    contains: frozenset


def says(text: str, *kinds: str) -> Declared:
    if not kinds or not set(kinds) <= set(KINDS):
        raise ValueError("say what the text contains, with the names in gate.KINDS")
    out = Declared(text)
    out.contains = frozenset(kinds)
    return out


@dataclass(frozen=True)
class Policy:
    level: str = STANDARD
    backup: bool = True                 # whether the backup provider may be asked


# Tools that are run by hand have no workspace and set none of these: for them the rules are those of Standard.
_policy: Optional[Callable[[], Policy]] = None
_mask: Callable[[str], str] = str
_note: Callable[..., None] = lambda **about: None


def use(policy: Optional[Callable[[], Policy]], mask: Callable[[str], str] = str, note: Callable[..., None] = lambda **about: None) -> None:
    global _policy, _mask, _note
    _policy, _mask, _note = policy, mask, note


def allowed(prompt: str) -> Policy:
    contains = getattr(prompt, "contains", None)
    if not isinstance(prompt, Declared) or not contains:
        print("[gate] refused a text for the AI that does not say what it contains", flush=True)
        raise NotSent(UNDECLARED)
    try:
        policy = Policy() if _policy is None else _policy()
        may = LEVELS[policy.level]
    except UserFacingError:
        raise
    except Exception as e:
        print(f"[gate] the policy could not be read: {type(e).__name__}", flush=True)
        raise NotSent(UNREADABLE) from None
    if not contains <= may:
        raise NotSent(TOO_MUCH[policy.level])
    return policy


def passed(prompt: str) -> tuple[str, Policy]:
    policy = allowed(prompt)
    return _mask(str(prompt)), policy


def note(prompt: Declared, provider: str) -> None:
    """Records which kinds went to which provider, never the text."""
    _note(kinds=[k for k in KINDS if k in prompt.contains], provider=provider)
