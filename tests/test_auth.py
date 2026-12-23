"""Login, admin and transaction tests. No network or Google access.

Run with: python -m unittest discover tests
"""

import json
import os
import sys
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests
from joserfc import jwt
from joserfc.jwk import RSAKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from transactions import local_today

ISSUER = "https://okta.mit.edu"
SITE = "https://soundcheck.mit.edu"
KEY = RSAKey.generate_key(2048, {"kid": "test-key"})

SHEET_ENV = {
    "GOOGLE_DRIVE_IMAGES_FOLDER_ID": "folder",
    "GCS_IMAGES_BUCKET": "bucket",
    "GOOGLE_SHEET_ID": "sheet",
}
PROD_ENV = SHEET_ENV | {
    "SECRET_KEY": "test-secret",
    "OIDC_CLIENT_ID": "client-id",
    "OIDC_CLIENT_SECRET": "client-secret",
    "PUBLIC_BASE_URL": SITE,
}
DEV_ENV = SHEET_ENV | {"FLASK_DEBUG": "1", "DEV_FAKE_USER": "tester:Test User"}

INVENTORY = [
    ["item_id", "brand", "model", "number", "serial", "category", "location",
     "shelf", "components", "image"],
    ["mic1", "Shure", "SM58", "1", "n/a", "microphone", "lab", "2A", "mic", "a.png"],
]
TRANSACTIONS_HEADER = [
    "item_id", "timestamp", "action", "name", "kerberos", "projected_return_date",
    "condition", "condition_description", "reservation_id", "reserve_start",
    "reserve_end",
]


class FakeGoogle:
    def __init__(self, admins=(("kerberos", "name"), ("Boss@mit.edu ", "The Boss"))):
        self.inventory = INVENTORY
        self.transactions = [TRANSACTIONS_HEADER]
        self.admins = [list(row) for row in admins]

    def batch_get_sheet_values(self, sheet_id, ranges):
        return [self.inventory, self.transactions, self.admins]

    def append_sheet_row(self, sheet_id, sheet_range, values):
        self.transactions.append(values)

    def rows(self):
        return [dict(zip(TRANSACTIONS_HEADER, r)) for r in self.transactions[1:]]


def load_app(env, google=None):
    """Import a fresh copy of the app under env."""
    for name in ("app", "repository", "auth"):
        sys.modules.pop(name, None)
    with mock.patch.dict(os.environ, env, clear=True):
        import repository

        repository._repository = repository.SoundcheckRepository.from_env(
            google=google or FakeGoogle(), gcs=mock.Mock()
        )
        repository._repository._images_version = "v1"
        import app

        return app.app


class FakeOkta:
    """Answers the app's requests to okta.mit.edu."""

    def __init__(self, claims):
        self.claims = {"sub": "00u1"} | claims
        self.nonce = None
        self.audience = "client-id"
        self.token_request = None

    def send(self, session, request, **kwargs):
        path = urlsplit(request.url).path
        if path == "/.well-known/openid-configuration":
            body = {
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/oauth2/v1/authorize",
                "token_endpoint": f"{ISSUER}/oauth2/v1/token",
                "userinfo_endpoint": f"{ISSUER}/oauth2/v1/userinfo",
                "jwks_uri": f"{ISSUER}/oauth2/v1/keys",
                "id_token_signing_alg_values_supported": ["RS256"],
            }
        elif path == "/oauth2/v1/token":
            self.token_request = parse_qs(request.body)
            now = int(time.time())
            id_token = jwt.encode(
                {"alg": "RS256", "kid": "test-key"},
                {
                    "iss": ISSUER, "sub": "00u1", "aud": self.audience,
                    "iat": now, "exp": now + 3600, "nonce": self.nonce,
                },
                KEY,
            )
            body = {
                "access_token": "at", "token_type": "Bearer",
                "expires_in": 3600, "id_token": id_token,
            }
        elif path == "/oauth2/v1/keys":
            body = {"keys": [KEY.as_dict(private=False)]}
        elif path == "/oauth2/v1/userinfo":
            body = self.claims
        else:
            raise AssertionError(f"unexpected request: {request.url}")
        response = requests.Response()
        response.status_code = 200
        response.headers["Content-Type"] = "application/json"
        response._content = json.dumps(body).encode()
        response.request = request
        response.url = request.url
        return response


