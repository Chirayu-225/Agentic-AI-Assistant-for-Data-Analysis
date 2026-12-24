"""
checks.py - asks for a check of regular tables: compute what is missing, then look at the rules (jobs/check_job.py does it).

    soon(conn, space, dataset_id=... | feed_id=...)    in the transaction that changes something, so that no change goes without a check
    seen(conn, space, feed_id)                         what a check depends on, as one text. Asked before the work and before its end
    running(space)                                     the regular tables that are waiting for a check

One check for a regular table and its file waits or runs at a time, however many metrics it has. When one runs already, its row is locked
until this change is recorded: the check asks seen() again before it ends, and then begins anew.
"""
from __future__ import annotations

import json
from typing import Optional

from storage import database, job_queue


def soon(conn, space, dataset_id=None, feed_id=None) -> None:
    rows = conn.execute("SELECT x.feed_id, x.dataset_id FROM feed_files x WHERE x.workspace_id = %s AND x.state = 'current' AND (x.dataset_id = %s OR x.feed_id = %s) "
                        "AND EXISTS (SELECT 1 FROM metrics m WHERE m.feed_id = x.feed_id AND m.workspace_id = x.workspace_id) ORDER BY x.feed_id", (str(space), dataset_id, feed_id)).fetchall()
    for feed, dataset in rows:
        _add(conn, space, dataset, json.dumps({"feed": str(feed)}))


def _add(conn, space, dataset_id, settings: str) -> None:
    kind = job_queue.KINDS[job_queue.CHECK]
    while True:
        if conn.execute("SELECT 1 FROM jobs WHERE workspace_id = %s AND kind = %s AND dataset_id = %s AND settings = %s::jsonb AND status IN ('waiting', 'running') FOR UPDATE",
                        (str(space), job_queue.CHECK, dataset_id, settings)).fetchone():
            return
        if conn.execute("INSERT INTO jobs (workspace_id, kind, dataset_id, lane, retries, settings) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                        (str(space), job_queue.CHECK, dataset_id, kind.lane, kind.retries, settings)).rowcount:
            return


def seen(conn, space, feed_id) -> Optional[str]:
    """None: the regular table is not there any more."""
    row = conn.execute("SELECT concat_ws(' ', x.dataset_id, d.current_version_id, x.complete_to, (SELECT max(c.id) FROM cleaning_decisions c WHERE c.dataset_id = d.id), "
                       "(SELECT string_agg(v.id::text, ' ' ORDER BY v.id) FROM metric_versions v JOIN metrics m ON m.id = v.metric_id AND m.workspace_id = v.workspace_id WHERE m.feed_id = f.id AND m.workspace_id = f.workspace_id), "
                       "(SELECT string_agg(k.id::text || k.changed_at::text, ' ' ORDER BY k.id) FROM kpis k JOIN metrics m ON m.id = k.metric_id AND m.workspace_id = k.workspace_id WHERE m.feed_id = f.id AND k.workspace_id = f.workspace_id)) "
                       "FROM feeds f LEFT JOIN feed_files x ON x.feed_id = f.id AND x.workspace_id = f.workspace_id AND x.state = 'current' LEFT JOIN datasets d ON d.id = x.dataset_id AND d.workspace_id = f.workspace_id "
                       "WHERE f.id = %s AND f.workspace_id = %s", (feed_id, str(space))).fetchone()
    return row[0] if row else None


def running(space) -> set[str]:
    with database.transaction(space) as conn:
        return {r[0] for r in conn.execute("SELECT settings->>'feed' FROM jobs WHERE workspace_id = %s AND kind = %s AND status IN ('waiting', 'running')", (str(space), job_queue.CHECK)).fetchall()}
