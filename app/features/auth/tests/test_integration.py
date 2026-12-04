import time
from unittest.mock import patch

import pyotp
import pytest
from flask import url_for

from app import db
from app.features.auth.models import User
from app.features.auth.services import PENDING_2FA_MAX_ATTEMPTS, PENDING_2FA_SESSION_KEY
from app.features.profile.models import UserProfile

pytestmark = pytest.mark.integration

NEXT_URL = "/dataset/import/?import=https://www.uvlhub.io/doi/10.5281/zenodo.1/files/raw/editor_model.uvl"


def _logout(test_client):
    test_client.get("/logout", follow_redirects=True)


# --- login ---------------------------------------------------------------


def test_login_succeeds_with_valid_credentials(test_client):
    response = test_client.post(
        "/login", data=dict(email="test@example.com", password="test1234"), follow_redirects=True
    )

    assert response.request.path != url_for("auth.login")
    _logout(test_client)


def test_login_redirects_to_next_when_present(test_client):
    response = test_client.post(
        f"/login?next={NEXT_URL}",
        data=dict(email="test@example.com", password="test1234", next=NEXT_URL),
        follow_redirects=False,
    )

    assert response.status_code in (301, 302)
    assert response.headers["Location"].endswith(NEXT_URL)
    _logout(test_client)


def test_login_ignores_an_unsafe_next_url(test_client):
    response = test_client.post(
        "/login?next=https://evil.example.com",
        data=dict(email="test@example.com", password="test1234", next="https://evil.example.com"),
        follow_redirects=False,
    )

    assert response.status_code in (301, 302)
    assert response.headers["Location"].endswith(url_for("public.index"))
    _logout(test_client)


def test_login_fails_with_an_unknown_email(test_client):
    _logout(test_client)
    response = test_client.post(
        "/login", data=dict(email="nobody@example.com", password="test1234"), follow_redirects=True
    )

    assert response.request.path == url_for("auth.login")


def test_login_fails_with_a_wrong_password(test_client):
    _logout(test_client)
    response = test_client.post(
        "/login", data=dict(email="test@example.com", password="wrong-password"), follow_redirects=True
    )

    assert response.request.path == url_for("auth.login")


# --- signup --------------------------------------------------------------


def test_signup_requires_the_name(test_client):
    _logout(test_client)
    response = test_client.post(
        "/signup", data=dict(surname="Foo", email="test@example.com", password="test1234"), follow_redirects=True
    )

    assert response.request.path == url_for("auth.signup")
    assert b"This field is required" in response.data


@patch("app.features.auth.routes.captcha_service.validate_captcha", return_value=True)
def test_signup_fails_when_passwords_do_not_match(_captcha, test_client):
    _logout(test_client)
    response = test_client.post(
        "/signup/",
        data=dict(name="Test", surname="Foo", email="test@example.com", password="test1234", captcha="x"),
        follow_redirects=True,
    )

    assert response.request.path == url_for("auth.signup")


@patch("app.features.auth.routes.captcha_service.validate_captcha", return_value=True)
def test_signup_succeeds_and_logs_the_user_in(_captcha, test_client):
    _logout(test_client)
    response = test_client.post(
        "/signup/",
        data=dict(
            name="Foo",
            surname="Example",
            email="foo@example.com",
            password="foo1234",
            confirm_password="foo1234",
            captcha="x",
        ),
        follow_redirects=True,
    )

    assert response.request.path == url_for("public.index")
    _logout(test_client)


@patch("app.features.auth.routes.captcha_service.validate_captcha", return_value=True)
def test_signup_redirects_to_next_when_present(_captcha, test_client):
    _logout(test_client)
    response = test_client.post(
        f"/signup/?next={NEXT_URL}",
        data=dict(
            name="Foo",
            surname="Example",
            email="foo-next@example.com",
            password="foo1234",
            confirm_password="foo1234",
            captcha="x",
            next=NEXT_URL,
        ),
        follow_redirects=False,
    )

    assert response.status_code in (301, 302)
    assert response.headers["Location"].endswith(NEXT_URL)
    _logout(test_client)


@patch("app.features.auth.services.TaskQueueManager.enqueue_task")
@patch("app.features.auth.routes.captcha_service.validate_captcha", return_value=True)
def test_signup_enqueues_the_confirmation_email(_captcha, enqueue, test_client):
    _logout(test_client)
    test_client.post(
        "/signup/",
        data=dict(
            name="Test",
            surname="Foo",
            email="confirm@example.com",
            password="test1234",
            confirm_password="test1234",
            captcha="x",
        ),
        follow_redirects=True,
    )

    enqueue.assert_called_once()
    assert enqueue.call_args.kwargs["email"] == "confirm@example.com"
    _logout(test_client)


# --- flamapyIDE auth status ---------------------------------------------


def test_auth_status_requires_authentication(test_client):
    _logout(test_client)
    response = test_client.get("/api/v1/auth/status")

    assert response.status_code == 401
    payload = response.get_json()
    assert payload["authenticated"] is False
    assert {"login_url", "signup_url", "orcid_url"} <= payload.keys()


def test_auth_status_returns_the_user_when_authenticated(test_client):
    _logout(test_client)
    test_client.post("/login", data=dict(email="test@example.com", password="test1234"), follow_redirects=True)

    response = test_client.get("/api/v1/auth/status")

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["authenticated"] is True
    assert payload["user"]["email"] == "test@example.com"
    _logout(test_client)


