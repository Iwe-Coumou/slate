"""Reads one ideas folder: the ideas with their status and documents, and the backlog.
Read-only; files are read fresh on every call. (Grown from the STPC-UNet Studio's
ideascan.py.)

  <name>.md                                the spec
  <name>.notes.md, .research.md, .plan.md  the idea's other documents
  INDEX.md                                 optional: "- <name> -- <status> -- <summary>"
  backlog.md                               "## <group>" sections of "- " items
  _template.md                             ignored

The status and summary come from the first of these that has them:
  1. the header (YAML between --- lines) of the main file: the spec, else the notes,
     else the research, else the plan
  2. the idea's line in INDEX.md
  3. a "Status: ..." line in the main file (status only)
If two places give different statuses, that is a warning.

An idea waits for the user when its main file says so, with "waiting: ..." in the header
or a "Waiting: ..." line under the title, and by its status when it is researched or
draft. "Waiting: nothing" turns that off.

Its progress is the ticked "- [ ]" lines under "## Acceptance ..." in the main file, or
all of them if there is no such section.

Anything that doesn't fit is returned under `problems`, never dropped silently.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path

import yaml

from .render import sections, to_html, to_inline

STATUSES = ["benched", "researching", "researched", "draft", "approved", "in progress",
            "done", "dropped"]
NO_STATUS = "no status"
FINISHED = {"done", "dropped"}
WAITING_BY_STATUS = {"researched": "decide what to do with the research",
                     "draft": "approve the spec, or say what to change"}
NOT_WAITING = {"", "-", "no", "none", "nothing", "false"}
KINDS = {"notes": ".notes.md", "research": ".research.md", "spec": ".md", "plan": ".plan.md"}
MAIN_ORDER = ["spec", "notes", "research", "plan"]
NOT_IDEAS = {"index.md", "backlog.md", "_template.md", "readme.md"}

_INDEX_LINE = re.compile(r"^-\s+(?P<name>[A-Za-z0-9][\w.-]*)\s+--\s+(?P<status>.+?)\s+--\s+"
                         r"(?P<summary>.+?)\s*$")
_LOG_HEAD = re.compile(r"^##\s+(decisions\s+)?log\s*$", re.I)
_LOG_LINE = re.compile(r"^[-*]\s+(\d{4}-\d{2}-\d{2})\s*:?\s*(.*)$")
_STATUS_LINE = re.compile(r"^Status:[ \t]*(.+?)[ \t]*$", re.M)
_REPOS_LINE = re.compile(r"^Repos:[ \t]*(.+?)[ \t]*$", re.M)
_WAITING_LINE = re.compile(r"^Waiting:[ \t]*(.*(?:\n[ \t]+\S.*)*)", re.M)   # may be wrapped
_FACT_LINE = re.compile(r"^((?:Status|Repos|Waiting):.*\S)[ \t]*\n(?=(?:Status|Repos|Waiting):)", re.M)
_CHECK = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s")


def _read(path: Path, problems: list[str]) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        problems.append(f"{path.name} can't be read: it is not UTF-8 text")
    except OSError as e:
        problems.append(f"{path.name} can't be read: {e.strerror or e}")
    return None


def _kind_of(filename: str) -> tuple[str, str] | None:
    """(idea name, kind) of a document's file name, or None for anything else."""
    if filename.lower() in NOT_IDEAS or not filename.endswith(".md"):
        return None
    for kind in ("notes", "research", "plan", "spec"):
        suffix = KINDS[kind]
        if filename.endswith(suffix) and len(filename) > len(suffix):
            return filename[: -len(suffix)], kind
    return None


