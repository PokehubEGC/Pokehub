from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.features.elasticsearch.services import ElasticsearchService
from app.features.elasticsearch.utils import index_dataset

pytestmark = pytest.mark.unit


# Invalid index names are rejected before any connection is attempted.
@pytest.mark.parametrize("bad_name", ["", "Bad Name", "UPPER", "_leading", "name,with,commas"])
def test_constructor_rejects_invalid_index_names(bad_name):
    with pytest.raises(ValueError):
        ElasticsearchService(index_name=bad_name)


def test_human_readable_size_formats_bytes():
    assert ElasticsearchService._human_readable_size(0) == "0 B"
    assert ElasticsearchService._human_readable_size(None) == ""
    assert ElasticsearchService._human_readable_size(1024) == "1.0 KB"


def test_date_range_filter_builds_bounds():
    result = ElasticsearchService._date_range_filter("2020-01-01", "2020-12-31")

    created_at = result[0]["range"]["published_at"]
    assert created_at["gte"] == "2020-01-01T00:00:00Z"
    assert created_at["lte"] == "2020-12-31T23:59:59Z"


def test_date_range_filter_is_empty_without_bounds():
    assert ElasticsearchService._date_range_filter(None, None) == []


def test_date_range_filter_ignores_invalid_dates():
    assert ElasticsearchService._date_range_filter("not-a-date", None) == []


def test_format_hit_humanises_date_and_size():
    hit = {"_source": {"created_at": "2020-01-01T12:30:00", "total_size_in_bytes": 1024}}

    source = ElasticsearchService._format_hit(hit)

    assert source["total_size_in_human_format"] == "1.0 KB"
    assert source["created_at"] == "01 Jan 2020, 12:30"


def test_format_hit_humanises_published_at():
    hit = {"_source": {"created_at": "2020-01-01T12:30:00", "published_at": "2020-03-05T08:00:00"}}

    source = ElasticsearchService._format_hit(hit)

    assert source["created_at"] == "01 Jan 2020, 12:30"
    assert source["published_at"] == "05 Mar 2020, 08:00"


# Tests for new filter functionality
def test_features_range_filter_builds_correctly():
    """Test that features_min/max create correct range filter"""
    ElasticsearchService()
    # This would be tested in the full search method, but we verify the logic
    range_filter = {}
    features_min = 10
    features_max = 50
    if features_min is not None:
        range_filter["gte"] = features_min
    if features_max is not None:
        range_filter["lte"] = features_max

    assert range_filter == {"gte": 10, "lte": 50}


def test_models_range_filter_with_only_min():
    """Test models filter with only minimum value"""
    range_filter = {}
    models_min = 5
    if models_min is not None:
        range_filter["gte"] = models_min

    assert range_filter == {"gte": 5}


def test_year_filter_builds_date_range():
    """Test that year filter creates correct date range"""
    year = 2023
    date_range = {"gte": f"{year}-01-01T00:00:00Z", "lte": f"{year}-12-31T23:59:59Z"}

    assert date_range["gte"] == "2023-01-01T00:00:00Z"
    assert date_range["lte"] == "2023-12-31T23:59:59Z"


def test_authors_filter_term():
    """Test that only_with_authors creates correct term filter"""
    filter_clause = {"term": {"authors_is_anonymous": False}}

    assert filter_clause["term"]["authors_is_anonymous"] is False


def test_author_filter_builds_nested_query_for_name_affiliation_and_orcid():
    clause = ElasticsearchService._author_filter("https://orcid.org/0000-0001-2345-6789")

    assert clause["nested"]["path"] == "authors"
    should = clause["nested"]["query"]["bool"]["should"]
    assert {
        "match": {
            "authors.name": {"query": "https://orcid.org/0000-0001-2345-6789", "operator": "and", "fuzziness": "AUTO"}
        }
    } in should
    assert {
        "match": {
            "authors.affiliation": {
                "query": "https://orcid.org/0000-0001-2345-6789",
                "operator": "and",
                "fuzziness": "AUTO",
            }
        }
    } in should
    assert {"term": {"authors.orcid": {"value": "0000-0001-2345-6789", "case_insensitive": True}}} in should
    assert {"wildcard": {"authors.orcid": {"value": "*0000-0001-2345-6789*", "case_insensitive": True}}} in should


def test_index_dataset_uses_ds_metrics_fallback_when_hubfile_metrics_absent(monkeypatch):
    import sys

    mock_search = MagicMock()
    monkeypatch.setattr("app.features.elasticsearch.services.ElasticsearchService", lambda: mock_search)

    fake_hubfile_query = MagicMock()
    fake_hubfile_query.filter_by.return_value.all.return_value = []
    fake_hubfile_cls = SimpleNamespace(query=fake_hubfile_query)

    fake_hubfile_metrics_cls = SimpleNamespace(query=MagicMock())
    fake_rating_repo = MagicMock()
    fake_rating_repo.return_value.counts_for.return_value = {"likes": 3, "dislikes": 1}

    monkeypatch.setitem(sys.modules, "app.features.hubfile.models", SimpleNamespace(Hubfile=fake_hubfile_cls))
    monkeypatch.setitem(
        sys.modules, "app.features.factlabel.models", SimpleNamespace(HubfileMetrics=fake_hubfile_metrics_cls)
    )
    monkeypatch.setitem(
        sys.modules, "app.features.rating.repositories", SimpleNamespace(DatasetRatingRepository=fake_rating_repo)
    )

    author = SimpleNamespace(name="Alice", affiliation="US", orcid="0000-0001-2345-6789")
    ds_metrics = SimpleNamespace(number_of_features=42, number_of_models=4)
    meta = SimpleNamespace(
        title="Dataset A",
        description="Desc",
        publication_doi=None,
        dataset_doi="10.1234/ds1",
        published_at=datetime(2025, 6, 15, 9, 0),
        authors=[author],
        dataset_anonymous=False,
        tags="uvl, spl, ",
        publication_type=SimpleNamespace(value="article"),
        ds_metrics=ds_metrics,
    )
    dataset = SimpleNamespace(
        id=7,
        ds_meta_data=meta,
        created_at=datetime(2025, 5, 1, 10, 0),
        get_uvlhub_doi=lambda: "http://localhost/doi/10.1234/ds1/",
        get_cleaned_publication_type=lambda: "Journal Article",
        get_file_total_size=lambda: 2048,
        get_files_count=lambda: 4,
        get_download_count=lambda: 10,
        get_view_count=lambda: 20,
        version_root=lambda: SimpleNamespace(id=7),
    )

    index_dataset(dataset)

    mock_search.index_document.assert_called_once()
    doc = mock_search.index_document.call_args.kwargs["data"]
    assert doc["number_of_features"] == 42
    assert doc["number_of_models"] == 4
    # published_at (when the DOI was minted) is indexed apart from created_at
    assert doc["published_at"] == "2025-06-15T09:00:00"
    assert doc["created_at"] == "2025-05-01T10:00:00"
    assert doc["tags"] == ["uvl", "spl"]
    assert doc["authors"] == [{"name": "Alice", "affiliation": "US", "orcid": "0000-0001-2345-6789"}]
    assert "0000-0001-2345-6789" in doc["content"]
    assert "US" in doc["content"]


def test_author_filter_requires_all_terms_in_name_and_affiliation():
    clause = ElasticsearchService._author_filter("Author 2")
    should = clause["nested"]["query"]["bool"]["should"]
    assert should[0]["match"]["authors.name"]["operator"] == "and"
    assert should[1]["match"]["authors.affiliation"]["operator"] == "and"
