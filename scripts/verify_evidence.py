"""Validate generated evidence Markdown files and their manifest."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import logging
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Mapping, Sequence

import yaml


LOGGER = logging.getLogger(__name__)

MANIFEST_FIELDS = (
    "evidence_id",
    "source_type",
    "path",
    "sha256",
    "source_uri",
    "created_at",
)
COMMON_REQUIRED_FIELDS = ("evidence_id", "source_type", "repo_name")
TYPE_REQUIRED_FIELDS = {
    "source_code": (
        "file_path",
        "language",
        "line_start",
        "line_end",
        "source_commit",
    ),
    "git_commit": (
        "commit_sha",
        "author",
        "commit_date",
        "subject",
    ),
}
FULL_GIT_HASH = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
SHA256_HASH = re.compile(r"[0-9a-fA-F]{64}")


class EvidenceValidationError(RuntimeError):
    """Raised when evidence validation cannot be started."""


@dataclass(frozen=True)
class EvidenceDocument:
    """A decoded evidence file and its parsed front matter."""

    path: Path
    relative_path: str
    raw_bytes: bytes
    metadata: Mapping[str, object]


@dataclass(frozen=True)
class VerificationReport:
    """Summary of a complete evidence verification run."""

    checked_files: int
    errors: tuple[str, ...]

    @property
    def is_valid(self) -> bool:
        return not self.errors


def _relative_display(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _read_evidence(path: Path, root: Path) -> EvidenceDocument:
    relative_path = _relative_display(path, root)
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise EvidenceValidationError(f"{relative_path}: unable to read file: {exc}") from exc

    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise EvidenceValidationError(
            f"{relative_path}: file is not valid UTF-8"
        ) from exc

    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise EvidenceValidationError(
            f"{relative_path}: Markdown must start with YAML front matter"
        )
    try:
        closing_index = lines.index("---", 1)
    except ValueError as exc:
        raise EvidenceValidationError(
            f"{relative_path}: YAML front matter has no closing delimiter"
        ) from exc

    yaml_text = "\n".join(lines[1:closing_index])
    try:
        metadata = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise EvidenceValidationError(
            f"{relative_path}: invalid YAML front matter: {exc}"
        ) from exc
    if not isinstance(metadata, Mapping):
        raise EvidenceValidationError(
            f"{relative_path}: YAML front matter must be a mapping"
        )
    return EvidenceDocument(
        path=path,
        relative_path=relative_path,
        raw_bytes=raw_bytes,
        metadata=metadata,
    )


def _missing_fields(
    metadata: Mapping[str, object],
    required_fields: Sequence[str],
) -> list[str]:
    return [
        field
        for field in required_fields
        if field not in metadata
        or metadata[field] is None
        or (isinstance(metadata[field], str) and not metadata[field].strip())
    ]


def _is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_metadata(document: EvidenceDocument) -> list[str]:
    """Return all metadata errors for one evidence document."""

    errors: list[str] = []
    metadata = document.metadata
    missing_common = _missing_fields(metadata, COMMON_REQUIRED_FIELDS)
    if missing_common:
        errors.append(
            f"{document.relative_path}: missing required YAML field(s): "
            + ", ".join(missing_common)
        )
        return errors

    evidence_id = metadata["evidence_id"]
    source_type = metadata["source_type"]
    if not isinstance(evidence_id, str):
        errors.append(f"{document.relative_path}: evidence_id must be a string")
    if not isinstance(source_type, str) or source_type not in TYPE_REQUIRED_FIELDS:
        errors.append(
            f"{document.relative_path}: unsupported source_type: {source_type!r}"
        )
        return errors

    missing_type_fields = _missing_fields(
        metadata,
        TYPE_REQUIRED_FIELDS[source_type],
    )
    if missing_type_fields:
        errors.append(
            f"{document.relative_path}: missing required YAML field(s): "
            + ", ".join(missing_type_fields)
        )

    if source_type == "source_code" and not missing_type_fields:
        line_start = metadata["line_start"]
        line_end = metadata["line_end"]
        if not _is_integer(line_start) or not _is_integer(line_end):
            errors.append(
                f"{document.relative_path}: line_start and line_end must be integers"
            )
        elif line_start < 1 or line_end < 1:
            errors.append(
                f"{document.relative_path}: line_start and line_end must be positive"
            )
        elif line_start > line_end:
            errors.append(
                f"{document.relative_path}: line_start must be <= line_end"
            )
        source_commit = metadata["source_commit"]
        if not isinstance(source_commit, str) or FULL_GIT_HASH.fullmatch(
            source_commit
        ) is None:
            errors.append(
                f"{document.relative_path}: source_commit must be a full 40- or "
                "64-character hexadecimal hash"
            )

    if source_type == "git_commit" and not missing_type_fields:
        commit_sha = metadata["commit_sha"]
        if not isinstance(commit_sha, str) or FULL_GIT_HASH.fullmatch(
            commit_sha
        ) is None:
            errors.append(
                f"{document.relative_path}: commit_sha must be a full 40- or "
                "64-character hexadecimal hash"
            )
    return errors


def collect_evidence(
    input_directory: Path,
) -> tuple[Path, list[EvidenceDocument], list[str]]:
    """Read and validate every Markdown evidence file below a directory."""

    root = input_directory.expanduser().resolve()
    if not root.is_dir():
        raise EvidenceValidationError(f"Input directory does not exist: {root}")

    evidence_paths = sorted(
        root.rglob("*.md"),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    documents: list[EvidenceDocument] = []
    errors: list[str] = []
    for path in evidence_paths:
        try:
            document = _read_evidence(path, root)
        except EvidenceValidationError as exc:
            errors.append(str(exc))
            continue
        documents.append(document)
        errors.extend(validate_metadata(document))

    if not evidence_paths:
        errors.append(f"{root}: no evidence Markdown files found")

    first_by_evidence_id: dict[str, str] = {}
    for document in documents:
        evidence_id = document.metadata.get("evidence_id")
        if not isinstance(evidence_id, str) or not evidence_id:
            continue
        first_path = first_by_evidence_id.get(evidence_id)
        if first_path is not None:
            errors.append(
                f"{document.relative_path}: duplicate evidence_id {evidence_id!r}; "
                f"first used by {first_path}"
            )
        else:
            first_by_evidence_id[evidence_id] = document.relative_path
    return root, documents, errors


def _manifest_path_to_file(root: Path, manifest_value: str) -> Path | None:
    pure_path = PurePosixPath(manifest_value)
    candidate = root.joinpath(*pure_path.parts).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def _verify_manifest(
    root: Path,
    manifest_path: Path,
    documents: Sequence[EvidenceDocument],
) -> list[str]:
    errors: list[str] = []
    display_manifest = _relative_display(manifest_path, root)
    try:
        raw_manifest = manifest_path.read_bytes()
    except OSError as exc:
        return [f"{display_manifest}: unable to read manifest: {exc}"]
    try:
        manifest_text = raw_manifest.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return [f"{display_manifest}: manifest is not valid UTF-8"]

    reader = csv.DictReader(io.StringIO(manifest_text, newline=""))
    if tuple(reader.fieldnames or ()) != MANIFEST_FIELDS:
        return [
            f"{display_manifest}: expected CSV fields "
            + ",".join(MANIFEST_FIELDS)
        ]

    documents_by_path = {document.relative_path: document for document in documents}
    seen_paths: dict[str, int] = {}
    seen_ids: dict[str, int] = {}
    for line_number, row in enumerate(reader, start=2):
        missing_values = [field for field in MANIFEST_FIELDS if not row.get(field)]
        if missing_values:
            errors.append(
                f"{display_manifest}:{line_number}: missing value(s): "
                + ", ".join(missing_values)
            )
            continue

        evidence_id = row["evidence_id"]
        manifest_relative_path = row["path"]
        if evidence_id in seen_ids:
            errors.append(
                f"{display_manifest}:{line_number}: duplicate evidence_id "
                f"{evidence_id!r}; first used on line {seen_ids[evidence_id]}"
            )
        else:
            seen_ids[evidence_id] = line_number
        if manifest_relative_path in seen_paths:
            errors.append(
                f"{display_manifest}:{line_number}: duplicate path "
                f"{manifest_relative_path!r}; first used on line "
                f"{seen_paths[manifest_relative_path]}"
            )
        else:
            seen_paths[manifest_relative_path] = line_number

        evidence_path = _manifest_path_to_file(root, manifest_relative_path)
        if evidence_path is None:
            errors.append(
                f"{display_manifest}:{line_number}: path escapes input directory: "
                f"{manifest_relative_path}"
            )
            continue
        if not evidence_path.is_file():
            errors.append(
                f"{display_manifest}:{line_number}: evidence file does not exist: "
                f"{manifest_relative_path}"
            )
            continue

        expected_sha256 = row["sha256"]
        if SHA256_HASH.fullmatch(expected_sha256) is None:
            errors.append(
                f"{display_manifest}:{line_number}: invalid SHA256 for "
                f"{manifest_relative_path}"
            )
        actual_sha256 = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
        if actual_sha256.casefold() != expected_sha256.casefold():
            errors.append(
                f"{manifest_relative_path}: manifest SHA256 does not match file"
            )

        document = documents_by_path.get(manifest_relative_path)
        if document is not None:
            if document.metadata.get("evidence_id") != evidence_id:
                errors.append(
                    f"{manifest_relative_path}: manifest evidence_id does not match YAML"
                )
            if document.metadata.get("source_type") != row["source_type"]:
                errors.append(
                    f"{manifest_relative_path}: manifest source_type does not match YAML"
                )

    for relative_path in documents_by_path:
        if relative_path not in seen_paths:
            errors.append(
                f"{display_manifest}: missing entry for evidence file {relative_path}"
            )
    return errors


def verify_evidence(
    input_directory: Path,
    manifest_path: Path | None = None,
) -> VerificationReport:
    """Validate evidence Markdown and verify the manifest SHA256 values."""

    root, documents, errors = collect_evidence(input_directory)
    resolved_manifest = (
        manifest_path.expanduser().resolve()
        if manifest_path is not None
        else root / "manifest.csv"
    )
    errors.extend(_verify_manifest(root, resolved_manifest, documents))
    return VerificationReport(
        checked_files=len(documents),
        errors=tuple(errors),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate generated evidence Markdown and manifest SHA256 values."
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Directory containing generated evidence and manifest.csv.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Optional manifest path (default: <input>/manifest.csv).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        report = verify_evidence(args.input, args.manifest)
    except EvidenceValidationError as exc:
        LOGGER.error("Evidence verification failed: %s", exc)
        return 1

    if not report.is_valid:
        for error in report.errors:
            LOGGER.error("%s", error)
        LOGGER.error(
            "Evidence verification failed with %d error(s).",
            len(report.errors),
        )
        return 1

    LOGGER.info("Verified %d evidence file(s).", report.checked_files)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
