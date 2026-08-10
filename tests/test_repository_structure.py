from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_DIRECTORIES = (
    "configs",
    "data/raw",
    "data/generated/code",
    "data/generated/commits",
    "scripts",
    "gateway",
    "tests",
    "workflows/dify",
    "docs",
)


def test_required_directories_exist() -> None:
    missing_directories = [
        relative_path
        for relative_path in REQUIRED_DIRECTORIES
        if not (REPOSITORY_ROOT / relative_path).is_dir()
    ]

    assert not missing_directories, (
        "Missing required directories: " + ", ".join(missing_directories)
    )
