"""
checks.py - what must hold after a run, however many people there were. Each check gives the sentence of what went wrong, or nothing.

    wrong(site, seen, minutes, killed)        a list of sentences, empty when all is right
"""
from __future__ import annotations

import collections
import re
import time

from loadtest import guard, model

ENDED = ("done", "failed", "interrupted", "cancelled")
A_MINUTE = {"ask": 20}                      # security/rate_limiter.py: questions of one user


def wait_for_jobs(site, seconds: float = 300) -> int:
    """How many jobs are still open after that."""
    end = time.monotonic() + seconds
    with site.db.connect("ast_owner", autocommit=True) as conn:
        while True:
            left = conn.execute("SELECT count(*) FROM jobs WHERE status IN ('waiting', 'running')").fetchone()[0]
            if not left or time.monotonic() > end:
                return left
            time.sleep(0.5)


def wrong(site, seen: dict, minutes: float, killed: bool = False) -> list[str]:
    out = [*seen["problems"][:20]]
    if seen["problemCount"] > 20:
        out.append(f"and {seen['problemCount'] - 20} problems more")
    out += [f"tried to reach {host}" for host in guard.tried(site.folder)]
    left = wait_for_jobs(site)
    if left:
        out.append(f"{left} jobs did not end")
    with site.db.connect("ast_owner", autocommit=True) as conn:
        rows = lambda sql, *p: conn.execute(sql, p).fetchall()
        out += _counters(site, seen, rows, minutes, killed)
        out += _jobs(site, seen, rows, killed)
        out += _markers(site, rows)
    return out


def _counters(site, seen, rows, minutes, killed) -> list[str]:
    out = []
    each, everybody = rows("SELECT u.email, d.calls FROM usage_daily d JOIN users u ON u.id = d.user_id"), rows("SELECT calls FROM usage_all")
    out += [f"{who} has {n} AI calls, over the limit of {site.limit}" for who, n in each if n > site.limit]
    total = sum(n for _, n in each)
    if everybody and (len(everybody) != 1 or everybody[0][0] != total):
        out.append(f"the calls of everybody are {everybody}, those of each together {total}")
    if total > site.cap:
        out.append(f"{total} AI calls, over the cap of {site.cap}")
    made = collections.Counter(c["what"] for c in model.calls(site.folder))
    right = made["answered"] + made["failed"]           # a refused call is given back, a failed one may have cost something and stays counted
    if not right <= total <= made["asked"] or (not killed and total != right):
        out.append(f"{total} AI calls were counted, {made['asked']} were made: {made['answered']} answered, {made['failed']} failed, {made['refused']} refused")
    for user, step, n in seen["accepted"]:
        most = A_MINUTE.get(step, 10 ** 9) * (minutes + 1)
        if n > most:
            out.append(f"one person had {n} requests of the kind '{step}' accepted, at most {most:.0f} are right")
    return out


def _stopped_by_the_cap(site, rows) -> set[str]:
    """The jobs that failed because the AI calls of the day were used up: they say so, and the calls really are."""
    from storage import saved
    used = rows("SELECT calls FROM usage_all")
    if not used or used[0][0] < site.cap:
        return set()
    failed = rows("SELECT j.id, a.response FROM jobs j JOIN job_results a ON a.job_id = j.id WHERE j.status = 'failed' AND a.response IS NOT NULL")
    return {str(i) for i, response in failed if "The daily AI usage limit" in str(saved.unpack(response)[1].get("error"))}


def _jobs(site, seen, rows, killed) -> list[str]:
    out, allowed = [], _stopped_by_the_cap(site, rows)
    jobs = {str(i): (kind, status, attempt, str(doc)) for i, kind, status, attempt, doc in rows("SELECT id, kind, status, attempt, document_id FROM jobs")}
    ended = collections.Counter(m[1] for line in list(site.log) if (m := re.search(r"\[worker\] job (\S+) (?:done|failed)", line)))
    for number, (kind, status, attempt, _) in jobs.items():
        if status == "done" and ended[number] != 1:
            out.append(f"a job of the kind {kind} ended {ended[number]} times")
        if attempt > (1 if kind != "index_document" or not killed else 2):
            out.append(f"a job of the kind {kind} was started {attempt} times")
        if status == "interrupted" and not killed or status == "failed" and site.model == "normal" and number not in allowed:
            out.append(f"a job of the kind {kind} is {status}")
    known = set(jobs) | {doc for *_, doc in jobs.values()}
    lost = [what for number, what in seen["jobs"].items() if number not in known]
    if lost:
        out.append(f"{len(lost)} jobs are lost: {sorted(set(lost))}")
    done = sum(kind == "auto_analyze" and status == "done" for kind, status, *_ in jobs.values())
    saved = rows("SELECT count(*) FROM results WHERE kind = 'auto_analyze'")[0][0]
    if done != saved:
        out.append(f"{done} reports are done and {saved} are saved")
    twice = rows("SELECT count(*) FROM (SELECT 1 FROM documents WHERE status = 'ready' GROUP BY workspace_id, file_sha256 HAVING count(*) > 1) x")[0][0]
    if twice:
        out.append(f"{twice} documents are there twice")
    return out


def _markers(site, rows) -> list[str]:
    """No row of a person has the marker of somebody else."""
    import json
    from storage import saved
    out = []
    mine = {p["user"]: p["marker"] for p in site.people}
    kept = {table: rows(f"SELECT workspace_id::text, {columns} FROM {table}") for table, columns in (
        ("datasets", "name, NULL"), ("documents", "name, NULL"), ("history", "question, response"), ("results", "title, response"))}
    for table, found in kept.items():
        for user, text, response in found:
            others = set(re.findall(r"MARK\d{3}X", text + (json.dumps(saved.unpack(response)) if response else ""))) - {mine.get(user)}
            if others:
                out.append(f"a row in {table} of {mine.get(user)} has {sorted(others)}")
    return out[:20]