# --- login with TOTP two-factor authentication ---------------------------

OTP_EMAIL = "otp-login@example.com"
OTP_PASSWORD = "otp-pass-123"


@pytest.fixture
def otp_user(test_client):
    """A user with 2FA already active; removed again after the test."""
    secret = pyotp.random_base32()
    user = User(email=OTP_EMAIL, password=OTP_PASSWORD, otp_secret=secret, otp_enabled=True)
    db.session.add(user)
    db.session.commit()
    db.session.add(UserProfile(user_id=user.id, name="Otp", surname="User"))
    db.session.commit()

    yield user, pyotp.TOTP(secret)

    _logout(test_client)
    db.session.delete(user.profile)
    db.session.delete(user)
    db.session.commit()


def _invalid_code(totp):
    valid = {totp.at(time.time() + offset) for offset in (-60, -30, 0, 30, 60)}
    return next(c for c in (f"{n:06d}" for n in range(1_000_000)) if c not in valid)


def _is_logged_in(test_client):
    return test_client.get("/api/v1/auth/status").status_code == 200


def _password_step(test_client, **extra):
    return test_client.post(
        "/login", data=dict(email=OTP_EMAIL, password=OTP_PASSWORD, **extra), follow_redirects=False
    )


def test_login_with_2fa_asks_for_the_code_instead_of_logging_in(test_client, otp_user):
    _logout(test_client)

    response = _password_step(test_client)

    assert response.status_code == 302
    assert response.headers["Location"].endswith(url_for("auth.login_two_factor"))
    assert not _is_logged_in(test_client)
    assert b"Authentication code" in test_client.get("/login/2fa").data


def test_login_with_2fa_and_a_valid_code_logs_in(test_client, otp_user):
    _, totp = otp_user
    _logout(test_client)
    _password_step(test_client)

    response = test_client.post("/login/2fa", data=dict(code=totp.now()), follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["Location"].endswith(url_for("public.index"))
    assert _is_logged_in(test_client)
    with test_client.session_transaction() as sess:
        assert PENDING_2FA_SESSION_KEY not in sess


def test_login_with_2fa_keeps_the_next_url(test_client, otp_user):
    _, totp = otp_user
    _logout(test_client)
    _password_step(test_client, next=NEXT_URL)

    response = test_client.post("/login/2fa", data=dict(code=totp.now()), follow_redirects=False)

    assert response.headers["Location"].endswith(NEXT_URL)


def test_login_with_2fa_and_an_invalid_code_is_rejected(test_client, otp_user):
    _, totp = otp_user
    _logout(test_client)
    _password_step(test_client)

    response = test_client.post("/login/2fa", data=dict(code=_invalid_code(totp)))

    assert response.status_code == 401
    assert b"Invalid verification code" in response.data
    assert not _is_logged_in(test_client)


def test_login_with_2fa_rejects_a_malformed_code(test_client, otp_user):
    _logout(test_client)
    _password_step(test_client)

    response = test_client.post("/login/2fa", data=dict(code="abc"))

    assert b"Field must be between 6 and 9 characters long" in response.data
    assert not _is_logged_in(test_client)


def test_login_with_2fa_rejects_a_replayed_code(test_client, otp_user):
    _, totp = otp_user
    code = totp.now()
    _logout(test_client)
    _password_step(test_client)
    test_client.post("/login/2fa", data=dict(code=code))
    _logout(test_client)

    _password_step(test_client)
    response = test_client.post("/login/2fa", data=dict(code=code))

    assert response.status_code == 401
    assert not _is_logged_in(test_client)


def test_login_with_2fa_restarts_after_too_many_invalid_codes(test_client, otp_user):
    _, totp = otp_user
    _logout(test_client)
    _password_step(test_client)
    wrong = _invalid_code(totp)

    for _ in range(PENDING_2FA_MAX_ATTEMPTS - 1):
        test_client.post("/login/2fa", data=dict(code=wrong))
    response = test_client.post("/login/2fa", data=dict(code=wrong), follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["Location"].endswith(url_for("auth.login"))
    # Even the right code is useless now: the password step must be repeated.
    test_client.post("/login/2fa", data=dict(code=totp.now()))
    assert not _is_logged_in(test_client)


def test_login_with_2fa_expires_the_pending_step(test_client, otp_user):
    _, totp = otp_user
    _logout(test_client)
    _password_step(test_client)
    with test_client.session_transaction() as sess:
        sess[PENDING_2FA_SESSION_KEY]["started_at"] -= 3600

    response = test_client.post("/login/2fa", data=dict(code=totp.now()), follow_redirects=False)

    assert response.headers["Location"].endswith(url_for("auth.login"))
    assert not _is_logged_in(test_client)


def test_login_2fa_page_without_password_step_redirects_to_login(test_client):
    _logout(test_client)

    response = test_client.get("/login/2fa", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["Location"].endswith(url_for("auth.login"))


def test_login_with_2fa_and_a_wrong_password_never_reaches_the_code_step(test_client, otp_user):
    _logout(test_client)

    response = test_client.post("/login", data=dict(email=OTP_EMAIL, password="wrong-password"))

    assert b"Invalid credentials" in response.data
    with test_client.session_transaction() as sess:
        assert PENDING_2FA_SESSION_KEY not in sess
