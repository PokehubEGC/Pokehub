import io
import shutil
import stat
import struct
import tempfile
import zipfile
import zlib
from types import SimpleNamespace

import pytest

from app.features.flamapy.uvl_validator import validate_uvl
from app.features.hubfile.zip_processor import ZipBudget, ZipImportError, ZipLimits, open_zip, process_zip

pytestmark = pytest.mark.unit


def make_zip(entries, compression=zipfile.ZIP_DEFLATED):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=compression) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return stream


def test_local_path_preserves_folders_and_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    path = tmp_path / "source.zip"
    path.write_bytes(make_zip([("a/model.uvl", "A"), ("b/model.uvl", "B")]).getvalue())
    with open_zip(path, extensions={".uvl"}) as contents:
        assert {file.relative_path.as_posix(): file.local_path.read_text() for file in contents.candidates} == {
            "a/model.uvl": "A",
            "b/model.uvl": "B",
        }
        paths = [file.local_path for file in contents.candidates]
    assert all(not file.exists() for file in paths)
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("extension,expected", [("uvl", "model.UVL"), (".JSON", "team.json"), (".xml", None)])
def test_stream_selects_format_in_mixed_archive(extension, expected):
    stream = make_zip([("model.UVL", "uvl"), ("team.json", "{}"), ("readme", "text")])
    with open_zip(stream, extensions={extension}) as contents:
        assert [f.relative_path.as_posix() for f in contents.candidates] == ([expected] if expected else [])
        assert {f.original_path.as_posix() for f in contents.omitted} == {"model.UVL", "team.json", "readme"} - {
            expected
        }
        assert all(f.code == "extension_not_selected" for f in contents.omitted)
    assert not stream.closed


@pytest.mark.parametrize("strip_wrapper,folder", [(False, "repo/models"), (True, "models")])
def test_selects_folder_by_components(strip_wrapper, folder):
    stream = make_zip([("repo/models/a.uvl", "A"), ("repo/models_other/b.uvl", "B"), ("README", "text")])
    with open_zip(stream, extensions={".uvl"}, strip_wrapper=strip_wrapper, folder=folder) as contents:
        assert [c.relative_path.as_posix() for c in contents.candidates] == ["a.uvl"]
        assert [f.code for f in contents.omitted] == ["outside_selected_folder", "extension_not_selected"]


@pytest.mark.parametrize("strip_wrapper,path", [(False, "repo/models/a.uvl"), (True, "models/a.uvl")])
def test_wrapper_is_optional(strip_wrapper, path):
    with open_zip(make_zip([("repo/models/a.uvl", "A")]), extensions={".uvl"}, strip_wrapper=strip_wrapper) as files:
        assert files.candidates[0].relative_path.as_posix() == path


@pytest.mark.parametrize(
    "name",
    [
        "../aux.txt",
        "a/../aux.txt",
        "/tmp/file.txt",
        "C:/file.txt",
        "C:file.txt",
        r"folder\file.txt",
        r"\\server\share\file.txt",
        "a//b.txt",
        "nul.txt",
    ],
)
def test_unsafe_paths_are_rejected_even_for_unselected_files(name):
    # zipfile's writer normalizes Windows separators; preserve the on-disk fixture.
    normalized = name.replace("\\", "/")
    archive = io.BytesIO(make_zip([(normalized, "A")]).getvalue().replace(normalized.encode(), name.encode()))
    with pytest.raises(ZipImportError) as error, open_zip(archive, extensions={".uvl"}):
        pytest.fail("Unsafe inventory was accepted")
    assert error.value.code == "unsafe_path"


@pytest.mark.parametrize("file_type", [stat.S_IFLNK, stat.S_IFIFO, stat.S_IFCHR])
def test_special_members_are_rejected(file_type):
    entry = zipfile.ZipInfo("member.txt")
    entry.create_system = 3
    entry.external_attr = (file_type | 0o600) << 16
    with pytest.raises(ZipImportError) as error, open_zip(make_zip([(entry, "x")]), extensions={".uvl"}):
        pytest.fail("Special entry was accepted")
    assert error.value.code == "special_entry"


