import hashlib

import pyotp
import pytest

from app.features.auth.models import User
from app.features.auth.services import TwoFactorService

pytestmark = pytest.mark.unit


def test_set_password_does_not_store_plaintext():
    user = User(email="user@example.com", password="s3cr3t-password")

    assert user.password != "s3cr3t-password"


def test_check_password_accepts_the_original_value():
    user = User(email="user@example.com", password="s3cr3t-password")

    assert user.check_password("s3cr3t-password") is True


def test_check_password_rejects_a_wrong_value():
    user = User(email="user@example.com", password="s3cr3t-password")

    assert user.check_password("wrong-password") is False


def test_repr_contains_the_email():
    user = User(email="user@example.com", password="s3cr3t-password")

    assert "user@example.com" in repr(user)


# --- TOTP two-factor authentication -------------------------------------

SECRET = "JBSWY3DPEHPK3PXP"
NOW = 1_700_000_000


def test_has_two_factor_enabled_requires_flag_and_secret():
    user = User(email="user@example.com", password="pw-123456")
    assert user.has_two_factor_enabled is False

    user.otp_enabled = True
    assert user.has_two_factor_enabled is False

    user.otp_secret = SECRET
    assert user.has_two_factor_enabled is True


def test_generate_secret_is_base32_and_random():
    first, second = TwoFactorService.generate_secret(), TwoFactorService.generate_secret()

    assert first != second
    assert len(first) == 32
    assert pyotp.TOTP(first).now().isdigit()


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("123456", "123456"),
        (" 123 456 ", "123456"),
        ("123-456", "123456"),
        ("12345", None),
        ("abcdef", None),
        (None, None),
    ],
)
def test_normalize_code(raw, expected):
    assert TwoFactorService.normalize_code(raw) == expected


def test_match_time_step_accepts_the_current_code():
    totp = pyotp.TOTP(SECRET)

    assert TwoFactorService().match_time_step(SECRET, totp.at(NOW), for_time=NOW) == NOW // totp.interval


def test_match_time_step_tolerates_one_step_of_clock_drift():
    totp = pyotp.TOTP(SECRET)
    service = TwoFactorService()

    assert service.match_time_step(SECRET, totp.at(NOW - 30), for_time=NOW) is not None
    assert service.match_time_step(SECRET, totp.at(NOW + 30), for_time=NOW) is not None


def test_match_time_step_rejects_old_and_wrong_codes():
    totp = pyotp.TOTP(SECRET)
    service = TwoFactorService()
    wrong = str((int(totp.at(NOW)) + 1) % 1_000_000).zfill(6)

    assert service.match_time_step(SECRET, totp.at(NOW - 120), for_time=NOW) is None
    assert service.match_time_step(SECRET, wrong, for_time=NOW) is None
    assert service.match_time_step(SECRET, "", for_time=NOW) is None


def test_match_time_step_rejects_a_replayed_code():
    totp = pyotp.TOTP(SECRET)
    step = NOW // totp.interval

    assert TwoFactorService().match_time_step(SECRET, totp.at(NOW), last_used_step=step, for_time=NOW) is None


def test_build_qr_code_data_uri_returns_an_inline_svg():
    data_uri = TwoFactorService.build_qr_code_data_uri("otpauth://totp/Pokehub:a%40b.com?secret=" + SECRET)

    assert data_uri.startswith("data:image/svg+xml;base64,")


# --- Recovery codes -----------------------------------------------------

RAW = "0123456789ABCDEF0123456789ABCDEF"


@pytest.mark.parametrize("value", [RAW, RAW.lower(), "01234567-89abcdef-01234567-89abcdef", " " + RAW + " "])
def test_normalizes_equivalent_recovery_codes(value):
    assert TwoFactorService.normalize_recovery_code(value) == RAW


@pytest.mark.parametrize(
    "value",
    [None, 123456, "", "123456", RAW[:-1], RAW + "0", "G" + RAW[1:], "Ａ" + RAW[1:], RAW + "\t"],
)
def test_rejects_malformed_recovery_codes(value):
    assert TwoFactorService.normalize_recovery_code(value) is None


def test_hash_is_sha256_of_the_canonical_code():
    expected = hashlib.sha256(RAW.encode("ascii")).hexdigest()
    assert TwoFactorService.hash_recovery_code(RAW) == expected
    assert len(expected) == 64
    assert TwoFactorService.hash_recovery_code("F" + RAW[1:]) != expected
