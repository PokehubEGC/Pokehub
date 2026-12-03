import io
import json
import zipfile
from unittest.mock import patch

import pytest

from app.features.pokehub import routes as pokehub_routes

pytestmark = pytest.mark.integration


def _login(test_client):
    test_client.post("/login", data=dict(email="test@example.com", password="test1234"), follow_redirects=True)


def _valid_team_bytes() -> bytes:
    payload = {
        "tags": {
            "reglamento": "VGC 2024 Reg G",
            "generacion": 9,
            "monotype": False,
            "modalidad": "Dobles",
        },
        "equipo": [
            {
                "nombre": "Incineroar",
                "mote": "Tigre",
                "tipo1": "Fuego",
                "tipo2": "Siniestro",
                "genero": True,
                "naturaleza": "Firme",
                "habilidad": "Intimidación",
                "nivel": 50,
                "movimientos": ["Sorpresa", "Envite Ígneo", "Última Palabra", "Desarme"],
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
    return json.dumps(payload).encode("utf-8")


def test_pokehub_index_removed_and_upload_page_renders(test_client):
    assert test_client.get("/pokehub").status_code == 404

    _login(test_client)
    resp = test_client.get("/pokehub/upload")
    assert resp.status_code == 200
    assert b"Upload Pok\xc3\xa9hub JSON files" in resp.data
    assert b"Upload UVL files" not in resp.data
    assert b".json,.zip" in resp.data
    assert b"models/feature.uvl" not in resp.data
    assert b"teams/team1.json" in resp.data
    test_client.get("/logout", follow_redirects=True)


def test_pokehub_seeded_orcids_have_valid_checksum():
    import inspect

    from app.features.dataset.services import DataSetService
    from app.features.pokehub.seeders import PokehubSeeder

    source = inspect.getsource(PokehubSeeder.run)
    svc = DataSetService()
    for orcid in ("0000-0002-1825-0097", "0000-0001-5109-3700"):
        assert orcid in source
        assert svc._validate_orcid_format(orcid) == orcid


def test_github_import_supports_single_json_file_and_blob_url(test_client, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    _login(test_client)

    class _MockResponse:
        def __init__(self, status_code=200, content=b"", json_data=None):
            self.status_code = status_code
            self.content = content
            self._json_data = json_data

        def raise_for_status(self):
            if self.status_code >= 400:
                import requests

                err = requests.exceptions.HTTPError(response=self)
                raise err

        def json(self):
            return self._json_data

    valid_bytes = _valid_team_bytes()

    # 1. /hubfile/upload-github with full GitHub blob URL in path
    with patch("app.features.hubfile.routes.requests.get", return_value=_MockResponse(200, content=valid_bytes)) as m:
        resp = test_client.post(
            "/hubfile/upload-github",
            json={
                "github_url": "https://github.com/PokehubEGC/Pokehub",
                "branch": "uvlhub-into-a-jsonhub",
                "file_path": (
                    "https://github.com/PokehubEGC/Pokehub/blob/uvlhub-into-a-jsonhub/"
                    "app/features/pokehub/json_examples/team1.json"
                ),
            },
        )
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["message"] == "JSON uploaded successfully from GitHub"
        assert body["filename"].endswith("_team1.json")
        called_url = m.call_args[0][0]
        assert called_url == (
            "https://raw.githubusercontent.com/PokehubEGC/Pokehub/uvlhub-into-a-jsonhub/"
            "app/features/pokehub/json_examples/team1.json"
        )

    # 2. /hubfile/list-github-files pointing directly to a single .json file
    single_file_api_resp = _MockResponse(
        200,
        json_data={
            "type": "file",
            "name": "team1.json",
            "path": "app/features/pokehub/json_examples/team1.json",
        },
    )
    with patch("app.features.hubfile.routes.requests.get", return_value=single_file_api_resp):
        list_resp = test_client.post(
            "/hubfile/list-github-files",
            json={
                "github_url": "https://github.com/PokehubEGC/Pokehub",
                "branch": "uvlhub-into-a-jsonhub",
                "folder_path": "app/features/pokehub/json_examples/team1.json",
                "dataset_kind": "pokehub",
            },
        )
        assert list_resp.status_code == 200
        list_body = list_resp.get_json()
        assert list_body["files"] == ["team1.json"]
        assert list_body["is_single_file"] is True

    test_client.get("/logout", follow_redirects=True)


def test_pokehub_check_json_endpoint_validates_strictly(test_client):
    valid_resp = test_client.post(
        "/pokehub/check_json",
        data={"file": (io.BytesIO(_valid_team_bytes()), "team.json")},
        content_type="multipart/form-data",
    )
    assert valid_resp.status_code == 200
    body = valid_resp.get_json()
    assert body["valid"] is True
    assert body["pokemon_count"] == 1

    invalid_resp = test_client.post(
        "/pokehub/check_json",
        json={"tags": {"reglamento": "VGC", "monotype": "not_bool", "modalidad": "Dobles"}, "equipo": []},
    )
    assert invalid_resp.status_code == 400
    assert invalid_resp.get_json()["valid"] is False


def test_hubfile_upload_validates_pokehub_json_and_rejects_invalid(test_client):
    _login(test_client)

    bad_resp = test_client.post(
        "/hubfile/upload",
        data={
            "uuid": "11111111-1111-1111-1111-111111111111",
            "file": (io.BytesIO(b'{"tags": {}, "equipo": []}'), "bad.json"),
        },
        content_type="multipart/form-data",
    )
    assert bad_resp.status_code == 400
    assert "tags" in bad_resp.get_json()["message"]

    good_resp = test_client.post(
        "/hubfile/upload",
        data={
            "uuid": "22222222-2222-2222-2222-222222222222",
            "file": (io.BytesIO(_valid_team_bytes()), "good_team.json"),
        },
        content_type="multipart/form-data",
    )
    assert good_resp.status_code == 200
    assert "JSON uploaded successfully" in good_resp.get_json()["message"]
    test_client.get("/logout", follow_redirects=True)


def test_pokehub_end_to_end_upload_view_download_and_zenodo_sync(test_client, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    _login(test_client)

    # 1. Stage a valid Pokémon team JSON via /hubfile/upload
    stage_resp = test_client.post(
        "/hubfile/upload",
        data={
            "uuid": "33333333-3333-3333-3333-333333333333",
            "file": (io.BytesIO(_valid_team_bytes()), "vgc_reg_g.json"),
        },
        content_type="multipart/form-data",
    )
    assert stage_resp.status_code == 200

    # 2. Create and synchronize the Pokéhub dataset via /pokehub/upload (mocking Zenodo & ES)
    with (
        patch.object(pokehub_routes.zenodo_service, "create_new_deposition", return_value={"id": 701}),
        patch.object(pokehub_routes.zenodo_service, "upload_zip", return_value={}),
        patch.object(pokehub_routes.zenodo_service, "publish_deposition", return_value=None),
        patch.object(pokehub_routes.zenodo_service, "get_doi", return_value="10.5072/pokehub.701"),
        patch.object(pokehub_routes.zenodo_service, "get_concept_doi", return_value="10.5072/pokehub.700"),
        patch("app.features.pokehub.routes.IndexingService"),
    ):
        create_resp = test_client.post(
            "/pokehub/upload",
            data={
                "title": "Pokéhub VGC 2024 Dataset",
                "description": "Competitive doubles team with Incineroar",
                "publication_type": "datamanagementplan",
                "publication_doi": "",
                "dataset_type": "zenodo",
                "dataset_kind": "pokehub",
                "tags[]": "vgc",
                "authors[0][name]": "Ash Ketchum",
                "authors[0][affiliation]": "Pallet Town",
                "authors[0][orcid]": "",
            },
        )

    assert create_resp.status_code == 200
    created_body = create_resp.get_json()
    assert created_body["doi"] == "10.5072/pokehub.701"
    dataset_id = created_body["dataset_id"]

    # 3. View public DOI page and verify Pokéhub workbench template is rendered
    doi_resp = test_client.get("/doi/10.5072/pokehub.701/")
    assert doi_resp.status_code == 200
    assert b"Pok\xc3\xa9hub VGC 2024 Dataset" in doi_resp.data
    assert b"pokehub-workbench-panel" in doi_resp.data
    assert b"vgc_reg_g.json" in doi_resp.data

    # 4. Workbench content endpoint returns parsed pokehub_data
    dataset = pokehub_routes.dataset_service.get_by_id(dataset_id)
    hubfile = dataset.files()[0]
    wb_resp = test_client.get(f"/hubfiles/{hubfile.id}/workbench-content")
    assert wb_resp.status_code == 200
    wb_json = wb_resp.get_json()
    assert wb_json["pokehub_data"]["tags"]["reglamento"] == "VGC 2024 Reg G"
    assert wb_json["pokehub_data"]["equipo"][0]["nombre"] == "Incineroar"

    # 5. Download dataset ZIP and verify json/vgc_reg_g.json is inside
    dl_resp = test_client.get(f"/datasets/download/{dataset_id}")
    assert dl_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(dl_resp.data), "r") as zf:
        assert "json/vgc_reg_g.json" in set(zf.namelist())

    test_client.get("/logout", follow_redirects=True)