class OktaLoginTest(unittest.TestCase):
    def setUp(self):
        self.google = FakeGoogle()
        self.app = load_app(PROD_ENV, self.google)
        self.client = self.app.test_client()

    def use_okta(self, **claims):
        okta = FakeOkta(claims)
        patcher = mock.patch.object(
            requests.Session, "send", lambda s, r, **kw: okta.send(s, r, **kw)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return okta

    def get(self, path, **kwargs):
        return self.client.get(path, base_url=SITE, **kwargs)

    def log_in(self, okta, path="/"):
        response = self.get(path)
        self.assertEqual(response.status_code, 302)
        response = self.get(response.location)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.startswith(f"{ISSUER}/oauth2/v1/authorize"))
        self.authorize = parse_qs(urlsplit(response.location).query)
        okta.nonce = okta.nonce or self.authorize["nonce"][0]
        return self.get(f"/auth/callback?code=abc&state={self.authorize['state'][0]}")

    def test_login_returns_to_requested_item(self):
        okta = self.use_okta(preferred_username="Alice@mit.edu", name="Alice A")
        response = self.log_in(okta, "/items/mic1?x=1")
        self.assertEqual(response.location, "/items/mic1?x=1")
        self.assertEqual(
            self.authorize["redirect_uri"], [f"{SITE}/auth/callback"]
        )
        self.assertEqual(self.authorize["code_challenge_method"], ["S256"])
        self.assertIn("code_verifier", okta.token_request)
        cookie = response.headers["Set-Cookie"]
        for flag in ("Secure", "HttpOnly", "SameSite=Lax"):
            self.assertIn(flag, cookie)
        self.assertLess(len(cookie), 4000)
        page = self.get("/items/mic1").text
        self.assertIn("Alice A (alice)", " ".join(page.split()))

    def test_plain_username_is_accepted(self):
        okta = self.use_okta(preferred_username="alice")
        self.assertEqual(self.log_in(okta).location, "/")

    def test_other_domains_are_refused(self):
        okta = self.use_okta(preferred_username="alice@gmail.com")
        self.assertEqual(self.log_in(okta).status_code, 403)
        self.assertEqual(self.get("/api/inventory").status_code, 401)

    def test_missing_claim_logs_names_only(self):
        okta = self.use_okta(email="secret@mit.edu")
        with self.assertLogs("auth", "ERROR") as logs:
            self.assertEqual(self.log_in(okta).status_code, 403)
        self.assertIn("email", logs.output[0])
        self.assertNotIn("secret", logs.output[0])

    def test_bad_nonce_audience_and_state_are_refused(self):
        okta = self.use_okta(preferred_username="alice")
        okta.nonce = "wrong"
        self.assertEqual(self.log_in(okta).status_code, 400)
        okta.nonce = None
        okta.audience = "another-app"
        self.assertEqual(self.log_in(okta).status_code, 400)
        response = self.get("/auth/callback?code=abc&state=forged")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.get("/api/inventory").status_code, 401)

    def test_okta_down(self):
        with mock.patch.object(
            requests.Session, "send", side_effect=requests.ConnectionError
        ):
            self.assertEqual(self.get("/login").status_code, 502)

    def test_login_never_leaves_the_site(self):
        for target in ("https://evil.com", "//evil.com", "/\\evil.com", "/\t/evil.com"):
            okta = self.use_okta(preferred_username="alice")
            self.client = self.app.test_client()
            self.get("/login", query_string={"next": target})
            with self.client.session_transaction(base_url=SITE) as session:
                self.assertEqual(session["next"], "/", target)

    def test_other_hostname_moves_to_public_address(self):
        response = self.client.get(
            "/items/mic1", base_url="https://soundcheck-abc.a.run.app"
        )
        self.assertEqual(response.location, f"{SITE}/items/mic1")

    def test_everything_else_needs_login(self):
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint in (
                "static", "robots_txt", "login", "auth_callback", "logout",
                "signed_out",
            ):
                continue
            path = rule.rule.replace("<item_id>", "mic1")
            method = "POST" if "POST" in rule.methods else "GET"
            response = self.client.open(path, method=method, base_url=SITE)
            self.assertIn(response.status_code, (302, 401), path)
            if response.status_code == 302:
                self.assertTrue(response.location.startswith("/login"), path)
        self.assertEqual(self.google.rows(), [])
        self.assertEqual(self.get("/favicon.ico").status_code, 404)
        self.assertEqual(self.get("/robots.txt").status_code, 200)

    def test_expired_form_returns_to_item_page(self):
        response = self.client.post("/items/mic1/checkin", base_url=SITE)
        self.assertEqual(response.location, "/login?next=/items/mic1")

    def test_login_expires_after_30_days(self):
        self.log_in(self.use_okta(preferred_username="alice"))
        self.assertEqual(self.get("/api/inventory").status_code, 200)
        with self.client.session_transaction(base_url=SITE) as session:
            session["login_at"] -= 31 * 24 * 3600
        self.assertEqual(self.get("/api/inventory").status_code, 401)

    def test_sign_out(self):
        self.log_in(self.use_okta(preferred_username="alice"))
        self.assertEqual(self.get("/signed-out").location, "/")
        response = self.client.post("/logout", base_url=SITE)
        self.assertEqual(response.location, "/signed-out")
        page = self.get("/signed-out").text
        self.assertIn("signed out of Soundcheck", page)
        self.assertEqual(self.get("/api/inventory").status_code, 401)


