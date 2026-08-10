"""Export Git commit metadata as evidence-grounded Markdown files."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


LOGGER = logging.getLogger(__name__)


class CommitExportError(RuntimeError):
    """Raised when commit evidence cannot be exported safely."""


@dataclass(frozen=True)
class CommitEvidence:
    """Original Git evidence needed for one commit Markdown file."""

    commit_sha: str
    author: str
    commit_date: str
    subject: str
    message: str
    changed_files: str
    diff_stat: str


def _run_git(repo: Path, arguments: Sequence[str]) -> str:
    command = [
        "git",
        "-c",
        "core.quotepath=false",
        "-c",
        "i18n.logOutputEncoding=utf-8",
        "-C",
        str(repo),
        *arguments,
    ]
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="strict",
        )
    except FileNotFoundError as exc:
        raise CommitExportError(
            "Git executable was not found. Install Git and ensure it is on PATH."
        ) from exc
    except (OSError, UnicodeError) as exc:
        raise CommitExportError(f"Unable to execute Git: {exc}") from exc

    if result.returncode != 0:
        detail = result.stderr.strip() or "Git returned no error details."
        raise CommitExportError(f"Git command failed: {detail}")

    return result.stdout


def _resolve_repository(repo: Path) -> Path:
    candidate = repo.expanduser().resolve()
    if not candidate.is_dir():
        raise CommitExportError(f"Repository directory does not exist: {candidate}")

    root_text = _run_git(candidate, ["rev-parse", "--show-toplevel"]).strip()
    if not root_text:
        raise CommitExportError(f"Unable to determine Git repository root: {candidate}")

    root = Path(root_text).resolve()
    _run_git(root, ["rev-parse", "--verify", "HEAD"])
    return root


def _list_commit_shas(repo: Path, max_count: int | None) -> list[str]:
    arguments = ["rev-list", "--topo-order"]
    if max_count is not None:
        arguments.append(f"--max-count={max_count}")
    arguments.append("HEAD")
    return [line for line in _run_git(repo, arguments).splitlines() if line]


def _read_commit_evidence(repo: Path, commit_sha: str) -> CommitEvidence:
    metadata = _run_git(
        repo,
        ["show", "-s", "--format=%H%x00%an%x00%aI%x00%s%x00%B", commit_sha],
    )
    fields = metadata.split("\x00", maxsplit=4)
    if len(fields) != 5:
        raise CommitExportError(
            f"Unexpected Git metadata format for commit {commit_sha}."
        )

    full_sha, author, commit_date, subject, message = fields
    parent_line = _run_git(repo, ["rev-list", "--parents", "-n", "1", full_sha])
    commit_and_parents = parent_line.strip().split()

    if len(commit_and_parents) > 1:
        first_parent = commit_and_parents[1]
        changed_files = _run_git(
            repo,
            ["diff", "--name-status", "--find-renames", first_parent, full_sha, "--"],
        )
        diff_stat = _run_git(
            repo,
            ["diff", "--stat", "--no-color", "--find-renames", first_parent, full_sha, "--"],
        )
    else:
        changed_files = _run_git(
            repo,
            [
                "diff-tree",
                "--root",
                "--no-commit-id",
                "--name-status",
                "-r",
                "--find-renames",
                full_sha,
            ],
        )
        diff_stat = _run_git(
            repo,
            ["show", "--format=", "--stat", "--no-color", "--find-renames", full_sha, "--"],
        )

    return CommitEvidence(
        commit_sha=full_sha.strip(),
        author=author,
        commit_date=commit_date,
        subject=subject,
        message=message.rstrip("\r\n"),
        changed_files=changed_files.rstrip("\r\n"),
        diff_stat=diff_stat.rstrip("\r\n"),
    )


def _yaml_string(value: str) -> str:
    """Return a JSON-quoted string, which is also a valid YAML scalar."""

    return json.dumps(value, ensure_ascii=False)


def _text_block(value: str) -> str:
    return value if value else "(none)"


def _render_markdown(repo_name: str, evidence: CommitEvidence) -> str:
    evidence_id = f"git_commit:{repo_name}:{evidence.commit_sha}"
    front_matter = [
        "---",
        f"evidence_id: {_yaml_string(evidence_id)}",
        "source_type: git_commit",
        f"repo_name: {_yaml_string(repo_name)}",
        f"commit_sha: {_yaml_string(evidence.commit_sha)}",
        f"author: {_yaml_string(evidence.author)}",
        f"commit_date: {_yaml_string(evidence.commit_date)}",
        f"subject: {_yaml_string(evidence.subject)}",
        "---",
    ]
    body = [
        f"# Commit `{evidence.commit_sha}`",
        "",
        "## Message",
        "",
        _text_block(evidence.message),
        "",
        "## Changed files",
        "",
        "```text",
        _text_block(evidence.changed_files),
        "```",
        "",
        "## Diff stat",
        "",
        "```text",
        _text_block(evidence.diff_stat),
        "```",
        "",
    ]
    return "\n".join([*front_matter, *body])


def export_commits(
    repo: Path,
    output: Path,
    max_count: int | None = None,
) -> list[Path]:
    """Export Git commits to stable, UTF-8 Markdown evidence files."""

    if max_count is not None and max_count < 1:
        raise CommitExportError("max_count must be a positive integer.")

    repository = _resolve_repository(repo)
    output_directory = output.expanduser().resolve()
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CommitExportError(
            f"Unable to create output directory {output_directory}: {exc}"
        ) from exc

    if not output_directory.is_dir():
        raise CommitExportError(f"Output path is not a directory: {output_directory}")

    generated_files: list[Path] = []
    for commit_sha in _list_commit_shas(repository, max_count):
        evidence = _read_commit_evidence(repository, commit_sha)
        destination = output_directory / f"{evidence.commit_sha}.md"
        markdown = _render_markdown(repository.name, evidence)
        try:
            with destination.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(markdown)
        except OSError as exc:
            raise CommitExportError(
                f"Unable to write commit evidence {destination}: {exc}"
            ) from exc
        generated_files.append(destination)

    return generated_files


def _positive_integer(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export Git commit metadata as Markdown evidence files."
    )
    parser.add_argument(
        "--repo",
        required=True,
        type=Path,
        help="Path to a local Git repository.",
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Directory where commit Markdown files are written.",
    )
    parser.add_argument(
        "--max-count",
        type=_positive_integer,
        default=None,
        help="Limit export to the newest N commits (default: all commits).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    try:
        generated_files = export_commits(args.repo, args.output, args.max_count)
    except CommitExportError as exc:
        LOGGER.error("Commit export failed: %s", exc)
        return 1

    LOGGER.info(
        "Exported %d commit evidence file(s) to %s",
        len(generated_files),
        args.output.expanduser().resolve(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