@pytest.mark.parametrize("names", [("a.uvl", "A.UVL"), ("a", "a/b.uvl"), ("a/", "a"), ("A/one", "a/two")])
def test_conflicting_paths_are_rejected(names):
    with (
        pytest.raises(ZipImportError) as error,
        open_zip(make_zip([(name, "" if name.endswith("/") else "A") for name in names]), extensions={".uvl"}),
    ):
        pytest.fail("Conflicting paths were accepted")
    assert error.value.code == "path_collision"


def test_duplicate_member_is_rejected():
    with pytest.warns(UserWarning, match="Duplicate"):
        archive = make_zip([("a.uvl", "A"), ("a.uvl", "B")])
    with pytest.raises(ZipImportError) as error, open_zip(archive, extensions={".uvl"}):
        pytest.fail("Duplicate path was accepted")
    assert error.value.code == "path_collision"


@pytest.mark.parametrize(
    "limits,code",
    [
        (ZipLimits(compressed_bytes=5), "compressed_size_limit"),
        (ZipLimits(expanded_bytes=3), "expanded_size_limit"),
        (ZipLimits(entries=1), "entry_limit"),
    ],
)
def test_limits_count_the_entire_inventory(limits, code):
    archive = make_zip([("folder/", ""), ("folder/omitted.txt", "1234")])
    with pytest.raises(ZipImportError) as error, open_zip(archive, limits=limits, extensions={".uvl"}):
        pytest.fail("Over-limit archive was accepted")
    assert error.value.code == code


def test_shared_budget_counts_declared_bytes_including_omissions():
    budget = ZipBudget(5)
    archive = make_zip([("a.uvl", "A"), ("readme", "12")])
    with open_zip(archive, extensions={".uvl"}, budget=budget):
        assert budget.remaining_bytes == 2
    with pytest.raises(ZipImportError) as error, open_zip(archive, extensions={".uvl"}, budget=budget):
        pytest.fail("Exceeded batch budget")
    assert error.value.code == "batch_size_limit"
    assert budget.remaining_bytes == 2


def test_nested_zip_is_omitted():
    nested = make_zip([("inner.uvl", "A")])
    outer = make_zip([("nested.zip", nested.getvalue()), ("outer.uvl", "B")])
    with open_zip(outer, extensions={".uvl"}) as contents:
        assert [f.relative_path.as_posix() for f in contents.candidates] == ["outer.uvl"]
        assert contents.omitted[0].original_path.name == "nested.zip"


@pytest.mark.parametrize("offset,value,code", [(8, 1, "encrypted_zip"), (10, 99, "unsupported_zip")])
def test_rejects_encrypted_flags_and_unsupported_methods(offset, value, code):
    data = bytearray(make_zip([("ignored.txt", "A")]).getvalue())
    central = data.index(zipfile.stringCentralDir)
    struct.pack_into("<H", data, central + offset, value)

    with pytest.raises(ZipImportError) as error, open_zip(io.BytesIO(data), extensions={".uvl"}):
        pytest.fail("Unsupported ZIP was accepted")
    assert error.value.code == code


def test_rejects_corrupt_zip():
    with pytest.raises(ZipImportError) as error, open_zip(io.BytesIO(b"corrupt"), extensions={".uvl"}):
        pytest.fail("Corrupt ZIP was accepted")
    assert error.value.code == "invalid_zip"


