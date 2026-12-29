"""Writing files. Slate writes two: its own config, and a repo's backlog.md when an item
is added on the page."""

from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path

INBOX = "Inbox"
_writing = threading.Lock()


class Refused(Exception):
    """A change that isn't made; the message says why."""


def replace(path: Path, content: bytes) -> None:
    """Write a file in one step, so nobody ever reads half of it."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        os.chmod(temp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def add_to_backlog(folder: Path, text: str, group: str = "") -> str:
    """Add one item at the end of a group of backlog.md, and return the group's name.
    Everything else in the file stays byte for byte the same."""
    text = " ".join(text.split()).removeprefix("- ").strip()
    group = " ".join(group.split()).lstrip("# ") or INBOX
    if not text:
        raise Refused("Write down the idea first.")
    if len(text) > 4000 or len(group) > 100:
        raise Refused("That is too long for the backlog.")
    if not folder.is_dir():
        raise Refused(f"{folder} does not exist yet. Create that folder first.")
    path = (folder / "backlog.md").resolve()
    with _writing:
        for _ in range(5):
            before = path.read_bytes() if path.exists() else b""
            try:
                after = _with_item(before.decode("utf-8"), text, group).encode("utf-8")
            except UnicodeDecodeError:
                raise Refused("backlog.md is not UTF-8 text, so nothing was added.") from None
            # An agent or editor may have saved it meanwhile: then start from that version.
            if (path.read_bytes() if path.exists() else b"") == before:
                replace(path, after)
                return group
    raise Refused("backlog.md keeps changing, so nothing was added. Try again.")


def _with_item(old: str, text: str, group: str) -> str:
    eol = "\r\n" if "\r\n" in old else "\n"
    if not old.strip():
        return f"# Backlog\n\n## {group}\n\n- {text}\n"
    if not old.endswith("\n"):
        old += eol
    lines = old.split("\n")   # keeps any \r, and so the file's own line ends
    end = "\r" if eol == "\r\n" else ""
    start = next((n for n, line in enumerate(lines) if line.startswith("## ")
                  and line[3:].strip().casefold() == group.casefold()), None)
    if start is None:
        return old + ("" if old.endswith(eol * 2) else eol) + f"## {group}{eol}{eol}- {text}{eol}"
    stop = next((n for n in range(start + 1, len(lines)) if lines[n].startswith(("## ", "# "))),
                len(lines))
    last = max(n for n in range(start, stop) if lines[n].strip())
    in_list = last > start and lines[last].startswith(("- ", "* ", "  "))
    lines[last + 1:last + 1] = ([] if in_list else [end]) + [f"- {text}{end}"]
    return "\n".join(lines)
