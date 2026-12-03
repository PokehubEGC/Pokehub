import json
import os
import shutil

from dotenv import load_dotenv
from splent_framework.seeders.BaseSeeder import BaseSeeder

from app.features.auth.models import User
from app.features.dataset.models import Author, DSMetaData, DSMetrics, PublicationType
from app.features.hubfile.models import Hubfile
from app.features.pokehub.models import PokehubDataset, PokehubModel


class PokehubSeeder(BaseSeeder):
    priority = 3  # Runs after AuthSeeder (1) and DataSetSeeder (2)

    def run(self):
        user1 = User.query.filter_by(email="user1@example.com").first()
        user2 = User.query.filter_by(email="user2@example.com").first()

        if not user1 or not user2:
            raise Exception("Users not found. Please seed users first.")

        ds_metrics = DSMetrics(number_of_models=2, number_of_features=4)
        seeded_ds_metrics = self.seed([ds_metrics])[0]

        ds_meta_data_list = [
            DSMetaData(
                deposition_id=101 + i,
                title=f"Pokéhub competitive team dataset {i + 1}",
                description=f"Sample Pokémon competitive team dataset {i + 1} in JSON format.",
                publication_type=PublicationType.DATA_MANAGEMENT_PLAN,
                publication_doi=f"https://www.doi.org/10.1234/pokehub_dataset{i + 1}",
                dataset_doi=f"10.1234/pokehub_dataset{i + 1}",
                tags="pokemon, vgc, competitive",
                ds_metrics_id=seeded_ds_metrics.id,
            )
            for i in range(2)
        ]
        seeded_ds_meta_data = self.seed(ds_meta_data_list)

        seeded_orcids = ("0000-0002-1825-0097", "0000-0001-5109-3700")
        authors = [
            Author(
                name=f"Pokéhub Trainer {i + 1}",
                affiliation="Pokémon League",
                orcid=seeded_orcids[i],
                ds_meta_data_id=seeded_ds_meta_data[i].id,
            )
            for i in range(2)
        ]
        self.seed(authors)

        datasets = [
            PokehubDataset(
                user_id=user1.id if i % 2 == 0 else user2.id,
                ds_meta_data_id=seeded_ds_meta_data[i].id,
                dataset_kind="pokehub",
                feature_model_count=2,
            )
            for i in range(2)
        ]
        seeded_datasets = self.seed(datasets)

        load_dotenv()
        working_dir = os.getenv("WORKING_DIR", "")
        src_folder = os.path.join(working_dir, "app", "features", "pokehub", "json_examples")

        for i in range(4):
            file_name = f"team{i + 1}.json"
            dataset = seeded_datasets[i // 2]
            user_id = dataset.user_id

            dest_folder = os.path.join(
                working_dir,
                "uploads",
                f"user_{user_id}",
                f"dataset_{dataset.id}",
                "json",
            )
            os.makedirs(dest_folder, exist_ok=True)
            src_path = os.path.join(src_folder, file_name)
            dest_path = os.path.join(dest_folder, file_name)

            shutil.copy(src_path, dest_path)

            with open(dest_path, "r", encoding="utf-8") as f:
                parsed = json.load(f)

            hubfile = Hubfile(
                name=file_name,
                checksum=f"pokehub_checksum_{i + 1}",
                size=os.path.getsize(dest_path),
                feature_model_id=None,
                dataset_id=dataset.id,
            )
            seeded_hubfile = self.seed([hubfile])[0]

            tags = parsed["tags"]
            pokehub_model = PokehubModel(
                dataset_id=dataset.id,
                hubfile_id=seeded_hubfile.id,
                reglamento=tags["reglamento"],
                generacion=tags.get("generacion"),
                monotype=bool(tags["monotype"]),
                modalidad=tags["modalidad"],
                pokemon_count=len(parsed["equipo"]),
            )
            self.seed([pokehub_model])
