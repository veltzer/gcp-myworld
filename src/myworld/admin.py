"""
What only an admin may do: run the checks over the whole database (see
checks/), see the structure of the database as the database itself
reports it, see the rows of their old MySQL database as they landed, and
see every account and give or take the admin role. Regular accounts are users; an admin can make another account an
admin, and so delegate, or turn an admin back into a user, but the last
admin always stays one, so the site is never left without.
"""

from typing import Any

import flask
import sqlalchemy
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from myworld import auth, checks, storage
from myworld.api import ApiError, json_body
from myworld.models import LEGACY_STATES, ROLE_ADMIN, ROLES, Base, DisabledCheck, LegacyRow, LegacyTable, User

bp = flask.Blueprint("admin", __name__)


def user_json(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "name": user.name,
        # every way they sign in: google, github, email, dev
        "methods": [login.method for login in user.logins],
        "role": user.role,
        "created_at": user.created_at.isoformat(timespec="seconds"),
    }


@bp.route("/api/users", methods=["GET"])
@auth.admin_required
def api_users() -> flask.Response:
    users = flask.g.db.execute(select(User).options(selectinload(User.logins)).order_by(User.id)).scalars().all()
    return flask.jsonify([user_json(u) for u in users])


@bp.route("/api/users/<int:user_id>", methods=["PUT"])
@auth.admin_required
def api_user_update(user_id: int) -> flask.Response:
    user = flask.g.db.get(User, user_id)
    if user is None:
        raise ApiError(404, "no such account")
    role = json_body().get("role")
    if role not in ROLES:
        raise ApiError(400, f"role: one of {', '.join(ROLES)}")
    if user.role == ROLE_ADMIN and role != ROLE_ADMIN:
        admins = flask.g.db.scalar(select(func.count()).select_from(User).where(User.role == ROLE_ADMIN))
        if admins <= 1:
            raise ApiError(409, "this is the last admin: make another account an admin first")
    user.role = role
    flask.g.db.commit()
    return flask.jsonify(user_json(user))


@bp.route("/api/checks", methods=["GET"])
@auth.admin_required
def api_checks() -> flask.Response:
    """
    The checks there are, to run one by one, grouped by dataset (in the
    order of checks.DATASETS); ?dataset=book gives one dataset's only.
    """
    wanted = flask.request.args.get("dataset")
    if wanted is not None and wanted not in checks.DATASETS:
        raise ApiError(404, f"no dataset called {wanted}")
    order = list(checks.DATASETS)
    disabled = _disabled()
    return flask.jsonify(
        [
            {
                "name": c.name,
                "title": c.title,
                "description": c.description,
                "noun": c.noun,
                "dataset": c.dataset,
                "dataset_name": checks.DATASETS[c.dataset],
                # turned off by the signed-in admin: Run all skips it
                "enabled": c.name not in disabled,
            }
            for c in sorted(checks.CHECKS.values(), key=lambda c: order.index(c.dataset))
            if wanted is None or c.dataset == wanted
        ]
    )


def _disabled() -> set[str]:
    """The checks the signed-in admin turned off."""
    return set(flask.g.db.scalars(select(DisabledCheck.check_name).where(DisabledCheck.owner_id == flask.g.user.id)))


def _known_check(name: str) -> str:
    if name not in checks.CHECKS:
        raise ApiError(404, f"no check called {name}")
    return name


@bp.route("/api/disabled-checks", methods=["GET"])
@auth.admin_required
def api_disabled_checks() -> flask.Response:
    """The names of the checks the signed-in admin turned off."""
    return flask.jsonify(sorted(_disabled()))


@bp.route("/api/disabled-checks/<name>", methods=["PUT"])
@auth.admin_required
def api_disable_check(name: str) -> tuple[str, int]:
    """Turn a check off for the signed-in admin (again is fine)."""
    db = flask.g.db
    if db.get(DisabledCheck, (flask.g.user.id, _known_check(name))) is None:
        db.add(DisabledCheck(owner_id=flask.g.user.id, check_name=name))
        db.commit()
    return "", 204


@bp.route("/api/disabled-checks/<name>", methods=["DELETE"])
@auth.admin_required
def api_enable_check(name: str) -> tuple[str, int]:
    """Turn a check back on for the signed-in admin (again is fine)."""
    db = flask.g.db
    row = db.get(DisabledCheck, (flask.g.user.id, _known_check(name)))
    if row is not None:
        db.delete(row)
        db.commit()
    return "", 204


