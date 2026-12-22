"""
ai_calls.py - the AI calls of the app are counted in the accounts database (auth/usage.py), for every process together: on the daily
limit of the user they are for and on the cap for everybody. The backend and the workers both call count_in_the_database() when
they start, so a call made by a job counts for the user of the job.

Without a user or without the database nothing can be counted, so no model is called.
"""
from __future__ import annotations

from auth import usage
from llm import llm_provider
from storage import database, owner


class _Calls:
    @staticmethod
    def take(day: str, cap: int, before):
        user_id = owner.current()
        if not user_id:
            print("[ai] refused a model call: no user is set for it", flush=True)
            raise llm_provider.CannotCount("This could not be done, because it is not clear who asked. Reload the page and try again.")
        try:
            refusal = usage.take(user_id, day, cap, before)
        except usage.AllUsed:
            raise llm_provider.DailyLimitReached(llm_provider.CAP_REACHED) from None
        except database.DatabaseUnavailable as e:
            raise llm_provider.CannotCount(str(e)) from None
        if refusal:
            raise llm_provider.DailyLimitReached(refusal)
        return lambda: usage.give_back(user_id, day)

    note_backup = staticmethod(usage.note_backup)
    read = staticmethod(usage.all_today)


def count_in_the_database() -> None:
    llm_provider.set_counter(_Calls)
