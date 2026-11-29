from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

from app import db
from app.features.auth.models import User
from app.features.dataset.models import DataSet, DSDownloadRecord, DSMetaData
from app.features.featuremodel.models import FeatureModel
from app.features.hubfile.models import Hubfile, HubfileDownloadRecord, ModelCartItem

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolate_current_user(test_app):
    # Flask-Login caches the loaded user on the shared application context.
    with test_app.app_context():
        yield


@pytest.fixture
def make_model(test_client, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    owner = User.query.filter_by(email="test@example.com").one()

    def create(name, *, directory="", dataset=None, public=True):
        if dataset is None:
            metadata = DSMetaData(
                title="Cart dataset",
                description="Models for the cart",
                dataset_doi=f"10.1234/{Path(name).stem}-{directory}" if public else None,
            )
            dataset = DataSet(user_id=owner.id, ds_meta_data=metadata)
            db.session.add(dataset)
            db.session.flush()

        model = FeatureModel(dataset_id=dataset.id)
        db.session.add(model)
        db.session.flush()
        file = Hubfile(
            name=name,
            directory_path=directory,
            checksum="test",
            size=10,
            feature_model_id=model.id,
            dataset=dataset,
        )
        db.session.add(file)
        db.session.commit()

        path = tmp_path / "uploads" / f"user_{owner.id}" / f"dataset_{dataset.id}" / "uvl" / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"features\n    {name}", encoding="utf-8")
        return file

    return create


def update(client, file_id, in_cart):
    return client.post(f"/model-cart/items/{file_id}", json={"in_cart": in_cart})


def cart_client(test_app, authenticated):
    client = test_app.test_client()
    if authenticated:
        assert client.post("/login", data={"email": "test@example.com", "password": "test1234"}).status_code == 302
    return client


def test_guest_cart_add_remove_and_keep_selection_in_session(test_app, make_model):
    file = make_model("guest.uvl")
    client = test_app.test_client()
    assert client.get("/model-cart/items").json == {"ids": []}
    assert update(client, file.id, True).json == {"ids": [file.id]}
    assert update(client, file.id, True).json == {"ids": [file.id]}
    assert b"guest.uvl" in client.get("/model-cart").data
    assert test_app.test_client().get("/model-cart/items").json == {"ids": []}
    assert update(client, file.id, False).json == {"ids": []}
    assert update(client, file.id, False).json == {"ids": []}
    assert client.get("/model-cart/download").status_code == 302


def test_account_cart_persists_and_respects_dataset_access(test_app, make_model):
    file = make_model("draft.uvl", public=False)
    file_id = file.id
    first = test_app.test_client()
    assert update(first, file_id, True).status_code == 404

    credentials = {"email": "test@example.com", "password": "test1234"}
    assert first.post("/login", data=credentials).status_code == 302
    assert update(first, file_id, True).json == {"ids": [file_id]}
    assert update(first, file_id, True).json == {"ids": [file_id]}
    assert ModelCartItem.query.filter_by(file_id=file_id).count() == 1
    first.get("/logout")
    assert first.get("/model-cart/items").json == {"ids": []}

    second = test_app.test_client()
    assert second.post("/login", data=credentials).status_code == 302
    assert second.get("/model-cart/items").json == {"ids": [file_id]}
    assert update(second, file_id, False).json == {"ids": []}
    assert ModelCartItem.query.filter_by(file_id=file_id).count() == 0