@bp.route("/api/checks/<name>", methods=["GET"])
@auth.admin_required
def api_check_run(name: str) -> flask.Response:
    """Run one check; it only reads, so this is a GET."""
    chosen = checks.CHECKS.get(name)
    if chosen is None:
        raise ApiError(404, f"no check called {name}")
    return flask.jsonify(checks.result_json(chosen, chosen.run(flask.g.db)))


# ─── the structure of the database ──────────────────────────────────────────


def _column_json(column: dict[str, Any], primary: list[str]) -> dict[str, Any]:
    default = column.get("default")
    return {
        "name": column["name"],
        "type": str(column["type"]),
        "nullable": bool(column["nullable"]),
        "default": "" if default is None else str(default),
        "primary_key": column["name"] in primary,
    }


# where Alembic remembers which migration the database is at
MIGRATIONS_TABLE = "alembic_version"


class Catalog:
    """
    What the database's catalog says of every table, read at once: one
    statement for each kind of thing (columns, keys, indexes, ...) of all
    the tables, not one for each table, which made the Schema page take
    seconds on PostgreSQL. Asked as an inspector is (get_columns(name), ...).
    """

    def __init__(self, inspector: Any) -> None:
        # the tables of the default schema are keyed (None, name)
        self.primary = inspector.get_multi_pk_constraint()
        self.columns = inspector.get_multi_columns()
        self.foreign = inspector.get_multi_foreign_keys()
        self.indexes = inspector.get_multi_indexes()
        self.unique = inspector.get_multi_unique_constraints()
        self.checks = inspector.get_multi_check_constraints()

    def get_pk_constraint(self, name: str) -> dict[str, Any]:
        found: dict[str, Any] = self.primary.get((None, name)) or {}
        return found

    def get_columns(self, name: str) -> list[dict[str, Any]]:
        return list(self.columns.get((None, name), []))

    def get_foreign_keys(self, name: str) -> list[dict[str, Any]]:
        return list(self.foreign.get((None, name), []))

    def get_indexes(self, name: str) -> list[dict[str, Any]]:
        return list(self.indexes.get((None, name), []))

    def get_unique_constraints(self, name: str) -> list[dict[str, Any]]:
        return list(self.unique.get((None, name), []))

    def get_check_constraints(self, name: str) -> list[dict[str, Any]]:
        return list(self.checks.get((None, name), []))


def row_counts(db: Any, names: list[str]) -> dict[str, int]:
    """How many rows each of the tables has, counted in one statement."""
    if not names:
        return {}
    counts = sqlalchemy.union_all(
        *(
            select(sqlalchemy.literal(name).label("name"), func.count().label("rows")).select_from(sqlalchemy.table(name))
            for name in names
        )
    )
    return {str(name): int(rows) for name, rows in db.execute(counts)}


def table_json(inspector: Any, name: str, rows: int) -> dict[str, Any]:
    """One table as the database reports it (an inspector, or a Catalog), and how it differs from the model the code has."""
    primary = inspector.get_pk_constraint(name).get("constrained_columns") or []
    columns = [_column_json(c, primary) for c in inspector.get_columns(name)]
    model = Base.metadata.tables.get(name)
    in_model: set[str] = set() if model is None else {c.name for c in model.columns}
    in_database: set[str] = {str(c["name"]) for c in columns}
    return {
        "name": name,
        "rows": rows,
        "columns": columns,
        "foreign_keys": [
            {
                "name": fk.get("name") or "",
                "columns": fk["constrained_columns"],
                "table": fk["referred_table"],
                "referred": fk["referred_columns"],
                "on_delete": (fk.get("options") or {}).get("ondelete") or "",
            }
            for fk in inspector.get_foreign_keys(name)
        ],
        "indexes": [
            {"name": ix["name"] or "", "columns": [c for c in ix["column_names"] if c], "unique": bool(ix["unique"])}
            for ix in inspector.get_indexes(name)
        ],
        "unique": [{"name": u.get("name") or "", "columns": u["column_names"]} for u in inspector.get_unique_constraints(name)],
        "checks": [{"name": c.get("name") or "", "sql": c["sqltext"]} for c in inspector.get_check_constraints(name)],
        # drift: what a migration has not caught up with (or left behind)
        # (the table the migrations keep their place in is not the code's, and is no drift)
        "in_model": model is not None or name == MIGRATIONS_TABLE,
        "only_in_database": sorted(in_database - in_model) if model is not None else [],
        "only_in_model": sorted(in_model - in_database),
    }


