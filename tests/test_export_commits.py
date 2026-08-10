from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts.export_commits import CommitExportError, export_commits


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


def _commit(
    repo: Path,
    subject: str,
    body_paragraphs: tuple[str, ...],
    commit_date: str,
) -> str:
    arguments = ["commit", "-m", subject]
    for paragraph in body_paragraphs:
        arguments.extend(["-m", paragraph])
    commit_environment = {
        "GIT_AUTHOR_DATE": commit_date,
        "GIT_COMMITTER_DATE": commit_date,
    }
    _run_git(repo, *arguments, extra_environment=commit_environment)
    return _run_git(repo, "rev-parse", "HEAD")


@pytest.fixture
def git_repository(tmp_path: Path) -> tuple[Path, list[str]]:
    repo = tmp_path / "source-repo"
    repo.mkdir()
    _run_git(repo, "init")
    _run_git(repo, "config", "user.name", "Test Author")
    _run_git(repo, "config", "user.email", "test@example.com")

    source_file = repo / "src" / "example.py"
    source_file.parent.mkdir()
    source_file.write_text(
        "print('UNIQUE_SOURCE_LINE_NOT_IN_EVIDENCE')\n",
        encoding="utf-8",
        newline="\n",
    )
    _run_git(repo, "add", "src/example.py")
    first_sha = _commit(
        repo,
        "Initial commit",
        ("Create the first source file.",),
        "2024-01-01T10:00:00+00:00",
    )

    source_file.write_text(
        "print('updated source content')\n",
        encoding="utf-8",
        newline="\n",
    )
    documentation = repo / "docs with space.md"
    documentation.write_text("Original documentation.\n", encoding="utf-8")
    _run_git(repo, "add", "src/example.py", "docs with space.md")
    second_sha = _commit(
        repo,
        'Fix parser: keep "quotes"',
        ("Detailed explanation.", "Second paragraph."),
        "2024-01-02T11:30:00+00:00",
    )
    return repo, [first_sha, second_sha]


def _parse_front_matter(markdown: str) -> dict[str, str]:
    assert markdown.startswith("---\n")
    front_matter, _body = markdown[4:].split("\n---\n", maxsplit=1)
    values: dict[str, str] = {}
    for line in front_matter.splitlines():
        key, raw_value = line.split(":", maxsplit=1)
        stripped_value = raw_value.strip()
        values[key] = (
            json.loads(stripped_value)
            if stripped_value.startswith('"')
            else stripped_value
        )
    return values


def test_export_all_commits_with_required_evidence_and_stable_files(
    git_repository: tuple[Path, list[str]],
    tmp_path: Path,
) -> None:
    repo, commit_shas = git_repository
    output = tmp_path / "evidence"

    first_run = export_commits(repo, output)

    assert {path.name for path in first_run} == {
        f"{commit_sha}.md" for commit_sha in commit_shas
    }
    assert len(list(output.glob("*.md"))) == 2

    newest_markdown = (output / f"{commit_shas[-1]}.md").read_text(encoding="utf-8")
    front_matter = _parse_front_matter(newest_markdown)
    assert front_matter == {
        "evidence_id": f"git_commit:{repo.name}:{commit_shas[-1]}",
        "source_type": "git_commit",
        "repo_name": repo.name,
        "commit_sha": commit_shas[-1],
        "author": "Test Author",
        "commit_date": "2024-01-02T11:30:00Z",
        "subject": 'Fix parser: keep "quotes"',
    }
    assert "## Message" in newest_markdown
    assert "Detailed explanation.\n\nSecond paragraph." in newest_markdown
    assert "## Changed files" in newest_markdown
    assert "docs with space.md" in newest_markdown
    assert "src/example.py" in newest_markdown
    assert "## Diff stat" in newest_markdown
    assert "2 files changed" in newest_markdown
    assert "diff --git" not in newest_markdown
    assert "updated source content" not in newest_markdown

    original_contents = {
        path.name: path.read_text(encoding="utf-8") for path in first_run
    }
    second_run = export_commits(repo, output)

    assert {path.name for path in second_run} == set(original_contents)
    assert len(list(output.glob("*.md"))) == 2
    assert {
        path.name: path.read_text(encoding="utf-8") for path in second_run
    } == original_contents


def test_max_count_exports_only_the_newest_commit(
    git_repository: tuple[Path, list[str]],
    tmp_path: Path,
) -> None:
    repo, commit_shas = git_repository
    output = tmp_path / "limited-evidence"

    generated = export_commits(repo, output, max_count=1)

    assert [path.name for path in generated] == [f"{commit_shas[-1]}.md"]
    assert len(list(output.glob("*.md"))) == 1


def test_export_rejects_missing_and_non_git_directories(tmp_path: Path) -> None:
    missing_repo = tmp_path / "missing-repo"
    with pytest.raises(CommitExportError, match="does not exist"):
        export_commits(missing_repo, tmp_path / "missing-output")

    non_git_repo = tmp_path / "not-a-repository"
    non_git_repo.mkdir()
    with pytest.raises(CommitExportError, match="Git command failed"):
        export_commits(non_git_repo, tmp_path / "non-git-output")


def test_export_rejects_invalid_limits(
    git_repository: tuple[Path, list[str]],
    tmp_path: Path,
) -> None:
    repo, _commit_shas = git_repository

    with pytest.raises(CommitExportError, match="positive integer"):
        export_commits(repo, tmp_path / "evidence", max_count=0)
