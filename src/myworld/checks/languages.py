"""
Checks of the languages.
"""

from typing import TYPE_CHECKING

from myworld import languages
from myworld.checks.core import (
    Problem,
    Result,
    check,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


@check("language-scripts", "Every language is written in a script there is", "languages", "languages")
def check_language_scripts(session: Session) -> Result:
    """
    Every language names the script it is written in as
    Unicode names it ("Latin", "Hebrew", "Cyrillic"): a title or a name is
    told to be in a language by its letters, so a script misspelt fits nothing.
    """
    listed = languages.known(session).values()
    return Result(
        checked=len(listed),
        problems=[
            Problem(
                f"{language.name} ({language.code})",
                f"is written in {language.script or 'no script'}, which is not a script letters are in",
                f"languages/{language.position}",
            )
            for language in listed
            if language.script not in languages.scripts()
        ],
    )


@check("language-native-names", "Every language has its own name, in its own script", "languages", "languages")
def check_language_native_names(session: Session) -> Result:
    """
    Every language says what it is called in itself,
    written in its own script ("עברית", "Русский"): its picture is that
    name, written out, so the page shows what the script looks like.
    """
    listed = languages.known(session).values()
    problems = []
    for language in listed:
        if not language.native.strip():
            problems.append(
                Problem(
                    f"{language.name} ({language.code})",
                    "does not say what it is called in itself",
                    f"languages/{language.position}",
                )
            )
        elif not languages.fits(language, language.native):
            problems.append(
                Problem(
                    f"{language.name} ({language.code})",
                    f"is called {language.native} in itself, which is not written in {language.script} letters",
                    f"languages/{language.position}",
                )
            )
    return Result(checked=len(listed), problems=problems)
