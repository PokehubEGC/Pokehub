from datetime import datetime

import pytz
from flask_login import UserMixin
from sqlalchemy import false
from werkzeug.security import check_password_hash, generate_password_hash

from app import db


class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)

    email = db.Column(db.String(256), unique=True, nullable=True)
    password = db.Column(db.String(256), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc))

    data_sets = db.relationship("DataSet", backref="user", lazy=True)
    profile = db.relationship("UserProfile", backref="user", uselist=False)
    active = db.Column(db.Boolean, default=True, nullable=False)

    # TOTP two-factor authentication. The secret is only stored once the user
    # has proven, with a first valid code, that their authenticator app has it.
    otp_secret = db.Column(db.String(32), nullable=True)
    otp_enabled = db.Column(db.Boolean, default=False, server_default=false(), nullable=False)
    # Last TOTP time step accepted, so a code cannot be replayed within its window.
    otp_last_used_step = db.Column(db.BigInteger, nullable=True)
    recovery_codes = db.relationship("RecoveryCode", cascade="all, delete-orphan", passive_deletes=True)
    api_keys = db.relationship("ApiKey", back_populates="user", cascade="all, delete-orphan")
    external_identities = db.relationship("ExternalIdentity", backref="user", cascade="all, delete-orphan")

    def __init__(self, **kwargs):
        super(User, self).__init__(**kwargs)
        if "password" in kwargs:
            self.set_password(kwargs["password"])

    @property
    def has_two_factor_enabled(self) -> bool:
        return bool(self.otp_enabled and self.otp_secret)

    def __repr__(self):
        return f"<User {self.email}>"

    def set_password(self, password):
        self.password = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password, password)

    def temp_folder(self) -> str:
        from app.features.auth.services import AuthenticationService

        return AuthenticationService().temp_folder_by_user(self)


class ExternalIdentity(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    provider = db.Column(db.String(50), nullable=False)
    provider_id = db.Column(db.String(256), nullable=False)
    provider_username = db.Column(db.String(256), nullable=True)
    email = db.Column(db.String(256), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(pytz.utc))
    __table_args__ = (db.UniqueConstraint("provider", "provider_id", name="uq_provider_id"),)


class RecoveryCode(db.Model):
    __tablename__ = "recovery_code"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    code_hash = db.Column(db.String(64), nullable=False)
    __table_args__ = (db.UniqueConstraint("user_id", "code_hash", name="uq_recovery_code_user_hash"),)
