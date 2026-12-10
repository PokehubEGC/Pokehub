import os
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

from app.features.fakenodo.models import Deposition
from app.features.zenodo.services import ZenodoService

pytestmark = pytest.mark.integration


def _bridge_requests_to_flask(test_client, monkeypatch):
    def fake_request(method, url, **kwargs):
        path = urlparse(url).path
        req_kwargs = {"query_string": kwargs.get("params")}
        if "json" in kwargs:
            req_kwargs["json"] = kwargs["json"]
        elif "files" in kwargs:
            data = dict(kwargs.get("data") or {})
            for field_name, file_obj in kwargs["files"].items():
                data[field_name] = (file_obj, getattr(file_obj, "name", "upload.zip"))
            req_kwargs["data"] = data
            req_kwargs["content_type"] = "multipart/form-data"

        resp = test_client.open(path, method=method, **req_kwargs)
        return SimpleNamespace(
            status_code=resp.status_code,
            text=resp.get_data(as_text=True),
            reason=resp.status,
            json=resp.get_json,
        )

    monkeypatch.setattr("app.features.zenodo.services.requests.request", fake_request)


def _dummy_dataset():
    return SimpleNamespace(
        ds_meta_data=SimpleNamespace(
            title="Test dataset",
            description="Testing ZenodoService with fakenodo",
            publication_type=None,
            authors=[],
            tags="uvl,test",
        ),
        dataset_version=1,
    )


def test_zenodo_index_renders(test_client):
    assert test_client.get("/zenodo").status_code == 200


# --- ZenodoService integration when ZENODO_API_URL points to fakenodo ---


def test_zenodo_service_connection(test_client, monkeypatch):
    monkeypatch.setenv("ZENODO_API_URL", "http://localhost/fakenodo")
    response = test_client.get(os.getenv("ZENODO_API_URL"))
    assert response.status_code == 200


def test_zenodo_service_create_upload_and_publish_against_fakenodo(test_client, monkeypatch, tmp_path):
    monkeypatch.setenv("ZENODO_API_URL", "http://localhost/fakenodo")
    _bridge_requests_to_flask(test_client, monkeypatch)
    service = ZenodoService()
    dataset = _dummy_dataset()
    deposition = service.create_new_deposition(dataset)
    deposition_id = deposition["id"]
    zip_file = tmp_path / "dataset.zip"
    zip_file.write_bytes(b"fake-zip-content")
    service.upload_zip(dataset, deposition_id, str(zip_file))
    service.publish_deposition(deposition_id)
    doi = service.get_doi(deposition_id)
    concept_doi = service.get_concept_doi(deposition_id)

    assert doi is not None
    assert "fakenodo" in doi
    assert concept_doi == f"10.5281/fakenodo.concept.{deposition_id}"
    assert Deposition.query.get(deposition_id).doi == doi


def test_zenodo_service_new_version_against_fakenodo(test_client, monkeypatch):
    monkeypatch.setenv("ZENODO_API_URL", "http://localhost/fakenodo")
    _bridge_requests_to_flask(test_client, monkeypatch)
    service = ZenodoService()
    dataset = _dummy_dataset()
    first_id = service.create_new_deposition(dataset)["id"]
    service.publish_deposition(first_id)
    first_doi = service.get_doi(first_id)
    second_id = service.create_new_version_draft(first_id)
    service.publish_deposition(second_id)
    second_doi = service.get_doi(second_id)

    assert second_id != first_id
    assert second_doi != first_doi
    assert service.get_concept_doi(second_id) == service.get_concept_doi(first_id)
    assert Deposition.query.get(first_id).doi == first_doi
    assert Deposition.query.get(second_id).doi == second_doi


def test_zenodo_service_update_metadata_only_keeps_same_doi(test_client, monkeypatch):
    monkeypatch.setenv("ZENODO_API_URL", "http://localhost/fakenodo")
    _bridge_requests_to_flask(test_client, monkeypatch)
    service = ZenodoService()
    dataset = _dummy_dataset()

    deposition_id = service.create_new_deposition(dataset)["id"]
    service.publish_deposition(deposition_id)
    original_doi = service.get_doi(deposition_id)

    updated_dataset = _dummy_dataset()
    updated_dataset.ds_meta_data.title = "Updated dataset title"
    service.update_deposition(deposition_id, updated_dataset)

    assert service.get_doi(deposition_id) == original_doi
    assert Deposition.query.get(deposition_id).doi == original_doi


def test_zenodo_service_create_deposition_upload_file_and_delete_deposition(test_client, monkeypatch):
    monkeypatch.setenv("ZENODO_API_URL", "http://localhost/fakenodo")
    ZENODO_API_URL = os.getenv("ZENODO_API_URL")

    # Create a test file
    working_dir = os.getenv("WORKING_DIR", "")
    file_path = os.path.join(working_dir, "test_file.txt")
    with open(file_path, "w") as f:
        f.write("This is a test file with some content.")

    # Step 1: Create a deposition on Zenodo
    data = {
        "metadata": {
            "title": "Test Deposition",
            "upload_type": "dataset",
            "description": "This is a test deposition created via Zenodo API",
            "creators": [{"name": "John Doe"}],
        }
    }

    response = test_client.post(ZENODO_API_URL, json=data)

    assert response.status_code == 201

    deposition_id = response.json["id"]

    # Step 2: Upload an empty file to the deposition
    file_data = {"name": "test_file.txt", "file": open(file_path, "rb")}
    publish_url = f"{ZENODO_API_URL}/{deposition_id}/files"
    response = test_client.post(publish_url, data=file_data)
    file_data["file"].close()  # Close the file after uploading

    if os.path.exists(file_path):
        os.remove(file_path)

    assert response.status_code == 201

    # Step 3: Delete the deposition
    response = test_client.delete(f"{ZENODO_API_URL}/{deposition_id}")

    assert response.status_code == 204
