from __future__ import annotations

import csv
import hashlib
from pathlib import Path

import pytest
import yaml

from scripts.build_manifest import ManifestBuildError, build_manifest
from scripts.verify_evidence import (
    MANIFEST_FIELDS,
    collect_evidence,
    main as verify_main,
    verify_evidence,
)


SOURCE_COMMIT = "a" * 40
COMMIT_SHA = "b" * 40


def _write_evidence(
    path: Path,
    metadata: dict[str, object],
    body: str = "```text\noriginal evidence\n```\n",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    front_matter = yaml.safe_dump(
        metadata,
        allow_unicode=True,
        sort_keys=False,
    ).rstrip("\n")
    path.write_text(
        f"---\n{front_matter}\n---\n{body}",
        encoding="utf-8",
        newline="\n",
    )


def _code_metadata(evidence_id: str = "code-1") -> dict[str, object]:
    return {
        "evidence_id": evidence_id,
        "source_type": "source_code",
        "repo_name": "sample-repo",
        "file_path": "src/example.py",
        "language": "python",
        "line_start": 1,
        "line_end": 2,
        "source_commit": SOURCE_COMMIT,
    }


def _commit_metadata(evidence_id: str = "commit-1") -> dict[str, object]:
    return {
        "evidence_id": evidence_id,
        "source_type": "git_commit",
        "repo_name": "sample-repo",
        "commit_sha": COMMIT_SHA,
        "author": "Test Author",
        "commit_date": "2024-01-01T00:00:00Z",
        "subject": "Initial commit",
    }


@pytest.fixture
def valid_evidence_directory(tmp_path: Path) -> Path:
    root = tmp_path / "generated"
    _write_evidence(root / "code" / "code.md", _code_metadata())
    _write_evidence(root / "commits" / "commit.md", _commit_metadata())
    return root


def test_build_manifest_and_verify_all_evidence(
    valid_evidence_directory: Path,
) -> None:
    root = valid_evidence_directory
    manifest_path = root / "manifest.csv"

    rows = build_manifest(root, manifest_path)

    assert len(rows) == 2
    with manifest_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        manifest_rows = list(reader)
        assert tuple(reader.fieldnames or ()) == MANIFEST_FIELDS
    assert [row["path"] for row in manifest_rows] == [
        "code/code.md",
        "commits/commit.md",
    ]
    for row in manifest_rows:
        evidence_path = root.joinpath(*Path(row["path"]).parts)
        assert row["sha256"] == hashlib.sha256(evidence_path.read_bytes()).hexdigest()
        assert row["created_at"].endswith("Z")
    assert manifest_rows[0]["source_uri"] == (
        f"git://sample-repo/blob/{SOURCE_COMMIT}/src/example.py#L1-L2"
    )
    assert manifest_rows[1]["source_uri"] == (
        f"git://sample-repo/commit/{COMMIT_SHA}"
    )

    first_manifest = manifest_path.read_text(encoding="utf-8")
    build_manifest(root, manifest_path)
    assert manifest_path.read_text(encoding="utf-8") == first_manifest

    report = verify_evidence(root)
    assert report.is_valid
    assert report.checked_files == 2
    assert report.errors == ()


def test_duplicate_evidence_id_reports_both_filenames(tmp_path: Path) -> None:
    root = tmp_path / "generated"
    _write_evidence(root / "code" / "first.md", _code_metadata("duplicate-id"))
    duplicate = _commit_metadata("duplicate-id")
    _write_evidence(root / "commits" / "second.md", duplicate)

    _root, _documents, errors = collect_evidence(root)

    joined_errors = "\n".join(errors)
    assert "commits/second.md" in joined_errors
    assert "code/first.md" in joined_errors
    assert "duplicate evidence_id" in joined_errors
    with pytest.raises(ManifestBuildError, match="duplicate evidence_id"):
        build_manifest(root, root / "manifest.csv")


def test_invalid_yaml_and_non_utf8_report_filenames(tmp_path: Path) -> None:
    root = tmp_path / "generated"
    invalid_yaml = root / "code" / "invalid-yaml.md"
    invalid_yaml.parent.mkdir(parents=True)
    invalid_yaml.write_text(
        "---\nevidence_id: [unterminated\n---\nbody\n",
        encoding="utf-8",
    )
    invalid_utf8 = root / "commits" / "invalid-utf8.md"
    invalid_utf8.parent.mkdir(parents=True)
    invalid_utf8.write_bytes(b"---\n\xff\xfe\n---\n")

    _root, _documents, errors = collect_evidence(root)

    joined_errors = "\n".join(errors)
    assert "code/invalid-yaml.md" in joined_errors
    assert "invalid YAML" in joined_errors
    assert "commits/invalid-utf8.md" in joined_errors
    assert "not valid UTF-8" in joined_errors


def test_required_fields_line_range_and_hashes_are_validated(tmp_path: Path) -> None:
    root = tmp_path / "generated"
    invalid_code = _code_metadata()
    invalid_code["line_start"] = 9
    invalid_code["line_end"] = 3
    invalid_code["source_commit"] = "short"
    _write_evidence(root / "code" / "bad-lines.md", invalid_code)

    invalid_commit = _commit_metadata()
    invalid_commit["commit_sha"] = "1234567"
    del invalid_commit["author"]
    _write_evidence(root / "commits" / "bad-commit.md", invalid_commit)

    _root, _documents, errors = collect_evidence(root)

    joined_errors = "\n".join(errors)
    assert "code/bad-lines.md: line_start must be <= line_end" in joined_errors
    assert "code/bad-lines.md: source_commit must be" in joined_errors
    assert "commits/bad-commit.md: missing required YAML field(s): author" in joined_errors


def test_manifest_sha_mismatch_returns_nonzero_and_names_file(
    valid_evidence_directory: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = valid_evidence_directory
    manifest_path = root / "manifest.csv"
    build_manifest(root, manifest_path)
    tampered_path = root / "code" / "code.md"
    with tampered_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("tampered\n")

    report = verify_evidence(root)

    assert not report.is_valid
    assert any(
        "code/code.md: manifest SHA256 does not match file" == error
        for error in report.errors
    )
    assert verify_main(["--input", str(root)]) != 0
    assert "code/code.md" in caplog.text
