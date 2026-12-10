"""Extract selected ZIP members into an isolated, context-managed directory."""

import os
import stat
import struct
import tempfile
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable, Iterable, Iterator, Protocol, Sequence

MIB = 1024 * 1024
SUPPORTED_METHODS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
CENTRAL_HEADER = struct.Struct("<4s24xHHH12x")
LOCAL_HEADER = struct.Struct("<4s5H3I2H")
BLOCK_SIZE = 64 * 1024
ZIP64_SIZE = 0xFFFFFFFF
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{device}{digit}" for device in ("COM", "LPT") for digit in "123456789\u00b9\u00b2\u00b3"
}


class ZipImportError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ZipLimits:
    compressed_bytes: int = 20 * MIB
    expanded_bytes: int = 100 * MIB
    entries: int = 1000


@dataclass
class ZipBudget:
    """One budget per batch. A reservation is retained if extraction later fails."""

    remaining_bytes: int = 100 * MIB

    def reserve(self, size: int) -> None:
        if size > self.remaining_bytes:
            raise ZipImportError("batch_size_limit", "The batch exceeds its uncompressed size limit.")
        self.remaining_bytes -= size


@dataclass(frozen=True)
class ZipCandidate:
    original_path: PurePosixPath
    relative_path: PurePosixPath
    local_path: Path


@dataclass(frozen=True)
class OmittedZipFile:
    original_path: PurePosixPath
    code: str


@dataclass(frozen=True)
class ZipContents:
    candidates: tuple[ZipCandidate, ...]
    omitted: tuple[OmittedZipFile, ...]


def _portable_path(name: str) -> PurePosixPath:
    parts = name.split("/")
    if any(
        part in {"", ".", ".."}
        or part.endswith((".", " "))
        or any(ord(char) < 32 or char in '<>:"\\|?*' for char in part)
        or part.partition(".")[0].rstrip().upper() in RESERVED_NAMES
        for part in parts
    ):
        raise ZipImportError("unsafe_path", "The ZIP contains an unsafe or non-portable path.")
    return PurePosixPath(*parts)


@dataclass
class _PathEntry:
    name: str
    directory: bool
    explicit: bool
    children: dict[str, "_PathEntry"] = field(default_factory=dict)


def _register_path(paths: dict[str, _PathEntry], path: PurePosixPath, directory: bool) -> None:
    for index, name in enumerate(path.parts, start=1):
        key = unicodedata.normalize("NFC", name).casefold()
        explicit = index == len(path.parts)
        is_directory = directory or not explicit
        previous = paths.get(key)
        if previous is None:
            previous = paths[key] = _PathEntry(name, is_directory, explicit)
        elif previous.name != name or previous.directory != is_directory or (explicit and previous.explicit):
            raise ZipImportError("path_collision", "The ZIP contains duplicate or conflicting paths.")
        else:
            previous.explicit |= explicit
        paths = previous.children


def _check_entry_count(stream: BinaryIO, maximum: int) -> None:
    # Use the same EOCD/ZIP64 discovery as Python 3.13's ZipFile, without
    # constructing its ZipInfo objects. Count actual central records as well.
    end = zipfile._EndRecData(stream)
    if not end:
        raise zipfile.BadZipFile("Missing central directory")
    if end[zipfile._ECD_DISK_NUMBER] or end[zipfile._ECD_DISK_START]:
        raise NotImplementedError("Multi-disk ZIP")
    if end[zipfile._ECD_ENTRIES_TOTAL] > maximum:
        raise ZipImportError("entry_limit", "The ZIP contains too many entries.")
    directory_end = end[zipfile._ECD_LOCATION]
    if end[zipfile._ECD_SIGNATURE] == zipfile.stringEndArchive64:
        # Older zipfile versions report the classic EOCD position even for
        # ZIP64. Newer versions report the ZIP64 EOCD position directly.
        stream.seek(directory_end)
        signature = stream.read(4)
        if signature == zipfile.stringEndArchive:
            directory_end -= zipfile.sizeEndCentDir64 + zipfile.sizeEndCentDir64Locator
        elif signature != zipfile.stringEndArchive64:
            raise zipfile.BadZipFile("Invalid end of central directory position")
    position = directory_end - end[zipfile._ECD_SIZE]
    count = 0
    if position < 0:
        raise zipfile.BadZipFile("Invalid central directory size")
    while position < directory_end:
        stream.seek(position)
        header = stream.read(CENTRAL_HEADER.size)
        if len(header) != CENTRAL_HEADER.size:
            raise zipfile.BadZipFile("Incomplete central header")
        signature, name_size, extra_size, comment_size = CENTRAL_HEADER.unpack(header)
        if signature != zipfile.stringCentralDir:
            raise zipfile.BadZipFile("Invalid central header")
        count += 1
        if count > maximum:
            raise ZipImportError("entry_limit", "The ZIP contains too many entries.")
        position += CENTRAL_HEADER.size + name_size + extra_size + comment_size
    if position != directory_end or count != end[zipfile._ECD_ENTRIES_TOTAL]:
        raise zipfile.BadZipFile("Inconsistent central directory inventory")


