"""
ai_calls.py - the AI calls of the app are counted in the accounts database (auth/usage.py), for every process together: on the daily
limit of the user they are for and on the cap for everybody. Work in a team counts for the person who asked. The backend and the workers both call count_in_the_database() when
they start, so a call made by a job counts for the user of the job.

asking(fn): fn() runs before each call that is made inside the block, and may raise to refuse it.

Without a user or without the database nothing can be counted, so no model is called.
"""
from __future__ import annotations

import contextlib
import contextvars
from typing import Callable, Optional

from auth import usage
from llm import llm_provider
from storage import database, owner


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
        person = owner.person()
        if person is None:
            print("[ai] refused a model call: no user is set for it", flush=True)
            raise llm_provider.CannotCount("This could not be done, because it is not clear who asked. Reload the page and try again.")
        first = _first.get()
        if first is not None:
            first()
        try:
            refusal = usage.take(person, day, cap, before)
        except usage.AllUsed:
            raise llm_provider.DailyLimitReached(llm_provider.CAP_REACHED) from None
        except database.DatabaseUnavailable as e:
            raise llm_provider.CannotCount(str(e)) from None
        if refusal:
            raise llm_provider.DailyLimitReached(refusal)
        return lambda: usage.give_back(person, day)

    note_backup = staticmethod(usage.note_backup)
    read = staticmethod(usage.all_today)


def count_in_the_database() -> None:
    llm_provider.set_counter(_Calls)
