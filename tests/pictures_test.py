"""
The pictures (myworld/pictures.py): what may be uploaded, where an image is
fetched from and that its bytes are in the store (myworld/storage.py), and
how the photos of a row that has several are kept.
"""

import hashlib
from typing import TYPE_CHECKING

import pytest

from myworld import pictures, storage
from myworld.logos import logo_problems
from tests.conftest import image_address, sign_in, sign_in_admin

if TYPE_CHECKING:
    import webtest
    from sqlalchemy.engine import Engine

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
GIF = b"GIF89a" + b"0" * 32
LOGO = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect/></svg>'
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"0" * 24


@pytest.mark.parametrize(
    ("data", "content_type"),
    [
        (JPEG, "image/jpeg"),
        (PNG, "image/png"),
        (GIF, "image/gif"),
        (b"GIF87a" + b"0" * 8, "image/gif"),
        (WEBP, "image/webp"),
        (b"", None),
        (b"not an image", None),
        # a sound in the same wrapper as WebP is not a picture
        (b"RIFF\x24\x00\x00\x00WAVEfmt ", None),
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", None),
        (b"%PDF-1.7", None),
    ],
)
def test_an_image_is_told_by_its_first_bytes(data: bytes, content_type: str | None) -> None:
    assert pictures.sniff(data) == content_type


@pytest.mark.parametrize(
    ("data", "extension", "content_type"),
    [(JPEG, ".jpg", "image/jpeg"), (PNG, ".png", "image/png"), (GIF, ".gif", "image/gif"), (WEBP, ".webp", "image/webp")],
)
def test_upload(app: webtest.TestApp, store: storage.Directory, data: bytes, extension: str, content_type: str) -> None:
    sign_in(app)
    # the name and the type the browser claims count for nothing
    upload = app.post("/api/images", upload_files=[("file", "claims-to-be.txt", data)], status=201).json
    # it is named by the hash of its bytes, with the extension of what it is
    name = hashlib.sha256(data).hexdigest() + extension
    assert upload["url"] == image_address(app, upload["id"]) == storage.LOCAL_ADDRESS + name
    assert store.names() == {name}
    served = app.get(upload["url"])
    assert (served.body, served.content_type) == (data, content_type)
    assert served.headers["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in served.headers["Content-Security-Policy"]
    # a name shows the same picture for ever
    assert served.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert extension in pictures.IMAGE_EXTENSIONS.values()


def test_upload_refuses(app: webtest.TestApp, monkeypatch: pytest.MonkeyPatch) -> None:
    sign_in(app)
    assert app.post("/api/images", status=400).json == {"error": "file: required"}
    assert app.post("/api/images", upload_files=[("other", "x.jpg", JPEG)], status=400).json == {"error": "file: required"}
    for data in (b"", b"plain text", b"<html/>"):
        assert app.post("/api/images", upload_files=[("file", "x.jpg", data)], status=400).json == {
            "error": "file: not a JPEG, PNG, GIF, WebP or SVG image"
        }
    monkeypatch.setattr(pictures, "IMAGE_MAX_BYTES", 2 * 1024 * 1024)
    big = JPEG + b"0" * (2 * 1024 * 1024)
    assert app.post("/api/images", upload_files=[("file", "big.jpg", big)], status=413).json == {
        "error": "file: larger than 2 MB"
    }


def test_the_same_picture_is_kept_once(app: webtest.TestApp, store: storage.Directory) -> None:
    sign_in(app)
    first = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)], status=201).json
    again = app.post("/api/images", upload_files=[("file", "b.jpg", JPEG)], status=200).json
    assert again == first
    other = app.post("/api/images", upload_files=[("file", "c.jpg", JPEG + b"1")], status=201).json
    assert other["id"] != first["id"]
    # each account has a row of its own, and the two are the same bytes, kept once
    sign_in(app, sub="someone-else")
    theirs = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)], status=201).json
    assert theirs["id"] not in (first["id"], other["id"])
    assert theirs["url"] == first["url"]
    assert len(store.names()) == 2


def test_an_image_is_fetched_by_its_name_by_anyone(app: webtest.TestApp) -> None:
    sign_in(app)
    url = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)], status=201).json["url"]
    # the name is all it takes: the address is given only to those who may see the row
    app.post("/auth/logout")
    assert app.get(url).body == JPEG
    # nothing that is not the name of an image is a file of the directory
    for name in ("0" * 64 + ".jpg", "a.jpg", "..%2Fdb.sqlite", "0" * 64):
        app.get(storage.LOCAL_ADDRESS + name, status=404)
    # the address by the number of the row is gone
    app.get("/api/images/1", status=404)


