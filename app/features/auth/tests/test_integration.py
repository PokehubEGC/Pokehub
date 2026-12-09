import hashlib
import time
from types import SimpleNamespace
from unittest.mock import patch

import pyotp
import pytest
from bs4 import BeautifulSoup
from flask import url_for

from app import db
from app.features.auth.models import RecoveryCode, User
from app.features.auth.services import (
    PENDING_2FA_MAX_ATTEMPTS,
    PENDING_2FA_SESSION_KEY,
    PENDING_2FA_TTL_SECONDS,
    AuthenticationService,
    TwoFactorService,
)
from app.features.profile.models import UserProfile
from app.features.profile.routes import TWO_FACTOR_SETUP_SESSION_KEY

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

    assert b"Field must be between 6 and 64 characters long" in response.data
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


# --- Recovery codes -----------------------------------------------------

PASSWORD = "recovery-pass-123"
SECRET = "JBSWY3DPEHPK3PXP"
NOW = 1_700_000_010
RECOVERY_URL = "/profile/2fa/recovery-codes"
STATUS_URL = "/api/v1/auth/status"


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=NOW)
    monkeypatch.setattr("app.features.auth.services.time", SimpleNamespace(time=lambda: clock.now))
    return clock


@pytest.fixture
def accounts(test_client):
    test_client.get("/logout")
    created = []

    def create(email="recovery-http@example.com"):
        user = AuthenticationService().create_with_profile(
            name="Recovery", surname="Test", email=email, password=PASSWORD
        )
        created.append(user)
        return user

    yield create

    db.session.rollback()
    test_client.get("/logout")
    for user in created:
        db.session.delete(user.profile)
        db.session.delete(user)
    db.session.commit()


def _password(client, user, **extra):
    return client.post("/login", data={"email": user.email, "password": PASSWORD, **extra})


def _hashes(user):
    return {row.code_hash for row in RecoveryCode.query.filter_by(user_id=user.id).all()}


def _digest(code):
    return hashlib.sha256(code.replace("-", "").upper().encode("ascii")).hexdigest()


def _codes(response):
    assert response.status_code == 200
    pre = BeautifulSoup(response.data, "html.parser").select_one("#recovery-codes")
    assert pre is not None
    codes = pre.get_text().splitlines()
    assert len(codes) == len(set(codes)) == 10
    return codes


def _assert_pending(client, user):
    assert client.get(STATUS_URL).status_code == 401
    with client.session_transaction() as sess:
        assert sess[PENDING_2FA_SESSION_KEY]["user_id"] == user.id


def _assert_authenticated(client, user):
    response = client.get(STATUS_URL)
    assert response.status_code == 200
    assert response.get_json()["user"]["email"] == user.email
    with client.session_transaction() as sess:
        assert PENDING_2FA_SESSION_KEY not in sess


def _assert_not_disclosed(response, codes):
    assert b'id="recovery-codes"' not in response.data
    assert all(code.encode() not in response.data for code in codes)


def _assert_sensitive_response(client, response, codes):
    assert "no-store" in response.headers["Cache-Control"]
    assert "private" in response.headers["Cache-Control"]
    assert response.headers["Pragma"] == "no-cache"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "Location" not in response.headers
    assert all(code not in str(response.headers) for code in codes)
    with client.session_transaction() as sess:
        assert all(code not in repr(dict(sess)) for code in codes)


@pytest.fixture
def enabled_account(accounts, clock):
    user = accounts()
    codes = TwoFactorService().enable_with_recovery_codes(user, SECRET, pyotp.TOTP(SECRET).at(clock.now))
    assert codes is not None
    return user, codes


def test_setup_displays_codes_once_and_never_stores_them_in_cleartext(test_client, accounts, clock):
    user = accounts()
    _password(test_client, user)
    test_client.get("/profile/2fa/setup")
    with test_client.session_transaction() as sess:
        secret = sess[TWO_FACTOR_SETUP_SESSION_KEY]["secret"]
    assert _hashes(user) == set()
    response = test_client.post("/profile/2fa/setup", data={"code": pyotp.TOTP(secret).at(clock.now)})
    codes = _codes(response)
    _assert_sensitive_response(test_client, response, codes)
    assert _hashes(user) == {_digest(code) for code in codes}
    with test_client.session_transaction() as sess:
        assert TWO_FACTOR_SETUP_SESSION_KEY not in sess
    _assert_not_disclosed(test_client.get(RECOVERY_URL), codes)
    _assert_not_disclosed(test_client.get("/profile/edit"), codes)
    assert test_client.get("/profile/2fa/setup").status_code == 302


def test_invalid_setup_generates_no_recovery_codes(test_client, accounts, clock):
    user = accounts()
    _password(test_client, user)
    test_client.get("/profile/2fa/setup")
    response = test_client.post("/profile/2fa/setup", data={"code": "abcdef"})
    assert response.status_code == 400
    assert _hashes(user) == set()
    assert not user.has_two_factor_enabled


def test_recovery_login_consumes_code_and_preserves_safe_next_url(test_client, enabled_account):
    user, codes = enabled_account
    response = _password(test_client, user, next="/profile/edit")
    assert response.headers["Location"].endswith("/login/2fa")
    _assert_pending(test_client, user)
    assert b"recovery code" in test_client.get("/login/2fa").data
    response = test_client.post("/login/2fa", data={"code": codes[0].lower()})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/profile/edit")
    _assert_authenticated(test_client, user)
    assert _hashes(user) == {_digest(code) for code in codes[1:]}
    test_client.get("/logout")
    _password(test_client, user)
    response = test_client.post("/login/2fa", data={"code": codes[0]})
    assert response.status_code == 401
    assert b"Invalid verification code" in response.data
    assert codes[0].encode() not in response.data
    _assert_pending(test_client, user)
    test_client.post("/login/2fa", data={"code": codes[1]})
    _assert_authenticated(test_client, user)


