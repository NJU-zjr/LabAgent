"""Export source files from a Git commit as line-addressable Markdown evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Sequence


LOGGER = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = frozenset(
    {".py", ".java", ".ql", ".md", ".yml", ".yaml", ".sh", ".txt"}
)
EXCLUDED_DIRECTORIES = frozenset(
    {
        ".git",
        "dataset",
        "bug_reports",
        "tgt_sys",
        "results",
        "venv",
        ".venv",
        "node_modules",
    }
)
LANGUAGES = {
    ".py": "python",
    ".java": "java",
    ".ql": "ql",
    ".md": "markdown",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".sh": "bash",
    ".txt": "text",
}


class CodeExportError(RuntimeError):
    """Raised when source-code evidence cannot be exported safely."""


@dataclass(frozen=True)
class GitBlob:
    """A tracked blob and its repository-relative POSIX path."""

    file_path: str
    object_id: str


@dataclass(frozen=True)
class CodeChunk:
    """One source-code chunk with inclusive, one-based line numbers."""

    file_path: str
    language: str
    line_start: int
    line_end: int
    content: str


def _git_command(repo: Path, arguments: Sequence[str]) -> list[str]:
    return [
        "git",
        "-c",
        "core.quotepath=false",
        "-c",
        "i18n.logOutputEncoding=utf-8",
        "-C",
        str(repo),
        *arguments,
    ]


def _run_git_bytes(repo: Path, arguments: Sequence[str]) -> bytes:
    try:
        result = subprocess.run(
            _git_command(repo, arguments),
            check=False,
            capture_output=True,
        )
    except FileNotFoundError as exc:
        raise CodeExportError(
            "Git executable was not found. Install Git and ensure it is on PATH."
        ) from exc
    except OSError as exc:
        raise CodeExportError(f"Unable to execute Git: {exc}") from exc

    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise CodeExportError(
            f"Git command failed: {detail or 'Git returned no error details.'}"
        )
    return result.stdout


def _run_git_text(repo: Path, arguments: Sequence[str]) -> str:
    output = _run_git_bytes(repo, arguments)
    try:
        return output.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise CodeExportError("Git returned text that is not valid UTF-8.") from exc


def _resolve_repository(repo: Path) -> tuple[Path, str]:
    candidate = repo.expanduser().resolve()
    if not candidate.is_dir():
        raise CodeExportError(f"Repository directory does not exist: {candidate}")

    root_text = _run_git_text(candidate, ["rev-parse", "--show-toplevel"]).strip()
    if not root_text:
        raise CodeExportError(f"Unable to determine Git repository root: {candidate}")

    root = Path(root_text).resolve()
    source_commit = _run_git_text(root, ["rev-parse", "--verify", "HEAD"]).strip()
    if re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", source_commit) is None:
        raise CodeExportError(f"Git returned an invalid HEAD commit: {source_commit}")
    return root, source_commit


def _list_git_blobs(repo: Path, source_commit: str) -> list[GitBlob]:
    tree = _run_git_bytes(
        repo,
        ["ls-tree", "-r", "-z", "--full-tree", source_commit],
    )
    blobs: list[GitBlob] = []
    for record in tree.split(b"\x00"):
        if not record:
            continue
        try:
            metadata, raw_path = record.split(b"\t", maxsplit=1)
            _mode, object_type, object_id = metadata.split(b" ", maxsplit=2)
            file_path = raw_path.decode("utf-8", errors="strict")
        except (ValueError, UnicodeDecodeError) as exc:
            raise CodeExportError("Git returned an invalid tree entry.") from exc

        if object_type != b"blob" or not _is_allowed_path(file_path):
            continue
        blobs.append(
            GitBlob(
                file_path=file_path,
                object_id=object_id.decode("ascii", errors="strict"),
            )
        )
    return sorted(blobs, key=lambda blob: blob.file_path)


def _is_allowed_path(file_path: str) -> bool:
    path = PurePosixPath(file_path)
    directories = {part.casefold() for part in path.parts[:-1]}
    if directories.intersection(EXCLUDED_DIRECTORIES):
        return False
    return path.suffix.casefold() in ALLOWED_EXTENSIONS


def _decode_source(file_path: str, content: bytes) -> str | None:
    if b"\x00" in content:
        LOGGER.warning("Skipping binary file: %s", file_path)
        return None
    try:
        return content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        LOGGER.warning("Skipping non-UTF-8 file: %s", file_path)
        return None


def _chunk_source(
    file_path: str,
    text: str,
    chunk_lines: int,
    overlap: int,
) -> list[CodeChunk]:
    lines = text.splitlines(keepends=True)
    if not lines:
        LOGGER.info("Skipping empty source file: %s", file_path)
        return []

    extension = PurePosixPath(file_path).suffix.casefold()
    language = LANGUAGES[extension]
    chunks: list[CodeChunk] = []
    start_index = 0
    while start_index < len(lines):
        end_index = min(start_index + chunk_lines, len(lines))
        chunks.append(
            CodeChunk(
                file_path=file_path,
                language=language,
                line_start=start_index + 1,
                line_end=end_index,
                content="".join(lines[start_index:end_index]),
            )
        )
        if end_index == len(lines):
            break
        start_index = end_index - overlap
    return chunks


def _yaml_string(value: str) -> str:
    """Return a JSON-quoted string, which is also a valid YAML scalar."""

    return json.dumps(value, ensure_ascii=False)


def _code_fence(content: str) -> str:
    longest_run = max(
        (len(match.group(0)) for match in re.finditer(r"`+", content)),
        default=0,
    )
    return "`" * max(3, longest_run + 1)


def _render_markdown(
    repo_name: str,
    source_commit: str,
    chunk: CodeChunk,
) -> str:
    evidence_id = (
        f"source_code:{repo_name}:{source_commit}:{chunk.file_path}:"
        f"{chunk.line_start}-{chunk.line_end}"
    )
    front_matter = [
        "---",
        f"evidence_id: {_yaml_string(evidence_id)}",
        "source_type: source_code",
        f"repo_name: {_yaml_string(repo_name)}",
        f"file_path: {_yaml_string(chunk.file_path)}",
        f"language: {_yaml_string(chunk.language)}",
        f"line_start: {chunk.line_start}",
        f"line_end: {chunk.line_end}",
        f"source_commit: {_yaml_string(source_commit)}",
        "---",
    ]
    fence = _code_fence(chunk.content)
    separator = "" if chunk.content.endswith(("\n", "\r")) else "\n"
    return (
        "\n".join(front_matter)
        + f"\n{fence}{chunk.language}\n"
        + chunk.content
        + separator
        + f"{fence}\n"
    )


def _destination_path(output: Path, chunk: CodeChunk) -> Path:
    path_digest = hashlib.sha256(chunk.file_path.encode("utf-8")).hexdigest()
    filename = f"{path_digest}_{chunk.line_start:07d}_{chunk.line_end:07d}.md"
    return output / filename


def export_code(
    repo: Path,
    output: Path,
    chunk_lines: int = 180,
    overlap: int = 20,
) -> list[Path]:
    """Export allowed UTF-8 source files from Git HEAD as Markdown chunks."""

    if chunk_lines < 1:
        raise CodeExportError("chunk_lines must be a positive integer.")
    if overlap < 0:
        raise CodeExportError("overlap must be zero or greater.")
    if overlap >= chunk_lines:
        raise CodeExportError("overlap must be smaller than chunk_lines.")

    repository, source_commit = _resolve_repository(repo)
    output_directory = output.expanduser().resolve()
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CodeExportError(
            f"Unable to create output directory {output_directory}: {exc}"
        ) from exc
    if not output_directory.is_dir():
        raise CodeExportError(f"Output path is not a directory: {output_directory}")

    generated_files: list[Path] = []
    for blob in _list_git_blobs(repository, source_commit):
        source_bytes = _run_git_bytes(repository, ["cat-file", "blob", blob.object_id])
        source_text = _decode_source(blob.file_path, source_bytes)
        if source_text is None:
            continue
        for chunk in _chunk_source(
            blob.file_path,
            source_text,
            chunk_lines,
            overlap,
        ):
            destination = _destination_path(output_directory, chunk)
            markdown = _render_markdown(repository.name, source_commit, chunk)
            try:
                with destination.open("w", encoding="utf-8", newline="") as handle:
                    handle.write(markdown)
            except OSError as exc:
                raise CodeExportError(
                    f"Unable to write source evidence {destination}: {exc}"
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


def _non_negative_integer(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export Git source files as line-addressable Markdown evidence."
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
        help="Directory where source Markdown files are written.",
    )
    parser.add_argument(
        "--chunk-lines",
        type=_positive_integer,
        default=180,
        help="Maximum source lines per chunk (default: 180).",
    )
    parser.add_argument(
        "--overlap",
        type=_non_negative_integer,
        default=20,
        help="Overlapping source lines between chunks (default: 20).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    try:
        generated_files = export_code(
            args.repo,
            args.output,
            args.chunk_lines,
            args.overlap,
        )
    except CodeExportError as exc:
        LOGGER.error("Source-code export failed: %s", exc)
        return 1

    LOGGER.info(
        "Exported %d source-code evidence file(s) to %s",
        len(generated_files),
        args.output.expanduser().resolve(),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
