"""
My World: a per-user library of books, films and other works, and the
concerts, museum visits and people of its owner, behind a Google sign-in.
Runs on Cloud Run with Cloud SQL (PostgreSQL) and a Cloud Storage bucket of
the images in production, and on sqlite and a directory locally.
"""

import datetime as dt
import gzip
import json
import os
import secrets
import urllib.parse
import warnings
from typing import TYPE_CHECKING

import flask
from flask.json.provider import DefaultJSONProvider
from sqlalchemy.orm import Session

from myworld import (
    admin,
    assets,
    audible,
    auth,
    dump,
    enumerations,
    gcalendar,
    imports,
    pictures,
    shared_languages,
    sharing,
    stats,
    verification,
    views,
    world,
    youtube,
)
from myworld.api import ApiError, handle_api_error
from myworld.models import make_engine

if TYPE_CHECKING:
    import werkzeug
    from sqlalchemy.engine import Engine

# responses longer than this (of COMPRESSED_TYPES) are sent gzipped to clients that take it
GZIP_MIN_BYTES = 4096
# what is gzipped for a browser that takes it: text, which shrinks to a fifth or a quarter (not images, which are compressed already)
COMPRESSED_TYPES = frozenset(
    {"application/json", "text/javascript", "application/javascript", "text/css", "text/html", "image/svg+xml", "text/plain"}
)

# build_info.json is written next to src/, at the repo (and image) root; build_time beside it by the Dockerfile
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUILD_INFO = os.path.join(ROOT, "build_info.json")
BUILD_TIME = os.path.join(ROOT, "build_time")


def load_build_info() -> dict[str, str]:
    """
    The deploy stamp written by gcloud_deploy.sh (deploy_date: when it was
    deployed; git_describe: the commit), and built_at, when the image was
    built (the Dockerfile writes it); absent in dev.
    """
    try:
        with open(BUILD_INFO, encoding="UTF8") as fp:
            info = json.load(fp)
    except FileNotFoundError:
        info = {"deploy_date": "unknown", "git_describe": "dev"}
    try:
        with open(BUILD_TIME, encoding="UTF8") as fp:
            info["built_at"] = fp.read().strip()
    except FileNotFoundError:
        info["built_at"] = "unknown"
    return info


def secret_key() -> str:
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    if "K_SERVICE" in os.environ:
        raise RuntimeError("SECRET_KEY must be set on Cloud Run (see .gcp.conf)")
    warnings.warn("SECRET_KEY not set: sessions will not survive a restart", stacklevel=1)
    return secrets.token_hex(32)


def mailer() -> verification.Mailer:
    """Identity Platform mails the verification links on Cloud Run; locally they go to the log."""
    if "K_SERVICE" in os.environ:
        return verification.IdentityPlatform.from_environment()
    return verification.LogMailer()


# What a page may load and do (the Content-Security-Policy of every HTML page).
# Google's sign-in button (Google Identity Services) is Google's own script,
# stylesheet and frame, and it talks to Google: the four sources Google's
# documentation lists. That script also writes a <style> of its own into the
# page and style attributes on the button it draws, which no source can name:
# that is what 'unsafe-inline' styles are for (without it the button is drawn
# unstyled; seen on the live site on 2026-12-06). The pictures are the page's
# own plus the profile pictures of the Google and GitHub accounts.
# The libraries (Tom Select, chess.js, Leaflet, Mermaid) come from cdnjs, each
# pinned by its hash where it is loaded; Mermaid too writes a <style> into
# the diagram it draws. Pictures
# come from anywhere over https: map tiles, film posters, video thumbnails
# and the covers of catalogues, besides the user's own.
# {import_map}: the hash of the pages' import map, an inline script (assets.Assets)
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://accounts.google.com/gsi/client https://cdnjs.cloudflare.com {import_map}; "
    "style-src 'self' https://accounts.google.com/gsi/style https://cdnjs.cloudflare.com 'unsafe-inline'; "
    "frame-src https://accounts.google.com/gsi/; "
    "connect-src 'self' https://accounts.google.com/gsi/; "
    "img-src 'self' data: blob: https:; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