def test_a_picture_is_the_users_own(app: webtest.TestApp, engine: Engine) -> None:
    sign_in(app, sub="someone-else")
    theirs = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)], status=201).json["id"]
    sign_in_admin(app, engine)
    mine = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)], status=201).json["id"]
    assert app.post_json("/api/places", {"name": "Barby", "image_id": theirs}, status=400).json == {
        "error": "image_id: unknown image"
    }
    assert app.post_json("/api/places", {"name": "Barby", "image_id": "one"}, status=400).json == {
        "error": "image_id: expected a number"
    }
    cases: tuple[tuple[object, str], ...] = (
        ("mine", "photos: expected a list of {image_id, image_source, image_license, image_author}"),
        ([mine], "photos: expected a list of {image_id, image_source, image_license, image_author}"),
        ([{"image_id": theirs}], "photos: unknown image"),
        ([{"image_id": mine}, {"image_id": mine}], "photos: expected a list of image ids, each once"),
        ([{"image_id": "one"}], "photos: expected a list of image ids, each once"),
        ([{}], "photos: expected a list of image ids, each once"),
        ([{"image_id": mine, "image_source": 3}], "image_source: expected a string"),
    )
    for photos, error in cases:
        assert app.post_json("/api/cities", {"name": "Haifa", "photos": photos}, status=400).json == {"error": error}, photos
        assert app.post_json("/api/people", {"first_name": "Dana", "photos": photos}, status=400).json == {"error": error}, photos


def test_a_shared_rows_picture_is_seen_by_everyone(app: webtest.TestApp, engine: Engine) -> None:
    sign_in_admin(app, engine, sub="the-admin")
    photo = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)], status=201).json["id"]
    logo = app.post("/api/images", upload_files=[("file", "b.jpg", JPEG + b"1")], status=201).json["id"]
    app.post_json("/api/places", {"name": "Barby", "image_id": photo}, status=201)
    app.post_json("/api/groups", {"name": "Trio", "image_id": logo}, status=201)
    sign_in(app)
    # the place is everyone's, and so is its photo: another account is told where it is, and may show it on a row of its own
    assert app.get("/api/places").json[0]["image"] == image_address(app, photo)
    app.post_json("/api/groups", {"name": "Duo", "image_id": photo}, status=201)
    # the admin's own group's is theirs
    assert app.post_json("/api/groups", {"name": "Solo", "image_id": logo}, status=400).json == {
        "error": "image_id: unknown image"
    }


@pytest.mark.parametrize("path", ["cities", "people"])
def test_photos_keep_their_order_and_their_credit(
    app: webtest.TestApp, engine: Engine, store: storage.Directory, path: str
) -> None:
    sign_in_admin(app, engine)
    one, two, three = (
        app.post("/api/images", upload_files=[("file", f"{n}.jpg", JPEG + bytes([n]))]).json["id"] for n in range(3)
    )
    name = {"name": "Haifa"} if path == "cities" else {"first_name": "Dana"}

    def photo(image_id: int, author: str) -> dict[str, object]:
        return {
            "image_id": image_id,
            "image_source": f"https://example.com/{image_id}",
            "image_license": "CC0",
            "image_author": author,
        }

    row = app.post_json(f"/api/{path}", {**name, "photos": [photo(one, "Ann"), photo(two, "Ben")]}, status=201).json
    assert [(p["id"], p["image_author"]) for p in row["photos"]] == [(one, "Ann"), (two, "Ben")]
    assert row["image"] == image_address(app, one)
    # turned around, with a third and a credit put right: each photo keeps what is sent for it
    row = app.put_json(
        f"/api/{path}/{row['id']}", {**name, "photos": [photo(three, "Cy"), photo(two, "Benjamin"), photo(one, "Ann")]}
    ).json
    assert [(p["id"], p["image_author"], p["image_source"]) for p in row["photos"]] == [
        (three, "Cy", f"https://example.com/{three}"),
        (two, "Benjamin", f"https://example.com/{two}"),
        (one, "Ann", f"https://example.com/{one}"),
    ]
    assert row["image"] == image_address(app, three)
    # not sent, the photos stay; sent empty, they go, and their images with them
    assert len(app.put_json(f"/api/{path}/{row['id']}", name).json["photos"]) == 3
    row = app.put_json(f"/api/{path}/{row['id']}", {**name, "photos": []}).json
    assert (row["photos"], row["image"]) == ([], None)
    assert store.names() == set()


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("places", {"name": "Barby"}),
        ("groups", {"name": "Trio"}),
        ("countries", {"name": "Israel"}),
        ("concert-visits", {"name": "Jarrett"}),
        ("organizations", {"name": "ACME"}),
        ("audio-courses", {"name": "Logic"}),
    ],
)
def test_one_picture_replaced_or_taken_away(
    app: webtest.TestApp, engine: Engine, store: storage.Directory, path: str, body: dict[str, str]
) -> None:
    sign_in_admin(app, engine)
    # an organization's picture is its logo, an SVG
    first, second = (LOGO, LOGO.replace(b"<rect/>", b"<circle/>")) if path == "organizations" else (JPEG, JPEG + b"1")
    old = app.post("/api/images", upload_files=[("file", "old", first)]).json["id"]
    row = app.post_json(f"/api/{path}", {**body, "image_id": old}, status=201).json
    assert row["image"] == image_address(app, old)
    # left out, it stays
    assert app.put_json(f"/api/{path}/{row['id']}", body).json["image"] == image_address(app, old)
    # replaced (an upload is for the save that follows it), the old image is nobody's and goes, its bytes too
    was = image_address(app, old)
    new = app.post("/api/images", upload_files=[("file", "new", second)]).json["id"]
    now = image_address(app, new)
    assert app.put_json(f"/api/{path}/{row['id']}", {**body, "image_id": new}).json["image"] == now
    app.get(was, status=404)
    assert store.names() == {now.removeprefix(storage.LOCAL_ADDRESS)}
    # taken away
    assert app.put_json(f"/api/{path}/{row['id']}", {**body, "image_remove": True}).json["image"] is None
    app.get(now, status=404)
    assert store.names() == set()