@bp.route("/api/schema", methods=["GET"])
@auth.admin_required
def api_schema() -> flask.Response:
    """Every table, read from the database's own catalog (SQLAlchemy's inspector), with its row count."""
    db = flask.g.db
    engine = db.get_bind()
    inspector = sqlalchemy.inspect(engine)
    names = sorted(inspector.get_table_names())
    catalog = Catalog(inspector)
    counts = row_counts(db, names)
    tables = [table_json(catalog, name, counts.get(name, 0)) for name in names]
    return flask.jsonify(
        {
            "dialect": engine.dialect.name,
            "server_version": ".".join(str(part) for part in engine.dialect.server_version_info or ()),
            "tables": tables,
            # tables the code has that the database does not: a migration (scripts/migrate.sh) still to run
            "missing": sorted(set(Base.metadata.tables) - set(names)),
        }
    )


# ─── the old MySQL database, as it landed ────────────────────────────────────
#
# What scripts/import_mysql.py --land brought (plan.md): the admin's own old
# tables and their rows, to be seen before they have pages of their own.

# how many landed rows a page has
LEGACY_PAGE = 100


def _legacy_value(value: Any) -> Any:
    """A landed value as it is shown: a blob, which landed as what names its bytes, also says where they are fetched from."""
    if isinstance(value, dict) and "sha256" in value:
        return {**value, "address": storage.current().address + storage.name_of(value["sha256"], value["content_type"])}
    return value


@bp.route("/api/admin/legacy", methods=["GET"])
@auth.admin_required
def api_legacy() -> flask.Response:
    """The old tables of the signed-in admin: each with how it was defined, how many rows it had and how many are here in each state."""
    db = flask.g.db
    me = flask.g.user.id
    states: dict[str, dict[str, int]] = {}
    for table, state, count in db.execute(
        select(LegacyRow.source_table, LegacyRow.state, func.count())
        .where(LegacyRow.owner_id == me)
        .group_by(LegacyRow.source_table, LegacyRow.state)
    ):
        states.setdefault(table, dict.fromkeys(LEGACY_STATES, 0))[state] = count
    tables = db.scalars(select(LegacyTable).where(LegacyTable.owner_id == me).order_by(LegacyTable.name)).all()
    return flask.jsonify(
        {
            "tables": [
                {
                    "name": table.name,
                    "rows": table.rows,
                    "definition": table.definition,
                    "states": states.get(table.name, dict.fromkeys(LEGACY_STATES, 0)),
                }
                for table in tables
            ],
            "rows": sum(table.rows for table in tables),
            "page_size": LEGACY_PAGE,
        }
    )


@bp.route("/api/admin/legacy/<name>", methods=["GET"])
@auth.admin_required
def api_legacy_rows(name: str) -> flask.Response:
    """The landed rows of one old table of the signed-in admin, in the order of their ids, a page at a time (?page=, from 1)."""
    db = flask.g.db
    me = flask.g.user.id
    if db.scalar(select(LegacyTable.id).where(LegacyTable.owner_id == me, LegacyTable.name == name)) is None:
        raise ApiError(404, f"no old table called {name}")
    try:
        page = int(flask.request.args.get("page", "1"))
    except ValueError as e:
        raise ApiError(400, "page: a number, from 1") from e
    if page < 1:
        raise ApiError(400, "page: a number, from 1")
    mine = (LegacyRow.owner_id == me, LegacyRow.source_table == name)
    total = db.scalar(select(func.count()).select_from(LegacyRow).where(*mine)) or 0
    rows = db.scalars(
        select(LegacyRow).where(*mine).order_by(LegacyRow.source_id).offset((page - 1) * LEGACY_PAGE).limit(LEGACY_PAGE)
    ).all()
    return flask.jsonify(
        {
            "table": name,
            "total": total,
            "page": page,
            "pages": max(1, -(-total // LEGACY_PAGE)),
            "rows": [
                {
                    "source_id": row.source_id,
                    "state": row.state,
                    "target_table": row.target_table,
                    "target_id": row.target_id,
                    "target_key": row.target_key,
                    "data": {column: _legacy_value(value) for column, value in row.data.items()},
                }
                for row in rows
            ],
        }
    )
