"""
watch.py - one check of a regular table: computes what is missing, then looks at the rules of every watched figure. Asks no AI.

    run(space, feed_id, still)      may be repeated at any time: a value is computed once for a version, an alert is recorded once for
                                    a rule and a period

Only the last finished period can raise an alert, so that a first file with years of data does not raise hundreds. An older period that
newer data changed is not alerted again: its alert says what the value was and what it is now.
"""
from __future__ import annotations

from typing import Callable

from metrics import catalogue
from monitoring import rules
from storage import feeds, kpi_rows, metric_rows


def run(space, feed_id, still: Callable[[], bool] = lambda: True) -> int:
    """How many alerts are new."""
    feed = feeds.get(space, feed_id)
    if feed is None or feed.current is None:
        return 0
    metrics = {m.id: m for m in metric_rows.list_all(space, feed.id)}
    catalogue.compute(space, feed, list(metrics.values()), still=still)
    feed, new, broken = feeds.get(space, feed_id), 0, {}
    if feed is None or feed.current is None:
        return 0
    for kpi in kpi_rows.list_all(space, feed.id):
        if not still():
            return new
        metric = metrics.get(kpi.metric_id)
        found = metric and catalogue.kept(space, feed, metric, kpi.period)
        if not found:
            continue
        if found.problem:
            broken[metric.name] = found.problem
        elif found.values:
            new += _look(space, feed, kpi, metric, {v.start: v.value for v in found.values}, found.values[-1].start)
    if broken:
        facts = {"feed": feed.name, "problems": [{"metric": name, "text": text} for name, text in sorted(broken.items())]}
        new += kpi_rows.note_alert(space, kpi_rows.rule_of_feed(space, feed.id, rules.BROKEN), feed.current.dataset_id, feed.current.complete_to, facts)
    return new


def _look(space, feed: feeds.Feed, kpi: kpi_rows.Kpi, metric: metric_rows.Metric, values: dict, last) -> int:
    earlier = kpi_rows.alerts(space, kpi_id=kpi.id)
    for alert in earlier:
        _revise(space, alert, metric, values)
    new = 0
    for rule in kpi.rules:
        if not rule.enabled:
            continue
        found = rules.judge(rule.kind, rule.settings, kpi.period, values, last)
        if not found.outside:
            continue
        said = any(a.rule_id == rule.id and a.period_start < last for a in earlier)
        if said and rules.continues(rule.kind, rule.settings, kpi.period, values, last):
            continue
        facts = {**found.facts, "metric": metric.name, "version": metric.version_no, "unit": metric.definition.get("unit", ""), "period": kpi.period, "feed": feed.name}
        new += kpi_rows.note_alert(space, rule.id, feed.current.dataset_id, last, facts)
    return new


def _revise(space, alert: kpi_rows.Alert, metric: metric_rows.Metric, values: dict) -> None:
    facts = alert.facts
    if facts.get("version") != metric.version_no or alert.period_start not in values or "value" not in facts:
        return                              # another definition is not newer data
    now = values[alert.period_start]
    known = facts["revised"]["to"] if "revised" in facts else facts["value"]
    same = now is not None and known is not None and abs(now - known) <= 1e-9 * max(abs(now), abs(known), 1.0)
    if same or now is known:
        return
    back = now is not None and abs(now - facts["value"]) <= 1e-9 * max(abs(now), abs(facts["value"]), 1.0)
    kpi_rows.revise(space, alert.id, {k: v for k, v in facts.items() if k != "revised"} | ({} if back else {"revised": {"to": now}}))
