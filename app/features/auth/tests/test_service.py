import hashlib
import re
import time
from types import SimpleNamespace
from unittest.mock import patch

import pyotp
import pytest

from app import db
from app.features.auth.models import RecoveryCode
from app.features.auth.repositories import RecoveryCodeRepository, UserRepository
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


# --- Recovery codes -----------------------------------------------------

NOW = 1_700_000_010  # exact beginning of a 30-second step
SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=NOW)
    monkeypatch.setattr("app.features.auth.services.time", SimpleNamespace(time=lambda: clock.now))
    return clock


def _recovery_user(email="recovery-service@example.com", **kwargs):
    return UserRepository().create(email=email, password="pw-123456", **kwargs)


def _hashes(user):
    return {row.code_hash for row in RecoveryCode.query.filter_by(user_id=user.id).all()}


def _digest(code):
    return hashlib.sha256(code.replace("-", "").upper().encode("ascii")).hexdigest()


def _enable(user, clock):
    codes = TwoFactorService().enable_with_recovery_codes(user, SECRET, pyotp.TOTP(SECRET).at(clock.now))
    assert codes is not None
    return codes


def test_enable_generates_ten_distinct_codes_and_persists_only_hashes(test_app, clean_database, clock):
    user = _recovery_user()
    codes = _enable(user, clock)
    assert len(codes) == len(set(codes)) == 10
    assert all(re.fullmatch(r"[0-9A-F]{8}(?:-[0-9A-F]{8}){3}", code) for code in codes)
    assert user.has_two_factor_enabled
    assert _hashes(user) == {_digest(code) for code in codes}
    assert all(code not in _hashes(user) and code.replace("-", "") not in _hashes(user) for code in codes)


def test_generation_uses_secure_random_bytes_and_retries_duplicates(test_app, clean_database, clock):
    user = _recovery_user()
    tokens = [f"{n:032x}" for n in range(10)]
    with patch("app.features.auth.services.secrets.token_hex", side_effect=[tokens[0], *tokens]) as random_hex:
        codes = _enable(user, clock)
    assert len(set(codes)) == 10
    assert random_hex.call_count == 11
    assert all(call.args == (16,) for call in random_hex.call_args_list)
    assert {code.replace("-", "").lower() for code in codes} == set(tokens)


def test_invalid_setup_does_not_generate_codes(test_app, clean_database, clock):
    user = _recovery_user()
    assert TwoFactorService().enable_with_recovery_codes(user, SECRET, "invalid") is None
    assert not user.has_two_factor_enabled
    assert _hashes(user) == set()


def test_enable_cannot_overwrite_an_already_enabled_account(test_app, clean_database, clock):
    user = _recovery_user()
    original = _enable(user, clock)
    clock.now += 30
    assert TwoFactorService().enable_with_recovery_codes(user, SECRET, pyotp.TOTP(SECRET).at(clock.now)) is None
    assert _hashes(user) == {_digest(code) for code in original}


def test_consumes_only_the_used_code_and_accepts_equivalent_input(test_app, clean_database, clock):
    user = _recovery_user()
    codes = _enable(user, clock)
    service = TwoFactorService()
    step = user.otp_last_used_step
    assert service.verify_login_code(user, codes[0].replace("-", "").lower()) is True
    assert service.verify_login_code(user, codes[0]) is False
    assert user.otp_last_used_step == step
    assert _hashes(user) == {_digest(code) for code in codes[1:]}
    assert service.verify_login_code(user, codes[1]) is True


def test_wrong_and_malformed_codes_leave_all_codes_available(test_app, clean_database, clock):
    user = _recovery_user()
    original = _enable(user, clock)
    wrong = next(f"{n:032X}" for n in range(11) if _digest(f"{n:032X}") not in _hashes(user))
    service = TwoFactorService()
    assert service.verify_login_code(user, wrong) is False
    assert service.verify_login_code(user, "invalid") is False
    assert _hashes(user) == {_digest(code) for code in original}


