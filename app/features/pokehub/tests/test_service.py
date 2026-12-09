import io
import json
import os
import zipfile
from unittest.mock import MagicMock

import pytest
from werkzeug.datastructures import FileStorage, MultiDict

from app.features.auth.repositories import UserRepository
from app.features.dataset.models import PublicationType
from app.features.dataset.repositories import DSMetaDataRepository
from app.features.dataset.services import (
    AuthorService,
    DatasetMetadataValidationError,
    DataSetService,
    DSMetaDataService,
    LocalDatasetService,
)
from app.features.featuremodel.services import FeatureModelService
from app.features.pokehub.models import PokehubDataset
from app.features.pokehub.repositories import PokehubDatasetRepository
from app.features.pokehub.services import PokehubService
from app.features.pokehub.validators import PokehubValidationError

pytestmark = pytest.mark.service


def _sample_team(reglamento="VGC 2024 Reg G", modalidad="Dobles", monotype=False, generacion=9, count=2) -> dict:
    pokemon = {
        "nombre": "Incineroar",
        "mote": "Tigre",
        "tipo1": "Fuego",
        "tipo2": "Siniestro",
        "genero": True,
        "naturaleza": "Firme",
        "habilidad": "IntimidaciÃ³n",
        "nivel": 50,
        "movimientos": ["Sorpresa", "Envite Ãgneo", "Ãšltima Palabra", "Desarme"],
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
    return {
        "tags": {
            "reglamento": reglamento,
            "generacion": generacion,
            "monotype": monotype,
            "modalidad": modalidad,
        },
        "equipo": [dict(pokemon, nombre=f"Pokemon{i + 1}") for i in range(count)],
    }


def test_pokehub_service_creates_models_and_metrics_from_staged_json(test_app, clean_database, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    user = UserRepository().create(email="pokesvc@example.com", password="pw-123456")
    meta = DSMetaDataRepository().create(
        title="Pokéhub Service Dataset",
        description="Desc",
        publication_type=PublicationType.DATA_MANAGEMENT_PLAN,
    )
    dataset = PokehubDatasetRepository().create(
        user_id=user.id,
        ds_meta_data_id=meta.id,
        dataset_kind="pokehub",
    )

    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "team_a.json").write_text(json.dumps(_sample_team(count=2)), encoding="utf-8")
    (stage / "team_b.json").write_text(json.dumps(_sample_team(count=3, monotype=True)), encoding="utf-8")

    service = PokehubService()
    created = service.create_from_json_files(dataset, base_dir=str(stage))

    assert len(created) == 2
    assert len(dataset.files()) == 2
    assert dataset.ds_meta_data.ds_metrics.number_of_models == 2
    assert dataset.ds_meta_data.ds_metrics.number_of_features == 5
    for hf in dataset.files():
        assert os.path.isfile(hf.get_full_path())
        assert hf.get_full_path().endswith(os.path.join("json", hf.name))


def test_pokehub_service_rejects_invalid_json_before_creating_rows(test_app, clean_database, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    user = UserRepository().create(email="pokesvc_bad@example.com", password="pw-123456")
    meta = DSMetaDataRepository().create(
        title="Bad Pokéhub",
        description="Desc",
        publication_type=PublicationType.DATA_MANAGEMENT_PLAN,
    )
    dataset = PokehubDatasetRepository().create(
        user_id=user.id,
        ds_meta_data_id=meta.id,
        dataset_kind="pokehub",
    )

    stage = tmp_path / "stage_bad"
    stage.mkdir()
    bad_team = _sample_team()
    bad_team["equipo"][0]["nivel"] = True  # boolean instead of integer
    (stage / "invalid.json").write_text(json.dumps(bad_team), encoding="utf-8")

    with pytest.raises(PokehubValidationError, match="nivel"):
        PokehubService().create_from_json_files(dataset, base_dir=str(stage))

    assert PokehubService().count_pokehub_models() == 0


def test_local_dataset_service_creates_pokehub_dataset_and_zips_json_format(
    test_app, clean_database, tmp_path, monkeypatch
):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    user = UserRepository().create(email="local_poke@example.com", password="pw-123456")

    temp_dir = tmp_path / "user_temp"
    temp_dir.mkdir()
    (temp_dir / "vgc_team.json").write_text(json.dumps(_sample_team(count=4)), encoding="utf-8")

    form = MultiDict(
        [
            ("title", "VGC Championship Team"),
            ("description", "Top cut team"),
            ("publication_type", "datamanagementplan"),
            ("publication_doi", ""),
            ("dataset_kind", "pokehub"),
            ("tags[]", "vgc"),
            ("authors[0][name]", "Trainer Red"),
            ("authors[0][affiliation]", "Kanto"),
            ("authors[0][orcid]", ""),
        ]
    )

    dataset_service = DataSetService()
    local_service = LocalDatasetService(
        dsmetadata_service=DSMetaDataService(),
        dataset_service=dataset_service,
        author_service=AuthorService(),
        feature_model_service=FeatureModelService(),
        logger=MagicMock(),
    )

    dataset, ds_meta, created_models, _ = local_service.create_local_dataset(form, user, temp_root=str(temp_dir))

    assert isinstance(dataset, PokehubDataset)
    assert dataset.dataset_kind == "pokehub"
    assert len(created_models) == 1
    assert dataset.feature_model_count == 1
    assert ds_meta.ds_metrics.number_of_features == 4

    zip_path = dataset_service.zip_from_storage(dataset)
    assert zip_path is not None and os.path.isfile(zip_path)
    with zipfile.ZipFile(zip_path, "r") as zf:
        assert "json/vgc_team.json" in set(zf.namelist())


def test_replace_hubfile_and_create_new_version_work_for_pokehub_dataset(
    test_app, clean_database, tmp_path, monkeypatch
):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    user = UserRepository().create(email="poke_version@example.com", password="pw-123456")
    meta = DSMetaDataRepository().create(
        title="Draft Pokéhub",
        description="Desc",
        publication_type=PublicationType.BOOK,
    )
    dataset = PokehubDatasetRepository().create(
        user_id=user.id,
        ds_meta_data_id=meta.id,
        dataset_kind="pokehub",
    )

    stage = tmp_path / "stage_v1"
    stage.mkdir()
    (stage / "team1.json").write_text(json.dumps(_sample_team(count=1)), encoding="utf-8")
    PokehubService().create_from_json_files(dataset, base_dir=str(stage))

    hubfile = dataset.files()[0]
    dataset_service = DataSetService()

    # 1. Replacing with an invalid JSON is rejected
    bad_upload = FileStorage(stream=io.BytesIO(b'{"tags": {}, "equipo": []}'), filename="team1.json")
    with pytest.raises(DatasetMetadataValidationError):
        dataset_service.replace_hubfile(dataset, hubfile.id, bad_upload)

    # 2. Replacing with a valid JSON updates the model and metrics in place
    valid_v1_replacement = FileStorage(
        stream=io.BytesIO(json.dumps(_sample_team(reglamento="Smogon OU", count=3)).encode("utf-8")),
        filename="team1.json",
    )
    dataset_service.replace_hubfile(dataset, hubfile.id, valid_v1_replacement)
    assert dataset.pokehub_models[0].reglamento == "Smogon OU"
    assert dataset.pokehub_models[0].pokemon_count == 3
    assert dataset.ds_meta_data.ds_metrics.number_of_features == 3

    # 3. Publish and create a new version (v2) with a new valid JSON file
    dataset.ds_meta_data.dataset_doi = "10.5072/zenodo.501"
    dataset.ds_meta_data.deposition_id = 501
    dataset_service.repository.session.commit()

    zenodo = MagicMock()
    zenodo.create_new_version_draft.return_value = 502
    zenodo.build_metadata.return_value = {"title": "Draft Pokéhub", "version": "2"}
    zenodo.get_doi.return_value = "10.5072/zenodo.502"
    zenodo.get_concept_doi.return_value = "10.5072/zenodo.500"

    v2_upload = FileStorage(
        stream=io.BytesIO(json.dumps(_sample_team(reglamento="VGC 2025", count=6)).encode("utf-8")),
        filename="team_v2.json",
    )
    new_ds = dataset_service.create_new_version(dataset, v2_upload, user, zenodo_service=zenodo)

    assert isinstance(new_ds, PokehubDataset)
    assert new_ds.dataset_kind == "pokehub"
    assert new_ds.dataset_version == 2
    assert new_ds.dataset_origin_id == dataset.id
    assert new_ds.ds_meta_data.dataset_doi == "10.5072/zenodo.502"
    assert len(new_ds.pokehub_models) == 1
    assert new_ds.pokehub_models[0].pokemon_count == 6