def _local_sizes(extra: bytes, expanded: int, compressed: int) -> tuple[int, int]:
    if ZIP64_SIZE not in (expanded, compressed):
        return expanded, compressed
    position = 0
    while position + 4 <= len(extra):
        tag, size = struct.unpack_from("<HH", extra, position)
        position += 4
        field = extra[position : position + size]
        if len(field) != size:
            break
        if tag == 1:  # ZIP64 extended information, expanded size first.
            needed = 8 * ((expanded == ZIP64_SIZE) + (compressed == ZIP64_SIZE))
            if len(field) < needed:
                break
            if expanded == ZIP64_SIZE:
                expanded = struct.unpack_from("<Q", field)[0]
                field = field[8:]
            if compressed == ZIP64_SIZE:
                compressed = struct.unpack_from("<Q", field)[0]
            return expanded, compressed
        position += size
    raise zipfile.BadZipFile("Missing ZIP64 member size")


def _local_data_offset(stream: BinaryIO, entry: zipfile.ZipInfo, boundary: int) -> int:
    stream.seek(entry.header_offset)
    header = stream.read(LOCAL_HEADER.size)
    if len(header) != LOCAL_HEADER.size:
        raise zipfile.BadZipFile("Incomplete local header")
    signature, _, flags, method, _, _, crc, compressed, expanded, name_size, extra_size = LOCAL_HEADER.unpack(header)
    if signature != zipfile.stringFileHeader or flags != entry.flag_bits or method != entry.compress_type:
        raise zipfile.BadZipFile("Inconsistent local header")
    stream.seek(name_size, os.SEEK_CUR)
    extra = stream.read(extra_size)
    offset = stream.tell()
    end = offset + entry.compress_size
    if len(extra) != extra_size or end > boundary:
        raise zipfile.BadZipFile("Incomplete or overlapping member")
    zip64 = ZIP64_SIZE in (expanded, compressed) or max(entry.file_size, entry.compress_size) >= ZIP64_SIZE
    expanded, compressed = _local_sizes(extra, expanded, compressed)
    expected = (entry.CRC, entry.compress_size, entry.file_size)
    local = (crc, compressed, expanded)
    if not flags & 8:
        if local != expected:
            raise zipfile.BadZipFile("Local CRC or sizes disagree with inventory")
    else:
        if any(value not in (0, actual) for value, actual in zip(local, expected)):
            raise zipfile.BadZipFile("Invalid local descriptor placeholders")
        stream.seek(end)
        descriptor = struct.Struct("<IQQ" if zip64 else "<III")
        data = stream.read(min(boundary - end, descriptor.size + 4))
        # The signature is optional. A CRC may also equal the signature.
        if not any(
            len(candidate) >= descriptor.size and descriptor.unpack_from(candidate) == expected
            for candidate in (data, data[4:] if data.startswith(b"PK\x07\x08") else b"")
        ):
            raise zipfile.BadZipFile("Invalid data descriptor")
    return offset