def test_code_cannot_authenticate_a_different_account(test_app, clean_database, clock):
    owner, other = _recovery_user(), _recovery_user("other-service@example.com")
    codes = _enable(owner, clock)
    other_codes = _enable(other, clock)
    service = TwoFactorService()
    assert service.verify_login_code(other, codes[0]) is False
    assert _hashes(other) == {_digest(code) for code in other_codes}
    assert service.verify_login_code(owner, codes[0]) is True


@pytest.mark.parametrize("active, enabled", [(False, True), (True, False)])
def test_code_is_not_consumed_for_inactive_or_2fa_disabled_user(test_app, clean_database, clock, active, enabled):
    user = _recovery_user(active=active, otp_enabled=enabled, otp_secret=SECRET if enabled else None)
    code = "A" * 32
    RecoveryCodeRepository().replace_for_user(user.id, [_digest(code)])
    db.session.commit()
    assert TwoFactorService().verify_login_code(user, code) is False
    assert _hashes(user) == {_digest(code)}


def test_totp_login_still_works_without_consuming_recovery_codes(test_app, clean_database, clock):
    user = _recovery_user()
    codes = _enable(user, clock)
    clock.now += 30
    totp = pyotp.TOTP(SECRET).at(clock.now)
    service = TwoFactorService()
    assert service.verify_login_code(user, totp) is True
    assert service.verify_login_code(user, totp) is False
    assert _hashes(user) == {_digest(code) for code in codes}


def test_regeneration_invalidates_old_codes_and_restores_full_set(test_app, clean_database, clock):
    user = _recovery_user()
    old = _enable(user, clock)
    service = TwoFactorService()
    assert service.verify_login_code(user, old[0]) is True
    clock.now += 30
    new = service.regenerate_recovery_codes(user, pyotp.TOTP(SECRET).at(clock.now))
    assert len(new) == len(set(new)) == 10
    assert set(new).isdisjoint(old)
    assert _hashes(user) == {_digest(code) for code in new}
    assert all(not service.verify_login_code(user, code) for code in old)
    assert service.verify_login_code(user, new[0]) is True


def test_regeneration_requires_fresh_totp_not_a_recovery_code(test_app, clean_database, clock):
    user = _recovery_user()
    codes = _enable(user, clock)
    service = TwoFactorService()
    for invalid in ("invalid", pyotp.TOTP(SECRET).at(clock.now), codes[0]):
        assert service.regenerate_recovery_codes(user, invalid) is None
    assert _hashes(user) == {_digest(code) for code in codes}


def test_existing_2fa_user_can_generate_first_recovery_codes(test_app, clean_database, clock):
    user = _recovery_user(otp_enabled=True, otp_secret=SECRET)
    assert _hashes(user) == set()
    codes = TwoFactorService().regenerate_recovery_codes(user, pyotp.TOTP(SECRET).at(clock.now))
    assert len(codes) == 10
    assert _hashes(user) == {_digest(code) for code in codes}


def test_disable_requires_totp_and_revokes_all_recovery_codes(test_app, clean_database, clock):
    user = _recovery_user()
    codes = _enable(user, clock)
    service = TwoFactorService()
    assert service.disable(user, codes[0]) is False
    assert _hashes(user) == {_digest(code) for code in codes}
    clock.now += 30
    assert service.disable(user, pyotp.TOTP(SECRET).at(clock.now)) is True
    assert not user.has_two_factor_enabled
    assert _hashes(user) == set()
    assert service.verify_login_code(user, codes[0]) is False


def test_all_codes_can_be_exhausted_without_disabling_totp(test_app, clean_database, clock):
    user = _recovery_user()
    codes = _enable(user, clock)
    service = TwoFactorService()
    for code in codes:
        assert service.verify_login_code(user, code) is True
    assert _hashes(user) == set()
    assert all(not service.verify_login_code(user, code) for code in codes)
    assert user.has_two_factor_enabled
    clock.now += 30
    assert service.verify_login_code(user, pyotp.TOTP(SECRET).at(clock.now)) is True
