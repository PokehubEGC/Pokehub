import json
import logging
import os
import shutil

from splent_framework.services.BaseService import BaseService

from app import db
from app.features.dataset.models import DSMetrics
from app.features.hubfile.services import HubfileService
from app.features.pokehub.models import PokehubDataset, PokehubModel
from app.features.pokehub.repositories import PokehubDatasetRepository, PokehubModelRepository
from app.features.pokehub.validators import validate_pokehub_json

logger = logging.getLogger(__name__)


class PokehubService(BaseService):
    def __init__(self):
        super().__init__(PokehubModelRepository())
        self.dataset_repository = PokehubDatasetRepository()
        self.hubfile_service = HubfileService()

    def count_pokehub_models(self) -> int:
        return self.repository.count_pokehub_models()

    def validate_json_file(self, filepath: str) -> dict:
        """Read and validate a Pokémon team JSON file from disk."""
        with open(filepath, "rb") as f:
            raw = f.read()
        return validate_pokehub_json(raw)

    def create_from_json_files(self, dataset: PokehubDataset, base_dir: str = None) -> list[PokehubModel]:
        """Validate and ingest every .json file found under ``base_dir`` into ``dataset``."""
        user = dataset.user
        source_dir = base_dir or user.temp_folder()

        # 1. Pre-validate every staged JSON file before moving or creating DB rows.
        staged_files: list[tuple[str, str, str, dict]] = []
        for subdir, _, files in os.walk(source_dir):
            rel_dir = os.path.relpath(subdir, source_dir)
            rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")

            for filename in sorted(files):
                if not filename.lower().endswith(".json"):
                    continue
                src_path = os.path.join(subdir, filename)
                parsed = self.validate_json_file(src_path)
                staged_files.append((src_path, rel_dir, filename, parsed))

        if not staged_files:
            raise ValueError("No .json files were found to create the Pokéhub dataset.")

        working_dir = os.getenv("WORKING_DIR", "")
        dest_dir = os.path.join(working_dir, "uploads", f"user_{user.id}", f"dataset_{dataset.id}", "json")
        os.makedirs(dest_dir, exist_ok=True)

        created_models: list[PokehubModel] = []
        total_pokemon = 0

        for src_path, rel_dir, filename, parsed in staged_files:
            dest_folder = os.path.join(dest_dir, *rel_dir.split("/")) if rel_dir else dest_dir
            os.makedirs(dest_folder, exist_ok=True)
            dest_path = os.path.join(dest_folder, filename)
            shutil.move(src_path, dest_path)

            hubfile = self.hubfile_service.create_from_file(
                None,
                dataset.id,
                dest_path,
                directory_path=rel_dir,
            )
            db.session.flush()

            tags = parsed["tags"]
            equipo = parsed["equipo"]
            pokemon_count = len(equipo)
            total_pokemon += pokemon_count

            pokehub_model = self.repository.create(
                commit=False,
                dataset_id=dataset.id,
                hubfile_id=hubfile.id,
                reglamento=tags["reglamento"].strip(),
                generacion=tags.get("generacion"),
                monotype=bool(tags["monotype"]),
                modalidad=tags["modalidad"].strip(),
                pokemon_count=pokemon_count,
            )
            created_models.append(pokehub_model)

        self._update_dataset_metrics(dataset, len(created_models), total_pokemon)
        self.repository.session.commit()
        logger.info(f"[POKEHUB] {len(created_models)} team models created for dataset {dataset.id}")
        return created_models

    def update_model_from_file(self, dataset: PokehubDataset, hubfile, filepath: str) -> PokehubModel:
        """Update the PokehubModel and dataset metrics after replacing a draft JSON file."""
        parsed = self.validate_json_file(filepath)
        tags = parsed["tags"]
        pokemon_count = len(parsed["equipo"])

        model = self.repository.get_by_hubfile_id(hubfile.id)
        if model is None:
            model = self.repository.create(
                commit=False,
                dataset_id=dataset.id,
                hubfile_id=hubfile.id,
                reglamento=tags["reglamento"].strip(),
                generacion=tags.get("generacion"),
                monotype=bool(tags["monotype"]),
                modalidad=tags["modalidad"].strip(),
                pokemon_count=pokemon_count,
            )
        else:
            model.reglamento = tags["reglamento"].strip()
            model.generacion = tags.get("generacion")
            model.monotype = bool(tags["monotype"])
            model.modalidad = tags["modalidad"].strip()
            model.pokemon_count = pokemon_count

        db.session.flush()
        all_models = PokehubModel.query.filter_by(dataset_id=dataset.id).all()
        total_pokemon = sum(m.pokemon_count for m in all_models)
        self._update_dataset_metrics(dataset, len(all_models), total_pokemon)
        self.repository.session.commit()
        return model

    @staticmethod
    def _update_dataset_metrics(dataset: PokehubDataset, models_count: int, total_pokemon: int) -> None:
        meta = dataset.ds_meta_data
        if meta is None:
            return
        if meta.ds_metrics is None:
            metrics = DSMetrics(number_of_models=models_count, number_of_features=total_pokemon)
            db.session.add(metrics)
            meta.ds_metrics = metrics
        else:
            meta.ds_metrics.number_of_models = models_count
            meta.ds_metrics.number_of_features = total_pokemon

    @staticmethod
    def parse_hubfile_json(hubfile) -> dict | None:
        """Read and parse a JSON hubfile from disk for workbench rendering."""
        path = hubfile.get_full_path()
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            return None
