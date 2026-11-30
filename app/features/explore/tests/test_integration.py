import pytest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def mock_elasticsearch(mocker):
    """/api/v1/search talks to a real Elasticsearch cluster via ElasticsearchService,
    and CI has no Elasticsearch service configured. Mock the low-level client the
    same way app/features/elasticsearch/tests/test_search_filters.py does, so these
    tests exercise routing/parameter handling without a live cluster."""
    mock_es_class = mocker.patch("app.features.elasticsearch.services.Elasticsearch")
    mock_es = mocker.MagicMock()
    mock_es_class.return_value = mock_es
    mock_es.search.return_value = {"hits": {"hits": [], "total": {"value": 0}}}
    return mock_es


def test_explore_page_renders_all_filter_controls(test_client):
    response = test_client.get("/explore")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for element_id in (
        "search-query",
        "filter-publication-type",
        "filter-author",
        "filter-tags",
        "filter-date-from",
        "filter-date-to",
        "filter-features-min",
        "filter-features-max",
        "filter-models-min",
        "filter-models-max",
        "filter-year",
        "filter-only-authors",
        "filter-sorting",
        "clear-filters",
    ):
        assert element_id in html
    assert html.count('id="date-error"') == 1
    assert "js-tag-filter" in html


def test_api_search_with_author_filter(test_client, mock_elasticsearch):
    """Test /api/v1/search with author filter (name, affiliation or ORCID)"""
    response = test_client.get("/api/v1/search?author=0000-0002-1825-0097")
    assert response.status_code == 200
    body = mock_elasticsearch.search.call_args.kwargs["body"]
    filters = body["query"]["bool"]["filter"]
    assert any("nested" in f and f["nested"]["path"] == "authors" for f in filters)


def test_api_search_with_tags_filter(test_client, mock_elasticsearch):
    """Test /api/v1/search with multiple tags"""
    response = test_client.get("/api/v1/search?tags=uvl,automotive")
    assert response.status_code == 200
    body = mock_elasticsearch.search.call_args.kwargs["body"]
    filters = body["query"]["bool"]["filter"]
    assert {
        "bool": {
            "should": [
                {"term": {"tags.keyword": {"value": "uvl", "case_insensitive": True}}},
                {"term": {"tags.keyword": {"value": "automotive", "case_insensitive": True}}},
            ],
            "minimum_should_match": 1,
        }
    } in filters


def test_api_search_with_date_range_filter(test_client, mock_elasticsearch):
    """Test /api/v1/search with date_from and date_to parameters"""
    response = test_client.get("/api/v1/search?date_from=2024-01-01&date_to=2024-12-31")
    assert response.status_code == 200
    body = mock_elasticsearch.search.call_args.kwargs["body"]
    filters = body["query"]["bool"]["filter"]
    assert {"range": {"published_at": {"gte": "2024-01-01T00:00:00Z", "lte": "2024-12-31T23:59:59Z"}}} in filters


def test_api_search_with_features_filter(test_client):
    """Test /api/v1/search with features_min and features_max parameters"""
    response = test_client.get("/api/v1/search?features_min=5&features_max=50")
    assert response.status_code == 200
    data = response.get_json()
    assert "results" in data
    assert "total" in data
    assert "page" in data


def test_api_search_with_models_filter(test_client):
    """Test /api/v1/search with models_min and models_max parameters"""
    response = test_client.get("/api/v1/search?models_min=1&models_max=10")
    assert response.status_code == 200
    data = response.get_json()
    assert "results" in data


def test_api_search_with_year_filter(test_client):
    """Test /api/v1/search with year parameter"""
    response = test_client.get("/api/v1/search?year=2023")
    assert response.status_code == 200
    data = response.get_json()
    assert "results" in data


def test_api_search_with_only_authors_filter(test_client):
    """Test /api/v1/search with only_with_authors parameter"""
    response = test_client.get("/api/v1/search?only_with_authors=true")
    assert response.status_code == 200
    data = response.get_json()
    assert "results" in data


def test_api_search_with_multiple_filters(test_client, mock_elasticsearch):
    """Test /api/v1/search with multiple filters combined"""
    response = test_client.get(
        "/api/v1/search?q=spl&author=Alice&tags=uvl,iot&date_from=2023-01-01&date_to=2024-12-31"
        "&publication_type=article&features_min=5&features_max=50&models_min=1&models_max=5"
        "&year=2023&only_with_authors=true"
    )
    assert response.status_code == 200
    data = response.get_json()
    assert "results" in data
    assert "total" in data

    body = mock_elasticsearch.search.call_args.kwargs["body"]
    filters_str = str(body["query"]["bool"]["filter"])
    assert "authors" in filters_str
    assert "tags.keyword" in filters_str
    assert "published_at" in filters_str
    assert "publication_type.keyword" in filters_str
    assert "number_of_features" in filters_str
    assert "number_of_models" in filters_str
    assert "authors_is_anonymous" in filters_str


def test_api_search_with_large_ranges(test_client):
    """Test that search works with large range values"""
    response = test_client.get("/api/v1/search?features_min=1&features_max=10000")
    assert response.status_code == 200
    data = response.get_json()
    assert "results" in data
    assert isinstance(data["results"], list)


def test_api_search_response_structure(test_client):
    """Test that response has required structure"""
    response = test_client.get("/api/v1/search")
    assert response.status_code == 200
    data = response.get_json()
    assert "results" in data
    assert "total" in data
    assert "page" in data
    assert "size" in data


def test_api_search_with_query_and_filters(test_client):
    """Test /api/v1/search combining text query with filters"""
    response = test_client.get("/api/v1/search?q=dataset&features_min=1&features_max=100")
    assert response.status_code == 200
    data = response.get_json()
    assert "results" in data