class FakeUserTest(unittest.TestCase):
    def client_for(self, user, google=None):
        self.google = google or FakeGoogle()
        client = load_app(DEV_ENV | {"DEV_FAKE_USER": user}, self.google).test_client()
        client.get("/login")
        return client

    def test_actions_record_the_logged_in_user(self):
        client = self.client_for("alice:Alice A")
        today = local_today()
        fake = {"name": "Mallory", "kerberos": "mallory"}
        client.post("/items/mic1/checkout", data=fake | {
            "projected_return_date": (today + timedelta(days=1)).isoformat()})

        # Someone else checks it in, reserves it and cancels.
        client = self.client_for("bob:Bob B", self.google)
        client.post("/items/mic1/checkin", data=fake | {"condition": "ok"})
        client.post("/items/mic1/change-condition", data=fake | {
            "condition": "problem", "condition_description": "dent"})
        start = (today + timedelta(days=5)).isoformat()
        client.post("/items/mic1/reserve", data=fake | {
            "reserve_start": start, "reserve_end": start})
        client = self.client_for("carol:Carol C", self.google)
        reservation_id = self.google.rows()[-1]["reservation_id"]
        client.post("/items/mic1/cancel-reservation",
                    data={"reservation_id": reservation_id})

        self.assertEqual(
            [(r["action"], r["name"], r["kerberos"]) for r in self.google.rows()],
            [
                ("checkout", "Alice A", "alice"),
                ("checkin", "Bob B", "bob"),
                ("change_condition", "Bob B", "bob"),
                ("reserve", "Bob B", "bob"),
                ("cancel_reservation", "Carol C", "carol"),
            ],
        )
        page = client.get("/items/mic1/fragment").text
        self.assertIn(f"Carol C (carol), reservation {reservation_id}", page)

    def test_checkout_is_limited_to_30_days(self):
        client = self.client_for("alice:Alice A")
        today = local_today()
        latest = (today + timedelta(days=30)).isoformat()
        self.assertIn(f'max="{latest}"', client.get("/items/mic1/fragment").text)

        def checkout(days):
            client.post("/items/mic1/checkout", data={
                "projected_return_date": (today + timedelta(days=days)).isoformat()})

        checkout(31)
        self.assertIn("at most 30 days", client.get("/items/mic1/fragment").text)
        self.assertEqual(self.google.rows(), [])
        checkout(30)
        client.post("/items/mic1/checkin", data={"condition": "ok"})
        checkout(30)
        self.assertEqual([r["action"] for r in self.google.rows()],
                         ["checkout", "checkin", "checkout"])

    def test_inventory_has_status_filter_fields(self):
        client = self.client_for("alice:Alice A")
        item = client.get("/api/inventory").json["items"][0]
        self.assertIsNone(item["projected_return_iso"])

        due = local_today() - timedelta(days=2)
        google = FakeGoogle()
        google.transactions.append(
            ["mic1", "2026-01-01 10:00:00", "checkout", "Alice A", "alice",
             due.isoformat()])
        payload = self.client_for("alice:Alice A", google).get("/api/inventory").json
        item = payload["items"][0]
        self.assertEqual(payload["kerberos"], "alice")
        self.assertEqual(item["projected_return_iso"], due.isoformat())
        self.assertEqual((item["custody"], item["is_past_due"]), ("checked_out", True))

    def test_old_cancellations_without_a_name_still_load(self):
        google = FakeGoogle()
        day = (local_today() + timedelta(days=5)).isoformat()
        google.transactions += [
            ["mic1", "2026-01-01 10:00:00", "reserve", "A", "a", "", "", "",
             "res-1", day, day],
            ["mic1", "2026-01-01 11:00:00", "cancel_reservation", "", "", "", "",
             "", "res-1"],
        ]
        page = self.client_for("alice:A", google).get("/items/mic1/fragment").text
        self.assertIn("Reservation res-1", page)

    def test_admin_access(self):
        client = self.client_for("boss:The Boss")
        self.assertTrue(client.get("/api/inventory").json["is_admin"])
        self.assertEqual(client.get("/admin/print-qr").status_code, 200)

        client = self.client_for("alice:Alice A")
        self.assertFalse(client.get("/api/inventory").json["is_admin"])
        self.assertEqual(client.get("/admin/print-qr").status_code, 403)
        self.assertEqual(client.post("/admin/refresh-inventory").status_code, 403)

    def test_no_admins(self):
        for admins in ([], [("kerberos", "name")], [("wrong",), ("boss",)]):
            client = self.client_for("boss:The Boss", FakeGoogle(admins))
            payload = client.get("/api/inventory").json
            self.assertEqual((payload["is_admin"], payload["error"]), (False, None))

    def test_admin_can_refresh_when_inventory_is_invalid(self):
        google = FakeGoogle()
        google.inventory = [["item_id"]]
        payload = self.client_for("boss:B", google).get("/api/inventory").json
        self.assertTrue(payload["error"])
        self.assertTrue(payload["is_admin"])


