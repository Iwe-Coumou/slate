"""The config file: which folders to show, under which names. Read on every request, and
changed only by add() and remove(), for the settings on the page."""

from __future__ import annotations

import io
import threading
from dataclasses import dataclass
from pathlib import Path

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

from . import files
from .files import Refused

IDEAS = Path("docs/ideas")   # where a repo keeps its ideas
_writing = threading.Lock()


class ConfigError(Exception):
    """The config can't be used at all; the message says what to fix."""


@dataclass(frozen=True)
class Project:
    name: str
    path: Path


def hosts(path: Path) -> list[str]:
    """Extra host names the server answers to (`hosts:`), e.g. a tailscale name. Read once
    at startup. A config that can't be read gives none; the page reports what is wrong."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return []
    names = data.get("hosts") if isinstance(data, dict) else None
    # "*" would switch the check off, so only plain names count.
    return [n for n in names if isinstance(n, str) and "*" not in n] \
        if isinstance(names, list) else []


def load(path: Path) -> tuple[list[Project], list[str]]:
    """The usable projects, and a warning for every entry that isn't usable."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], []
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ConfigError(f"{path} can't be read: {e}") from None

    if data is not None and not isinstance(data, dict):
        raise ConfigError(f"{path} should have a 'projects:' list with a name and a path for each.")
    entries = (data or {}).get("projects") or []
    if not isinstance(entries, list):
        raise ConfigError(f"'projects:' in {path} should be a list with a name and a path for each.")
    projects: list[Project] = []
    warnings: list[str] = []
    for n, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or not entry.get("name") or not entry.get("path"):
            warnings.append(f"config: project {n} needs both a name and a path")
            continue
        name = str(entry["name"])
        if any(p.name == name for p in projects):
            warnings.append(f"config: the name {name} is used twice; only the first is shown")
            continue
        folder = Path(str(entry["path"])).expanduser()
        if not folder.is_absolute():
            folder = path.resolve().parent / folder
        projects.append(Project(name, folder))
    return projects, warnings


def repo_of(folder: Path) -> Path | None:
    """The git repo a folder is in (the folder doesn't have to exist)."""
    return next((p for p in (folder, *folder.parents) if (p / ".git").exists()), None)


def tilde(path: Path) -> str:
    home = Path.home()
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def nearby(projects: list[Project]) -> list[Path]:
    """Git repos next to the ones in the config that aren't in it yet; those that
    already have an ideas folder first."""
    known = {r.resolve() for p in projects if (r := repo_of(p.path))}
    found: set[Path] = set()
    for parent in {r.parent for r in known}:
        try:
            found |= {p.resolve() for p in parent.iterdir() if (p / ".git").exists()}
        except OSError:
            continue
    return sorted(found - known, key=lambda p: (not (p / IDEAS).is_dir(), p.name.lower()))


def add(path: Path, folder: str, name: str = "") -> str:
    """Add a repo, or a folder with ideas, and return the name it got. Only folders in
    the home directory: the page may be open to other devices, and what is added
    becomes readable there. (Editing the file by hand has no such limit.)"""
    if not folder.strip():
        raise Refused("Fill in the folder of the repo.")
    try:
        target = Path(folder.strip()).expanduser()
    except RuntimeError:
        raise Refused(f"{folder} is not a folder on this computer.") from None
    if not target.is_absolute():
        raise Refused("Give the full path, starting with / or ~/.")
    target = target.resolve()
    if not target.is_relative_to(Path.home().resolve()):
        raise Refused("Only folders in your home directory can be added here. "
                      "Add others in config.yaml.")
    if not target.is_dir():
        raise Refused(f"{target} does not exist.")
    repo = repo_of(target)
    if (target / ".git").exists():
        target = target / IDEAS
    name = name.strip() or (repo or target).name
    with _writing:
        projects, _ = load(path)
        if any(p.name == name for p in projects):
            raise Refused(f"There already is a repo called {name}. Give this one another name.")
        if same := next((p for p in projects if p.path.resolve() == target.resolve()), None):
            raise Refused(f"That folder is already shown, as {same.name}.")
        entry = CommentedMap(name=name, path=tilde(target))
        entry.fa.set_flow_style()
        _change(path, lambda entries: entries.append(entry))
    return name


def remove(path: Path, name: str) -> None:
    """Take a repo out of the config. Its files are not touched."""
    with _writing:
        if all(p.name != name for p in load(path)[0]):
            raise Refused(f"There is no repo called {name}.")

        def drop(entries: list) -> None:
            for n, entry in enumerate(entries):
                if isinstance(entry, dict) and str(entry.get("name")) == name and entry.get("path"):
                    del entries[n]
                    return
        _change(path, drop)


def _change(path: Path, change) -> None:
    """Rewrite the config through `change`, keeping comments; all or nothing."""
    ryaml = YAML()
    ryaml.width = 10_000
    ryaml.preserve_quotes = True
    ryaml.indent(mapping=2, sequence=4, offset=2)
    path = path.resolve()
    data = ryaml.load(path.read_text(encoding="utf-8")) if path.exists() else None
    if data is None:
        data = CommentedMap()
    if not data.get("projects"):
        data["projects"] = []
    change(data["projects"])
    out = io.StringIO()
    ryaml.dump(data, out)
    files.replace(path, out.getvalue().encode("utf-8"))