@pytest.mark.parametrize("authenticated", [False, True], ids=["guest", "account"])
def test_cart_download_contains_only_selected_files_and_records_them(test_app, make_model, mocker, authenticated):
    sync_metrics = mocker.patch("app.features.elasticsearch.utils.update_dataset_metrics")
    first = make_model("shared.uvl", directory="nested")
    second = make_model("shared.uvl")
    third = make_model("another.uvl", dataset=first.dataset)
    make_model("unselected.uvl", dataset=first.dataset)
    client = cart_client(test_app, authenticated)
    ids = {first.id, second.id, third.id}
    for file_id in ids:
        assert update(client, file_id, True).status_code == 200

    assert client.head("/model-cart/download").status_code == 200
    assert set(client.get("/model-cart/items").json["ids"]) == ids
    assert HubfileDownloadRecord.query.filter(HubfileDownloadRecord.file_id.in_(ids)).count() == 0
    assert first.dataset.get_download_count() == second.dataset.get_download_count() == 0
    assert client.get_cookie("download_cookie") is None
    with client.get("/model-cart/download") as response:
        assert response.status_code == 200
        assert response.mimetype == "application/zip"
        assert "attachment; filename=models.zip" in response.headers["Content-Disposition"]
        with ZipFile(BytesIO(response.data)) as archive:
            assert {name: archive.read(name) for name in archive.namelist()} == {
                f"dataset_{first.dataset_id}/nested/shared.uvl": b"features\n    shared.uvl",
                f"dataset_{second.dataset_id}/shared.uvl": b"features\n    shared.uvl",
                f"dataset_{first.dataset_id}/another.uvl": b"features\n    another.uvl",
            }

    assert client.get("/model-cart/items").json == {"ids": []}
    assert client.get("/model-cart/download").status_code == 302
    if authenticated:
        with test_app.app_context():
            assert cart_client(test_app, True).get("/model-cart/items").json == {"ids": []}
    assert first.dataset.get_download_count() == second.dataset.get_download_count() == 1
    assert [call.args[0].id for call in sync_metrics.call_args_list] == [first.dataset_id, second.dataset_id]

    if authenticated:
        client.set_cookie("download_cookie", "different-browser-cookie")
    for file_id in ids:
        update(client, file_id, True)
    with client.get("/model-cart/download") as response:
        assert response.status_code == 200
    assert first.dataset.get_download_count() == second.dataset.get_download_count() == 1
    assert sync_metrics.call_count == 2
    records = HubfileDownloadRecord.query.filter_by(download_cookie=client.get_cookie("file_download_cookie").value)
    assert sorted(record.file_id for record in records) == sorted(ids)


@pytest.mark.parametrize("authenticated", [False, True], ids=["guest", "account"])
def test_missing_file_does_not_record_a_partial_download(test_app, make_model, authenticated):
    available = make_model("available.uvl")
    missing = make_model("missing.uvl", dataset=available.dataset)
    client = cart_client(test_app, authenticated)
    update(client, available.id, True)
    update(client, missing.id, True)
    Path(missing.get_full_path()).unlink()
    assert client.get("/model-cart/download").status_code == 302
    assert client.get_cookie("file_download_cookie") is None
    assert client.get_cookie("download_cookie") is None
    assert HubfileDownloadRecord.query.filter_by(file_id=available.id).count() == 0
    assert available.dataset.get_download_count() == 0
    assert client.get("/model-cart/items").json == {"ids": [available.id, missing.id]}


def test_cart_reuses_dataset_download_cookie_and_updates_visible_counts(test_app, make_model, tmp_path, mocker):
    file = make_model("counted.uvl")
    client = test_app.test_client()
    archive_path = tmp_path / "dataset.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.write(file.get_full_path(), file.name)
    mocker.patch("app.features.dataset.routes.dataset_service.zip_from_storage", return_value=archive_path)
    mocker.patch("app.features.elasticsearch.utils.update_dataset_metrics")
    mocker.patch(
        "app.features.elasticsearch.services.ElasticsearchService.search",
        return_value=([{"type": "dataset", "id": file.dataset_id, "download_count": 0}], 1),
    )

    with client.get(f"/datasets/download/{file.dataset_id}") as response:
        assert response.status_code == 200
    dataset_cookie = client.get_cookie("download_cookie").value
    update(client, file.id, True)
    with client.get("/model-cart/download") as response:
        assert response.status_code == 200
    assert client.get_cookie("download_cookie").value == dataset_cookie
    assert DSDownloadRecord.query.filter_by(dataset_id=file.dataset_id).count() == 1
    assert client.get("/api/v1/search").json["results"][0]["download_count"] == 1
    detail_url = f"/doi/{file.dataset.ds_meta_data.dataset_doi}/"
    detail = client.get(detail_url)
    assert detail.status_code == 200
    assert b"</i>1 download" in detail.data

    other_guest = test_app.test_client()
    update(other_guest, file.id, True)
    with other_guest.get("/model-cart/download") as response:
        assert response.status_code == 200
    assert other_guest.get_cookie("download_cookie").value != dataset_cookie
    assert client.get("/api/v1/search").json["results"][0]["download_count"] == 2
    assert b"</i>2 downloads" in client.get(detail_url).data
