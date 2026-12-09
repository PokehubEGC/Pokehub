import base64
import hashlib
import hmac
import io
import os
import secrets
import time
from urllib.parse import urljoin, urlparse

import pyotp
import qrcode
import qrcode.image.svg
from flask import current_app, request, session, url_for
from flask_login import current_user, login_user
from splent_framework.configuration.configuration import uploads_folder_name
from splent_framework.services.BaseService import BaseService

from app import db
from app.features.auth.models import User
from app.features.auth.repositories import ExternalIdentityRepository, RecoveryCodeRepository, UserRepository
from app.features.profile.models import UserProfile
from app.features.profile.repositories import UserProfileRepository
from app.managers.task_queue_manager import TaskQueueManager

CONFIRMATION_EMAIL_TASK = "app.features.auth.tasks.send_confirmation_email"

# Session key holding a login whose password step succeeded but whose 2FA code
# has not been verified yet. The user is NOT logged in while it exists.
PENDING_2FA_SESSION_KEY = "two_factor_pending_login"
# How long the second step may take, and how many wrong codes it tolerates,
# before the user has to type the password again.
PENDING_2FA_TTL_SECONDS = 300
PENDING_2FA_MAX_ATTEMPTS = 5


class AuthenticationService(BaseService):

    def __init__(self):
        super().__init__(UserRepository())
        self.user_profile_repository = UserProfileRepository()

    def authenticate(self, email, password) -> User | None:
        """Check the password step only: returns the user, never logs them in."""
        user = self.repository.get_by_email(email)
        if user is not None and user.check_password(password):
            return user
        return None

    def login(self, email, password, remember=True):
        """Log in with email and password.

        Users with 2FA enabled are never logged in here: the password alone is
        not enough for them, so callers must use authenticate() and the
        pending 2FA flow instead.
        """
        user = self.authenticate(email, password)
        if user is None or user.has_two_factor_enabled:
            return False
        login_user(user, remember=remember)
        return True

    # --- pending 2FA login -------------------------------------------------

    def start_two_factor_login(self, user: User, remember: bool = True, next_url: str | None = None) -> None:
        session[PENDING_2FA_SESSION_KEY] = {
            "user_id": user.id,
            "remember": bool(remember),
            "next": next_url,
            "started_at": int(time.time()),
            "attempts": 0,
        }

    def get_pending_two_factor_login(self) -> dict | None:
        pending = session.get(PENDING_2FA_SESSION_KEY)
        if not pending:
            return None
        if time.time() - pending.get("started_at", 0) > PENDING_2FA_TTL_SECONDS:
            self.clear_pending_two_factor_login()
            return None
        return pending

    def clear_pending_two_factor_login(self) -> None:
        session.pop(PENDING_2FA_SESSION_KEY, None)

    def complete_two_factor_login(self, code: str) -> tuple[bool, str | None]:
        """Verify the code of the pending login and, if valid, log the user in.

        Returns (success, error). When the pending login expired or ran out of
        attempts it is discarded and the caller must restart from the password.
        """
        pending = self.get_pending_two_factor_login()
        if pending is None:
            return False, "Your verification session has expired. Please sign in again."

        user = self.repository.get_by_id(pending["user_id"])
        if user is None or not user.active or not user.has_two_factor_enabled:
            self.clear_pending_two_factor_login()
            return False, "Your verification session has expired. Please sign in again."

        if TwoFactorService().verify_login_code(user, code):
            self.clear_pending_two_factor_login()
            login_user(user, remember=pending["remember"])
            return True, None

        pending["attempts"] = pending.get("attempts", 0) + 1
        if pending["attempts"] >= PENDING_2FA_MAX_ATTEMPTS:
            self.clear_pending_two_factor_login()
            return False, "Too many invalid codes. Please sign in again."
        session[PENDING_2FA_SESSION_KEY] = pending
        return False, "Invalid verification code."

    def is_email_available(self, email: str) -> bool:
        return self.repository.get_by_email(email) is None

    def get_oauth_only_login_hint(self, email: str) -> str | None:
        """When email+password login fails, point the user at the provider they
        actually signed up with (a linked account created via ORCID/GitHub has
        no usable password until they reset it)."""
        if not email:
            return None
        user = self.repository.get_by_email(email, active=None)
        if not user:
            return None
        providers = sorted({i.provider.upper() for i in ExternalIdentityRepository().get_all_by_user(user.id)})
        if not providers:
            return None
        return (
            f"This account signs in with {' or '.join(providers)}. "
            "Use that option above, or reset your password to set one."
        )

    def create_with_profile(self, **kwargs):
        email = (kwargs.get("email") or "").strip().lower()
        password = kwargs.get("password")
        name = kwargs.get("name")
        surname = kwargs.get("surname")

        if not email:
            raise ValueError("Email is required.")
        if not password:
            raise ValueError("Password is required.")
        if not name:
            raise ValueError("Name is required.")
        if not surname:
            raise ValueError("Surname is required.")
        if not self.is_email_available(email):
            raise ValueError("This email is already registered. Try logging in or using ORCID.")

        try:
            # The repositories own persistence; the service only orchestrates the
            # user + profile pair as a single atomic unit of work.
            user = self.repository.create(commit=False, email=email, password=password, active=True)
            self.user_profile_repository.create(commit=False, user_id=user.id, name=name, surname=surname)
            self.repository.session.commit()
            return user
        except Exception:
            self.repository.session.rollback()
            raise

    def enqueue_confirmation_email(self, email: str) -> None:
        """Schedule the confirmation email for asynchronous delivery."""
        TaskQueueManager().enqueue_task(CONFIRMATION_EMAIL_TASK, email=email, timeout=10)

    def update_profile(self, user_profile_id, form):
        if not form.validate():
            return None, form.errors

        if self.user_profile_repository.get_by_id(user_profile_id) is None:
            return None, {"error": "Profile not found"}

        # Only update the fields the user is allowed to edit. ORCID is left
        # untouched on purpose: it is managed exclusively through the OAuth flow.
        profile = self.user_profile_repository.update(
            user_profile_id,
            name=form.name.data,
            surname=form.surname.data,
            affiliation=form.affiliation.data,
        )
        return profile, None

    def get_authenticated_user(self) -> User | None:
        if current_user.is_authenticated:
            return current_user
        return None

    def get_authenticated_user_profile(self) -> UserProfile | None:
        if current_user.is_authenticated:
            return current_user.profile
        return None

    def temp_folder_by_user(self, user: User) -> str:
        return os.path.join(uploads_folder_name(), "temp", str(user.id))

    def get_by_email(self, email: str, active: bool = True) -> User:
        return self.repository.get_by_email(email, active)

    def activate_user(self, email: str) -> User:
        user = self.repository.get_by_email(email, active=None)
        if user is None:
            raise ValueError(f"No account is associated with {email}.")
        if not user.active:
            self.repository.update(user.id, active=True)
        return user

    def is_safe_redirect_target(self, target: str | None) -> bool:
        if not target:
            return False

        ref_url = urlparse(request.host_url)
        test_url = urlparse(urljoin(request.host_url, target))
        return test_url.scheme in {"http", "https"} and test_url.netloc == ref_url.netloc

    def get_safe_next_url(self) -> str | None:
        next_url = request.form.get("next") or request.args.get("next")
        if self.is_safe_redirect_target(next_url):
            return next_url
        return None

    def get_flamapy_ide_auth_links(self) -> dict:
        return {
            "login_url": url_for("auth.login", _external=True),
            "signup_url": url_for("auth.signup", _external=True),
            "orcid_url": url_for("orcid.login", _external=True),
        }

    def get_flamapy_ide_auth_status_payload(self) -> tuple[dict, int]:
        user = self.get_authenticated_user()
        if not user:
            payload = {
                "authenticated": False,
                "message": "You need to sign in before saving a model from flamapyIDE to UVLHub.",
                **self.get_flamapy_ide_auth_links(),
            }
            return payload, 401

        profile = self.get_authenticated_user_profile()
        payload = {
            "authenticated": True,
            "user": {
                "id": user.id,
                "email": user.email,
                "name": profile.name if profile else None,
                "surname": profile.surname if profile else None,
                "affiliation": profile.affiliation if profile else None,
                "orcid": profile.get_orcid() if profile else None,
            },
        }
        return payload, 200