class StartupTest(unittest.TestCase):
    def test_refuses_unsafe_settings(self):
        cases = {
            "fake user without debug": PROD_ENV | {"DEV_FAKE_USER": "a:A"},
            "fake user on Cloud Run": DEV_ENV | {"K_SERVICE": "soundcheck"},
            "no login configured": SHEET_ENV | {"FLASK_DEBUG": "1"},
        }
        for name in ("SECRET_KEY", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET",
                     "PUBLIC_BASE_URL"):
            cases[f"no {name}"] = {k: v for k, v in PROD_ENV.items() if k != name}
        for label, env in cases.items():
            with self.subTest(label), self.assertRaises(RuntimeError):
                load_app(env)


class TimestampTests(unittest.TestCase):
    def test_history_shows_eastern_time(self):
        from transactions import format_local_timestamp

        for stored, shown in (
            ("2026-01-15 02:30:00", "2026-01-14 21:30:00"),  # EST
            ("2026-07-15 02:30:00", "2026-07-14 22:30:00"),  # EDT
        ):
            self.assertEqual(format_local_timestamp(stored), shown)

    def test_today_is_eastern_date(self):
        # 9:30 pm on Jan 14 in Boston, already Jan 15 in UTC.
        now = datetime(2026, 1, 15, 2, 30, tzinfo=timezone.utc)
        with mock.patch("transactions.datetime") as fake:
            fake.now.side_effect = now.astimezone
            self.assertEqual(local_today(), date(2026, 1, 14))


if __name__ == "__main__":
    unittest.main()
