"""Build a deterministic CSV manifest for generated evidence files."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Sequence
from urllib.parse import quote

if __package__:
    from .verify_evidence import (
        MANIFEST_FIELDS,
        EvidenceValidationError,
        collect_evidence,
    )
else:
    from verify_evidence import (  # type: ignore[no-redef]
        MANIFEST_FIELDS,
        EvidenceValidationError,
        collect_evidence,
    )


LOGGER = logging.getLogger(__name__)


class ManifestBuildError(RuntimeError):
    """Raised when a trustworthy evidence manifest cannot be built."""


def _source_uri(metadata: Mapping[str, object]) -> str:
    repo_name = quote(str(metadata["repo_name"]), safe="")
    source_type = str(metadata["source_type"])
    if source_type == "source_code":
        source_commit = str(metadata["source_commit"])
        file_path = quote(str(metadata["file_path"]), safe="/")
        line_start = int(metadata["line_start"])
        line_end = int(metadata["line_end"])
        return (
            f"git://{repo_name}/blob/{source_commit}/{file_path}"
            f"#L{line_start}-L{line_end}"
        )
    commit_sha = str(metadata["commit_sha"])
    return f"git://{repo_name}/commit/{commit_sha}"


def _load_existing_created_at(output_path: Path) -> dict[tuple[str, str], str]:
    if not output_path.exists():
        return {}
    try:
        raw_bytes = output_path.read_bytes()
        text = raw_bytes.decode("utf-8", errors="strict")
    except (OSError, UnicodeDecodeError) as exc:
        raise ManifestBuildError(
            f"Unable to read existing manifest {output_path}: {exc}"
        ) from exc

    reader = csv.DictReader(io.StringIO(text, newline=""))
    if tuple(reader.fieldnames or ()) != MANIFEST_FIELDS:
        raise ManifestBuildError(
            f"Existing manifest {output_path} has unexpected CSV fields."
        )

    created_at_by_identity: dict[tuple[str, str], str] = {}
    for line_number, row in enumerate(reader, start=2):
        evidence_id = row.get("evidence_id", "")
        sha256 = row.get("sha256", "")
        created_at = row.get("created_at", "")
        if not evidence_id or not sha256 or not created_at:
            raise ManifestBuildError(
                f"Existing manifest {output_path}:{line_number} has an incomplete row."
            )
        identity = (evidence_id, sha256)
        if identity in created_at_by_identity:
            raise ManifestBuildError(
                f"Existing manifest {output_path}:{line_number} contains a duplicate "
                f"evidence_id/SHA256 pair: {evidence_id}"
            )
        created_at_by_identity[identity] = created_at
    return created_at_by_identity


def build_manifest(input_directory: Path, output_path: Path) -> list[dict[str, str]]:
    """Validate evidence and write a UTF-8 CSV manifest."""

    try:
        _root, documents, errors = collect_evidence(input_directory)
    except EvidenceValidationError as exc:
        raise ManifestBuildError(str(exc)) from exc
    if errors:
        raise ManifestBuildError(
            "Cannot build manifest because evidence validation failed:\n"
            + "\n".join(errors)
        )

    destination = output_path.expanduser().resolve()
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ManifestBuildError(
            f"Unable to create manifest directory {destination.parent}: {exc}"
        ) from exc
    if destination.exists() and not destination.is_file():
        raise ManifestBuildError(f"Manifest output is not a file: {destination}")

    existing_created_at = _load_existing_created_at(destination)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )
    rows: list[dict[str, str]] = []
    for document in documents:
        evidence_id = str(document.metadata["evidence_id"])
        source_type = str(document.metadata["source_type"])
        sha256 = hashlib.sha256(document.raw_bytes).hexdigest()
        rows.append(
            {
                "evidence_id": evidence_id,
                "source_type": source_type,
                "path": document.relative_path,
                "sha256": sha256,
                "source_uri": _source_uri(document.metadata),
                "created_at": existing_created_at.get(
                    (evidence_id, sha256),
                    generated_at,
                ),
            }
        )

    temporary_path = destination.with_name(f".{destination.name}.tmp")
    try:
        with temporary_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=MANIFEST_FIELDS,
                lineterminator="\n",
            )
            writer.writeheader()
            writer.writerows(rows)
        temporary_path.replace(destination)
    except OSError as exc:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ManifestBuildError(f"Unable to write manifest {destination}: {exc}") from exc
    return rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build a CSV manifest for generated evidence Markdown files."
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Directory containing generated evidence Markdown files.",
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Path of the manifest.csv file to write.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        rows = build_manifest(args.input, args.output)
    except ManifestBuildError as exc:
        LOGGER.error("Manifest build failed: %s", exc)
        return 1

    LOGGER.info("Wrote %d manifest row(s) to %s", len(rows), args.output.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
