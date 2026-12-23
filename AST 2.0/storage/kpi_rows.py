"""
kpi_rows.py - the rows of watched figures, their rules and the alerts (migration 0033). What a rule means is in monitoring/rules.py.

    list_all(space), get(space, id)            each KPI with its rules
    make, change                               the check that follows is asked for in the same transaction. Raise Refused
    note_alert(...)                            records an alert once for a rule and a period
    alerts(space, ...), alert(space, id), handle(...), revise(...)
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

from storage import checks, database
from storage.feeds import Refused, as_id, clean_name

MOST = 100
OPEN, SEEN, CLOSED = "open", "seen", "closed"


@dataclass(frozen=True)
class Rule:
    id: uuid.UUID
    kind: str
    settings: dict
    enabled: bool


@dataclass(frozen=True)
class Kpi:
    id: uuid.UUID
    metric_id: uuid.UUID
    feed_id: uuid.UUID
    period: str
    target: Optional[float]
    rules: list[Rule] = field(default_factory=list)


@dataclass(frozen=True)
class Alert:
    id: uuid.UUID
    kind: str
    kpi_id: Optional[uuid.UUID]
    feed_id: uuid.UUID
    rule_id: uuid.UUID
    dataset_id: uuid.UUID
    period_start: date
    facts: dict
    state: str
    note: str
    handled_by: Optional[uuid.UUID]
    handled_at: Optional[datetime]
    created_at: datetime


def _read(conn, space, only=None, feed=None) -> list[Kpi]:
    rows = conn.execute("SELECT k.id, k.metric_id, m.feed_id, k.period, k.target FROM kpis k JOIN metrics m ON m.id = k.metric_id AND m.workspace_id = k.workspace_id WHERE k.workspace_id = %s "
                        "AND (%s::uuid IS NULL OR k.id = %s) AND (%s::uuid IS NULL OR m.feed_id = %s) ORDER BY lower(m.name), k.period", (str(space), only, only, feed, feed)).fetchall()
    rules: dict = {r[0]: [] for r in rows}
    for kpi, *rest in conn.execute("SELECT kpi_id, id, kind, settings, enabled FROM alert_rules WHERE workspace_id = %s AND kpi_id = ANY(%s) ORDER BY kind", (str(space), list(rules))).fetchall():
        rules[kpi].append(Rule(*rest))
    return [Kpi(*r, rules=rules[r[0]]) for r in rows]


def list_all(space, feed_id=None) -> list[Kpi]:
    with database.transaction(space) as conn:
        return _read(conn, space, feed=feed_id)


def get(space, kpi_id) -> Optional[Kpi]:
    wanted = as_id(kpi_id)
    if wanted is None:
        return None
    with database.transaction(space) as conn:
        return next(iter(_read(conn, space, wanted)), None)


def _put_rules(conn, space, feed_id, kpi_id, rules: list) -> None:
    for kind, settings, enabled in rules:
        conn.execute("INSERT INTO alert_rules (workspace_id, feed_id, kpi_id, kind, settings, enabled) VALUES (%s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT (feed_id, coalesce(kpi_id, feed_id), kind) DO UPDATE SET settings = EXCLUDED.settings, enabled = EXCLUDED.enabled",
                     (str(space), feed_id, kpi_id, kind, json.dumps(settings), enabled))


def make(space, metric_id, feed_id, period: str, target: Optional[float], rules: list) -> Optional[uuid.UUID]:
    """`rules`: (kind, settings, enabled). None: the metric is not there any more."""
    import psycopg
    try:
        with database.transaction(space) as conn:
            if not conn.execute("SELECT 1 FROM metrics WHERE id = %s AND workspace_id = %s FOR UPDATE", (metric_id, str(space))).fetchone():
                return None
            if conn.execute("SELECT count(*) FROM kpis WHERE workspace_id = %s", (str(space),)).fetchone()[0] >= MOST:
                raise Refused(f"A workspace can watch up to {MOST} figures.")
            made = conn.execute("INSERT INTO kpis (workspace_id, metric_id, period, target) VALUES (%s, %s, %s, %s) RETURNING id", (str(space), metric_id, period, target)).fetchone()[0]
            _put_rules(conn, space, feed_id, made, rules)
            checks.soon(conn, space, feed_id=feed_id)
            return made
    except psycopg.errors.UniqueViolation:
        raise Refused("This metric is watched already for this period. Change it on the Monitor page.") from None


def change(space, kpi: Kpi, target: Optional[float], rules: list) -> bool:
    with database.transaction(space) as conn:
        if not conn.execute("UPDATE kpis SET target = %s, changed_at = clock_timestamp() WHERE id = %s AND workspace_id = %s", (target, kpi.id, str(space))).rowcount:
            return False
        _put_rules(conn, space, kpi.feed_id, kpi.id, rules)
        checks.soon(conn, space, feed_id=kpi.feed_id)
        return True


def may_erase(space, kpi_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_may_erase_kpi(%s)", (kpi_id,)).fetchone()[0]


def erase(space, kpi_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_erase_kpi(%s)", (kpi_id,)).fetchone()[0]


# ── alerts ───────────────────────────────────────────────────────────────────

_COLUMNS = "a.id, r.kind, r.kpi_id, r.feed_id, a.rule_id, a.dataset_id, a.period_start, a.facts, a.state, a.note, a.handled_by, a.handled_at, a.created_at"
_FROM = "FROM alerts a JOIN alert_rules r ON r.id = a.rule_id AND r.workspace_id = a.workspace_id WHERE a.workspace_id = %s"


def rule_of_feed(space, feed_id, kind: str) -> uuid.UUID:
    """The rule of a regular table as a whole, made when it is needed for the first time."""
    with database.transaction(space) as conn:
        while True:
            row = conn.execute("SELECT id FROM alert_rules WHERE workspace_id = %s AND feed_id = %s AND kpi_id IS NULL AND kind = %s", (str(space), feed_id, kind)).fetchone()
            if row:
                return row[0]
            conn.execute("INSERT INTO alert_rules (workspace_id, feed_id, kind) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (str(space), feed_id, kind))


def note_alert(space, rule_id, dataset_id, period_start: date, facts: dict) -> bool:
    """False: there is one already for this rule and period."""
    with database.transaction(space) as conn:
        return conn.execute("INSERT INTO alerts (workspace_id, rule_id, dataset_id, period_start, facts) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (rule_id, period_start) DO NOTHING",
                            (str(space), rule_id, dataset_id, period_start, json.dumps(facts, ensure_ascii=False))).rowcount == 1


def alerts(space, state: Optional[str] = None, kpi_id=None, most: int = 100) -> list[Alert]:
    with database.transaction(space) as conn:
        rows = conn.execute(f"SELECT {_COLUMNS} {_FROM} AND (%s::text IS NULL OR a.state = %s) AND (%s::uuid IS NULL OR r.kpi_id = %s) ORDER BY a.created_at DESC, a.id LIMIT %s",
                            (str(space), state, state, kpi_id, kpi_id, most)).fetchall()
    return [Alert(*r) for r in rows]


def count_open(space) -> int:
    with database.transaction(space) as conn:
        return conn.execute("SELECT count(*) FROM alerts WHERE workspace_id = %s AND state = 'open'", (str(space),)).fetchone()[0]


def count_for(space, column: str, item_id) -> int:
    """How many alerts go with this dataset, KPI, metric or regular table."""
    where = {"dataset": "a.dataset_id = %s", "kpi": "r.kpi_id = %s", "feed": "r.feed_id = %s",
             "metric": "r.kpi_id IN (SELECT id FROM kpis WHERE metric_id = %s)"}[column]
    with database.transaction(space) as conn:
        return conn.execute(f"SELECT count(*) {_FROM} AND {where}", (str(space), item_id)).fetchone()[0]


def alert(space, alert_id) -> Optional[Alert]:
    wanted = as_id(alert_id)
    if wanted is None:
        return None
    with database.transaction(space) as conn:
        row = conn.execute(f"SELECT {_COLUMNS} {_FROM} AND a.id = %s", (str(space), wanted)).fetchone()
    return Alert(*row) if row else None


def handle(space, alert_id, state: str, note: str) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("UPDATE alerts SET state = %s, note = %s, handled_by = ast_current_user(), handled_at = clock_timestamp() WHERE id = %s AND workspace_id = %s",
                            (state, clean_name(note, 500), alert_id, str(space))).rowcount == 1


def revise(space, alert_id, facts: dict) -> None:
    with database.transaction(space) as conn:
        conn.execute("UPDATE alerts SET facts = %s WHERE id = %s AND workspace_id = %s", (json.dumps(facts, ensure_ascii=False), alert_id, str(space)))
