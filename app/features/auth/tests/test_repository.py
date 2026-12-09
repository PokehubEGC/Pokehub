import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError

from app import db
from app.features.auth.models import RecoveryCode, User
from app.features.auth.repositories import RecoveryCodeRepository, UserRepository

pytestmark = pytest.mark.repository


def test_create_hashes_the_password_and_persists(test_app, clean_database):
    repo = UserRepository()

    user = repo.create(email="repo@example.com", password="pw-123456")

    assert user.id is not None
    assert user.password != "pw-123456"
    assert user.check_password("pw-123456") is True
    assert repo.count() == 1


def test_get_by_email_normalises_case_and_whitespace(test_app, clean_database):
    repo = UserRepository()
    repo.create(email="Mixed@Example.com", password="pw-123456")

    assert repo.get_by_email("  mixed@example.com  ") is not None


def test_get_by_email_returns_none_when_absent(test_app, clean_database):
    assert UserRepository().get_by_email("absent@example.com") is None


def test_get_by_email_honours_the_active_filter(test_app, clean_database):
    repo = UserRepository()
    repo.create(email="inactive@example.com", password="pw-123456", active=False)

    assert repo.get_by_email("inactive@example.com", active=True) is None
    assert repo.get_by_email("inactive@example.com", active=False) is not None


# --- Recovery codes -----------------------------------------------------

H1, H2, H3 = (hashlib.sha256(str(n).encode()).hexdigest() for n in range(3))


def _user(email="recovery-repo@example.com"):
    return UserRepository().create(email=email, password="pw-123456")


def _hashes(user_id):
    return {row.code_hash for row in RecoveryCode.query.filter_by(user_id=user_id).all()}


def test_replace_and_delete_only_affect_the_target_account(test_app, clean_database):
    first, second = _user(), _user("other-repo@example.com")
    repo = RecoveryCodeRepository()
    repo.replace_for_user(first.id, [H1, H2])
    repo.replace_for_user(second.id, [H1])
    db.session.commit()
    repo.replace_for_user(first.id, [H3])
    db.session.commit()
    assert _hashes(first.id) == {H3}
    assert _hashes(second.id) == {H1}
    repo.delete_all_by_user(first.id)
    db.session.commit()
    assert _hashes(first.id) == set()
    assert _hashes(second.id) == {H1}


def test_consume_is_account_scoped_and_single_use(test_app, clean_database):
    first, second = _user(), _user("other-repo@example.com")
    repo = RecoveryCodeRepository()
    repo.replace_for_user(first.id, [H1, H2])
    db.session.commit()
    assert repo.consume(second.id, H1) is False
    assert repo.consume(first.id, H3) is False
    assert repo.consume(first.id, H1) is True
    db.session.commit()
    assert repo.consume(first.id, H1) is False
    assert _hashes(first.id) == {H2}


def test_consume_does_not_commit_its_own_transaction(test_app, clean_database):
    user_id = _user().id
    repo = RecoveryCodeRepository()
    repo.replace_for_user(user_id, [H1])
    db.session.commit()
    assert repo.consume(user_id, H1) is True
    db.session.rollback()
    assert _hashes(user_id) == {H1}


def test_unique_constraint_rejects_duplicate_hash_for_same_user(test_app, clean_database):
    user_id = _user().id
    db.session.add_all([RecoveryCode(user_id=user_id, code_hash=H1) for _ in range(2)])
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    assert _hashes(user_id) == set()


def test_foreign_key_rejects_nonexistent_account(test_app, clean_database):
    db.session.add(RecoveryCode(user_id=999999, code_hash=H1))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_database_cascades_recovery_codes_when_user_is_deleted(test_app, clean_database):
    user_id = _user().id
    RecoveryCodeRepository().replace_for_user(user_id, [H1])
    db.session.commit()
    # Core DELETE deliberately bypasses the ORM's relationship cascade.
    db.session.execute(delete(User.__table__).where(User.__table__.c.id == user_id))
    db.session.commit()
    assert _hashes(user_id) == set()


def test_two_concurrent_transactions_cannot_consume_the_same_code(test_app, clean_database):
    user_id = _user().id
    RecoveryCodeRepository().replace_for_user(user_id, [H1])
    db.session.commit()
    barrier = Barrier(2, timeout=10)

    def consume():
        # Separate Flask app contexts mean separate SQLAlchemy sessions/connections.
        with test_app.app_context():
            try:
                barrier.wait()
                consumed = RecoveryCodeRepository().consume(user_id, H1)
                db.session.commit()
                return consumed
            finally:
                db.session.remove()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(consume) for _ in range(2)]
        results = [future.result(timeout=30) for future in futures]
    assert sorted(results) == [False, True]
    db.session.expire_all()
    assert _hashes(user_id) == set()