def _inventory(archive: zipfile.ZipFile, stream: BinaryIO, limits: ZipLimits):
    entries = archive.infolist()
    if len(entries) > limits.entries:
        raise ZipImportError("entry_limit", "The ZIP contains too many entries.")
    declared_bytes = sum(entry.file_size for entry in entries)
    if declared_bytes > limits.expanded_bytes:
        raise ZipImportError("expanded_size_limit", "The ZIP exceeds its uncompressed size limit.")

    paths = {}
    ordered = sorted(entries, key=lambda entry: entry.header_offset)
    boundaries = [entry.header_offset for entry in ordered[1:]] + [archive.start_dir]
    next_offset = {id(entry): boundary for entry, boundary in zip(ordered, boundaries)}
    files = []
    for entry in entries:
        boundary = next_offset[id(entry)]
        name = entry.orig_filename
        directory = name.endswith("/")
        path = _portable_path(name[:-1] if directory else name)
        file_type = stat.S_IFMT(entry.external_attr >> 16)
        expected_type = stat.S_IFDIR if directory else stat.S_IFREG
        dos_directory = entry.external_attr & 0x10
        if file_type not in (0, expected_type) or entry.external_attr & 0x400 or (dos_directory and not directory):
            raise ZipImportError("special_entry", "The ZIP contains a link or other special entry.")
        if entry.flag_bits & (1 | 0x40):
            raise ZipImportError("encrypted_zip", "Encrypted ZIP entries are unsupported.")
        if entry.compress_type not in SUPPORTED_METHODS or entry.flag_bits & (0x20 | 0x2000):
            raise ZipImportError("unsupported_zip", "The ZIP uses an unsupported compression method or feature.")
        if entry.compress_type == zipfile.ZIP_STORED and entry.file_size != entry.compress_size:
            raise ZipImportError("invalid_zip", "A stored ZIP entry does not match its declared size.")
        if directory and entry.file_size:
            raise ZipImportError("invalid_zip", "A ZIP directory contains unexpected data.")

        _register_path(paths, path, directory)

        if not 0 <= entry.header_offset < boundary:
            raise zipfile.BadZipFile("Invalid or overlapping member offset")
        offset = _local_data_offset(stream, entry, boundary)
        # Keep the standard library's local/central name and encoding checks.
        with archive.open(entry):
            pass
        if not directory:
            files.append((path, entry, offset))
    return files, declared_bytes


def _member_chunks(stream: BinaryIO, entry: zipfile.ZipInfo):
    remaining = entry.compress_size
    decoder = zlib.decompressobj(-zlib.MAX_WBITS) if entry.compress_type == zipfile.ZIP_DEFLATED else None
    while remaining:
        block = stream.read(min(remaining, BLOCK_SIZE))
        if not block:
            raise zipfile.BadZipFile("Truncated compressed member")
        remaining -= len(block)
        if decoder is None:
            yield block
            continue
        while True:
            output = decoder.decompress(block, BLOCK_SIZE)
            if decoder.unused_data or (decoder.eof and remaining):
                raise zipfile.BadZipFile("Data after the end of the Deflate stream")
            yield output
            block = decoder.unconsumed_tail
            if decoder.eof or (not block and (remaining or len(output) < BLOCK_SIZE)):
                break
    if decoder is not None and not decoder.eof:
        raise zipfile.BadZipFile("Incomplete Deflate stream")


def _extract(stream, directory, candidates, declared_bytes):
    total = 0
    for candidate, entry, offset in candidates:
        target = candidate.local_path
        if not target.resolve().is_relative_to(directory):
            raise ZipImportError("unsafe_path", "The ZIP contains an unsafe destination.")
        target.parent.mkdir(parents=True, exist_ok=True)
        stream.seek(offset)
        written = crc = 0
        with target.open("xb") as destination:
            for chunk in _member_chunks(stream, entry):
                written += len(chunk)
                total += len(chunk)
                if written > entry.file_size or total > declared_bytes:
                    raise zipfile.BadZipFile("A member exceeds its declared size")
                crc = zlib.crc32(chunk, crc)
                destination.write(chunk)
        if written != entry.file_size or crc != entry.CRC:
            raise zipfile.BadZipFile("A member does not match its declared size or CRC")


def _prepare(source, directory, extensions, folder, strip_wrapper, limits, budget):
    if source.seek(0, os.SEEK_END) > limits.compressed_bytes:
        raise ZipImportError("compressed_size_limit", "The ZIP exceeds its compressed size limit.")
    _check_entry_count(source, limits.entries)
    with zipfile.ZipFile(source) as archive:
        files, declared_bytes = _inventory(archive, source, limits)
        if budget is not None:
            budget.reserve(declared_bytes)
        matching = [path for path, _, _ in files if path.suffix.casefold() in extensions]
        roots = {path.parts[0] for path in matching}
        wrapper = ()
        if strip_wrapper and len(roots) == 1 and all(len(path.parts) > 1 for path in matching):
            wrapper = (next(iter(roots)),)

        candidates = []
        omitted = []
        for original, entry, offset in files:
            parts = original.parts
            if original.suffix.casefold() not in extensions:
                omitted.append(OmittedZipFile(original, "extension_not_selected"))
                continue
            parts = parts[len(wrapper) :]
            if parts[: len(folder)] != folder or len(parts) == len(folder):
                omitted.append(OmittedZipFile(original, "outside_selected_folder"))
                continue
            relative = PurePosixPath(*parts[len(folder) :])
            candidates.append((ZipCandidate(original, relative, directory.joinpath(*relative.parts)), entry, offset))
        _extract(source, directory, candidates, declared_bytes)
        return ZipContents(tuple(candidate for candidate, _, _ in candidates), tuple(omitted))