def split_header(text: str) -> tuple[dict, str, str | None]:
    """(header fields, the text after the header, what is wrong with the header)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text, None
    end = next((n for n, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        return {}, text, None   # a horizontal rule, not a header
    raw, body = "\n".join(lines[1:end]), "\n".join(lines[end + 1:])
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" (line {mark.line + 2})" if mark else ""
        return {}, text, f"the header is not valid YAML{where}"
    if data is None:
        return {}, body, None
    if not isinstance(data, dict):
        return {}, text, "the header is not a list of 'key: value' lines"
    return {str(k).lower(): v for k, v in data.items()}, body, None


def _index(folder: Path, problems: list[str]) -> dict[str, dict]:
    path = folder / "INDEX.md"
    if not path.exists():
        return {}
    text = _read(path, problems)
    if text is None:
        return {}
    lines = text.splitlines()
    # With a "## Ideas" section only its lines are ideas: the sections before it
    # (the status legend and its rules) may have "- " lines of their own.
    heads = [n for n, line in enumerate(lines) if line.startswith("## ")]
    start = next((n for n in heads if lines[n][3:].strip().lower() == "ideas"), None)
    end = len(lines) if start is None else next((n for n in heads if n > start), len(lines))
    out: dict[str, dict] = {}
    for n in range(0 if start is None else start + 1, end):
        if not lines[n].startswith("- "):
            continue
        m = _INDEX_LINE.match(lines[n])
        if not m:
            problems.append(f"INDEX.md line {n + 1} is not '- name -- status -- summary': "
                            f"{lines[n]}")
        elif m["name"] in out:
            problems.append(f"{m['name']} is listed twice in INDEX.md; the first line is used")
        else:
            out[m["name"]] = {"status": _norm(m["status"]), "summary": m["summary"]}
    return out


def _norm(status: object) -> str:
    return " ".join(str(status).lower().replace("_", " ").split())


def _continue(parts: list[str], line: str) -> None:
    """Add an indented line to a list item, keeping nested lists and code intact."""
    parts.append(line[2:] if line.startswith("  ") else line)


def _log(text: str, kind: str, filename: str, problems: list[str]) -> list[dict]:
    """The dated lines of a document's Log / Decisions log section(s)."""
    out: list[dict] = []
    inside, current = False, None
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith(("## ", "# ")):
            inside, current = bool(_LOG_HEAD.match(line)), None
            continue
        if not inside or not line.strip():
            continue
        m = _LOG_LINE.match(line)
        if m:
            current = {"date": m[1], "parts": [m[2]], "doc": kind}
            out.append(current)
        elif current and line.startswith("  "):
            _continue(current["parts"], line)
        elif line.startswith(("- ", "* ")):
            current = None
            problems.append(f"{filename}: log line without a date: {line[:90]}")
    # Newest first, also within a day: logs are written top to bottom, unless the dates
    # show that this one has its newest line at the top.
    if out and out[0]["date"] <= out[-1]["date"]:
        out.reverse()
    return [{"date": e["date"], "doc": kind, "html": to_inline("\n".join(e["parts"]))}
            for e in out]


def _repos(value: object) -> list[str]:
    """Repo names from a header list or a "Repos: a, b (remark)" line."""
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    bare = re.sub(r"\([^)]*\)?", "", str(value or ""))
    return [r.strip() for r in bare.split(",") if r.strip()]


def _waiting(header: dict, intro: str, status: str) -> str | None:
    """What the user has to do before the idea can go on, or None."""
    if status in FINISHED:
        return None
    if "waiting" in header:
        said = str(header["waiting"] if header["waiting"] is not None else "")
    elif m := _WAITING_LINE.search(intro):
        said = m[1]
    else:
        return WAITING_BY_STATUS.get(status)
    said = " ".join(said.split())
    return None if said.lower().rstrip(".") in NOT_WAITING else said


def _checks(body: str) -> dict:
    """How many of the acceptance checks are ticked."""
    every, accepted = [], []
    found = inside = fenced = False
    for line in body.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif fenced:
            continue
        elif line.startswith(("# ", "## ")):
            inside = line.lower().startswith("## acceptance")
            found = found or inside
        elif m := _CHECK.match(line):
            every.append(m[1] != " ")
            if inside:
                accepted.append(m[1] != " ")
    counted = accepted if found else every
    return {"done": sum(counted), "total": len(counted)}


