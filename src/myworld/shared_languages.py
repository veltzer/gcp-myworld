"""
The languages: the one list every account has, which
everyone sees and an admin keeps; what an account says in them is its own. A
language is known by its code, which what is said in it points at, so the
code never changes; the app's rows have a number, its place in the list.
"""

import collections
import hashlib
import html
import re
from typing import Any

import flask
from sqlalchemy import func, select

from myworld import auth, languages
from myworld.api import ApiError, json_body, require_edit_shared, text
from myworld.models import (
    DEFAULT_LANGUAGE,
    Language,
    Owning,
    Person,
    PersonName,
    Read,
    User,
    Work,
    WorkTitle,
)

bp = flask.Blueprint("languages", __name__)


def _language_uses(code: str, owner_id: int | None = None) -> int:
    """
    How much is said in a language, counting every column that points at
    languages.code: by the account owner_id, or by every account (what
    decides whether a language may go).
    """
    # each column, and how its row says whose it is
    uses = (
        (select(func.count()).select_from(Work).where(Work.title_language == code), Work.owner_id),
        (select(func.count()).select_from(Work).where(Work.original_language == code), Work.owner_id),
        (select(func.count()).select_from(WorkTitle).join(Work).where(WorkTitle.language == code), Work.owner_id),
        (select(func.count()).select_from(Read).where(Read.language == code), Read.owner_id),
        (select(func.count()).select_from(Owning).where(Owning.language == code), Owning.owner_id),
        (select(func.count()).select_from(PersonName).join(Person).where(PersonName.language == code), Person.owner_id),
        (select(func.count()).select_from(User).where(User.language == code), User.id),
    )
    return sum(flask.g.db.scalar(query if owner_id is None else query.where(owner == owner_id)) or 0 for query, owner in uses)


def _uses_by_language(owner_id: int) -> collections.Counter[str]:
    """How much the account says in each language, of every language at once: what _language_uses counts, in a query a column."""
    columns = (
        (Work.title_language, select(Work.title_language, func.count()).where(Work.owner_id == owner_id)),
        (Work.original_language, select(Work.original_language, func.count()).where(Work.owner_id == owner_id)),
        (WorkTitle.language, select(WorkTitle.language, func.count()).join(Work).where(Work.owner_id == owner_id)),
        (Read.language, select(Read.language, func.count()).where(Read.owner_id == owner_id)),
        (Owning.language, select(Owning.language, func.count()).where(Owning.owner_id == owner_id)),
        (PersonName.language, select(PersonName.language, func.count()).join(Person).where(Person.owner_id == owner_id)),
        (User.language, select(User.language, func.count()).where(User.id == owner_id)),
    )
    uses: collections.Counter[str] = collections.Counter()
    for column, query in columns:
        for code, count in flask.g.db.execute(query.where(column.is_not(None)).group_by(column)):
            uses[code] += count
    return uses


def language_json(language: Language, count: int | None = None) -> dict[str, Any]:
    return {
        "id": language.position,
        "code": language.code,
        "name": language.name,
        "script": language.script,
        "native": language.native,
        # its picture: its own name in its own script, drawn (the address changes with what it shows)
        "image": f"/api/languages/{language.position}/picture.svg?v={hashlib.sha256(_language_picture(language).encode()).hexdigest()[:12]}",
        # how much the signed-in account says in it: what the others say is theirs
        "description": f"{language.code}, written in {language.script} letters"
        if language.script
        else f"{language.code}, its script not said",
        # its three-letter codes, as ISO 639-2 has them: the one of libraries and the one of its own name
        "iso_639_2b": language.iso_639_2b,
        "iso_639_2t": language.iso_639_2t,
        "count": _language_uses(language.code, flask.g.user.id) if count is None else count,
    }


def _language(row_id: int) -> Language:
    language: Language | None = flask.g.db.scalars(select(Language).where(Language.position == row_id)).first()
    if language is None:
        raise ApiError(404, "no such language")
    return language


def _admin_only() -> None:
    require_edit_shared("the languages are the same for every account")


