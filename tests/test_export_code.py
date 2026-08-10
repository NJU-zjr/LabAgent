from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from scripts.export_code import CodeExportError, build_parser, export_code


def _run_git(
    repo: Path,
    *arguments: str,
    extra_environment: dict[str, str] | None = None,
) -> str:
    environment = os.environ.copy()
    if extra_environment:
        environment.update(extra_environment)
    result = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
    )
    return result.stdout.strip()


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


@pytest.fixture
def source_repository(tmp_path: Path) -> tuple[Path, str, list[str]]:
    repo = tmp_path / "source-project"
    repo.mkdir()
    _run_git(repo, "init")
    _run_git(repo, "config", "user.name", "Test Author")
    _run_git(repo, "config", "user.email", "test@example.com")

    source_lines = [f"line_{number} = {number}" for number in range(1, 9)]
    _write_text(repo / "src" / "sample.py", "\n".join(source_lines) + "\n")
    _write_text(
        repo / "README.md",
        "# Example\n\n```python\nprint('inside fence')\n```\n",
    )
    _write_text(repo / "src" / "Example.java", "class Example {}\n")
    _write_text(repo / "queries" / "check.ql", "select 1\n")
    _write_text(repo / "config" / "first.yml", "enabled: true\n")
    _write_text(repo / "config" / "second.yaml", "name: example\n")
    _write_text(repo / "scripts" / "run.sh", "#!/usr/bin/env bash\n")
    _write_text(repo / "notes with spaces.txt", "original notes\n")

    for directory in (
        "dataset",
        "bug_reports",
        "tgt_sys",
        "results",
        "venv",
        ".venv",
        "node_modules",
    ):
        _write_text(repo / directory / "excluded.py", "must_not_export = True\n")
    _write_text(repo / "other" / "ignored.json", '{"ignored": true}\n')
    binary_file = repo / "binary.txt"
    binary_file.write_bytes(b"text-before-null\x00text-after-null")
    non_utf8_file = repo / "legacy.txt"
    non_utf8_file.write_bytes(b"\xff\xfe\xfd")

    _run_git(repo, "add", ".")
    commit_environment = {
        "GIT_AUTHOR_DATE": "2024-02-01T09:00:00+00:00",
        "GIT_COMMITTER_DATE": "2024-02-01T09:00:00+00:00",
    }
    _run_git(
        repo,
        "commit",
        "-m",
        "Add source fixtures",
        extra_environment=commit_environment,
    )
    source_commit = _run_git(repo, "rev-parse", "HEAD")

    _write_text(repo / "src" / "sample.py", "dirty_worktree_content = True\n")
    _write_text(repo / "untracked.py", "untracked_content = True\n")
    return repo, source_commit, source_lines


def _parse_evidence(markdown: str) -> tuple[dict[str, str | int], str, str]:
    assert markdown.startswith("---\n")
    front_matter, body = markdown[4:].split("\n---\n", maxsplit=1)
    values: dict[str, str | int] = {}
    for line in front_matter.splitlines():
        key, raw_value = line.split(":", maxsplit=1)
        stripped_value = raw_value.strip()
        if stripped_value.startswith('"'):
            values[key] = json.loads(stripped_value)
        elif stripped_value.isdigit():
            values[key] = int(stripped_value)
        else:
            values[key] = stripped_value

    fence_line, fenced_content = body.split("\n", maxsplit=1)
    fence_match = re.match(r"(`{3,})", fence_line)
    assert fence_match is not None
    fence = fence_match.group(1)
    assert fenced_content.endswith(f"{fence}\n")
    code = fenced_content[: -len(f"{fence}\n")]
    return values, code, fence


