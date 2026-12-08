"""
Checks of the music each account played.
"""

from typing import TYPE_CHECKING

from sqlalchemy import select

from myworld.checks.core import (
    Result,
    check,
    problem,
)
from myworld.models import MusicPlay

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _plays(session: Session) -> list[MusicPlay]:
    """Every track played, of every account: by account, then as played."""
    return list(session.scalars(select(MusicPlay).order_by(MusicPlay.owner_id, MusicPlay.id)))


@check("music-play-titles", "Every track played says its title", "music plays", "music-plays")
def check_music_play_titles(session: Session) -> Result:
    """Every track played, of every account, has a title (the old log had the file's tags, and some files had none)."""
    found = _plays(session)
    return Result(checked=len(found), problems=[problem(p, "has no title") for p in found if not p.title])


@check("music-play-genres", "Every track played says its genre", "music plays", "music-plays")
def check_music_play_genres(session: Session) -> Result:
    """Every track played, of every account, has a genre, which its page filters by."""
    found = _plays(session)
    return Result(checked=len(found), problems=[problem(p, "has no genre") for p in found if not p.genre])
