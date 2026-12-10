import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest

from app import db
from app.features.auth.repositories import UserRepository
from app.features.dataset.models import DataSet, PublicationType, UVLDataset
from app.features.dataset.repositories import DataSetRepository, DSMetaDataRepository
from app.features.hubfile.repositories import HubfileRepository
from app.features.pokehub.models import PokehubDataset
from app.features.pokehub.repositories import PokehubDatasetRepository, PokehubModelRepository

pytestmark = pytest.mark.repository


def test_pokehub_dataset_and_model_persistence(test_app, clean_database):
    user = UserRepository().create(email="pokerepo@example.com", password="pw-123456")
    meta = DSMetaDataRepository().create(
        title="Pokéhub Repo Dataset",
        description="VGC Teams",
        publication_type=PublicationType.DATA_MANAGEMENT_PLAN,
        dataset_doi="10.1234/pokerepo.1",
    )

    poke_ds = PokehubDatasetRepository().create(
        user_id=user.id,
        ds_meta_data_id=meta.id,
        dataset_kind="pokehub",
        feature_model_count=1,
    )

    hubfile = HubfileRepository().create(
        name="team1.json",
        checksum="abc123checksum",
        size=512,
        feature_model_id=None,
        dataset_id=poke_ds.id,
    )

    poke_model = PokehubModelRepository().create(
        dataset_id=poke_ds.id,
        hubfile_id=hubfile.id,
        reglamento="VGC 2024 Reg G",
        generacion=9,
        monotype=False,
        modalidad="Dobles",
        pokemon_count=6,
    )

    db.session.expire_all()

    loaded = DataSetRepository().get_by_id(poke_ds.id)
    assert isinstance(loaded, PokehubDataset)
    assert loaded.dataset_kind == "pokehub"
    assert len(loaded.pokehub_models) == 1
    assert loaded.pokehub_models[0].id == poke_model.id
    assert loaded.pokehub_models[0].hubfile.id == hubfile.id
    assert loaded.files() == [hubfile]
    assert loaded.get_files_count() == 1
    assert loaded.get_file_total_size() == 512
    assert hubfile.feature_model_id is None
    assert hubfile.pokehub_model.id == poke_model.id
    assert PokehubModelRepository().get_by_hubfile_id(hubfile.id).id == poke_model.id
    assert PokehubModelRepository().count_pokehub_models() == 1
    assert PokehubDatasetRepository().count_pokehub_datasets() == 1


def test_uvl_and_pokehub_datasets_coexist_polymorphically(test_app, clean_database):
    user = UserRepository().create(email="coexist@example.com", password="pw-123456")
    uvl_meta = DSMetaDataRepository().create(
        title="UVL Dataset", description="d", publication_type=PublicationType.BOOK
    )
    poke_meta = DSMetaDataRepository().create(
        title="Pokéhub Dataset", description="d", publication_type=PublicationType.BOOK
    )

    DataSetRepository().create(user_id=user.id, ds_meta_data_id=uvl_meta.id)
    PokehubDatasetRepository().create(user_id=user.id, ds_meta_data_id=poke_meta.id, dataset_kind="pokehub")

    db.session.expire_all()

    all_datasets = DataSet.query.order_by(DataSet.id.asc()).all()
    assert len(all_datasets) == 2
    assert isinstance(all_datasets[0], UVLDataset)
    assert not isinstance(all_datasets[0], PokehubDataset)
    assert all_datasets[0].dataset_kind == "uvl"
    assert isinstance(all_datasets[1], PokehubDataset)
    assert all_datasets[1].dataset_kind == "pokehub"


def _load_pokehub_migration():
    path = (
        Path(__file__).resolve().parents[4] / "migrations" / "versions" / "d4e5f6a7b8c9_add_pokehub_dataset_support.py"
    )
    spec = importlib.util.spec_from_file_location("d4e5f6a7b8c9_add_pokehub_dataset_support", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pokehub_migration_upgrade_and_downgrade_roundtrip(test_app, clean_database):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect

    migration = _load_pokehub_migration()

    with db.engine.begin() as connection:
        operations = Operations(MigrationContext.configure(connection))
        with patch.object(migration, "op", operations):
            # create_all() already created the head schema; test downgrade then upgrade back to head.
            assert "pokehub_model" in inspect(connection).get_table_names()

            migration.downgrade()
            assert "pokehub_model" not in inspect(connection).get_table_names()
            ds_cols = [c["name"] for c in inspect(connection).get_columns("datasets")]
            assert "dataset_kind" not in ds_cols

            migration.upgrade()
            assert "pokehub_model" in inspect(connection).get_table_names()
            ds_cols_after = [c["name"] for c in inspect(connection).get_columns("datasets")]
            assert "dataset_kind" in ds_cols_after