def create_app(engine: Engine | None = None, mail: verification.Mailer | None = None) -> flask.Flask:
    # the static files are next to the package, in src/static
    app = flask.Flask(__name__, static_folder="../static")
    app.config["SECRET_KEY"] = secret_key()
    if "K_SERVICE" in os.environ and not auth.client_id():
        raise RuntimeError("GOOGLE_CLIENT_ID must be set on Cloud Run (gcp_oauth_client_id in .gcp.conf)")
    # keep KINDS/STATUSES in declaration order in /api/config
    assert isinstance(app.json, DefaultJSONProvider)
    app.json.sort_keys = False
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = "K_SERVICE" in os.environ
    app.config["build_info"] = load_build_info()
    # when this server started: a deploy starts new ones, and so does Cloud Run as it scales
    app.config["started_at"] = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    app.config["engine"] = engine or make_engine()
    app.config["MAILER"] = mail or mailer()
    app.config["GZIP_MIN_BYTES"] = GZIP_MIN_BYTES
    # The hostname the service is meant to be reached on (gcp_domain in .gcp.conf); empty in dev.
    app.config["CANONICAL_HOST"] = os.environ.get("CANONICAL_HOST", "")
    # More hostnames the site is served on as it is (gcp_alias_domains in .gcp.conf), space separated.
    app.config["ALIAS_HOSTS"] = frozenset(os.environ.get("ALIAS_HOSTS", "").split())

    @app.before_request
    def redirect_to_canonical_host() -> werkzeug.Response | None:
        # Cloud Run also answers on its run.app hostnames. Send those to the custom domain
        # before anything else happens, so the sign-in providers only ever see origins and
        # callback URLs that are registered with them. The alias hosts are registered too and
        # are served as they are, each with its own cookies and links.
        # The health check and /app/version are exempt, so probes that address the service directly
        # keep working and a revision can be asked what it is.
        host = app.config["CANONICAL_HOST"]
        if (
            not host
            or flask.request.host == host
            or flask.request.host in app.config["ALIAS_HOSTS"]
            or flask.request.path in ("/app/health", "/app/version")
        ):
            return None
        url = urllib.parse.urlsplit(flask.request.url)._replace(scheme="https", netloc=host).geturl()
        # 302, not a permanent 301/308: browsers cache a permanent redirect indefinitely, so
        # when gcp_domain changes they would keep sending people to the old hostname.
        return flask.redirect(url, code=302)

    @app.before_request
    def open_session() -> None:
        flask.g.db = Session(app.config["engine"])

    @app.teardown_request
    def close_session(_exc: BaseException | None) -> None:
        db: Session | None = flask.g.pop("db", None)
        if db is not None:
            db.close()

    @app.after_request
    def no_content_type_without_content(response: flask.Response) -> flask.Response:
        # a 204 has no body, so it has no type for it either (HTTP says so; Flask would say text/html)
        if response.status_code == 204:
            response.headers.pop("Content-Type", None)
        return response

    @app.after_request
    def compress(response: flask.Response) -> flask.Response:
        # The long lists (30,000 YouTube videos) are JSON that shrinks to a fifth, and the
        # scripts, the stylesheet and the pages to a quarter: Cloud Run sends what it is
        # given, so the app gzips them. A file (direct_passthrough: send_file's) is read
        # to be gzipped; its ETag becomes weak, as the bytes sent are not the file's, and
        # a weak tag still answers the browser's If-None-Match with a 304.
        if (
            response.mimetype in COMPRESSED_TYPES
            and response.status_code == 200
            # a file (send_file's) is read whole; what is made as it is sent (the dump) is sent as it comes
            and (response.direct_passthrough or not response.is_streamed)
            and "gzip" in flask.request.headers.get("Accept-Encoding", "")
            and "Content-Encoding" not in response.headers
            and response.content_length is not None
            and response.content_length > app.config["GZIP_MIN_BYTES"]
        ):
            response.direct_passthrough = False
            response.set_data(gzip.compress(response.get_data(), compresslevel=6))
            response.headers["Content-Encoding"] = "gzip"
            response.vary.add("Accept-Encoding")
            # a range is of the file's bytes, which are not the ones sent
            response.headers.pop("Accept-Ranges", None)
            etag, weak = response.get_etag()
            if etag and not weak:
                response.set_etag(etag, weak=True)
        return response

    # the scripts and the stylesheet, named by their content (assets.py)
    app.config["ASSETS"] = site_assets = assets.Assets()
    policy = CONTENT_SECURITY_POLICY.replace("{import_map}", site_assets.csp_hash)

    @app.after_request
    def keep_versioned_files(response: flask.Response) -> flask.Response:
        # a file asked for at its versioned address is kept for a year: a new version is a new address
        if response.status_code in (200, 304) and site_assets.is_current(flask.request.path, flask.request.args.get("v")):
            response.headers["Cache-Control"] = assets.IMMUTABLE
        return response

    @app.after_request
    def security_headers(response: flask.Response) -> flask.Response:
        """
        Headers every response carries. The CSP goes on HTML pages only: an SVG
        under /static has its own inline <style>, which the policy would block.
        A response that already set one of these (a user's file, served
        sandboxed) keeps its own.
        """
        headers = response.headers
        if response.mimetype == "text/html":
            headers.setdefault("Content-Security-Policy", policy)
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        # browsers remember to use https only; said on Cloud Run, never in development
        if "K_SERVICE" in os.environ:
            headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    app.register_error_handler(ApiError, handle_api_error)
    app.register_blueprint(admin.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(views.bp)
    app.register_blueprint(world.bp)
    app.register_blueprint(enumerations.bp)
    app.register_blueprint(shared_languages.bp)
    app.register_blueprint(pictures.bp)
    app.register_blueprint(stats.bp)
    app.register_blueprint(imports.bp)
    app.register_blueprint(dump.bp)
    app.register_blueprint(sharing.bp)
    app.register_blueprint(youtube.bp)
    app.register_blueprint(audible.bp)
    app.register_blueprint(gcalendar.bp)
    return app
