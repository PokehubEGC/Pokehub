from flask import session
from flask_login import current_user
from sqlalchemy.orm import joinedload

from app import db
from app.features.auth.models import User
from app.features.dataset.models import DataSet
from app.features.hubfile.models import Hubfile, ModelCartItem


class ModelCart:
    session_key = "model_cart"

    def ids(self):
        if current_user.is_authenticated:
            return db.session.scalars(db.select(ModelCartItem.file_id).filter_by(user_id=current_user.id)).all()
        return session.get(self.session_key, [])

    def files(self, ids=None):
        if ids is None:
            ids = self.ids()
        if not ids:
            return []
        query = Hubfile.query.options(joinedload(Hubfile.dataset).joinedload(DataSet.ds_meta_data))
        query = query.filter(Hubfile.id.in_(ids))
        return [file for file in query.order_by(Hubfile.dataset_id, Hubfile.id) if file.is_readable_by(current_user)]

    def complete_download(self, ids):
        # Remove the cart snapshot so models added meanwhile can remain in the account.
        if current_user.is_authenticated:
            ModelCartItem.query.filter_by(user_id=current_user.id).filter(ModelCartItem.file_id.in_(ids)).delete()
        db.session.commit()
        if not current_user.is_authenticated:
            session.pop(self.session_key, None)

    def set_membership(self, file_id, in_cart):
        if not current_user.is_authenticated:
            ids = set(session.get(self.session_key, []))
            if in_cart:
                ids.add(file_id)
            else:
                ids.discard(file_id)
            session[self.session_key] = sorted(ids)
            return

        user_id = current_user.id
        # Serialize changes to this account's cart, including simultaneous adds.
        db.session.get(User, user_id, with_for_update=True)
        item = db.session.get(ModelCartItem, (user_id, file_id), with_for_update=True)
        if in_cart and item is None:
            db.session.add(ModelCartItem(user_id=user_id, file_id=file_id))
        elif not in_cart and item is not None:
            db.session.delete(item)
        db.session.commit()
