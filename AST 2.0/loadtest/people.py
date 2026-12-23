"""
people.py - the people of the load test, for Locust. loadtest/run.py starts it.

In the environment:
    AST_LOAD_PEOPLE     the file the site has written: where it is and who the people are
    AST_LOAD_SEEN       where to write what they were answered
    AST_LOAD_LONG       how many percent of what people do are jobs. Usually 5
    AST_LOAD_FLOOD      not empty: the last person sends far too much, ten at a time and without a pause
"""
import itertools
import json
import os
import sys

import gevent
from locust import HttpUser, between, constant, events, task

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import person  # noqa: E402

with open(os.environ["AST_LOAD_PEOPLE"], encoding="utf-8") as _f:
    SITE = json.load(_f)
FLOOD = bool(os.environ.get("AST_LOAD_FLOOD"))
SEEN = person.Seen()
person.Person.STEPS = person.steps(int(os.environ.get("AST_LOAD_LONG") or 5))
_next = itertools.count()


class InLocust(person.Person):
    def request(self, step, method, url, **more):
        with self.http.request(method, url, name=step, catch_response=True, **more) as r:
            if r.status_code == 0:
                raise ConnectionError(str(r.error))
            if r.status_code == 429:
                r.success()                 # the limits work: not an error
            return r


class Somebody(HttpUser):
    wait_time = between(2, 6)

    def on_start(self):
        people = SITE["people"][:-1] if FLOOD else SITE["people"]
        self.me = InLocust(self.client, SITE, people[next(_next) % len(people)], SEEN, gevent.sleep)
        self.me.arrive()

    @task
    def something(self):
        self.me.something()


if FLOOD:
    class TooMuch(HttpUser):
        fixed_count = 1
        wait_time = constant(0)

        def on_start(self):
            self.me = InLocust(self.client, SITE, SITE["people"][-1], SEEN, gevent.sleep)
            self.me.arrive()

        @task
        def everything_at_once(self):
            gevent.joinall([gevent.spawn(self.me.ask) for _ in range(10)] + [gevent.spawn(self.me.report)])


@events.quitting.add_listener
def _write(environment, **_):
    with open(os.environ["AST_LOAD_SEEN"], "w", encoding="utf-8") as f:
        json.dump(SEEN.as_dict(), f)
