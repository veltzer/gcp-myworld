#!/usr/bin/env python

"""
Set the language of every title and name whose letters are not that
language's (src/myworld/languages.py): a book's title in Hebrew letters
that says English becomes Hebrew, and so do a work's other titles and a
person's names in other languages. The text itself is never changed, and
nothing is deleted: a row that cannot take the language of its letters
(the work or the person already has one in that language, or a person's
name in Latin letters, which is their English name) is listed and left for the
book-title-languages and people-name-languages checks. Safe to run any time;
a second run changes nothing.

  scripts/fix_languages.py            change them
  scripts/fix_languages.py --dry-run  only print what would change

The database is DATABASE_URL (default: the local sqlite file); for Cloud SQL
run it through the proxy: scripts/with_cloud_db.sh scripts/fix_languages.py.
"""

import argparse
import os
import sys
from pathlib import Path

# the myworld package is in src/, not installed (see scripts/check.py)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy import select
from sqlalchemy.orm import Session

from myworld import languages
from myworld.models import DEFAULT_LANGUAGE, PersonName, Work, WorkTitle, make_engine

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)


def fix(session: Session) -> tuple[int, int]:
    """Set the languages in the session (not committed), printing each; how many changed and how many were left."""
    changed = left = 0
    by_code = languages.known(session)
    for work in session.scalars(select(Work).order_by(Work.id)):
        if not languages.fits(by_code[work.title_language], work.title):
            language = languages.language_of(by_code, work.title)
            if language and all(t.language != language for t in work.titles):
                changed += 1
                print(f"{work.kind} {work.id}: {work.title!r}: {work.title_language} -> {language}")
                work.title_language = language
            else:
                left += 1
                print(
                    f"{work.kind} {work.id}: {work.title!r} is not {work.title_language}: left (the work has another title in {language or 'no language known here'})"
                )
    for title in session.scalars(select(WorkTitle).order_by(WorkTitle.id)):
        if not languages.fits(by_code[title.language], title.title):
            language = languages.language_of(by_code, title.title)
            work = title.work
            have = {work.title_language, *(t.language for t in work.titles)}
            if language and language not in have:
                changed += 1
                print(f"{work.kind} {work.id}, other title {title.title!r}: {title.language} -> {language}")
                title.language = language
            else:
                left += 1
                print(
                    f"{work.kind} {work.id}, other title {title.title!r} is not {title.language}: left (the work has a title in {language or 'no language known here'})"
                )
    for name in session.scalars(select(PersonName).order_by(PersonName.id)):
        if not languages.fits(by_code[name.language], name.name):
            language = languages.language_of(by_code, name.name)
            taken = {n.language for n in name.person.names}
            if language and language != DEFAULT_LANGUAGE and language not in taken:
                changed += 1
                print(f"person {name.person_id}, name {name.name!r}: {name.language} -> {language}")
                name.language = language
            else:
                left += 1
                print(f"person {name.person_id}, name {name.name!r} is not {name.language}: left")
    return changed, left


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="only print what would change")
    args = parser.parse_args()
    with Session(make_engine()) as session:
        changed, left = fix(session)
        if not args.dry_run:
            session.commit()
    print(f"{changed} languages {'would change' if args.dry_run else 'changed'}, {left} left to fix by hand")
    return 0


if __name__ == "__main__":
    sys.exit(main())