def test_a_picture_two_rows_show_is_kept_while_one_does(app: webtest.TestApp, engine: Engine) -> None:
    sign_in_admin(app, engine)
    image = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)]).json["id"]
    place = app.post_json("/api/places", {"name": "Barby", "image_id": image}, status=201).json
    group = app.post_json("/api/groups", {"name": "Trio", "image_id": image}, status=201).json
    address = image_address(app, image)
    app.delete(f"/api/places/{place['id']}", status=204)
    app.get(address, status=200)
    app.delete(f"/api/groups/{group['id']}", status=204)
    app.get(address, status=404)


def test_the_bytes_two_accounts_have_go_with_the_last_of_them(app: webtest.TestApp, store: storage.Directory) -> None:
    sign_in(app)
    mine = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)]).json
    group = app.post_json("/api/groups", {"name": "Trio", "image_id": mine["id"]}, status=201).json
    sign_in(app, sub="someone-else")
    theirs = app.post("/api/images", upload_files=[("file", "a.jpg", JPEG)]).json
    other = app.post_json("/api/groups", {"name": "Duo", "image_id": theirs["id"]}, status=201).json
    # theirs goes: the bytes are still mine
    app.delete(f"/api/groups/{other['id']}", status=204)
    assert app.get(mine["url"]).body == JPEG
    sign_in(app)
    app.delete(f"/api/groups/{group['id']}", status=204)
    assert store.names() == set()


SVG_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'


@pytest.mark.parametrize(
    ("data", "canvas"),
    [
        # the shorter side widened, the artwork centered: only the root element changes
        (
            f'{SVG_HEAD} viewBox="0 0 200 100"><rect width="200" height="100"/></svg>',
            'width="1000" height="1000" viewBox="0 -50 200 200"',
        ),
        (f'{SVG_HEAD} width="40px" height="80px"><rect/></svg>', 'width="1000" height="1000" viewBox="-20 0 80 80"'),
        (
            f'<?xml version="1.0"?>\n<!-- made by hand -->\n{SVG_HEAD} width="1000" height="1000" viewBox="0 0 10 10"><rect/></svg>',
            'width="1000" height="1000" viewBox="0 0 10 10"',
        ),
    ],
)
def test_upload_svg(app: webtest.TestApp, data: str, canvas: str) -> None:
    sign_in(app)
    upload = app.post("/api/images", upload_files=[("file", "logo.txt", data.encode())], status=201).json
    served = app.get(upload["url"])
    assert served.content_type == "image/svg+xml"
    assert f"{SVG_HEAD} {canvas}>" in served.text
    assert served.text.endswith("<rect/></svg>") or served.text.endswith('<rect width="200" height="100"/></svg>')
    assert not logo_problems(served.body)


@pytest.mark.parametrize(
    ("data", "wanted"),
    [
        (f'{SVG_HEAD} viewBox="0 0 10 10"><script>alert(1)</script></svg>', "has a <script> element"),
        (f'{SVG_HEAD} viewBox="0 0 10 10"><image href="https://example.com/x.png"/></svg>', "has a <image> element"),
        (f'{SVG_HEAD} viewBox="0 0 10 10"><rect onload="x()"/></svg>', "event handler"),
        (
            '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaa">]><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1">&a;</svg>',
            "document type declaration",
        ),
        (f'{SVG_HEAD} width="100%" height="100%"><rect/></svg>', "no viewBox"),
        (f'{SVG_HEAD} viewBox="0 0 10"><rect/></svg>', "not four numbers"),
        ("<svg", "not well-formed XML"),
    ],
)
def test_upload_svg_refuses(app: webtest.TestApp, data: str, wanted: str) -> None:
    sign_in(app)
    error = app.post("/api/images", upload_files=[("file", "logo.svg", data.encode())], status=400).json["error"]
    assert error.startswith("file: an SVG image that cannot be a logo: "), error
    assert wanted in error, error
