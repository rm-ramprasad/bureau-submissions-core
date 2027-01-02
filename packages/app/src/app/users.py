"""App users: who may use the app once signed in through the company identity provider (Entra ID SSO).

Passwords, MFA and leavers' accounts are managed by the company identity provider. This table only says who may use
the app (active flag) and who is an administrator, matched on the e-mail address of the signed-in identity.
Managed through the admin commands (step 1.3e) and the API.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Engine,
    ForeignKey,
    Index,
    String,
    Table,
    delete,
    exists,
    literal,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from canonical.db import metadata, utcnow

USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,50}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")

app_user = Table(  # migrations 010, 011
    "app_user",
    metadata,
    Column("username", String(50), primary_key=True),
    Column("display_name", String(100), nullable=False),
    Column("email", String(254)),  # unique while set: uq_app_user_email (migration 003)
    Column("is_active", Boolean, nullable=False, default=True),
    Column("is_admin", Boolean, nullable=False, default=False),
    Column("last_login_at", DateTime),
    Column("created_at", DateTime, nullable=False),
)
Index(
    "uq_app_user_email",
    app_user.c.email,
    unique=True,  # filtered: SQL Server allows only one NULL otherwise
    mssql_where=app_user.c.email.isnot(None),
    sqlite_where=app_user.c.email.isnot(None),
)


# Team roles, given per user on the Admin page (one table, migration 037). A user may hold several.
# Credit (LOS, migration 037, ADR 0005): offered only while the LOS module is on.
CREDIT_MAKER, CREDIT_CHECKER = "CREDIT_MAKER", "CREDIT_CHECKER"
CREDIT_ROLES = {CREDIT_MAKER: "Credit maker", CREDIT_CHECKER: "Credit checker"}
# Submissions (bureau reporting, #249; migration 041 gave both to every existing non-administrator).
SUBMISSIONS_MAKER, SUBMISSIONS_CHECKER = "SUBMISSIONS_MAKER", "SUBMISSIONS_CHECKER"
SUBMISSIONS_ROLES = {SUBMISSIONS_MAKER: "Submissions maker", SUBMISSIONS_CHECKER: "Submissions checker"}
TEAM_ROLES = {**SUBMISSIONS_ROLES, **CREDIT_ROLES}
# Team roles from Entra groups (owner 2027-01-02, #268): a member of a team's group gets both roles of that team.
CREDIT, SUBMISSIONS = "CREDIT", "SUBMISSIONS"
TEAMS = {CREDIT: tuple(CREDIT_ROLES), SUBMISSIONS: tuple(SUBMISSIONS_ROLES)}
BY_GROUP = "group"  # granted_by of a role the sign-in gave; only these are taken away when the user leaves the group

los_user_role = Table(
    "los_user_role",
    metadata,
    Column("username", String(50), ForeignKey("automn.app_user.username"), primary_key=True),
    Column("role", String(30), primary_key=True),
    Column("granted_by", String(100), nullable=False),
    Column("granted_at", DateTime, nullable=False),
)


# A role an administrator took away by hand: the sign-in never gives it back (#268, migration 043).
team_role_removed = Table(
    "team_role_removed",
    metadata,
    Column("username", String(50), ForeignKey("automn.app_user.username"), primary_key=True),
    Column("role", String(30), primary_key=True),
    Column("removed_by", String(100), nullable=False),
    Column("removed_at", DateTime, nullable=False),
)


class UserError(ValueError):
    """Shown to the user."""


@dataclass(frozen=True)
class User:
    username: str
    display_name: str
    email: str | None
    is_active: bool
    is_admin: bool
    last_login_at: datetime | None
    created_at: datetime

    @classmethod
    def from_row(cls, row) -> User:
        m = dict(row._mapping)
        m["is_active"], m["is_admin"] = bool(m["is_active"]), bool(m["is_admin"])
        return cls(**m)


def normalise_email(email: str | None) -> str:
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise UserError(f"Not a valid e-mail address: {email!r}")
    return email


class UserRepository:
    def __init__(self, engine: Engine, clock: Callable[[], datetime] = utcnow):
        self.engine = engine
        self.clock = clock

    def add(self, username: str, display_name: str, email: str, is_admin: bool = False) -> User:
        username = (username or "").strip().lower()
        if not USERNAME_RE.match(username):
            raise UserError("Username: 3-50 characters, a-z, 0-9, dot, dash or underscore")
        if not (display_name or "").strip():
            raise UserError("Enter the user's name")
        email = normalise_email(email)
        if self.find(username):
            raise UserError(f"User {username} already exists")
        if self.find_by_email(email):
            raise UserError(f"{email} already belongs to another user")
        with self.engine.begin() as conn:
            conn.execute(
                app_user.insert().values(
                    username=username,
                    display_name=display_name.strip()[:100],
                    email=email,
                    is_active=True,
                    is_admin=is_admin,
                    created_at=self.clock(),
                )
            )
        return cast(User, self.find(username))  # just inserted

    def find(self, username: str) -> User | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(app_user).where(app_user.c.username == (username or "").strip().lower())).first()
        return User.from_row(row) if row else None

    def find_by_email(self, email: str | None) -> User | None:
        if not email:
            return None
        with self.engine.connect() as conn:
            row = conn.execute(select(app_user).where(app_user.c.email == email.strip().lower())).first()
        return User.from_row(row) if row else None

    def list(self) -> list[User]:
        with self.engine.connect() as conn:
            return [User.from_row(r) for r in conn.execute(select(app_user).order_by(app_user.c.username))]

    def set_email(self, username: str, email: str) -> None:
        email = normalise_email(email)
        try:
            with self.engine.begin() as conn:
                if (
                    conn.execute(
                        update(app_user).where(app_user.c.username == (username or "").lower()).values(email=email)
                    ).rowcount
                    == 0
                ):
                    raise UserError(f"No user {username}")
        except IntegrityError:
            raise UserError(f"{email} already belongs to another user") from None

    def set_active(self, username: str, active: bool) -> None:
        with self.engine.begin() as conn:
            if (
                conn.execute(
                    update(app_user).where(app_user.c.username == (username or "").lower()).values(is_active=active)
                ).rowcount
                == 0
            ):
                raise UserError(f"No user {username}")

    def record_login(self, username: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(app_user).where(app_user.c.username == username).values(last_login_at=self.clock()))

    # ------------------------------------------------------------ team roles
    def roles(self, username: str) -> set[str]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(los_user_role.c.role).where(los_user_role.c.username == username.lower()))
            return set(rows.scalars())

    def all_roles(self) -> dict[str, set[str]]:
        """username -> roles, for every user holding one."""
        out: dict[str, set[str]] = {}
        with self.engine.connect() as conn:
            for name, role in conn.execute(select(los_user_role.c.username, los_user_role.c.role)):
                out.setdefault(name, set()).add(role)
        return out

    def set_role(self, username: str, role: str, held: bool, by: str) -> bool:
        """Give or take a team role. Returns False when nothing changed."""
        if role not in TEAM_ROLES:
            raise UserError(f"Unknown role {role}")
        user = self.find(username)
        if user is None:
            raise UserError(f"No user {username}")
        if (role in self.roles(user.username)) == held:
            return False
        removed = team_role_removed.c
        with self.engine.begin() as conn:
            # by hand: the sign-in's group sync follows it (a role taken away stays away; given back, it may sync again)
            conn.execute(delete(team_role_removed).where(removed.username == user.username, removed.role == role))
            if held:
                conn.execute(los_user_role.insert().values(
                    username=user.username, role=role, granted_by=by[:100], granted_at=self.clock()))  # fmt: skip
            else:
                conn.execute(delete(los_user_role).where(
                    los_user_role.c.username == user.username, los_user_role.c.role == role))  # fmt: skip
                conn.execute(team_role_removed.insert().values(
                    username=user.username, role=role, removed_by=by[:100], removed_at=self.clock()))  # fmt: skip
        return True

    def sync_team_roles(self, username: str, teams: frozenset[str], managed: set[str] | None = None
                        ) -> tuple[tuple[str, ...], tuple[str, ...]]:  # fmt: skip
        """At sign-in (#268): `teams` = the team groups the user is in; `managed` = the teams to sync (all by
        default). Gives both roles of each, except roles an administrator took away by hand; takes away roles the
        sign-in gave for a team whose group the user left. Roles given by hand are never taken away.
        Returns (given, taken). Safe when two requests sync at once, or an administrator changes a role meanwhile:
        a role is added only if it is neither held nor taken away by hand, in one statement."""
        name = username.lower()
        r = los_user_role.c
        given: set[str] = set()
        taken: set[str] = set()
        with self.engine.connect() as conn:
            held = {
                row.role: row.granted_by for row in conn.execute(select(r.role, r.granted_by).where(r.username == name))
            }
        for team, roles in TEAMS.items():
            if managed is not None and team not in managed:
                continue
            for role in roles:
                if team in teams and role not in held:
                    if self._give_from_group(name, role):
                        given.add(role)
                elif team not in teams and held.get(role) == BY_GROUP:
                    with self.engine.begin() as conn:
                        gone = conn.execute(delete(los_user_role).where(
                            r.username == name, r.role == role, r.granted_by == BY_GROUP)).rowcount  # fmt: skip
                    if gone:
                        taken.add(role)
        return tuple(sorted(given)), tuple(sorted(taken))

    def _give_from_group(self, name: str, role: str) -> bool:
        """Insert the role unless it is held or was taken away by hand, as one statement; False when not added."""
        r, removed = los_user_role.c, team_role_removed.c
        source = select(literal(name), literal(role), literal(BY_GROUP), literal(self.clock())).where(
            ~exists().where(r.username == name, r.role == role),
            ~exists().where(removed.username == name, removed.role == role),
        )
        try:
            with self.engine.begin() as conn:
                added = conn.execute(los_user_role.insert().from_select(
                    ["username", "role", "granted_by", "granted_at"], source)).rowcount  # fmt: skip
        except IntegrityError:  # another request added it a moment earlier
            return False
        return bool(added)
