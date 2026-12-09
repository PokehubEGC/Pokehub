from splent_framework.repositories.BaseRepository import BaseRepository
from sqlalchemy import select

from app import db
from app.features.auth.models import ExternalIdentity, RecoveryCode, User


class UserRepository(BaseRepository):
    def __init__(self):
        super().__init__(User)

    def create(self, commit: bool = True, **kwargs):
        password = kwargs.pop("password")
        instance = self.model(**kwargs)
        instance.set_password(password)
        self.session.add(instance)
        if commit:
            self.session.commit()
        else:
            self.session.flush()
        return instance

    def get_for_update(self, user_id: int) -> User | None:
        # Refresh the user under a row lock before modifying any 2FA credentials.
        statement = select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
        return db.session.execute(statement).scalar_one_or_none()

    def get_by_email(self, email: str, active: bool | None = None):
        normalized_email = email.strip().lower()
        query = self.model.query.filter_by(email=normalized_email)
        if active is not None:
            query = query.filter_by(active=active)
        return query.first()


class ExternalIdentityRepository(BaseRepository):
    def __init__(self):
        super().__init__(ExternalIdentity)

    def get_by_provider_id(self, provider: str, provider_id: str):
        return self.session.query(ExternalIdentity).filter_by(provider=provider, provider_id=str(provider_id)).first()

    def get_all_by_user(self, user_id: int):
        return self.session.query(ExternalIdentity).filter_by(user_id=user_id).all()

    def get_by_email(self, email: str):
        if not email:
            return None
        return self.session.query(ExternalIdentity).filter_by(email=email).first()


class RecoveryCodeRepository(BaseRepository):
    def __init__(self):
        super().__init__(RecoveryCode)

    def delete_all_by_user(self, user_id: int) -> None:
        db.session.query(RecoveryCode).filter_by(user_id=user_id).delete(synchronize_session=False)

    def replace_for_user(self, user_id: int, code_hashes: list[str]) -> None:
        self.delete_all_by_user(user_id)
        db.session.add_all([RecoveryCode(user_id=user_id, code_hash=code_hash) for code_hash in code_hashes])

    def consume(self, user_id: int, code_hash: str) -> bool:
        # An atomic DELETE succeeds for at most one request, even under concurrency.
        deleted = (
            db.session.query(RecoveryCode)
            .filter_by(user_id=user_id, code_hash=code_hash)
            .delete(synchronize_session=False)
        )
        return deleted == 1
