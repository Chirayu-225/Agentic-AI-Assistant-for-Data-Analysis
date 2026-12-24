"""
ai_calls.py - the AI calls of the app are counted in the accounts database (auth/usage.py), for every process together: on the daily
limit of the user they are for and on the cap for everybody. Work in a team counts for the person who asked. The backend and the workers both call count_in_the_database() when
they start, so a call made by a job counts for the user of the job.

The same function sets the rules of the gate (llm/gate.py): the policy of the workspace, the masking, and the audit entry.

asking(fn): fn() runs before each call that is made inside the block, and may raise to refuse it.

Without a user or without the database nothing can be counted, so no model is called.
"""
from __future__ import annotations

import contextlib
import contextvars
from typing import Callable, Optional

from audit import audit_log
from auth import usage
from jobs import privacy
from llm import gate, llm_provider
from security import pii_redaction
from storage import database, owner, pulse


_first: contextvars.ContextVar[Optional[Callable[[], None]]] = contextvars.ContextVar("ast_before_ai_call", default=None)


@contextlib.contextmanager
def asking(fn: Callable[[], None]):
    token = _first.set(fn)
    try:
        yield
    finally:
        _first.reset(token)


class _Calls:
    @staticmethod
    def take(day: str, cap: int, before):
        person, place = owner.person(), owner.current()             # no place: this process knows already that it is being deleted
        if person is not None and not place:
            raise llm_provider.CannotCount(usage.BEING_DELETED)
        if person is None:
            print("[ai] refused a model call: no user is set for it", flush=True)
            raise llm_provider.CannotCount(privacy.NO_ONE)
        first = _first.get()
        if first is not None:
            first()
        try:
            refusal = usage.take(person, day, cap, before, str(place))
        except usage.AllUsed:
            pulse.add("refused")
            raise llm_provider.DailyLimitReached(llm_provider.CAP_REACHED) from None
        except database.DatabaseUnavailable as e:
            raise llm_provider.CannotCount(str(e)) from None
        if refusal:
            pulse.add("refused")
            raise llm_provider.DailyLimitReached(refusal)
        return lambda: usage.give_back(person, day)

    @staticmethod
    def take_model(day: str, model: str, cap: int, before) -> bool:
        try:
            return usage.take_model(day, model, cap, before)
        except database.DatabaseUnavailable as e:
            raise llm_provider.CannotCount(str(e)) from None

    give_back_model = staticmethod(usage.give_back_model)
    models = staticmethod(usage.models_today)
    note_backup = staticmethod(usage.note_backup)
    read = staticmethod(usage.all_today)


def count_in_the_database() -> None:
    mask = lambda text: pii_redaction.redact_pii(text)[0]
    llm_provider.set_counter(_Calls)
    audit_log.mask_with(mask)
    gate.use(privacy.rules_for_the_gate, mask, lambda **about: audit_log.record("sent_to_ai", **about))
