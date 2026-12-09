"""Integration tests for GitHub repository import, secure JSON ZIP ingestion, and multiformat persistence."""

import io
import json
import zipfile
from unittest.mock import MagicMock, patch

import pytest
import requests
from werkzeug.datastructures import MultiDict

from app.features.auth.repositories import UserRepository
from app.features.dataset.models import UVLDataset
from app.features.dataset.services import AuthorService, DataSetService, DSMetaDataService, LocalDatasetService
from app.features.featuremodel.services import FeatureModelService
from app.features.hubfile.import_service import ModelImportService
from app.features.hubfile.services import UploadIngestService
from app.features.hubfile.zip_processor import ZipImportError
from app.features.pokehub.models import PokehubDataset

pytestmark = pytest.mark.integration


def _login(test_client):
    test_client.post("/login", data=dict(email="test@example.com", password="test1234"), follow_redirects=True)


def _valid_team_bytes(nombre: str = "Incineroar") -> bytes:
    return json.dumps(
        {
            "tags": {
                "reglamento": "VGC 2024 Reg G",
                "generacion": 9,
                "monotype": False,
                "modalidad": "Dobles",
            },
            "equipo": [
                {
                    "nombre": nombre,
                    "mote": "Tigre",
                    "tipo1": "Fuego",
                    "tipo2": "Siniestro",
                    "genero": True,
                    "naturaleza": "Firme",
                    "habilidad": "IntimidaciÃ³n",
                    "nivel": 50,
                    "movimientos": ["Sorpresa", "Envite Ãgneo"],
                    "objeto": "Gafas Protectoras",
                    "tera-type": "Fantasma",
                    "shiny": False,
                    "vida": 201,
                    "ataque": 154,
                    "ataque_esp": 90,
                    "defensa": 122,
                    "defensa_esp": 132,
                    "velocidad": 81,
                }
            ],
        }
    ).encode("utf-8")


def _make_zip(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content.encode("utf-8") if isinstance(content, str) else content)
    return buf.getvalue()


class _MockGitHubResponse:
    def __init__(
        self,
        status_code: int = 200,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
        text: str = "",
        json_data=None,
    ):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}
        self.text = text
        self._json_data = json_data

    def json(self):
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.text)

    def iter_content(self, chunk_size: int = 65536):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i : i + chunk_size]

    def close(self):
        pass


def _public_metadata_resp() -> _MockGitHubResponse:
    return _MockGitHubResponse(200, json_data={"private": False, "visibility": "public"})


def test_import_github_route_requires_authentication(test_client):
    resp = test_client.post(
        "/hubfile/import-github",
        json={"github_url": "https://github.com/PokehubEGC/Pokehub", "dataset_kind": "pokehub"},
    )
    assert resp.status_code in {302, 401}


def test_import_github_route_pokehub_mixed_batch_and_persistence(test_client, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    _login(test_client)

    archive = _make_zip(
        {
            "Pokehub-main/json_examples/team1.json": _valid_team_bytes("Incineroar"),
            "Pokehub-main/json_examples/bad.json": b'{"tags": {}, "equipo": []}',
            "Pokehub-main/json_examples/README.md": "ignored",
        }
    )

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_metadata_resp(), _MockGitHubResponse(200, archive)],
    ):
        resp = test_client.post(
            "/hubfile/import-github",
            json={
                "github_url": "https://github.com/PokehubEGC/Pokehub",
                "branch": "main",
                "folder": "json_examples",
                "dataset_kind": "pokehub",
            },
        )

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["summary"] == {"imported_count": 1, "rejected_count": 1, "skipped_count": 1}
    assert body["imported"][0]["relative_path"] == "team1.json"
    assert body["imported"][0]["dataset_kind"] == "pokehub"
    assert body["imported"][0]["stored_filename"].endswith("_team1.json")
    assert "staged_path" not in body["imported"][0]
    assert str(tmp_path) not in json.dumps(body)
    assert body["rejected"][0]["relative_path"] == "bad.json"
    assert body["skipped"][0]["code"] == "extension_not_selected"

    # Persist the staged GitHub files as a PokehubDataset via LocalDatasetService
    user = UserRepository().get_by_email("test@example.com")
    form = MultiDict(
        [
            ("title", "GitHub PokÃ©hub Dataset"),
            ("description", "Imported from GitHub archive"),
            ("publication_type", "datamanagementplan"),
            ("publication_doi", ""),
            ("dataset_kind", "pokehub"),
            ("tags[]", "github"),
            ("authors[0][name]", "Trainer Ash"),
            ("authors[0][affiliation]", "Pallet Town"),
            ("authors[0][orcid]", ""),
        ]
    )
    local_service = LocalDatasetService(
        dsmetadata_service=DSMetaDataService(),
        dataset_service=DataSetService(),
        author_service=AuthorService(),
        feature_model_service=FeatureModelService(),
        logger=MagicMock(),
    )
    dataset, _, created_models, _ = local_service.create_local_dataset(form, user)
    assert isinstance(dataset, PokehubDataset)
    assert dataset.dataset_kind == "pokehub"
    assert len(created_models) == 1
    assert created_models[0].pokemon_count == 1
    assert dataset.files()[0].name == "team1.json"

    test_client.get("/logout", follow_redirects=True)


