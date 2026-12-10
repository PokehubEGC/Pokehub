import logging

logger = logging.getLogger(__name__)


def init_search_index():
    try:
        from app.features.elasticsearch.services import ElasticsearchService

        search = ElasticsearchService()

        search.create_index_if_not_exists()
    except Exception as e:
        logger.exception("init_search_index failed: %s", e)
        raise


def index_dataset(dataset):

    from app.features.elasticsearch.services import ElasticsearchService
    from app.features.factlabel.models import HubfileMetrics

    search = ElasticsearchService()

    if not dataset.ds_meta_data.dataset_doi:
        logger.info("[SKIP] Dataset %s has no dataset_doi. Skipping indexing.", dataset.id)
        return

    authors_text = (
        " ".join(
            part
            for a in dataset.ds_meta_data.authors
            for part in (a.name, getattr(a, "affiliation", None), getattr(a, "orcid", None))
            if part
        )
        if not dataset.ds_meta_data.dataset_anonymous
        else ""
    )
    content = (
        f"{dataset.ds_meta_data.title} "
        f"{dataset.ds_meta_data.description} "
        f"{dataset.ds_meta_data.publication_doi} "
        f"{authors_text} "
    )

    # Compute total features across hubfiles, falling back to DSMetrics if needed
    from app.features.hubfile.models import Hubfile

    total_features = 0
    metrics_complete = True
    hubfiles = Hubfile.query.filter_by(dataset_id=dataset.id).all()
    for hubfile in hubfiles:
        hubfile_metrics = HubfileMetrics.query.filter_by(hubfile_id=hubfile.id).first()
        if hubfile_metrics and hubfile_metrics.features is not None:
            total_features += hubfile_metrics.features
        else:
            pokehub_model = getattr(hubfile, "pokehub_model", None)
            if pokehub_model and pokehub_model.pokemon_count:
                total_features += pokehub_model.pokemon_count
            else:
                metrics_complete = False

    if total_features == 0 and dataset.ds_meta_data.ds_metrics and dataset.ds_meta_data.ds_metrics.number_of_features:
        total_features = dataset.ds_meta_data.ds_metrics.number_of_features

    # DSMetrics holds the dataset-level aggregate. When some (or all) models have
    # no metrics the per-model sum undercounts, so the aggregate takes over if larger.
    ds_metrics = getattr(dataset.ds_meta_data, "ds_metrics", None)
    if ds_metrics and ds_metrics.number_of_features is not None:
        if total_features == 0 or not metrics_complete:
            total_features = max(total_features, ds_metrics.number_of_features)

    number_of_models = len(hubfiles)
    if ds_metrics and ds_metrics.number_of_models is not None:
        if number_of_models == 0 or not metrics_complete:
            number_of_models = max(number_of_models, ds_metrics.number_of_models)

    # like/dislike counts, aggregated over the whole version lineage.
    from app.features.rating.repositories import DatasetRatingRepository

    rating_counts = DatasetRatingRepository().counts_for(dataset.version_root().id)

    download_count = dataset.get_download_count()
    view_count = dataset.get_view_count()

    doc = {
        "type": "dataset",
        "id": dataset.id,
        "dataset_id": dataset.id,
        "dataset_kind": getattr(dataset, "dataset_kind", "uvl") or "uvl",
        "title": dataset.ds_meta_data.title,
        "description": dataset.ds_meta_data.description,
        "publication_doi": dataset.ds_meta_data.publication_doi,
        "dataset_doi": dataset.ds_meta_data.dataset_doi,
        "url": dataset.get_uvlhub_doi(),
        "authors": (
            [
                {
                    "name": a.name,
                    "affiliation": getattr(a, "affiliation", None),
                    "orcid": getattr(a, "orcid", None),
                }
                for a in dataset.ds_meta_data.authors
            ]
            if not dataset.ds_meta_data.dataset_anonymous
            else []
        ),
        "authors_is_anonymous": dataset.ds_meta_data.dataset_anonymous,
        "tags": (
            [t.strip() for t in dataset.ds_meta_data.tags.split(",") if t.strip()] if dataset.ds_meta_data.tags else []
        ),
        "publication_type": (
            dataset.ds_meta_data.publication_type.value if dataset.ds_meta_data.publication_type else None
        ),
        "publication_type_label": dataset.get_cleaned_publication_type(),
        "content": content,
        "created_at": dataset.created_at.isoformat(),
        "published_at": (dataset.ds_meta_data.published_at or dataset.created_at).isoformat(),
        "total_size_in_bytes": dataset.get_file_total_size(),
        "files_count": dataset.get_files_count(),
        "number_of_features": total_features,  # Suma de features/pokémon de todos los hubfiles
        "number_of_models": number_of_models,  # Cantidad de hubfiles/modelos
        "likes": rating_counts["likes"],
        "dislikes": rating_counts["dislikes"],
        "net_likes": rating_counts["likes"] - rating_counts["dislikes"],
        "download_count": download_count,
        "downloads": download_count,
        "view_count": view_count,
        "views": view_count,
    }

    search.index_document(doc_id=f"dataset-{dataset.id}", data=doc)

    logger.info(f"[SEARCH] Dataset {dataset.id} indexed with DOI: {dataset.ds_meta_data.dataset_doi}")


