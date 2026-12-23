"""MIT Touchstone (Okta) login via OpenID Connect."""

import logging
import os
import time
from datetime import timedelta
from urllib.parse import urlsplit

from authlib.integrations.flask_client import OAuth, OAuthError
from flask import (
    Flask,
    abort,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from requests import RequestException
from werkzeug.middleware.proxy_fix import ProxyFix

logger = logging.getLogger(__name__)

DEFAULT_ISSUER = "https://okta.mit.edu"
DEFAULT_KERBEROS_CLAIM = "preferred_username"
LOGIN_LIFETIME = timedelta(days=30)
REQUEST_TIMEOUT_SECONDS = 10

PUBLIC_ENDPOINTS = {
    "static",
    "robots_txt",
    "login",
    "auth_callback",
    "logout",
    "signed_out",
}

# Called with fetch(), which cannot follow a redirect to Okta.
FETCH_ENDPOINTS = {"api_inventory", "item_fragment", "admin_refresh_inventory"}


class AuthError(Exception):
    """Raised when a login succeeds at Okta but cannot be used here."""


def normalize_kerberos(value: str) -> str | None:
    """Return the bare kerberos name, or None if it is empty or not MIT's."""
    user, at, domain = value.strip().lower().partition("@")
    if not user or (at and domain != "mit.edu"):
        return None
    return user


def safe_next_path(target: str | None) -> str:
    """Return target if it is a path on this site, else the inventory page."""
    if (
        target
        and target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
        and target.isprintable()
    ):
        return target
    return url_for("index")


def user_from_claims(claims: dict, kerberos_claim: str) -> dict[str, str]:
    raw = claims.get(kerberos_claim)
    if not raw:
        # Names only: the values are personal data.
        logger.error(
            "Login has no %r claim. Claims received: %s",
            kerberos_claim,
            ", ".join(sorted(claims)),
        )
        raise AuthError("MIT did not tell us your kerberos username.")

    kerberos = normalize_kerberos(str(raw))
    if kerberos is None:
        raise AuthError("Only MIT Kerberos accounts can use this site.")

    return {
        "kerberos": kerberos,
        "name": str(claims.get("name") or "").strip() or kerberos,
        "email": str(claims.get("email") or "").strip(),
    }


def _parse_fake_user(value: str) -> dict[str, str]:
    raw_kerberos, _, name = value.partition(":")
    kerberos = normalize_kerberos(raw_kerberos)
    if kerberos is None:
        raise RuntimeError('DEV_FAKE_USER must look like "kerberos:Full Name".')
    return {
        "kerberos": kerberos,
        "name": name.strip() or kerberos,
        "email": f"{kerberos}@mit.edu",
    }


def _require_env(*names: str) -> list[str]:
    values = [os.environ.get(name, "").strip() for name in names]
    missing = [name for name, value in zip(names, values) if not value]
    if missing:
        raise RuntimeError(
            "Missing required environment variables: "
            + ", ".join(missing)
            + ". For local development, set DEV_FAKE_USER and run flask with --debug."
        )
    return values


def _start_session(user: dict[str, str]) -> None:
    session.clear()
    session.permanent = True
    session["user"] = user
    session["login_at"] = int(time.time())


def _session_user() -> dict[str, str] | None:
    user = session.get("user")
    if not user:
        return None
    if time.time() - session.get("login_at", 0) > LOGIN_LIFETIME.total_seconds():
        return None
    return user


def _login_error(message: str, status: int):
    retry_url = url_for("login", next=safe_next_path(session.get("next")))
    return (
        render_template("login_error.html", error=message, retry_url=retry_url),
        status,
    )


def init_auth(app: Flask) -> None:
    """Require an MIT login on every page of app except PUBLIC_ENDPOINTS."""
    fake_user = None
    fake_user_raw = os.environ.get("DEV_FAKE_USER", "").strip()
    if fake_user_raw:
        # K_SERVICE is always set on Cloud Run.
        if not app.debug or os.environ.get("K_SERVICE"):
            raise RuntimeError(
                "DEV_FAKE_USER skips login, so it only works locally with "
                "flask --debug."
            )
        fake_user = _parse_fake_user(fake_user_raw)

    if app.debug:
        app.secret_key = os.environ.get("SECRET_KEY") or "dev-secret-key"
    else:
        (app.secret_key,) = _require_env("SECRET_KEY")

    app.config.update(
        PERMANENT_SESSION_LIFETIME=LOGIN_LIFETIME,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Local development uses plain HTTP.
        SESSION_COOKIE_SECURE=not app.debug,
    )

    # Cloud Run terminates HTTPS; trust its header for the original scheme.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=1)

    okta = None
    base_url = ""
    kerberos_claim = (
        os.environ.get("OIDC_KERBEROS_CLAIM", "").strip() or DEFAULT_KERBEROS_CLAIM
    )
    if fake_user is None:
        client_id, client_secret, base_url = _require_env(
            "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "PUBLIC_BASE_URL"
        )
        base_url = base_url.rstrip("/")
        if not urlsplit(base_url).netloc:
            raise RuntimeError(
                "PUBLIC_BASE_URL must be a full address, "
                "such as https://soundcheck.mit.edu."
            )
        issuer = os.environ.get("OIDC_ISSUER", "").strip() or DEFAULT_ISSUER
        okta = OAuth(app).register(
            "okta",
            client_id=client_id,
            client_secret=client_secret,
            server_metadata_url=(
                issuer.rstrip("/") + "/.well-known/openid-configuration"
            ),
            client_kwargs={
                "scope": "openid profile email",
                "code_challenge_method": "S256",
                "default_timeout": REQUEST_TIMEOUT_SECONDS,
            },
        )

    canonical_host = urlsplit(base_url).netloc

    @app.before_request
    def require_login():
        g.user = _session_user()

        # Unknown URLs have no endpoint and become a plain 404. Sending them to
        # login would let a browser's /favicon.ico request start one.
        if request.endpoint in (None, "static", "robots_txt"):
            return None

        # Okta only returns to the registered address, and the login cookie is
        # tied to one host, so move visitors of the run.app address first.
        if (
            canonical_host
            and request.host != canonical_host
            and request.method == "GET"
            and request.endpoint not in FETCH_ENDPOINTS
        ):
            return redirect(base_url + request.full_path.rstrip("?"))

        if g.user or request.endpoint in PUBLIC_ENDPOINTS:
            return None

        if request.endpoint in FETCH_ENDPOINTS:
            return jsonify({"error": "Login required."}), 401

        if request.method == "GET":
            target = request.full_path.rstrip("?")
        elif "item_id" in request.view_args:
            # Forms post to addresses that cannot be opened after login.
            target = url_for("item_detail", item_id=request.view_args["item_id"])
        else:
            target = url_for("index")
        return redirect(url_for("login", next=target))

    @app.context_processor
    def inject_user():
        return {"current_user": g.get("user")}

    @app.get("/login")
    def login():
        target = safe_next_path(request.args.get("next"))
        if g.user:
            return redirect(target)
        if fake_user is not None:
            _start_session(fake_user)
            return redirect(target)

        session["next"] = target
        try:
            return okta.authorize_redirect(base_url + url_for("auth_callback"))
        except (OAuthError, RequestException):
            logger.exception("Could not start login")
            return _login_error("MIT login is not responding right now.", 502)

    @app.get("/auth/callback")
    def auth_callback():
        if okta is None:
            abort(404)
        try:
            token = okta.authorize_access_token()
            if not token.get("userinfo"):
                raise AuthError("MIT login returned an incomplete answer.")
            # Okta can leave profile claims out of the ID token.
            claims = okta.userinfo(token=token)
            user = user_from_claims(claims, kerberos_claim)
        except AuthError as e:
            return _login_error(str(e), 403)
        except OAuthError as e:
            logger.warning("Login failed: %s: %s", e.error, e.description)
            return _login_error("MIT login did not complete.", 400)
        except RequestException:
            logger.exception("Could not complete login")
            return _login_error("MIT login is not responding right now.", 502)

        target = safe_next_path(session.get("next"))
        _start_session(user)
        return redirect(target)

    @app.post("/logout")
    def logout():
        # Soundcheck only: Touchstone stays signed in for other MIT sites.
        session.clear()
        return redirect(url_for("signed_out"))

    @app.get("/signed-out")
    def signed_out():
        if g.user:
            return redirect(url_for("index"))
        return render_template("signed_out.html")