def test_recovery_code_without_password_step_or_with_wrong_password_is_not_consumed(test_client, enabled_account):
    user, codes = enabled_account
    assert test_client.post("/login/2fa", data={"code": codes[0]}).status_code == 302
    test_client.post("/login", data={"email": user.email, "password": "wrong"})
    response = test_client.post("/login/2fa", data={"code": codes[0]})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert test_client.get(STATUS_URL).status_code == 401
    assert _hashes(user) == {_digest(code) for code in codes}


def test_recovery_code_from_another_account_does_not_authenticate(test_client, enabled_account, accounts, clock):
    user, codes = enabled_account
    other = accounts("other-recovery-http@example.com")
    other_codes = TwoFactorService().enable_with_recovery_codes(other, SECRET, pyotp.TOTP(SECRET).at(clock.now))
    _password(test_client, other)
    assert test_client.post("/login/2fa", data={"code": codes[0]}).status_code == 401
    _assert_pending(test_client, other)
    assert _hashes(user) == {_digest(code) for code in codes}
    assert _hashes(other) == {_digest(code) for code in other_codes}


def test_recovery_login_obeys_pending_session_expiry(test_client, enabled_account, clock):
    user, codes = enabled_account
    _password(test_client, user)
    clock.now += PENDING_2FA_TTL_SECONDS + 1
    response = test_client.post("/login/2fa", data={"code": codes[0]})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert test_client.get(STATUS_URL).status_code == 401
    assert _digest(codes[0]) in _hashes(user)


def test_failed_recovery_codes_obey_the_shared_attempt_limit(test_client, enabled_account):
    user, codes = enabled_account
    wrong = next(f"{n:032X}" for n in range(11) if _digest(f"{n:032X}") not in _hashes(user))
    _password(test_client, user)
    for attempt in range(1, PENDING_2FA_MAX_ATTEMPTS):
        assert test_client.post("/login/2fa", data={"code": wrong}).status_code == 401
        with test_client.session_transaction() as sess:
            assert sess[PENDING_2FA_SESSION_KEY]["attempts"] == attempt
    response = test_client.post("/login/2fa", data={"code": wrong})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert test_client.post("/login/2fa", data={"code": codes[0]}).status_code == 302
    assert test_client.get(STATUS_URL).status_code == 401
    assert _digest(codes[0]) in _hashes(user)


@pytest.mark.parametrize("method", ["get", "post"])
def test_recovery_management_requires_authentication(test_client, accounts, method):
    user = accounts()
    response = getattr(test_client, method)(RECOVERY_URL)
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
    assert _hashes(user) == set()


def test_recovery_management_is_unavailable_without_2fa(test_client, accounts):
    user = accounts()
    _password(test_client, user)
    for method in (test_client.get, test_client.post):
        response = method(RECOVERY_URL)
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/profile/edit")
    assert _hashes(user) == set()


def test_regeneration_requires_totp_and_never_redisplays_old_codes(test_client, enabled_account, clock):
    user, old = enabled_account
    _password(test_client, user)
    test_client.post("/login/2fa", data={"code": old[0]})
    assert RECOVERY_URL.encode() in test_client.get("/profile/edit").data
    _assert_not_disclosed(test_client.get(RECOVERY_URL), old)
    for invalid in ("abcdef", pyotp.TOTP(SECRET).at(clock.now)):
        assert test_client.post(RECOVERY_URL, data={"code": invalid}).status_code == 400
    # Recovery codes cannot authorize regeneration (the form rejects their length).
    response = test_client.post(RECOVERY_URL, data={"code": old[1]})
    _assert_not_disclosed(response, old)
    assert _hashes(user) == {_digest(code) for code in old[1:]}
    clock.now += 30
    response = test_client.post(RECOVERY_URL, data={"code": pyotp.TOTP(SECRET).at(clock.now)})
    new = _codes(response)
    _assert_sensitive_response(test_client, response, new)
    assert set(new).isdisjoint(old)
    assert _hashes(user) == {_digest(code) for code in new}
    _assert_not_disclosed(test_client.get(RECOVERY_URL), new)
    test_client.get("/logout")
    _password(test_client, user)
    assert test_client.post("/login/2fa", data={"code": old[1]}).status_code == 401
    test_client.post("/login/2fa", data={"code": new[0]})
    _assert_authenticated(test_client, user)


def test_disable_revokes_all_codes_and_password_login_works_again(test_client, enabled_account, clock):
    user, codes = enabled_account
    _password(test_client, user)
    test_client.post("/login/2fa", data={"code": codes[0]})
    test_client.post("/profile/2fa/disable", data={"code": codes[1]})
    assert user.has_two_factor_enabled
    assert len(_hashes(user)) == 9
    clock.now += 30
    assert test_client.post("/profile/2fa/disable", data={"code": pyotp.TOTP(SECRET).at(clock.now)}).status_code == 302
    assert not user.has_two_factor_enabled
    assert _hashes(user) == set()
    test_client.get("/logout")
    _password(test_client, user)
    _assert_authenticated(test_client, user)