def test_crc_failure_cleans_previously_extracted_members(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    data = bytearray(make_zip([("a.uvl", "A"), ("b.uvl", "B")], zipfile.ZIP_STORED).getvalue())
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        offset = archive.getinfo("b.uvl").header_offset + 30 + len("b.uvl")
    data[offset] ^= 1
    budget = ZipBudget(3)
    with pytest.raises(ZipImportError) as error, open_zip(io.BytesIO(data), extensions={".uvl"}, budget=budget):
        pytest.fail("Bad CRC was accepted")
    assert error.value.code == "invalid_zip"
    assert budget.remaining_bytes == 1
    assert list(tmp_path.iterdir()) == []
    with open_zip(make_zip([("next.uvl", "C")]), extensions={".uvl"}, budget=budget):
        assert budget.remaining_bytes == 0


def test_cleans_up_if_consumer_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with pytest.raises(RuntimeError, match="consumer"):
        with open_zip(make_zip([("a.uvl", "A")]), extensions={".uvl"}):
            raise RuntimeError("consumer")
    assert list(tmp_path.iterdir()) == []


def test_rejects_selected_payload_larger_than_declared():
    data = bytearray(make_zip([("model.uvl", "AB")]).getvalue())
    central = data.index(zipfile.stringCentralDir)
    struct.pack_into("<I", data, central + 16, zlib.crc32(b"A"))
    struct.pack_into("<I", data, central + 24, 1)
    struct.pack_into("<I", data, 14, zlib.crc32(b"A"))
    struct.pack_into("<I", data, 22, 1)
    with pytest.raises(ZipImportError) as error, open_zip(io.BytesIO(data), extensions={".uvl"}):
        pytest.fail("Output beyond the declared size was accepted")
    assert error.value.code == "invalid_zip"


def test_limit_counts_actual_entries_before_constructing_zipfile(monkeypatch):
    data = bytearray(make_zip([("a.uvl", "A"), ("b.uvl", "B")]).getvalue())
    eocd = data.rindex(zipfile.stringEndArchive)
    struct.pack_into("<HH", data, eocd + 8, 1, 1)

    def unexpected(*args, **kwargs):
        pytest.fail("ZipFile was invoked before enforcing the actual entry quota")

    monkeypatch.setattr(zipfile, "ZipFile", unexpected)
    budget = ZipBudget(10)
    with (
        pytest.raises(ZipImportError) as error,
        open_zip(io.BytesIO(data), extensions={".uvl"}, limits=ZipLimits(entries=1), budget=budget),
    ):
        pytest.fail("Inventory exceeded the entry quota")
    assert error.value.code == "entry_limit"
    assert budget.remaining_bytes == 10


def test_local_sizes_are_checked_before_reserving_even_for_omitted_members():
    data = bytearray(make_zip([("readme.txt", "AB")]).getvalue())
    struct.pack_into("<I", data, 22, 1)
    budget = ZipBudget(10)
    with pytest.raises(ZipImportError) as error, open_zip(io.BytesIO(data), extensions={".uvl"}, budget=budget):
        pytest.fail("Inconsistent local size was accepted")
    assert error.value.code == "invalid_zip"
    assert budget.remaining_bytes == 10


def test_rejects_deflate_without_end_of_stream(monkeypatch):
    class IncompleteDeflate:
        def __init__(self):
            self.encoder = zlib.compressobj(wbits=-zlib.MAX_WBITS)

        def compress(self, data):
            return self.encoder.compress(data)

        def flush(self):
            return self.encoder.flush(zlib.Z_SYNC_FLUSH)

    with monkeypatch.context() as patch:
        patch.setattr(zipfile, "_get_compressor", lambda *args: IncompleteDeflate())
        archive = make_zip([("model.uvl", "AB")])
    budget = ZipBudget(10)
    with pytest.raises(ZipImportError) as error, open_zip(archive, extensions={".uvl"}, budget=budget):
        pytest.fail("Deflate data without an end marker was accepted")
    assert error.value.code == "invalid_zip"
    assert budget.remaining_bytes == 8


@pytest.mark.parametrize("zip64", [False, True])
def test_valid_data_descriptor(zip64):
    class WriteOnlyStream(io.BytesIO):
        def seek(self, *args):
            raise OSError("Unseekable ZIP output")

    stream = WriteOnlyStream()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        with archive.open("model.uvl", "w", force_zip64=zip64) as member:
            member.write(b"content")
    raw = stream.getvalue()
    with open_zip(io.BytesIO(raw), extensions={".uvl"}) as contents:
        assert contents.candidates[0].local_path.read_bytes() == b"content"
    damaged = bytearray(raw)
    descriptor = damaged.index(b"PK\x07\x08")
    damaged[descriptor + 4] ^= 1
    with pytest.raises(ZipImportError) as error, open_zip(io.BytesIO(damaged), extensions={".uvl"}):
        pytest.fail("Inconsistent descriptor was accepted")
    assert error.value.code == "invalid_zip"


def test_stored_archive_extracts_only_selected_members():
    stream = make_zip([("models/a.uvl", "A"), ("models/extra.json", "{}"), ("readme", "R")], zipfile.ZIP_STORED)
    with open_zip(stream, extensions={".uvl"}) as result:
        candidate = result.candidates[0]
        root = candidate.local_path.parent.parent
        assert [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()] == ["models/a.uvl"]
        assert candidate.local_path.read_bytes() == b"A"


def test_process_zip_retains_accepted_and_diagnostics_during_consumption(tmp_path):
    entries = [(f"{i}.uvl", "features\n    Root") for i in range(3)]
    stream = make_zip(entries + [("invalid.uvl", "features\n    @"), ("readme", "text"), ("team.json", "{}")])
    consumer = tmp_path / "consumer"
    consumer.mkdir()
    with process_zip(stream, extensions={".uvl"}, validator=validate_uvl) as result:
        assert len(result.accepted) == 3
        assert len(result.rejected) == 1
        failure = result.rejected[0]
        assert failure.relative_path.as_posix() == failure.original_path.as_posix() == "invalid.uvl"
        assert failure.diagnostics[0].code == "uvl_syntax"
        assert {file.original_path.name for file in result.omitted} == {"readme", "team.json"}
        extracted = [file.local_path for file in result.accepted]
        for file in result.accepted:
            shutil.copyfile(file.local_path, consumer / file.relative_path)
    assert all(not path.exists() for path in extracted)
    assert sorted(path.name for path in consumer.iterdir()) == ["0.uvl", "1.uvl", "2.uvl"]


@pytest.mark.parametrize("accepted", [False, True])
def test_process_zip_supports_another_validator(accepted):
    diagnostic = SimpleNamespace(code="invalid_json", message="Invalid JSON.")

    def validate(path):
        assert path.read_text() == "{}"
        return SimpleNamespace(accepted=accepted, diagnostics=() if accepted else (diagnostic,))

    source = make_zip([("repo/teams/team.JSON", "{}"), ("repo/other/other.json", "{}"), ("repo/readme", "R")])
    with process_zip(source, extensions={".json"}, folder="teams", strip_wrapper=True, validator=validate) as result:
        assert len(result.accepted) == int(accepted)
        assert len(result.rejected) == int(not accepted)
        selected = (result.accepted or result.rejected)[0]
        assert selected.relative_path.as_posix() == "team.JSON"
        assert selected.original_path.as_posix() == "repo/teams/team.JSON"
        assert len(result.omitted) == 2


def test_global_error_prevents_any_validation():
    def unexpected(path):
        pytest.fail("A candidate from a rejected archive was validated")

    with (
        pytest.raises(ZipImportError) as error,
        process_zip(
            make_zip([("model.uvl", "features\n    Root"), ("../omitted.txt", "unsafe")]),
            extensions={".uvl"},
            validator=unexpected,
        ),
    ):
        pytest.fail("Unsafe archive yielded results")
    assert error.value.code == "unsafe_path"


def test_cleanup_failure_preserves_consumer_exception(monkeypatch):
    original = tempfile.TemporaryDirectory.cleanup

    def fail_after_cleanup(directory):
        original(directory)
        raise OSError("cleanup error")

    monkeypatch.setattr(tempfile.TemporaryDirectory, "cleanup", fail_after_cleanup)
    with pytest.raises(ValueError, match="original error") as error:
        with open_zip(make_zip([("a.uvl", "A")]), extensions={".uvl"}):
            raise ValueError("original error")
    assert "cleanup also failed" in error.value.__notes__[0]


def test_zip64_archive_counts_entries_and_extracts_in_blocks(monkeypatch):
    payload = b"A" * (64 * 1024 * 3)
    with monkeypatch.context() as patch:
        patch.setattr(zipfile, "ZIP64_LIMIT", 40)
        stream = make_zip([("model.uvl", payload)])
    assert zipfile.stringEndArchive64 in stream.getvalue()
    with open_zip(stream, extensions={".uvl"}, limits=ZipLimits(entries=1)) as result:
        assert result.candidates[0].local_path.read_bytes() == payload


@pytest.mark.parametrize("valid", [False, True])
def test_process_zip_classifies_all_valid_or_all_invalid_uvl(valid):
    content = "features\n    Root" if valid else "features\n    Root\nconstraints\n    Missing"
    source = make_zip([("a.uvl", content), ("b.uvl", content)])
    with process_zip(source, extensions={".uvl"}, validator=validate_uvl) as result:
        assert len(result.accepted) == (2 if valid else 0)
        assert len(result.rejected) == (0 if valid else 2)
        assert all(file.local_path.is_file() for file in result.accepted)
        assert all(file.diagnostics[0].code == "uvl_structure" for file in result.rejected)