def test_import_github_route_uvl_and_multiformat_auto(test_client, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    _login(test_client)

    uvl_archive = _make_zip(
        {
            "repo-main/models/valid.uvl": "features\n    Root\n        optional\n            Child\n",
            "repo-main/models/invalid.uvl": "features\n    Root\nconstraints\n    MissingFeature\n",
            "repo-main/models/team.json": _valid_team_bytes(),
        }
    )

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_metadata_resp(), _MockGitHubResponse(200, uvl_archive)],
    ):
        resp = test_client.post(
            "/hubfile/import-github",
            json={
                "github_url": "https://github.com/org/repo",
                "folder": "models",
                "dataset_kind": "uvl",
            },
        )

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["summary"] == {"imported_count": 1, "rejected_count": 1, "skipped_count": 1}
    assert body["imported"][0]["relative_path"] == "valid.uvl"
    assert body["rejected"][0]["relative_path"] == "invalid.uvl"
    assert body["skipped"][0]["code"] == "extension_not_selected"

    # Persist staged UVL file as UVLDataset
    user = UserRepository().get_by_email("test@example.com")
    form = MultiDict(
        [
            ("title", "GitHub UVL Dataset"),
            ("description", "Imported UVL"),
            ("publication_type", "datamanagementplan"),
            ("publication_doi", ""),
            ("dataset_kind", "uvl"),
            ("authors[0][name]", "Researcher"),
            ("authors[0][affiliation]", "Lab"),
            ("authors[0][orcid]", ""),
        ]
    )
    local_service = LocalDatasetService(
        dsmetadata_service=DSMetaDataService(),
        dataset_service=DataSetService(),
        author_service=AuthorService(),
        feature_model_service=FeatureModelService(),
        logger=MagicMock(),
    )
    dataset, _, created_fms, _ = local_service.create_local_dataset(form, user)
    assert isinstance(dataset, UVLDataset)
    assert len(created_fms) == 1

    # Verify multiformat "auto" validates both .uvl and .json in the same GitHub archive
    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_metadata_resp(), _MockGitHubResponse(200, uvl_archive)],
    ):
        auto_result = ModelImportService().import_from_github(
            "https://github.com/org/repo",
            folder="models",
            dataset_kind="auto",
        )
    assert {item.dataset_kind for item in auto_result.imported} == {"uvl", "pokehub"}
    assert len(auto_result.rejected) == 1
    assert auto_result.rejected[0].relative_path == "invalid.uvl"

    test_client.get("/logout", follow_redirects=True)


@pytest.mark.parametrize(
    "raw_body,expected_code",
    [
        (b"[]", "invalid_request"),
        (b'"texto"', "invalid_request"),
        (b"123", "invalid_request"),
        (b"null", "invalid_request"),
        (b"{malformed json", "invalid_request"),
        (b"", "invalid_request"),
    ],
)
def test_import_github_route_rejects_non_object_or_malformed_json_body(test_client, raw_body, expected_code):
    _login(test_client)
    resp = test_client.post("/hubfile/import-github", data=raw_body, content_type="application/json")
    assert resp.status_code == 400
    assert resp.get_json()["code"] == expected_code
    test_client.get("/logout", follow_redirects=True)


