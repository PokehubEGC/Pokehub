import time

import pyotp
import pytest

pytestmark = pytest.mark.integration


def _login(test_client):
    test_client.post("/login", data=dict(email="test@example.com", password="test1234"), follow_redirects=True)


def test_summary_requires_login(test_client):
    test_client.get("/logout", follow_redirects=True)

    response = test_client.get("/profile/summary")

    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_edit_profile_page_renders_for_an_authenticated_user(test_client):
    _login(test_client)

    response = test_client.get("/profile/edit")

    assert response.status_code == 200
    assert b"Edit profile" in response.data
    test_client.get("/logout", follow_redirects=True)


def test_summary_renders_for_an_authenticated_user(test_client):
    _login(test_client)

    assert test_client.get("/profile/summary").status_code == 200
    test_client.get("/logout", follow_redirects=True)


def test_api_me_returns_the_profile_for_an_authenticated_user(test_client):
    _login(test_client)

    response = test_client.get("/api/me")

    assert response.status_code == 200
    assert response.get_json()["name"] == "Test"
    test_client.get("/logout", follow_redirects=True)


# --- TOTP two-factor authentication -------------------------------------

TWO_FACTOR_SETUP_SESSION_KEY = "two_factor_setup_secret"


@pytest.fixture
def logged_in(test_client):
    _login(test_client)
    yield
    # Leave the shared test user exactly as the other tests expect it.
    from app import db
    from app.features.auth.models import RecoveryCode, User

    user = User.query.filter_by(email="test@example.com").first()
    user.otp_secret, user.otp_enabled, user.otp_last_used_step = None, False, None
    RecoveryCode.query.filter_by(user_id=user.id).delete(synchronize_session=False)
    db.session.commit()
    test_client.get("/logout", follow_redirects=True)


def _setup_secret(test_client):
    test_client.get("/profile/2fa/setup")
    with test_client.session_transaction() as sess:
        return sess[TWO_FACTOR_SETUP_SESSION_KEY]["secret"]


def _invalid_code(totp):
    valid = {totp.at(time.time() + offset) for offset in (-60, -30, 0, 30, 60)}
    return next(c for c in (f"{n:06d}" for n in range(1_000_000)) if c not in valid)


def _stored_user():
    from app.features.auth.models import User

    return User.query.filter_by(email="test@example.com").first()


def _enable(test_client):
    secret = _setup_secret(test_client)
    test_client.post("/profile/2fa/setup", data=dict(code=pyotp.TOTP(secret).now()))
    return pyotp.TOTP(secret)


def test_two_factor_setup_requires_login(test_client):
    test_client.get("/logout", follow_redirects=True)

    response = test_client.get("/profile/2fa/setup")

    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_edit_profile_offers_to_enable_2fa(test_client, logged_in):
    response = test_client.get("/profile/edit")

    assert b"Two-factor authentication" in response.data
    assert b"/profile/2fa/setup" in response.data


def test_two_factor_setup_shows_a_qr_code_and_the_manual_key(test_client, logged_in):
    response = test_client.get("/profile/2fa/setup")

    assert response.status_code == 200
    assert b"data:image/svg+xml;base64," in response.data
    with test_client.session_transaction() as sess:
        secret = sess[TWO_FACTOR_SETUP_SESSION_KEY]["secret"]
    assert secret.encode() in response.data
    # Nothing is persisted until the first code is confirmed.
    assert _stored_user().otp_secret is None


def test_two_factor_setup_keeps_the_same_secret_across_reloads(test_client, logged_in):
    assert _setup_secret(test_client) == _setup_secret(test_client)


def test_two_factor_setup_ignores_a_secret_left_by_another_user(test_client, logged_in):
    with test_client.session_transaction() as sess:
        sess[TWO_FACTOR_SETUP_SESSION_KEY] = {"user_id": -1, "secret": "JBSWY3DPEHPK3PXP"}

    assert _setup_secret(test_client) != "JBSWY3DPEHPK3PXP"


def test_logout_discards_an_unconfirmed_setup_secret(test_client, logged_in):
    _setup_secret(test_client)

    test_client.get("/logout")

    with test_client.session_transaction() as sess:
        assert TWO_FACTOR_SETUP_SESSION_KEY not in sess
    _login(test_client)


def test_two_factor_setup_with_a_valid_code_enables_2fa(test_client, logged_in):
    secret = _setup_secret(test_client)

    response = test_client.post("/profile/2fa/setup", data=dict(code=pyotp.TOTP(secret).now()), follow_redirects=False)

    assert response.status_code == 200
    assert b'id="recovery-codes"' in response.data
    user = _stored_user()
    assert user.otp_enabled is True
    assert user.otp_secret == secret
    with test_client.session_transaction() as sess:
        assert TWO_FACTOR_SETUP_SESSION_KEY not in sess


def test_two_factor_setup_with_an_invalid_code_keeps_2fa_off(test_client, logged_in):
    secret = _setup_secret(test_client)

    response = test_client.post("/profile/2fa/setup", data=dict(code=_invalid_code(pyotp.TOTP(secret))))

    assert response.status_code == 400
    assert b"Invalid code" in response.data
    assert _stored_user().otp_enabled is False


def test_two_factor_setup_redirects_when_already_enabled(test_client, logged_in):
    _enable(test_client)

    response = test_client.get("/profile/2fa/setup", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/profile/edit")


def test_edit_profile_offers_to_disable_2fa_once_enabled(test_client, logged_in):
    _enable(test_client)

    response = test_client.get("/profile/edit")

    assert b"/profile/2fa/disable" in response.data


def test_two_factor_disable_with_a_valid_code(test_client, logged_in):
    totp = _enable(test_client)

    response = test_client.post(
        "/profile/2fa/disable", data=dict(code=totp.at(time.time() + 30)), follow_redirects=True
    )

    assert b"Two-factor authentication disabled" in response.data
    user = _stored_user()
    assert user.otp_enabled is False
    assert user.otp_secret is None


def test_two_factor_disable_with_an_invalid_code_keeps_2fa_on(test_client, logged_in):
    totp = _enable(test_client)

    response = test_client.post("/profile/2fa/disable", data=dict(code=_invalid_code(totp)), follow_redirects=True)

    assert b"still enabled" in response.data
    assert _stored_user().otp_enabled is True


def test_two_factor_disable_without_a_code_keeps_2fa_on(test_client, logged_in):
    _enable(test_client)

    test_client.post("/profile/2fa/disable", data=dict(code=""), follow_redirects=True)

    assert _stored_user().otp_enabled is True


def test_two_factor_full_cycle_enable_login_disable(test_client, logged_in):
    totp = _enable(test_client)
    test_client.get("/logout", follow_redirects=True)

    response = test_client.post(
        "/login", data=dict(email="test@example.com", password="test1234"), follow_redirects=False
    )
    assert response.headers["Location"].endswith("/login/2fa")
    test_client.post("/login/2fa", data=dict(code=totp.at(time.time() + 30)))
    assert test_client.get("/api/me").status_code == 200

    # Codes are single-use; let the clock move on so a fresh code is accepted.
    from app import db

    _stored_user().otp_last_used_step = None
    db.session.commit()
    response = test_client.post("/profile/2fa/disable", data=dict(code=totp.now()), follow_redirects=True)
    assert b"Two-factor authentication disabled" in response.data
    test_client.get("/logout", follow_redirects=True)

    response = test_client.post(
        "/login", data=dict(email="test@example.com", password="test1234"), follow_redirects=False
    )
    assert not response.headers["Location"].endswith("/login/2fa")
