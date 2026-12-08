import time
from unittest.mock import patch

import pyotp
import pytest

from app.features.auth.repositories import UserRepository
from app.features.auth.services import CONFIRMATION_EMAIL_TASK, AuthenticationService, TwoFactorService
from app.features.profile.repositories import UserProfileRepository

pytestmark = pytest.mark.service


def test_is_email_available_for_an_unused_address(test_app, clean_database):
    assert AuthenticationService().is_email_available("free@example.com") is True


def test_is_email_available_is_false_once_taken(test_app, clean_database):
    UserRepository().create(email="taken@example.com", password="pw-123456")

    assert AuthenticationService().is_email_available("taken@example.com") is False


def test_create_with_profile_persists_user_and_profile(test_app, clean_database):
    user = AuthenticationService().create_with_profile(
        name="Ada", surname="Lovelace", email="ada@example.com", password="pw-123456"
    )

    assert user.active is True
    assert UserRepository().count() == 1
    assert UserProfileRepository().count() == 1


@pytest.mark.parametrize(
    "missing, message",
    [
        ("email", "Email is required."),
        ("password", "Password is required."),
        ("name", "Name is required."),
        ("surname", "Surname is required."),
    ],
)
def test_create_with_profile_validates_required_fields(test_app, clean_database, missing, message):
    data = {"name": "Ada", "surname": "Lovelace", "email": "ada@example.com", "password": "pw-123456"}
    data[missing] = ""

    with pytest.raises(ValueError, match=message):
        AuthenticationService().create_with_profile(**data)

    assert UserRepository().count() == 0
    assert UserProfileRepository().count() == 0


def test_create_with_profile_rejects_a_duplicate_email(test_app, clean_database):
    service = AuthenticationService()
    service.create_with_profile(name="Ada", surname="Lovelace", email="dup@example.com", password="pw-123456")

    with pytest.raises(ValueError, match="already registered"):
        service.create_with_profile(name="Grace", surname="Hopper", email="dup@example.com", password="pw-123456")

    assert UserRepository().count() == 1


def test_create_with_profile_is_atomic_when_the_profile_fails(test_app, clean_database):
    service = AuthenticationService()

    with patch.object(service.user_profile_repository, "create", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            service.create_with_profile(name="Ada", surname="Lovelace", email="ada@example.com", password="pw-123456")

    # The user insert must be rolled back together with the failed profile insert.
    assert UserRepository().count() == 0


def test_enqueue_confirmation_email_delegates_to_the_task_queue(test_app):
    with patch("app.features.auth.services.TaskQueueManager.enqueue_task") as enqueue:
        AuthenticationService().enqueue_confirmation_email("ada@example.com")

    enqueue.assert_called_once_with(CONFIRMATION_EMAIL_TASK, email="ada@example.com", timeout=10)


# --- TOTP two-factor authentication -------------------------------------


def _invalid_code(secret):
    """A well-formed code that matches no step in the current window."""
    totp = pyotp.TOTP(secret)
    valid = {totp.at(time.time() + offset) for offset in (-60, -30, 0, 30, 60)}
    return next(c for c in (f"{n:06d}" for n in range(1_000_000)) if c not in valid)


def _user(email="otp@example.com"):
    return UserRepository().create(email=email, password="pw-123456")


def test_provisioning_uri_carries_issuer_and_account(test_app):
    secret = TwoFactorService.generate_secret()

    uri = TwoFactorService().get_provisioning_uri(secret, "ada@example.com")

    assert uri.startswith("otpauth://totp/")
    assert f"secret={secret}" in uri
    assert "issuer=Pokehub" in uri
    assert "ada%40example.com" in uri


def test_enable_with_a_valid_code_stores_the_secret(test_app, clean_database):
    user = _user()
    secret = TwoFactorService.generate_secret()

    assert TwoFactorService().enable(user, secret, pyotp.TOTP(secret).now()) is True

    stored = UserRepository().get_by_id(user.id)
    assert stored.otp_enabled is True
    assert stored.otp_secret == secret
    assert stored.has_two_factor_enabled is True


def test_enable_with_an_invalid_code_leaves_2fa_off(test_app, clean_database):
    user = _user()
    secret = TwoFactorService.generate_secret()
    stale = pyotp.TOTP(secret).at(time.time() - 300)

    assert TwoFactorService().enable(user, secret, stale) is False

    stored = UserRepository().get_by_id(user.id)
    assert stored.otp_enabled is False
    assert stored.otp_secret is None


def test_verify_user_code_consumes_the_code(test_app, clean_database):
    user = _user()
    secret = TwoFactorService.generate_secret()
    service = TwoFactorService()
    service.enable(user, secret, pyotp.TOTP(secret).now())
    next_code = pyotp.TOTP(secret).at(time.time() + 30)

    assert service.verify_user_code(user, next_code) is True
    # The same code cannot be used twice.
    assert service.verify_user_code(user, next_code) is False


def test_verify_user_code_is_false_without_2fa(test_app, clean_database):
    user = _user()

    assert TwoFactorService().verify_user_code(user, "123456") is False


def test_disable_requires_a_valid_current_code(test_app, clean_database):
    user = _user()
    secret = TwoFactorService.generate_secret()
    service = TwoFactorService()
    service.enable(user, secret, pyotp.TOTP(secret).now())

    assert service.disable(user, _invalid_code(secret)) is False
    assert UserRepository().get_by_id(user.id).otp_enabled is True

    assert service.disable(user, pyotp.TOTP(secret).at(time.time() + 30)) is True
    stored = UserRepository().get_by_id(user.id)
    assert stored.otp_enabled is False
    assert stored.otp_secret is None


def test_login_refuses_a_user_with_2fa(test_app, clean_database):
    user = _user()
    secret = TwoFactorService.generate_secret()
    TwoFactorService().enable(user, secret, pyotp.TOTP(secret).now())

    with test_app.test_request_context():
        assert AuthenticationService().authenticate("otp@example.com", "pw-123456") is not None
        # The password alone must never log a 2FA user in.
        assert AuthenticationService().login("otp@example.com", "pw-123456") is False