@pytest.mark.parametrize(
    "payload,expected_code",
    [
        ({"github_url": 123}, "invalid_url"),
        ({"github_url": ["https://github.com/org/repo"]}, "invalid_url"),
        ({"github_url": True}, "invalid_url"),
        ({"github_url": {}}, "invalid_url"),
        ({"github_url": None}, "invalid_url"),
        ({"github_url": "   "}, "invalid_url"),
        ({"github_url": "https://github.com/org/repo", "branch": 123}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "branch": True}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "branch": ["main"]}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "branch": {}}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "folder": 123}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "folder": False}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "folder": ["models"]}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "folder": {}}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "dataset_kind": 123}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "dataset_kind": True}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "dataset_kind": ["pokehub"]}, "invalid_request"),
        ({"github_url": "https://github.com/org/repo", "dataset_kind": {}}, "invalid_request"),
    ],
)
def test_import_github_route_rejects_invalid_field_types(test_client, payload, expected_code):
    _login(test_client)
    resp = test_client.post("/hubfile/import-github", json=payload)
    assert resp.status_code == 400
    assert resp.get_json()["code"] == expected_code
    test_client.get("/logout", follow_redirects=True)


@pytest.mark.parametrize(
    "payload,mock_side_effect,expected_status,expected_code",
    [
        ({"github_url": "http://127.0.0.1/a/b", "dataset_kind": "pokehub"}, None, 400, "invalid_host"),
        (
            {"github_url": "https://github.com/org/priv", "dataset_kind": "pokehub"},
            [_MockGitHubResponse(403, text="Forbidden")],
            403,
            "repo_inaccessible",
        ),
        (
            {"github_url": "https://github.com/org/priv-meta", "dataset_kind": "pokehub"},
            [_MockGitHubResponse(200, json_data={"private": True, "visibility": "private"})],
            403,
            "repo_inaccessible",
        ),
        (
            {"github_url": "https://github.com/org/nope", "dataset_kind": "pokehub"},
            [_MockGitHubResponse(404, text="Not Found")],
            404,
            "repo_not_found",
        ),
        (
            {"github_url": "https://github.com/org/rate", "dataset_kind": "pokehub"},
            [_MockGitHubResponse(429, text="Rate limit")],
            429,
            "rate_limit",
        ),
        (
            {"github_url": "https://github.com/org/slow", "dataset_kind": "pokehub"},
            requests.exceptions.Timeout("timeout"),
            504,
            "network_timeout",
        ),
        (
            {"github_url": "https://github.com/org/evil", "dataset_kind": "pokehub"},
            [
                _public_metadata_resp(),
                _MockGitHubResponse(200, _make_zip({"repo-main/../../escape.json": _valid_team_bytes()})),
            ],
            400,
            "unsafe_path",
        ),
    ],
)
def test_import_github_route_error_mapping(test_client, payload, mock_side_effect, expected_status, expected_code):
    _login(test_client)
    with patch("app.features.hubfile.github_importer.requests.get", side_effect=mock_side_effect):
        resp = test_client.post("/hubfile/import-github", json=payload)

    assert resp.status_code == expected_status
    assert resp.get_json()["code"] == expected_code
    test_client.get("/logout", follow_redirects=True)


def test_prepare_jsons_uses_secure_zip_processor_and_validates_schema(tmp_path):
    ingest = UploadIngestService(MagicMock())

    bad_dir = tmp_path / "bad_zip_case"
    bad_dir.mkdir()
    (bad_dir / "teams.zip").write_bytes(
        _make_zip(
            {
                "pack/good.json": _valid_team_bytes(),
                "pack/bad.json": b'{"tags": {}, "equipo": []}',
            }
        )
    )
    with pytest.raises(ValueError, match="bad.json"):
        ingest.prepare_jsons(str(bad_dir))

    slip_dir = tmp_path / "slip_case"
    slip_dir.mkdir()
    (slip_dir / "slip.zip").write_bytes(_make_zip({"../../escape.json": _valid_team_bytes()}))
    with pytest.raises(ZipImportError) as exc_info:
        ingest.prepare_jsons(str(slip_dir))
    assert exc_info.value.code == "unsafe_path"