@contextmanager
def open_zip(
    source: str | os.PathLike | BinaryIO,
    *,
    extensions: Iterable[str],
    folder: str | None = None,
    strip_wrapper: bool = False,
    limits: ZipLimits = ZipLimits(),
    budget: ZipBudget | None = None,
) -> Iterator[ZipContents]:
    """Yield extracted candidates and omissions. Candidate paths expire on exit.

    Interpret folder after optional wrapper removal and use it as the result root.
    An empty selection yields no candidates. Global failures raise ZipImportError.
    """
    suffixes = {f".{extension.lstrip('.').casefold()}" for extension in extensions}
    selected_folder = _portable_path(folder).parts if folder else ()
    temporary = None
    try:
        try:
            temporary = tempfile.TemporaryDirectory(prefix="pokehub_zip_")
            stream_context = open(source, "rb") if isinstance(source, (str, os.PathLike)) else nullcontext(source)
            with stream_context as stream:
                result = _prepare(
                    stream, Path(temporary.name).resolve(), suffixes, selected_folder, strip_wrapper, limits, budget
                )
        except (zipfile.BadZipFile, EOFError, zlib.error, UnicodeError) as exc:
            raise ZipImportError("invalid_zip", "The ZIP is corrupt or unreadable.") from exc
        except NotImplementedError as exc:
            raise ZipImportError("unsupported_zip", "The ZIP uses an unsupported feature.") from exc
        except OSError as exc:
            raise ZipImportError("zip_io_error", "The ZIP could not be read or staged.") from exc
        yield result
    except BaseException as error:
        if temporary is not None:
            try:
                temporary.cleanup()
            except Exception:
                error.add_note("ZIP temporary directory cleanup also failed.")
        raise
    else:
        try:
            temporary.cleanup()
        except OSError as exc:
            raise ZipImportError("zip_io_error", "The ZIP staging directory could not be removed.") from exc


class ValidationDiagnostic(Protocol):
    @property
    def code(self) -> str: ...

    @property
    def message(self) -> str: ...


class FileValidationResult(Protocol):
    @property
    def accepted(self) -> bool: ...

    @property
    def diagnostics(self) -> Sequence[ValidationDiagnostic]: ...


@dataclass(frozen=True)
class RejectedZipFile:
    original_path: PurePosixPath
    relative_path: PurePosixPath
    diagnostics: tuple[ValidationDiagnostic, ...]


@dataclass(frozen=True)
class ProcessedZip:
    accepted: tuple[ZipCandidate, ...]
    rejected: tuple[RejectedZipFile, ...]
    omitted: tuple[OmittedZipFile, ...]


@contextmanager
def process_zip(
    source: str | os.PathLike | BinaryIO,
    *,
    extensions: Iterable[str],
    validator: Callable[[Path], FileValidationResult],
    folder: str | None = None,
    strip_wrapper: bool = False,
    limits: ZipLimits = ZipLimits(),
    budget: ZipBudget | None = None,
) -> Iterator[ProcessedZip]:
    """Classify candidates using a format-specific validator; accepted paths live in the context."""
    with open_zip(
        source, extensions=extensions, folder=folder, strip_wrapper=strip_wrapper, limits=limits, budget=budget
    ) as contents:
        accepted = []
        rejected = []
        for candidate in contents.candidates:
            validation = validator(candidate.local_path)
            if validation.accepted:
                accepted.append(candidate)
            else:
                rejected.append(
                    RejectedZipFile(candidate.original_path, candidate.relative_path, tuple(validation.diagnostics))
                )
        yield ProcessedZip(tuple(accepted), tuple(rejected), contents.omitted)
