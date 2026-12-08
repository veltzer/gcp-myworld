"""
Give every test a fresh app on an in-memory sqlite database, with Google
token verification stubbed out, and a directory of its own for the bytes of
the images (myworld.storage).
"""

from typing import TYPE_CHECKING, Any

import pytest
import webtest
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from myworld import auth, create_app, storage
from myworld.models import ROLE_ADMIN, Base, Image, Login, User

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy.engine import Engine

FAKE_CLAIMS: dict[str, Any] = {
    "sub": "1234567890",
    "email": "alice@example.com",
    "name": "Alice",
    "picture": "https://example.com/alice.png",
    "email_verified": True,
}


def fake_claims(token: str) -> dict[str, Any]:
    """What Google says of a token: the token is the sub; each sub but Alice's has an email of its own."""
    return dict(FAKE_CLAIMS, sub=token, email=FAKE_CLAIMS["email"] if token == FAKE_CLAIMS["sub"] else f"{token}@example.com")


class FakeMailer:
    """Keeps the links instead of mailing them: (email, link) in the order sent."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.forgotten: list[str] = []

    def send(self, email: str, continue_url: str) -> None:
        self.sent.append((email, continue_url))

    def forget(self, email: str) -> None:
        self.forgotten.append(email)


@pytest.fixture(name="store", autouse=True)
def fixture_store(tmp_path: Path) -> Iterator[storage.Directory]:
    """Where the bytes of this test's images are kept: every test has a store, whether it asks for it or not."""
    store = storage.Directory(tmp_path / "images")
    storage.use(store)
    yield store
    storage.use(None)


def image_address(app: webtest.TestApp, image_id: int) -> str:
    """Where the image of that row is fetched from, as the app says it."""
    flask_app: Any = app.app
    with Session(flask_app.config["engine"]) as session:
        return storage.address(session.get_one(Image, image_id))


@pytest.fixture(name="mailer")
def fixture_mailer() -> FakeMailer:
    return FakeMailer()


@pytest.fixture(name="engine")
def fixture_engine() -> Iterator[Engine]:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture(name="app")
def fixture_app(engine: Engine, mailer: FakeMailer, monkeypatch: pytest.MonkeyPatch) -> webtest.TestApp:
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("CANONICAL_HOST", raising=False)
    monkeypatch.delenv("ALIAS_HOSTS", raising=False)
    monkeypatch.setattr(auth, "verify_google_token", fake_claims)
    return webtest.TestApp(create_app(engine, mailer))


def sign_in(app: webtest.TestApp, sub: str = "1234567890") -> None:
    """Go through /auth/login the way the Google button would."""
    app.set_cookie("g_csrf_token", "csrf")
    response = app.post("/auth/login", {"credential": sub, "g_csrf_token": "csrf"})
    assert response.status_int == 302


def sign_in_admin(app: webtest.TestApp, engine: Engine, sub: str = "1234567890", *, edit_shared: bool = True) -> None:
    """
    Sign in, as an admin: the one who may change what everyone shares
    (countries, cities, places, ...), by hand once Edit shared data is on
    (edit_shared, on here unless said otherwise).
    """
    sign_in(app, sub)
    with engine.begin() as connection:
        connection.execute(
            update(User)
            .where(User.id.in_(select(Login.owner_id).where(Login.subject == "google:" + sub)))
            .values(role=ROLE_ADMIN, edit_shared=edit_shared)
        )