_scanned: dict[Path, tuple[tuple, dict]] = {}


def scan(folder: Path) -> dict:
    """{"ideas": [...], "problems": [...]} for one folder. Never raises on bad content.
    The files are looked at on every call, but only read again when one has changed.
    The result is shared: don't change it."""
    try:
        now = tuple(sorted((p.name, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
                           for p in folder.iterdir() for st in [p.stat()]))
    except OSError:
        return _scan(folder)
    if folder not in _scanned or _scanned[folder][0] != now:
        _scanned[folder] = (now, _scan(folder))
    return _scanned[folder][1]


def _scan(folder: Path) -> dict:
    problems: list[str] = []
    if not folder.is_dir():
        what = "is not a folder" if folder.exists() else "does not exist"
        return {"ideas": [], "problems": [f"{folder} {what}"]}
    try:
        entries = sorted(folder.iterdir())
    except OSError as e:
        return {"ideas": [], "problems": [f"{folder} can't be read: {e.strerror or e}"]}

    listed = _index(folder, problems)
    docs: dict[str, dict[str, Path]] = {}
    for p in entries:
        if p.name.startswith("."):
            continue
        if p.is_dir():
            problems.append(f"{p.name}/ is a subfolder; files in it are not shown")
        elif hit := _kind_of(p.name):
            docs.setdefault(hit[0], {})[hit[1]] = p
        elif p.name.lower() not in NOT_IDEAS:
            problems.append(f"{p.name} is not a markdown file, so it is not shown")

    ideas = [_idea(name, docs.get(name, {}), listed.get(name), bool(listed), problems)
             for name in [*listed, *sorted(set(docs) - set(listed))]]
    return {"ideas": ideas, "problems": problems}


def _idea(name: str, found: dict[str, Path], line: dict | None, has_index: bool,
          problems: list[str]) -> dict:
    mine: list[str] = []
    if not found:
        mine.append(f"{name}: listed in INDEX.md but has no documents")
    main = next((k for k in MAIN_ORDER if k in found), None)
    header: dict = {}
    body = ""
    log: list[dict] = []
    content = hashlib.sha1()
    modified: dict[str, float] = {}
    for kind in KINDS:
        if kind not in found:
            continue
        path = found[kind]
        try:
            modified[kind] = path.stat().st_mtime
        except OSError:
            modified[kind] = 0
        text = _read(path, mine)
        if text is None:
            continue
        content.update(f"{kind}\0{text}\0".encode())
        fields, rest, wrong = split_header(text)
        if wrong:
            mine.append(f"{path.name}: {wrong}")
        if kind == main:
            header, body = fields, rest
        elif "status" in fields:
            mine.append(f"{path.name} has a status in its header, but {found[main].name} "
                        "is the main file, so it is not used")
        log += _log(rest, kind, path.name, mine)
    log.sort(key=lambda e: e["date"], reverse=True)   # stable: same-day order kept

    intro = re.split(r"^## ", body, maxsplit=1, flags=re.M)[0]   # above the first section
    m = _STATUS_LINE.search(intro)
    in_text = _norm(re.sub(r"\(.*", "", m[1])) if m and "|" not in m[1] else None
    said = {"its header": _norm(header["status"]) if header.get("status") else None,
            "INDEX.md": line["status"] if line else None,
            "its Status line": in_text}
    said = {where: s for where, s in said.items() if s}
    if len(set(said.values())) > 1:
        mine.append(f"{name}: the status differs: "
                    + ", ".join(f"{s!r} in {where}" for where, s in said.items())
                    + f". Showing {next(iter(said.values()))!r}")
    status = next(iter(said.values()), NO_STATUS)
    if status == NO_STATUS:
        mine.append(f"{name}: no status in its main file or INDEX.md")
    elif status not in STATUSES:
        mine.append(f"{name}: {status!r} is not one of the known statuses")
    if has_index and line is None and "its header" not in said:
        mine.append(f"{name}: has documents but no line in INDEX.md")

    m = _REPOS_LINE.search(intro)
    problems += mine
    summary = str(header.get("summary") or (line or {}).get("summary") or "")
    content.update(f"{status}\0{summary}".encode())
    waiting = _waiting(header, intro, status)
    return {"name": name, "status": status, "summary": summary,
            "waiting": to_inline(waiting) if waiting else None, "checks": _checks(body),
            "stamp": content.hexdigest()[:12],   # changes whenever the idea does
            "repos": _repos(header.get("repos") or (m[1] if m else "")),
            "docs": modified, "log": log, "last": log[0]["date"] if log else None,
            "problems": mine}


def backlog(folder: Path) -> dict:
    """backlog.md as an intro and groups of items, all as HTML."""
    problems: list[str] = []
    path = folder / "backlog.md"
    text = _read(path, problems) if path.is_file() else None
    if text is None:
        return {"found": path.is_file(), "intro": "", "groups": [], "problems": problems}
    intro: list[str] = []
    groups: list[dict] = []
    for n, line in enumerate(split_header(text)[1].splitlines(), 1):
        if line.startswith("# "):
            continue
        if line.startswith("## "):
            groups.append({"title": line[3:].strip(), "lead": [], "items": []})
        elif not groups:
            intro.append(line)
        elif line.startswith(("- ", "* ")):
            groups[-1]["items"].append([line[2:]])
        elif not groups[-1]["items"]:
            groups[-1]["lead"].append(line)
        elif line.startswith("  ") or not line.strip():
            _continue(groups[-1]["items"][-1], line)
        else:
            problems.append(f"backlog.md: text after the items of {groups[-1]['title']!r} "
                            f"is not part of an item: {line[:90]}")
    return {"found": True, "intro": to_html("\n".join(intro)), "problems": problems,
            "groups": [{"title": g["title"], "lead": to_html("\n".join(g["lead"])),
                        "items": [to_inline("\n".join(i).strip()) for i in g["items"]]}
                       for g in groups]}


def document(folder: Path, name: str, kind: str) -> dict | None:
    """One document as HTML, or None if there is no such document. The name is matched
    against the folder's own files, so it can't point outside it."""
    try:
        path = next((p for p in folder.iterdir()
                     if p.is_file() and _kind_of(p.name) == (name, kind)), None)
    except OSError:
        return None
    if path is None:
        return None
    problems: list[str] = []
    text = _read(path, problems)
    body = split_header(text)[1] if text is not None else ""
    # Keep "Status:", "Repos:" and "Waiting:" on lines of their own.
    intro = re.split(r"^## ", body, maxsplit=1, flags=re.M)[0]
    body = _FACT_LINE.sub(r"\1\\\n", intro) + body[len(intro):]
    return {"file": str(path), "problems": problems, "html": to_html(body)}


@lru_cache(maxsize=512)
def _sections(path: Path, _modified: int, _size: int) -> list[tuple[str, str]]:
    return sections(split_header(path.read_text(encoding="utf-8"))[1])


def search(folder: Path, idea: dict, query: str, most: int = 2) -> dict | None:
    """Where an idea's documents contain the query: the number of matches and the first
    few, each with its document, the heading it is under and the text around it."""
    pattern = re.compile(re.escape(" ".join(query.split())), re.I)
    total, hits = 0, []
    for kind in MAIN_ORDER:
        if kind not in idea["docs"]:
            continue
        path = folder / f"{idea['name']}{KINDS[kind]}"
        try:
            st = path.stat()
            parts = _sections(path, st.st_mtime_ns, st.st_size)
        except (OSError, UnicodeDecodeError):
            continue   # the board already warns about it
        for anchor, text in parts:
            for m in pattern.finditer(text):
                total += 1
                if len(hits) < most:
                    start, end = max(0, m.start() - 50), m.end() + 70
                    hits.append({"doc": kind, "anchor": anchor, "match": m[0],
                                 "before": ("…" if start else "") + text[start:m.start()],
                                 "after": text[m.end():end] + ("…" if end < len(text) else "")})
    return {"total": total, "hits": hits} if total else None
