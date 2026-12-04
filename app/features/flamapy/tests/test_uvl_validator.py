import pytest

from app.features.flamapy import uvl_validator

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "content",
    [
        "features\n    Root",
        "features\n    Root\n        optional\n            Child\nconstraints\n    Child\n    !Child\n",
        "features\n    Root {note 'imports'}\n// imports is a comment\n",
        "features\n    Root {cost 2}\nconstraints\n    Root.cost > 1\n",
    ],
)
def test_accepts_structurally_valid_uvl(tmp_path, content):
    path = tmp_path / "model.uvl"
    path.write_text(content, encoding="utf-8")

    assert uvl_validator.validate_uvl(path).accepted


@pytest.mark.parametrize(
    "content,code",
    [
        (b"features\n    @\n", "uvl_syntax"),
        (b"namespace only\n", "uvl_structure"),
        (b"features\n    Root\nconstraints\n    Missing\n", "uvl_structure"),
        (b"features\n    Root\nconstraints\n    Root.missing > 1\n", "uvl_structure"),
        (b"features\n    Root\n        optional\n            Root\n", "uvl_structure"),
        (b"features\n    \xff", "uvl_encoding"),
        (b"imports\n    missing as dep\nfeatures\n    Root\n", "uvl_imports_unsupported"),
    ],
)
def test_returns_structured_diagnostics(tmp_path, content, code):
    path = tmp_path / "model.uvl"
    path.write_bytes(content)
    result = uvl_validator.validate_uvl(path)
    assert not result.accepted
    assert result.diagnostics[0].code == code
    assert str(tmp_path) not in result.diagnostics[0].message
    if code in {"uvl_syntax", "uvl_imports_unsupported"} or b"Missing" in content:
        assert result.diagnostics[0].line is not None
        assert result.diagnostics[0].column is not None


def test_imports_are_blocked_before_flamapy_resolves_dependencies(tmp_path, monkeypatch):
    def fail(_reader):
        pytest.fail("Flamapy should not transform models with imports")

    monkeypatch.setattr(uvl_validator.UVLReader, "transform", fail)
    path = tmp_path / "model.uvl"
    path.write_text("imports\n    missing\nfeatures\n    Root\n", encoding="utf-8")

    assert uvl_validator.validate_uvl(path).diagnostics[0].code == "uvl_imports_unsupported"


def test_missing_uvl_reports_read_error(tmp_path):
    result = uvl_validator.validate_uvl(tmp_path / "missing.uvl")

    assert result.diagnostics[0].code == "uvl_read_error"


@pytest.mark.parametrize("error,code", [(NotImplementedError, "uvl_unsupported"), (RuntimeError, "uvl_internal_error")])
def test_transformation_failures_are_reported_without_internal_details(tmp_path, monkeypatch, error, code):
    path = tmp_path / "model.uvl"
    path.write_text("features\n    Root\n", encoding="utf-8")

    def fail(_reader):
        raise error(str(path))

    monkeypatch.setattr(uvl_validator.UVLReader, "transform", fail)
    result = uvl_validator.validate_uvl(path)
    assert result.diagnostics[0].code == code
    assert str(path) not in result.diagnostics[0].message


@pytest.mark.parametrize(
    "constraint", ["sum(cost) > 0", "avg(cost, Child) > 0", "len(Label) > 0", "floor(Amount) > 0", "Child.enabled"]
)
def test_accepts_well_typed_aggregate_arguments_and_boolean_attribute(tmp_path, constraint):
    path = tmp_path / "model.uvl"
    path.write_text(
        "features\n    Root\n        optional\n            Child {cost 2, enabled}\n"
        "            String Label\n            Real Amount\nconstraints\n    " + constraint + "\n",
        encoding="utf-8",
    )
    assert uvl_validator.validate_uvl(path).accepted


@pytest.mark.parametrize(
    "constraint",
    [
        "sum(Child) > 0",
        "sum(cost, Missing) > 0",
        "sum(cost, Label) > 0",
        "avg(enabled) > 0",
        "len(Amount) > 0",
        "ceil(Label) > 0",
    ],
)
def test_rejects_invalid_aggregate_arguments(tmp_path, constraint):
    path = tmp_path / "model.uvl"
    path.write_text(
        "features\n    Root\n        optional\n            Child {cost 2, enabled}\n"
        "            String Label\n            Real Amount\nconstraints\n    " + constraint + "\n",
        encoding="utf-8",
    )
    result = uvl_validator.validate_uvl(path)
    assert result.diagnostics[0].code == "uvl_structure"
    assert result.diagnostics[0].line == 8


@pytest.mark.parametrize(
    "declaration,accepted",
    [
        ("Child cardinality [1..3]", True),
        ("Child cardinality [1..*]", True),
        ("Child cardinality [3..1]", False),
        ("Child {cost 1, cost 2}", False),
        ("Child {nested {cost 1, cost 2}}", False),
        ("Child {cost 1, nested {cost 2}}", True),
    ],
)
def test_feature_cardinality_and_attribute_scopes(tmp_path, declaration, accepted):
    path = tmp_path / "model.uvl"
    path.write_text("features\n    Root\n        optional\n            " + declaration + "\n", encoding="utf-8")
    result = uvl_validator.validate_uvl(path)
    assert result.accepted is accepted
    if not accepted:
        assert result.diagnostics[0].code == "uvl_structure"