def update_dataset_metrics(dataset):
    """Synchronize download and view counters to Elasticsearch for a dataset."""
    if not dataset or not getattr(dataset, "ds_meta_data", None) or not dataset.ds_meta_data.dataset_doi:
        return

    from app.features.elasticsearch.services import ElasticsearchService

    search = ElasticsearchService()
    doc_id = f"dataset-{dataset.id}"
    dl = dataset.get_download_count()
    vw = dataset.get_view_count()
    try:
        search.es.update(
            index=search.index_name,
            id=doc_id,
            doc={
                "download_count": dl,
                "downloads": dl,
                "view_count": vw,
                "views": vw,
            },
            refresh=True,
        )
        logger.info("[SEARCH] Updated metrics for dataset %s (downloads=%s, views=%s)", dataset.id, dl, vw)
    except Exception:
        # Fall back to full indexing if the document is not yet in ES or update failed
        try:
            index_dataset(dataset)
        except Exception as exc:
            logger.warning("Could not sync Elasticsearch metrics for dataset %s: %s", getattr(dataset, "id", None), exc)


def index_hubfile(hubfile):

    from app.features.elasticsearch.services import ElasticsearchService
    from app.features.factlabel.models import HubfileMetrics

    search = ElasticsearchService()

    dataset = hubfile.dataset or (hubfile.feature_model.dataset if hubfile.feature_model else None)

    if not dataset or not dataset.ds_meta_data.dataset_doi:
        logger.info("[SKIP] Hubfile %s skipped (no dataset or dataset has no DOI).", hubfile.id)
        return

    # Obtener número de features del hubfile desde HubfileMetrics o PokehubModel
    hubfile_metrics = HubfileMetrics.query.filter_by(hubfile_id=hubfile.id).first()
    pokehub_model = getattr(hubfile, "pokehub_model", None)
    if hubfile_metrics and hubfile_metrics.features is not None:
        number_of_features = hubfile_metrics.features
    elif pokehub_model and pokehub_model.pokemon_count:
        number_of_features = pokehub_model.pokemon_count
    else:
        number_of_features = 0

    file_type_label = (
        dataset.file_type_label()
        if hasattr(dataset, "file_type_label")
        else ("JSON file" if hubfile.name.lower().endswith(".json") else "UVL file")
    )

    doc = {
        "type": "hubfile",
        "id": hubfile.id,
        "filename": hubfile.name,
        "content": hubfile.name,
        "feature_model_id": hubfile.feature_model_id,
        "dataset_id": dataset.id,
        "dataset_kind": getattr(dataset, "dataset_kind", "uvl") or "uvl",
        "file_type_label": file_type_label,
        "dataset_doi": dataset.get_uvlhub_doi(),
        "dataset_title": dataset.ds_meta_data.title,
        "checksum": hubfile.checksum,
        "url": hubfile.get_url(),
        "size_in_bytes": hubfile.size,
        "size_in_human_format": hubfile.get_formatted_size(),
        "number_of_features": number_of_features,
    }

    search.index_document(doc_id=f"hubfile-{hubfile.id}", data=doc)

    logger.info(f"[SEARCH] Hubfile {hubfile.id} indexed in dataset: {dataset.id}")


def reindex_all():
    from app.features.dataset.models import DataSet
    from app.features.hubfile.models import Hubfile

    datasets = DataSet.query.all()
    hubfiles = Hubfile.query.all()

    logger.info("[REINDEX] Reindexing %s datasets and %s hubfiles...", len(datasets), len(hubfiles))

    for dataset in datasets:
        index_dataset(dataset)

    for hubfile in hubfiles:
        index_hubfile(hubfile)

    logger.info("[REINDEX] Reindexing completed.")