class TwoFactorService(BaseService):
    """TOTP (RFC 6238) two-factor authentication, compatible with Google
    Authenticator, Aegis, FreeOTP and any other standard authenticator app."""

    DEFAULT_ISSUER = "Pokehub"
    # Accept the previous and next 30 s step too, to tolerate clock drift.
    VALID_WINDOW = 1
    CODE_LENGTH = 6
    RECOVERY_CODE_COUNT = 10
    RECOVERY_CODE_BYTES = 16

    def __init__(self):
        super().__init__(UserRepository())
        self.recovery_repository = RecoveryCodeRepository()

    @staticmethod
    def generate_secret() -> str:
        return pyotp.random_base32()

    @classmethod
    def normalize_code(cls, code) -> str | None:
        """Strip the spaces and dashes apps show for readability; None if malformed."""
        if code is None:
            return None
        cleaned = str(code).replace(" ", "").replace("-", "").strip()
        if len(cleaned) != cls.CODE_LENGTH or not cleaned.isascii() or not cleaned.isdigit():
            return None
        return cleaned

    def get_issuer(self) -> str:
        return current_app.config.get("TOTP_ISSUER") or self.DEFAULT_ISSUER

    def get_provisioning_uri(self, secret: str, account_name: str) -> str:
        return pyotp.TOTP(secret).provisioning_uri(name=account_name, issuer_name=self.get_issuer())

    @staticmethod
    def build_qr_code_data_uri(data: str) -> str:
        """Render data as an inline SVG QR code, ready for an <img src>."""
        image = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
        buffer = io.BytesIO()
        image.save(buffer)
        return "data:image/svg+xml;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")

    def match_time_step(self, secret: str, code, last_used_step: int | None = None, for_time=None) -> int | None:
        """Return the time step the code belongs to, or None if it is not valid.

        Steps at or before last_used_step are rejected so a code that has
        already been used cannot be replayed while it is still in its window.
        """
        normalized = self.normalize_code(code)
        if not secret or normalized is None:
            return None
        totp = pyotp.TOTP(secret)
        current_step = int(for_time if for_time is not None else time.time()) // totp.interval
        for step in range(current_step - self.VALID_WINDOW, current_step + self.VALID_WINDOW + 1):
            if last_used_step is not None and step <= last_used_step:
                continue
            if hmac.compare_digest(totp.generate_otp(step), normalized):
                return step
        return None

    @classmethod
    def normalize_recovery_code(cls, code) -> str | None:
        if not isinstance(code, str) or not code.isascii():
            return None
        normalized = code.replace("-", "").replace(" ", "").upper()
        if len(normalized) != cls.RECOVERY_CODE_BYTES * 2 or any(c not in "0123456789ABCDEF" for c in normalized):
            return None
        return normalized

    @staticmethod
    def hash_recovery_code(normalized: str) -> str:
        # Codes contain 128 bits of CSPRNG entropy; a SHA-256 digest is sufficient.
        return hashlib.sha256(normalized.encode("ascii")).hexdigest()

    def _replace_recovery_codes(self, user_id: int) -> list[str]:
        # Called inside the same transaction as the locked user's 2FA change.
        codes = set()
        while len(codes) < self.RECOVERY_CODE_COUNT:
            codes.add(secrets.token_hex(self.RECOVERY_CODE_BYTES).upper())
        normalized = sorted(codes)
        self.recovery_repository.replace_for_user(user_id, [self.hash_recovery_code(code) for code in normalized])
        return ["-".join(code[i : i + 8] for i in range(0, len(code), 8)) for code in normalized]

    def _locked_active_user(self, user: User) -> User | None:
        locked = self.repository.get_for_update(user.id)
        return locked if locked is not None and locked.active else None

    def _accept_totp(self, user: User, code) -> bool:
        if not user.has_two_factor_enabled:
            return False
        step = self.match_time_step(user.otp_secret, code, user.otp_last_used_step)
        if step is None:
            return False
        user.otp_last_used_step = step
        return True

    def verify_user_code(self, user: User, code) -> bool:
        """Check and consume a TOTP code (not a recovery code)."""
        locked = self._locked_active_user(user)
        if locked is None or not self._accept_totp(locked, code):
            db.session.rollback()
            return False
        db.session.commit()
        return True

    def verify_login_code(self, user: User, code) -> bool:
        """Accept either TOTP or a one-time recovery code for the pending login."""
        normalized = self.normalize_recovery_code(code)
        if normalized is None:
            return self.verify_user_code(user, code)

        locked = self._locked_active_user(user)
        if locked is None or not locked.has_two_factor_enabled:
            db.session.rollback()
            return False
        if not self.recovery_repository.consume(locked.id, self.hash_recovery_code(normalized)):
            db.session.rollback()
            return False
        db.session.commit()
        return True

    def enable_with_recovery_codes(self, user: User, secret: str, code) -> list[str] | None:
        """Enable 2FA and create the initial codes in one transaction."""
        locked = self._locked_active_user(user)
        if locked is None or locked.has_two_factor_enabled:
            db.session.rollback()
            return None
        step = self.match_time_step(secret, code)
        if step is None:
            db.session.rollback()
            return None
        locked.otp_secret = secret
        locked.otp_enabled = True
        locked.otp_last_used_step = step
        recovery_codes = self._replace_recovery_codes(locked.id)
        db.session.commit()
        return recovery_codes

    def enable(self, user: User, secret: str, code) -> bool:
        """Compatibility wrapper; interactive callers must use enable_with_recovery_codes."""
        return self.enable_with_recovery_codes(user, secret, code) is not None

    def regenerate_recovery_codes(self, user: User, code) -> list[str] | None:
        """Replace all remaining codes after a fresh TOTP verification."""
        locked = self._locked_active_user(user)
        if locked is None or not self._accept_totp(locked, code):
            db.session.rollback()
            return None
        recovery_codes = self._replace_recovery_codes(locked.id)
        db.session.commit()
        return recovery_codes

    def disable(self, user: User, code) -> bool:
        """Deactivate 2FA and invalidate its recovery codes in one transaction."""
        locked = self._locked_active_user(user)
        if locked is None or not self._accept_totp(locked, code):
            db.session.rollback()
            return False
        locked.otp_secret = None
        locked.otp_enabled = False
        locked.otp_last_used_step = None
        self.recovery_repository.delete_all_by_user(locked.id)
        db.session.commit()
        return True