def test_import_github_route_without_folder_imports_entire_repo(test_client, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    _login(test_client)

    archive = _make_zip(
        {
            "repo-main/root_team.json": _valid_team_bytes("Garchomp"),
            "repo-main/nested/sub_team.json": _valid_team_bytes("Flutter Mane"),
        }
    )

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_metadata_resp(), _MockGitHubResponse(200, archive)],
    ):
        resp = test_client.post(
            "/hubfile/import-github",
            json={
                "github_url": "https://github.com/org/repo",
                "branch": "main",
                "folder": None,
                "dataset_kind": "pokehub",
            },
        )

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["summary"] == {"imported_count": 2, "rejected_count": 0, "skipped_count": 0}
    assert {item["relative_path"] for item in body["imported"]} == {"root_team.json", "nested/sub_team.json"}
    test_client.get("/logout", follow_redirects=True)


def test_create_local_dataset_rejects_format_mismatch_and_prevents_empty_dataset(test_client, tmp_path, monkeypatch):
    from app.features.dataset.models import DataSet

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    _login(test_client)

    user = UserRepository().get_by_email("test@example.com")
    initial_count = DataSet.query.count()

    uvl_temp = tmp_path / "uvl_mismatch"
    uvl_temp.mkdir()
    (uvl_temp / "team.json").write_bytes(_valid_team_bytes())

    uvl_form = MultiDict(
        [
            ("title", "Should Not Exist UVL"),
            ("description", "Mismatch test"),
            ("publication_type", "datamanagementplan"),
            ("dataset_kind", "uvl"),
            ("authors[0][name]", "Author"),
        ]
    )
    local_service = LocalDatasetService(
        dsmetadata_service=DSMetaDataService(),
        dataset_service=DataSetService(),
        author_service=AuthorService(),
        feature_model_service=FeatureModelService(),
        logger=MagicMock(),
    )

    with pytest.raises(ValueError, match="Unsupported file format '.json'"):
        local_service.create_local_dataset(uvl_form, user, temp_root=str(uvl_temp), dataset_kind="uvl")

    assert DataSet.query.count() == initial_count

    poke_temp = tmp_path / "pokehub_zip_mismatch"
    poke_temp.mkdir()
    (poke_temp / "only_uvl.zip").write_bytes(_make_zip({"models/model.uvl": "features\n    Root\n"}))

    poke_form = MultiDict(
        [
            ("title", "Should Not Exist Pokehub"),
            ("description", "Mismatch zip test"),
            ("publication_type", "datamanagementplan"),
            ("dataset_kind", "pokehub"),
            ("authors[0][name]", "Trainer"),
        ]
    )
    with pytest.raises(ValueError, match="Unsupported file format '.uvl' inside ZIP"):
        local_service.create_local_dataset(poke_form, user, temp_root=str(poke_temp), dataset_kind="pokehub")

    assert DataSet.query.count() == initial_count
    test_client.get("/logout", follow_redirects=True)


def test_pokehub_upload_route_returns_import_breakdown(test_client, tmp_path, monkeypatch):
    import os
    import shutil

    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    _login(test_client)

    user = UserRepository().get_by_email("test@example.com")
    temp_dir = user.temp_folder()
    shutil.rmtree(temp_dir, ignore_errors=True)
    os.makedirs(temp_dir, exist_ok=True)

    with open(os.path.join(temp_dir, "good_team.json"), "wb") as f:
        f.write(_valid_team_bytes("Gholdengo"))
    with open(os.path.join(temp_dir, "wrong_format.uvl"), "w", encoding="utf-8") as f:
        f.write("features\n    Root\n")

    resp = test_client.post(
        "/pokehub/upload",
        data={
            "title": "Pokehub Partial Import",
            "description": "Tests breakdown response",
            "publication_type": "datamanagementplan",
            "dataset_type": "draft",
            "authors[0][name]": "Trainer Red",
        },
    )

    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body["imported"]) == 1
    assert body["imported"][0]["filename"] == "good_team.json"
    assert len(body["rejected"]) == 1
    assert body["rejected"][0]["filename"] == "wrong_format.uvl"
    assert "Unsupported file format '.uvl'" in body["rejected"][0]["reason"]
    test_client.get("/logout", follow_redirects=True)
