"""Safe, non-executing source code ingestion for .py files, ZIP archives, and sample apps."""

from io import BytesIO
from pathlib import Path, PurePosixPath
import zipfile

from src.config import (
    BASE_DIR,
    MAX_UNCOMPRESSED_ZIP_BYTES,
    MAX_UPLOAD_PY_BYTES,
    MAX_UPLOAD_ZIP_BYTES,
    MAX_ZIP_DEPTH,
    MAX_ZIP_FILE_COUNT,
)

NESTED_ARCHIVE_EXTENSIONS = frozenset({".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"})


class CodeIngestionError(ValueError):
    """Raised when uploaded source files or ZIP archives fail safety or format checks."""


def _decode_python_bytes(filename: str, raw: bytes) -> str:
    if len(raw) > MAX_UPLOAD_PY_BYTES:
        raise CodeIngestionError(
            f"File '{filename}' exceeds the {MAX_UPLOAD_PY_BYTES // 1024} KB per-file limit."
        )
    if b"\x00" in raw:
        raise CodeIngestionError(f"File '{filename}' contains binary null bytes and is not valid Python text.")
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(encoding)
            if not text.strip():
                raise CodeIngestionError(f"Python file '{filename}' is empty.")
            return text
        except UnicodeDecodeError:
            continue
    raise CodeIngestionError(f"Unable to decode '{filename}' as UTF-8 or Latin-1 text.")


def ingest_python_files(files: list[tuple[str, bytes]]) -> dict[str, str]:
    """Validate and decode one or more uploaded .py files in memory without executing them."""
    if not files:
        raise CodeIngestionError("Upload at least one Python (.py) file.")

    extracted: dict[str, str] = {}
    for filename, raw in files:
        clean_name = Path(filename).name
        if not clean_name.lower().endswith(".py"):
            raise CodeIngestionError(
                f"Unsupported file '{filename}'. Only Python (.py) files are allowed."
            )
        if not raw:
            raise CodeIngestionError(f"Uploaded file '{filename}' is empty.")
        extracted[clean_name] = _decode_python_bytes(clean_name, raw)
    return extracted


def _validate_zip_member_path(member_name: str) -> PurePosixPath:
    normalized = member_name.replace("\\", "/")
    if not normalized or normalized.startswith("/") or normalized.startswith("~"):
        raise CodeIngestionError(f"Unsafe absolute path detected in ZIP archive: '{member_name}'.")
    if len(normalized) >= 2 and normalized[1] == ":":
        raise CodeIngestionError(f"Unsafe drive path detected in ZIP archive: '{member_name}'.")

    posix_path = PurePosixPath(normalized)
    if ".." in posix_path.parts:
        raise CodeIngestionError(
            f"ZIP path traversal attempt rejected: '{member_name}'."
        )
    if len(posix_path.parts) > MAX_ZIP_DEPTH:
        raise CodeIngestionError(
            f"Archive nesting depth exceeds limit ({MAX_ZIP_DEPTH} levels): '{member_name}'."
        )
    return posix_path


def ingest_zip_archive(archive_name: str, archive_bytes: bytes) -> dict[str, str]:
    """Safely extract Python source files from a ZIP archive in memory."""
    if not archive_name.lower().endswith(".zip"):
        raise CodeIngestionError(f"Unsupported archive '{archive_name}'. Upload a .zip archive.")
    if not archive_bytes:
        raise CodeIngestionError(f"Archive '{archive_name}' is empty.")
    if len(archive_bytes) > MAX_UPLOAD_ZIP_BYTES:
        raise CodeIngestionError(
            f"Archive '{archive_name}' exceeds maximum size of {MAX_UPLOAD_ZIP_BYTES // (1024 * 1024)} MB."
        )

    try:
        zf = zipfile.ZipFile(BytesIO(archive_bytes), mode="r")
    except zipfile.BadZipFile as exc:
        raise CodeIngestionError(f"Invalid or corrupted ZIP archive '{archive_name}'.") from exc

    extracted: dict[str, str] = {}
    total_uncompressed = 0

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_FILE_COUNT:
            raise CodeIngestionError(
                f"Archive contains {len(infos)} entries, exceeding maximum of {MAX_ZIP_FILE_COUNT}."
            )

        for info in infos:
            posix_path = _validate_zip_member_path(info.filename)
            if info.is_dir():
                continue

            suffix = posix_path.suffix.lower()
            if suffix in NESTED_ARCHIVE_EXTENSIONS:
                raise CodeIngestionError(
                    f"Nested archive '{info.filename}' is not permitted inside uploaded ZIP files."
                )

            # Ignore symlink entries inside zip archives
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise CodeIngestionError(
                    f"Symbolic link entry rejected in ZIP archive: '{info.filename}'."
                )

            total_uncompressed += info.file_size
            if total_uncompressed > MAX_UNCOMPRESSED_ZIP_BYTES:
                raise CodeIngestionError(
                    f"Archive uncompressed size exceeds {MAX_UNCOMPRESSED_ZIP_BYTES // (1024 * 1024)} MB limit."
                )

            if suffix != ".py":
                continue

            raw_bytes = zf.read(info)
            if len(raw_bytes) > MAX_UPLOAD_PY_BYTES:
                raise CodeIngestionError(
                    f"Python file '{info.filename}' inside ZIP exceeds per-file size limit."
                )
            if raw_bytes.strip():
                extracted[posix_path.as_posix()] = _decode_python_bytes(
                    posix_path.as_posix(),
                    raw_bytes,
                )

    if not extracted:
        raise CodeIngestionError(
            f"ZIP archive '{archive_name}' contains no non-empty Python (.py) source files."
        )
    return extracted


def load_sample_project_sources() -> tuple[str, dict[str, str]]:
    """Load the read-only built-in Sample Authentication App source for parity inspection."""
    sample_file = BASE_DIR / "sample_app" / "auth_app.py"
    if not sample_file.exists():
        raise CodeIngestionError("Built-in sample_app/auth_app.py could not be found.")
    source = sample_file.read_text(encoding="utf-8")
    return ("Sample Auth Application", {"sample_app/auth_app.py": source})