def test_export_filters_chunks_and_preserves_committed_source(
    source_repository: tuple[Path, str, list[str]],
    tmp_path: Path,
) -> None:
    repo, source_commit, source_lines = source_repository
    output = tmp_path / "evidence"

    generated = export_code(repo, output, chunk_lines=4, overlap=1)
    parsed = [
        _parse_evidence(path.read_text(encoding="utf-8")) for path in generated
    ]
    metadata = [item[0] for item in parsed]
    exported_paths = {str(item["file_path"]) for item in metadata}

    assert exported_paths == {
        "README.md",
        "config/first.yml",
        "config/second.yaml",
        "notes with spaces.txt",
        "queries/check.ql",
        "scripts/run.sh",
        "src/Example.java",
        "src/sample.py",
    }
    assert "binary.txt" not in exported_paths
    assert "legacy.txt" not in exported_paths
    assert "untracked.py" not in exported_paths
    assert not any("excluded.py" in file_path for file_path in exported_paths)
    assert not any(file_path.endswith(".json") for file_path in exported_paths)

    sample_chunks = sorted(
        (item for item in parsed if item[0]["file_path"] == "src/sample.py"),
        key=lambda item: int(item[0]["line_start"]),
    )
    assert [
        (item[0]["line_start"], item[0]["line_end"]) for item in sample_chunks
    ] == [(1, 4), (4, 7), (7, 8)]
    for chunk_metadata, code, _fence in sample_chunks:
        line_start = int(chunk_metadata["line_start"])
        line_end = int(chunk_metadata["line_end"])
        assert code.splitlines() == source_lines[line_start - 1 : line_end]
        assert chunk_metadata["source_type"] == "source_code"
        assert chunk_metadata["repo_name"] == repo.name
        assert chunk_metadata["language"] == "python"
        assert chunk_metadata["source_commit"] == source_commit
        assert len(str(chunk_metadata["evidence_id"])) > 40
        assert "dirty_worktree_content" not in code

    markdown_item = next(
        item for item in parsed if item[0]["file_path"] == "README.md"
    )
    assert len(markdown_item[2]) == 4
    assert "```python" in markdown_item[1]

    safe_filename = re.compile(r"^[0-9a-f]{64}_[0-9]{7}_[0-9]{7}\.md$")
    assert all(safe_filename.fullmatch(path.name) for path in generated)


def test_repeated_export_has_stable_names_and_content(
    source_repository: tuple[Path, str, list[str]],
    tmp_path: Path,
) -> None:
    repo, _source_commit, _source_lines = source_repository
    output = tmp_path / "stable-evidence"

    first_run = export_code(repo, output, chunk_lines=4, overlap=1)
    first_contents = {
        path.name: path.read_text(encoding="utf-8") for path in first_run
    }
    second_run = export_code(repo, output, chunk_lines=4, overlap=1)

    assert {path.name for path in second_run} == set(first_contents)
    assert len(list(output.glob("*.md"))) == len(first_contents)
    assert {
        path.name: path.read_text(encoding="utf-8") for path in second_run
    } == first_contents


def test_cli_defaults_are_180_lines_with_20_lines_overlap() -> None:
    args = build_parser().parse_args(["--repo", "repo", "--output", "output"])

    assert args.chunk_lines == 180
    assert args.overlap == 20


def test_export_rejects_invalid_paths_and_chunk_settings(
    source_repository: tuple[Path, str, list[str]],
    tmp_path: Path,
) -> None:
    repo, _source_commit, _source_lines = source_repository
    with pytest.raises(CodeExportError, match="does not exist"):
        export_code(tmp_path / "missing", tmp_path / "output")

    non_git = tmp_path / "not-git"
    non_git.mkdir()
    with pytest.raises(CodeExportError, match="Git command failed"):
        export_code(non_git, tmp_path / "output")

    with pytest.raises(CodeExportError, match="positive integer"):
        export_code(repo, tmp_path / "output", chunk_lines=0)
    with pytest.raises(CodeExportError, match="zero or greater"):
        export_code(repo, tmp_path / "output", overlap=-1)
    with pytest.raises(CodeExportError, match="smaller than chunk_lines"):
        export_code(repo, tmp_path / "output", chunk_lines=20, overlap=20)
