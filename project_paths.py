"""Repository-relative paths shared by CLI modules and the pre-install bootstrap."""
from __future__ import annotations

from dataclasses import dataclass, fields
import json
import os
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class ProjectPaths:
    mentis: Path
    venv: Path
    env_file: Path
    requirements_lock: Path
    model_config: Path
    pairs: Path
    smoke_data: Path
    archive: Path
    outputs: Path


def load_paths(config: Path) -> ProjectPaths:
    # JSON-compatible YAML 1.2 keeps setup and offline scoring independent of PyYAML.
    try:
        data = json.loads(config.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{config.name} must use JSON-compatible YAML: {exc}") from exc
    paths = data.get("paths") if isinstance(data, dict) else None
    expected = {field.name for field in fields(ProjectPaths)}
    if not isinstance(paths, dict) or set(paths) != expected:
        keys = set(paths) if isinstance(paths, dict) else set()
        raise ValueError(f"Invalid {config.name} path keys: {sorted(keys ^ expected)}")
    root = config.resolve().parent
    resolved = {}
    for key, value in paths.items():
        # Reject drive-relative paths and UNC shares even on a POSIX host.
        if (not isinstance(value, str) or not value.strip() or PureWindowsPath(value).anchor
                or "\\" in value or value.startswith("~")):
            raise ValueError(f"paths.{key} must be a relative path using forward slashes")
        resolved[key] = root / value
    return ProjectPaths(**resolved)


def cli_path(value: str) -> Path:
    """Resolve a CLI override relative to the repository, preserving explicit full paths."""
    return ROOT / Path(value)


def display_path(path: Path) -> str:
    """Make human-readable output portable, including for external image inputs."""
    try:
        return Path(os.path.relpath(path, ROOT)).as_posix()
    except ValueError:  # An explicit CLI override on a different Windows drive.
        return path.name


PATHS = load_paths(ROOT / "config.yaml")

if __name__ == "__main__":
    print(json.dumps({key: display_path(path) for key, path in vars(PATHS).items()}))
