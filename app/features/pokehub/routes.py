import logging
import shutil

from flask import jsonify, render_template, request
from flask_login import current_user, login_required

from app.features.dataset.services import (
    AuthorService,
    DataSetService,
    DSMetaDataService,
    LocalDatasetService,
)
from app.features.elasticsearch.services import IndexingService
from app.features.elasticsearch.utils import index_dataset, index_hubfile
from app.features.featuremodel.services import FeatureModelService
from app.features.hubfile.services import HubfileService
from app.features.pokehub import pokehub_bp
from app.features.pokehub.forms import PokehubDatasetForm
from app.features.pokehub.services import PokehubService
from app.features.pokehub.validators import PokehubValidationError, validate_pokehub_json
from app.features.zenodo.services import ZenodoDatasetService, ZenodoService

logger = logging.getLogger(__name__)

dataset_service = DataSetService()
author_service = AuthorService()
dsmetadata_service = DSMetaDataService()
zenodo_service = ZenodoService()
hubfile_service = HubfileService()
pokehub_service = PokehubService()


@pokehub_bp.route("/pokehub/upload", methods=["GET", "POST"])
@login_required
def create_pokehub_dataset():
    form = PokehubDatasetForm()

    if request.method == "POST":
        dataset_type = request.form.get("dataset_type", "draft")

        local_service = LocalDatasetService(
            dsmetadata_service,
            dataset_service,
            author_service,
            FeatureModelService(),
            logger,
            pokehub_service=pokehub_service,
        )
        try:
            dataset, ds_meta, created_models, ingest_result = local_service.create_local_dataset(
                request.form, current_user, dataset_kind="pokehub"
            )
        except Exception as exc:
            return jsonify({"error": f"Error creating dataset: {str(exc)}"}), 400

        def _serialize_paths(obj):
            if isinstance(obj, dict):
                return {k: _serialize_paths(v) for k, v in obj.items()}
            if isinstance(obj, list):
                return [_serialize_paths(v) for v in obj]
            if hasattr(obj, "__fspath__"):
                return str(obj)
            return obj

        ingest_summary = _serialize_paths(ingest_result.to_dict())

        if dataset_type == "draft":
            shutil.rmtree(current_user.temp_folder(), ignore_errors=True)
            return (
                jsonify(
                    {
                        "message": "Dataset created locally (draft).",
                        "dataset_id": dataset.id,
                        **ingest_summary,
                    }
                ),
                200,
            )

        if dataset_type in {"zenodo", "zenodo_anonymous"}:
            zenodo_service_facade = ZenodoDatasetService(zenodo_service, dataset_service, logger)
            try:
                doi = zenodo_service_facade.upload_to_zenodo(dataset, ds_meta, dataset_type, current_user)
            except Exception as exc:
                return (
                    jsonify(
                        {
                            "error": (
                                f"Dataset created locally (ID: {dataset.id}), " f"but Zenodo upload failed: {exc}"
                            ),
                            "dataset_id": dataset.id,
                            **ingest_summary,
                        }
                    ),
                    200,
                )

            indexing_service = IndexingService(index_dataset, index_hubfile, logger)
            try:
                dataset = dataset_service.get_by_id(dataset.id)
                indexing_service.index_dataset_and_hubfiles(dataset, created_models)
            except Exception as exc:
                logger.warning(f"[POKEHUB UPLOAD] Dataset {dataset.id} uploaded, but indexing failed: {exc}")

            return (
                jsonify(
                    {
                        "message": "Dataset created and uploaded to Zenodo.",
                        "dataset_id": dataset.id,
                        "doi": doi,
                        **ingest_summary,
                    }
                ),
                200,
            )

        return jsonify({"error": f"Invalid dataset_type: {dataset_type}"}), 400

    hubfile_service.clear_temp()
    return render_template(
        "pokehub/upload_dataset.html",
        form=form,
        dataset_kind="pokehub",
        accepted_files=".json,.zip",
        upload_step_title="Upload Pokéhub JSON files",
        upload_step_hint=(
            "Attach .json Pokémon team files, or a .zip containing folders â€” "
            "the folder structure inside the zip is kept in your dataset."
        ),
        upload_file_label="JSON team file",
        upload_file_ext=".json",
        github_path_placeholder="teams/team1.json or teams/ (optional — leave empty for entire repo)",
        preloaded_temp_files=[],
    )


@pokehub_bp.route("/pokehub/check_json", methods=["POST"])
def check_json():
    """Validate a Pokémon team JSON file or raw JSON body against the Pokéhub schema."""
    uploaded_file = request.files.get("file")
    try:
        if uploaded_file:
            parsed = validate_pokehub_json(uploaded_file.read())
        elif request.is_json:
            parsed = validate_pokehub_json(request.get_json(silent=True))
        else:
            parsed = validate_pokehub_json(request.get_data())
    except PokehubValidationError as exc:
        return jsonify({"valid": False, "error": str(exc)}), 400

    return (
        jsonify(
            {
                "valid": True,
                "message": "Valid Pokéhub JSON team",
                "pokemon_count": len(parsed.get("equipo", [])),
                "tags": parsed.get("tags", {}),
            }
        ),
        200,
    )