def _apply_language(language: Language, body: dict[str, Any]) -> None:
    name = text(body, "name", required=True)
    if flask.g.db.execute(select(Language.code).where(Language.name == name, Language.code != language.code)).first() is not None:
        raise ApiError(409, f"{name} is already one of the languages")
    script = text(body, "script", required=True).title()
    if script not in languages.scripts():
        raise ApiError(
            400, f"script: {script} is not a script letters are written in (Latin, Hebrew, Cyrillic, Arabic, Greek, ...)"
        )
    native = text(body, "native")
    if languages.script_of(native) not in ("", script):
        raise ApiError(400, f"native: {native} is not written in {script} letters: it is what the language is called in itself")
    language.name, language.script, language.native = name, script, native


# the ground of a language's picture: the same for every language, so the page is of one piece
PICTURE_GROUND = "#1d4ed8"


def _language_picture(language: Language) -> str:
    """The picture of a language, as SVG: what it is called in itself, in its own script, on the ground every language has."""
    shown = language.native or language.name
    size = max(34, min(96, 560 // max(len(shown), 1)))
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" role="img">'
        f"<title>{html.escape(language.name)}</title>"
        f'<rect width="400" height="300" fill="{PICTURE_GROUND}"/>'
        f'<text x="200" y="150" text-anchor="middle" dominant-baseline="central" fill="#fff" font-family="serif" font-size="{size}">{html.escape(shown)}</text>'
        f'<text x="200" y="270" text-anchor="middle" fill="#fff" fill-opacity="0.75" font-family="sans-serif" font-size="20">{html.escape(language.script)}</text>'
        "</svg>"
    )


@bp.route("/api/languages/<int:row_id>/picture.svg", methods=["GET"])
@auth.login_required
def api_language_picture(row_id: int) -> flask.Response:
    response = flask.Response(_language_picture(_language(row_id)), mimetype="image/svg+xml")
    # the address says what it shows (v), so it can be kept; a drawing runs nothing
    response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return response


@bp.route("/api/languages", methods=["GET"])
@auth.login_required
def api_languages() -> flask.Response:
    """The languages, in the order the forms list them, each with how much is said in it."""
    uses = _uses_by_language(flask.g.user.id)
    return flask.jsonify([language_json(language, uses[language.code]) for language in languages.known(flask.g.db).values()])


@bp.route("/api/languages", methods=["POST"])
@auth.login_required
def api_languages_add() -> tuple[flask.Response, int]:
    _admin_only()
    body = json_body()
    code = text(body, "code", required=True).lower()
    if not re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]{2,6})?", code):
        raise ApiError(400, "code: a language code is two or three letters (he, en, yi), as ISO 639 names it")
    if flask.g.db.get(Language, code) is not None:
        raise ApiError(409, f"{code} is already one of the languages")
    language = Language(code=code, position=(flask.g.db.scalar(select(func.max(Language.position))) or 0) + 1)
    _apply_language(language, body)
    flask.g.db.add(language)
    flask.g.db.commit()
    return flask.jsonify(language_json(language)), 201


@bp.route("/api/languages/<int:row_id>", methods=["PUT"])
@auth.login_required
def api_languages_update(row_id: int) -> flask.Response:
    _admin_only()
    language = _language(row_id)
    body = json_body()
    if text(body, "code").lower() not in ("", language.code):
        raise ApiError(400, "code: the code of a language does not change: everything said in it points at it")
    _apply_language(language, body)
    flask.g.db.commit()
    return flask.jsonify(language_json(language))


@bp.route("/api/languages/<int:row_id>", methods=["DELETE"])
@auth.login_required
def api_languages_delete(row_id: int) -> flask.Response:
    """Only a language nothing is said in, and never the one everything starts in."""
    _admin_only()
    language = _language(row_id)
    if language.code == DEFAULT_LANGUAGE:
        raise ApiError(409, f"{language.name} is the language everything starts in: it stays")
    used = _language_uses(language.code)
    if used:
        raise ApiError(
            409,
            f"{used} title{'s, names or readings are' if used > 1 else ', name or reading is'} in {language.name}: change them first",
        )
    flask.g.db.delete(language)
    flask.g.db.commit()
    return flask.Response(status=204)
