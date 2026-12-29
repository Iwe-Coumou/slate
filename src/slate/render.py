"""Markdown to HTML. Raw HTML in a file is shown as text and unsafe links are not made
into links: the documents are partly written by agents from web sources."""

from __future__ import annotations

import re

from markdown_it import MarkdownIt

_md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
_TASK = re.compile(r"(<li>\s*(?:<p>)?)\[([ xX])\]\s")


def _slug(text: str, used: dict[str, int]) -> str:
    """GitHub's heading anchors, so links written for GitHub work here."""
    slug = re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", "-") or "section"
    n = used.get(slug, 0)
    used[slug] = n + 1
    return f"{slug}-{n}" if n else slug


def _parse(text: str) -> list:
    """The document's tokens, with an id on every heading."""
    tokens = _md.parse(text)
    used: dict[str, int] = {}
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            plain = "".join(c.content for c in tokens[i + 1].children or [])
            token.attrSet("id", _slug(plain, used))
    return tokens


def sections(text: str) -> list[tuple[str, str]]:
    """The document's plain text, as it reads on the page, cut at every heading:
    (the heading's id, "" before the first one; the text including the heading)."""
    out: list[tuple[str, list[str]]] = [("", [])]
    for token in _parse(text):
        if token.type == "heading_open":
            out.append((str(token.attrGet("id")), []))
        elif token.type == "inline":
            out[-1][1].append("".join(c.content if c.content else " " if "break" in c.type else ""
                                      for c in token.children or []))
        elif token.type in ("fence", "code_block"):
            out[-1][1].append(token.content)
    return [(anchor, " ".join(" ".join(parts).split())) for anchor, parts in out if parts]


def to_html(text: str) -> str:
    tokens = _parse(text)
    html = _md.renderer.render(tokens, _md.options, {})
    return _TASK.sub(lambda m: f'{m[1]}<span class="task" role="img" aria-label="'
                     f'{"to do" if m[2] == " " else "done"}">'
                     f'{"☐" if m[2] == " " else "☑"}</span> ', html)


def to_inline(text: str) -> str:
    """Like to_html, without the <p> around a single paragraph."""
    html = to_html(text).strip()
    if html.startswith("<p>") and html.endswith("</p>") and html.count("<p>") == 1:
        html = html[3:-4]
    return html
