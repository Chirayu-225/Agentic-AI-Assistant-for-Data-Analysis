"""
brief_job.py - makes the draft of a weekly brief: when its schedule is due (jobs/clock.py), when the data it waited for has come
(jobs/check_job.py), or because a person asks. The draft is a proposal. No job approves one.

The settings: {"schedule", "due"} from the clock, or {"week": 20261214} with "again" (a new draft beside or instead of what is there) and
"without" (tables that do not hold the whole week are left out). Making it twice changes nothing: a week gets one draft by itself.

The draft is complete before the AI is asked, at most once. When that fails, or this process ends, it stays as it is.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from audit import audit_log
from agents import writer
from briefs import facts, text
from jobs import ai_calls, dataset as dataset_work, privacy
from jobs.lease import Lease
from llm import llm_provider
from llm.resilience import UserFacingError
from storage import brief_rows, database, datasets, in_use, job_queue, owner as acting, schedules
from storage.job_queue import Job


def number(week: date) -> int:
    return week.year * 10000 + week.month * 100 + week.day


def _week(job: Job) -> date | None:
    n = job.settings.get("week")
    if n:
        return date(n // 10000, n // 100 % 100, n % 100)
    found = schedules.get(job.owner, job.settings.get("schedule"))
    return found and brief_rows.week_of(datetime.fromtimestamp(job.settings["due"], timezone.utc), found.time_zone)


def run(job: Job, lease: Lease) -> bool:
    space, again = job.owner, bool(job.settings.get("again"))
    with in_use.working(space), acting.acting_for(space):
        lease.at("computing")
        week = _week(job)
        if again and job.attempt > 1 and week and brief_rows.fresh_draft(space, week):
            again = False                                       # the first try made it, and ended before it could say so
        if week and (again or not brief_rows.has_one(space, week)) and (job.settings.get("without") or not facts.missing(space, week)):
            try:
                found = facts.gather(space, week, lambda: not lease.lost and not in_use.is_stopped(space))
            except facts.Refused:
                found = None                                    # the page says what is missing
            in_use.refuse_if_stopped(space)
            made = found and not lease.lost and brief_rows.add(space, week, found.facts, text.written(found.facts), found.metric_versions, found.sources, again)
            if made:
                audit_log.record("brief_made")
                lease.at("writing")
                _by_itself(space, made)
        with database.transaction(space) as conn:
            return job_queue.end(conn, job, "done")


KEPT_FREE = 20                          # calls of today that the app leaves to people


class NoCall(UserFacingError):
    """str(e) is written for the user."""


def _by_itself(space, brief_id) -> None:
    """The one AI call that nobody asked for. Whatever stands in its way, the text of the templates is there already."""
    left = llm_provider.calls_left("chat")
    if left is not None and left < KEPT_FREE:
        return
    try:
        write(space, brief_id, by_hand=False)
    except UserFacingError as e:
        print(f"[brief] without a summary of the AI: {type(e).__name__}", flush=True)


def write(space, brief_id, by_hand: bool) -> bool:
    """Lets the AI put the facts of a draft into a few sentences. False: none of them could be used, or the text was changed meanwhile."""
    brief = brief_rows.get(space, brief_id)
    if brief is None or brief.state != brief_rows.DRAFT:
        raise NoCall("This brief is not a draft any more.")
    slots = text.slots(brief.facts)
    if not slots:
        return False

    def first() -> None:
        if not brief_rows.note_call(space, brief.id, by_hand):
            raise NoCall("The AI wrote for this draft as often as it may. Change the text yourself, or make a new draft.")
    opened = [dataset_work.Open(space, d.url, d.name, d) for d in (datasets.get(space, str(i)) for i in brief_rows.datasets_of(space, brief.id)) if d]
    with privacy.about(space, opened), ai_calls.asking(first):
        said = writer.summary(slots, "one week of a business")
    return bool(said) and brief_rows.write(space, brief.id, brief.sha256, text.with_summary(brief.lines, said))


def ask(space, week: date, again: bool, without: bool) -> None:
    """For a person."""
    job_queue.start(space, job_queue.BRIEF, settings={"week": number(week), "again": again, "without": without})


def follow(conn, space) -> bool:
    """After newer data was computed, in the same transaction: the draft that waited for it."""
    week = brief_rows.to_make(conn, space)
    if week is None:
        return False
    about = job_queue.KINDS[job_queue.BRIEF]
    return conn.execute("INSERT INTO jobs (workspace_id, kind, lane, retries, settings) VALUES (%s, %s, %s, %s, %s::jsonb) ON CONFLICT DO NOTHING",
                        (str(space), job_queue.BRIEF, about.lane, about.retries, f'{{"week": {number(week)}}}')).rowcount == 1


def failed(job: Job, _error: BaseException) -> None:
    with database.transaction(job.owner) as conn:
        job_queue.end(conn, job, "failed")
