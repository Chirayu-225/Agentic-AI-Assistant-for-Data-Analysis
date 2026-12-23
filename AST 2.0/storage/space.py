"""
space.py - who asks, and where: a person and a workspace, as types of their own.

    Person(user_id)                    limits, AI calls, sessions and audit entries belong to a person
    Space(workspace_id, person, role)  files, rows, caches, jobs and indexes belong to a workspace. The person is the one who asks
    personal(person)                   the workspace everybody has: it has the same id as its user
    Place(workspace_id, team)          only where its files are, for work at start-up that nobody asked for

They are strings with the id as their text, so they can be keys, parts of a path and values in a query. But they are not
interchangeable: database.transaction() and the folders of local_store.py refuse a plain string, and each refuses the wrong one.
The role is what the database said when the request began. It is for the app's own checks: the row rules look it up again.
"""
from __future__ import annotations

import uuid
from typing import Optional

ROLES = ("owner", "editor", "viewer")


def _id(value) -> str:
    return str(uuid.UUID(str(value)))


class Person(str):
    __slots__ = ()

    def __new__(cls, value):
        if isinstance(value, Place):
            raise TypeError("a workspace is not a person")
        return super().__new__(cls, _id(value))


class Place(str):
    """A workspace, as far as its files go."""

    def __new__(cls, value, team: bool):
        this = super().__new__(cls, _id(value))
        this.team = team
        return this

    @property
    def folder(self) -> str:
        """Its folder inside the data folder, and the beginning of every file path in the database."""
        return f"{'workspaces' if self.team else 'users'}/{str(self)}"

    def __getnewargs__(self):
        return str(self), self.team

    def __str__(self) -> str:
        return str.__str__(self)


class Space(Place):
    def __new__(cls, value, person: Person, role: str):
        if not isinstance(person, Person):
            raise TypeError("a workspace is used by a person")
        if role not in ROLES:
            raise ValueError("no such role")
        this = super().__new__(cls, value, team=_id(value) != person)
        this.person, this.role = person, role
        return this

    @property
    def may_change(self) -> bool:
        return self.role in ("owner", "editor")

    def __getnewargs__(self):
        return str(self), self.person, self.role


def only_person(who) -> Person:
    """For limits and audit entries: a workspace is refused, because a team would then count as if it were somebody."""
    if not isinstance(who, Person):
        raise TypeError("this belongs to a person, not to a workspace")
    return who


def personal(person) -> Space:
    """Of a person, or of the folder of a personal workspace. A team is refused: it is nobody's."""
    if isinstance(person, Place) and not person.team:
        person = str(person)
    person = person if isinstance(person, Person) else Person(person)
    return Space(person, person, "owner")


def person_of(who) -> Optional[Person]:
    return who.person if isinstance(who, Space) else who if isinstance(who, Person) else None
