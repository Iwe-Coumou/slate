from datetime import date

import pytest
from fastapi.testclient import TestClient

from slate import files, scan
from slate.render import to_html
from slate.server import create_app


@pytest.fixture
def ideas(tmp_path):
    folder = tmp_path / "a" / "ideas"
    folder.mkdir(parents=True)
    return folder


def write(folder, **files):
    for name, text in files.items():
        (folder / (name.replace("__", ".") + ".md")).write_text(text)


def one(folder):
    result = scan.scan(folder)
    assert len(result["ideas"]) == 1
    return result["ideas"][0], result["problems"]


def test_status_from_index_ignores_the_legend(ideas):
    write(ideas, INDEX="## Rules\n- not an idea\n\n## Ideas\n- x -- in progress -- does a - b\n",
          x="# x\n\nStatus: in progress\n", _template="Status: draft | done\n")
    idea, problems = one(ideas)
    assert (idea["status"], idea["summary"], problems) == ("in progress", "does a - b", [])


def test_header_wins_and_disagreement_is_a_warning(ideas):
    write(ideas, INDEX="- x -- draft -- old\n",
          x="---\nstatus: done\nsummary: new\nrepos: [a, b]\n---\n# x\n")
    idea, problems = one(ideas)
    assert (idea["status"], idea["summary"], idea["repos"]) == ("done", "new", ["a", "b"])
    assert len(problems) == 1 and "differs" in problems[0]


def test_header_without_index_needs_no_warning(ideas):
    write(ideas, x__notes="---\nstatus: benched\n---\n# x\n")
    idea, problems = one(ideas)
    assert (idea["status"], problems) == ("benched", [])


def test_no_status_and_broken_header_are_shown(ideas):
    write(ideas, x="---\nstatus: [\n---\n# x\n")
    idea, problems = one(ideas)
    assert idea["status"] == scan.NO_STATUS
    assert any("not valid YAML" in p for p in problems)


def test_nothing_disappears_silently(ideas):
    write(ideas, INDEX="- ghost -- done -- gone\n- broken line\n")
    (ideas / "bad.md").write_bytes(b"\xff\xfe\x00")
    (ideas / "sub").mkdir()
    (ideas / "pic.png").write_bytes(b"")
    result = scan.scan(ideas)
    text = "\n".join(result["problems"])
    assert {i["name"] for i in result["ideas"]} == {"ghost", "bad"}
    for part in ("ghost", "broken line", "bad.md can't be read", "sub/", "pic.png"):
        assert part in text


def test_log_merges_documents_newest_first_with_wrapped_lines(ideas):
    write(ideas, x="Status: done\n## Decisions log\n- 2026-01-02: two\n  more\n- undated\n",
          x__notes="## Log\n- 2026-01-03: three\n- 2026-01-01: one\n## Other\n- 2026-01-09: no\n")
    idea, problems = one(ideas)
    assert [e["date"] for e in idea["log"]] == ["2026-01-03", "2026-01-02", "2026-01-01"]
    assert "more" in idea["log"][1]["html"]
    assert any("without a date" in p for p in problems)


def test_same_day_log_lines_are_newest_first(ideas):
    write(ideas, x="Status: done\n## Log\n- 2026-01-01: a\n- 2026-01-02: b\n- 2026-01-02: c\n")
    assert [e["html"] for e in one(ideas)[0]["log"]] == ["c", "b", "a"]


def test_backlog_groups_and_stray_text(ideas):
    write(ideas, backlog="# B\nintro\n## G\nlead\n- **a** one\n  wrapped\n- b\nstray\n")
    b = scan.backlog(ideas)
    assert b["groups"][0]["title"] == "G" and len(b["groups"][0]["items"]) == 2
    assert "wrapped" in b["groups"][0]["items"][0]
    assert "stray" in b["problems"][0]


def test_waiting_and_checks(ideas):
    write(ideas, a="# a\nStatus: in progress\nWaiting: train `v10`,\n  then tell me\n\n## Goal\n- [x] no\n"
                   "## Acceptance checks\n- [x] one\n```\n- [ ] code\n```\n- [ ] two\n## Log\nWaiting: no\n",
          b="Status: draft\n- [x] all\n", c="Status: draft\nWaiting: nothing\n",
          d="Status: done\nWaiting: old\n", e="---\nstatus: approved\nwaiting: go\n---\n")
    got = {i["name"]: i for i in scan.scan(ideas)["ideas"]}
    assert got["a"]["waiting"] == "train <code>v10</code>, then tell me"
    assert got["a"]["checks"] == {"done": 1, "total": 2}
    assert "approve the spec" in got["b"]["waiting"] and got["b"]["checks"] == {"done": 1, "total": 1}
    assert [got[n]["waiting"] for n in "cde"] == [None, None, "go"]
    html = scan.document(ideas, "a", "spec")["html"]
    assert "Status: in progress<br" in html


def test_a_change_gives_a_new_stamp(ideas):
    write(ideas, x="Status: done\n")
    first = one(ideas)[0]["stamp"]
    (ideas / "x.md").touch()
    assert one(ideas)[0]["stamp"] == first
    write(ideas, x="Status: draft\n")
    assert one(ideas)[0]["stamp"] != first and one(ideas)[0]["status"] == "draft"


def test_search_finds_wrapped_text_and_its_heading(ideas):
    write(ideas, x="Status: done\n# T\n## The *big* one\nsome **bold**\ntext here\n", x__plan="Bold Text\n")
    hit = scan.search(ideas, one(ideas)[0], "BOLD  text")
    assert hit["total"] == 2 and hit["hits"][0]["anchor"] == "the-big-one"
    assert (hit["hits"][0]["match"], hit["hits"][0]["after"], hit["hits"][1]["doc"]) == ("bold text", " here", "plan")
    assert scan.search(ideas, one(ideas)[0], "(") is None


@pytest.mark.parametrize("old, group, new", [
    (None, "", "# Backlog\n\n## Inbox\n\n- it\n"),
    ("# B\n\n## A\n- a\n  more\n\n## C\n- c\n", "a", "# B\n\n## A\n- a\n  more\n- it\n\n## C\n- c\n"),
    ("## A\nlead\n\n## C\n", "A", "## A\nlead\n\n- it\n\n## C\n"),
    ("## A\n- a", "A", "## A\n- a\n- it\n"),
    ("## A\n- a\n", "New", "## A\n- a\n\n## New\n\n- it\n"),
    ("## A\r\n- a\r\n", "A", "## A\r\n- a\r\n- it\r\n"),
])
def test_adding_to_the_backlog_keeps_the_rest(ideas, old, group, new):
    path = ideas / "backlog.md"
    if old is not None:
        path.write_bytes(old.encode())
        path.chmod(0o664)
    files.add_to_backlog(ideas, " - it\n", group)
    assert path.read_bytes().decode() == new
    if old is not None:
        assert path.stat().st_mode & 0o777 == 0o664
    assert [p.name for p in ideas.iterdir()] == ["backlog.md"]


def test_new_api(tmp_path, ideas):
    today, old = date.today().isoformat(), "2001-01-01"
    write(ideas, x=f"Status: draft\nneedle\n## Log\n- {old}: b\n- {today}: a\n")
    cfg = tmp_path / "config.yaml"
    cfg.write_text("projects:\n - {name: a, path: a/ideas}\n - {name: b, path: nope}\n")
    client = TestClient(create_app(cfg))
    assert client.get("/slate/api/projects").json()[0]["waiting"] == 1
    assert list(client.get("/slate/api/search", params={"project": "a", "q": "needle"}).json()) == ["a/x"]
    recent = client.get("/slate/api/activity").json()
    assert [e["date"] for e in recent["entries"]] == [today] and recent["more"]
    assert len(client.get("/slate/api/activity", params={"days": 99999}).json()["entries"]) == 2
    item, page = {"project": "a", "text": "hi"}, {"X-Slate": "1"}
    assert client.post("/slate/api/backlog", json=item).status_code == 403
    assert client.post("/slate/api/backlog", json={**item, "text": " "}, headers=page).status_code == 400
    assert client.post("/slate/api/backlog", json={**item, "project": "b"}, headers=page).status_code == 400
    assert not (ideas / "backlog.md").exists()
    assert client.post("/slate/api/backlog", json=item, headers=page).json() == {"group": "Inbox"}
    assert client.get("/slate/api/board", params={"project": "a"}).json()["backlog"]["groups"][0]["items"] == ["hi"]


def test_html_and_script_links_are_not_passed_through():
    html = to_html("<script>x</script>\n\n[a](javascript:alert(1))\n\n- [x] ok\n")
    assert "<script" not in html and "href" not in html and "☑" in html


def test_api(tmp_path, ideas):
    write(ideas, x="Status: done\nRepos: a, b (only docs)\n")
    (tmp_path / "secret.md").write_text("secret")
    cfg = tmp_path / "config.yaml"
    cfg.write_text("projects:\n - {name: a, path: a/ideas}\n - {name: b, path: nope}\n - {name: c}\n")
    client = TestClient(create_app(cfg))
    assert client.get("/slate/api/projects").json()[1] == {
        "name": "b", "folder": str(tmp_path / "nope"), "found": False, "waiting": 0}
    b = client.get("/slate/api/board", params={"project": "b"}).json()
    assert [(i["name"], i["home"]) for i in b["ideas"]] == [("x", "a")]
    assert any("does not exist" in p for p in b["problems"])
    assert any("project 3" in p for p in b["problems"])
    doc = {"project": "a", "idea": "x", "kind": "spec"}
    assert client.get("/slate/api/doc", params=doc).status_code == 200
    assert client.get("/slate/api/doc", params={**doc, "idea": "../../secret"}).status_code == 404
    assert client.get("/slate/p/a/idea/x").status_code == 200
    assert client.get("/slate/api/projects", headers={"host": "evil.example"}).status_code == 400
    assert "Slate" in client.get("/").text and client.get("/slate").status_code == 200
    cfg.write_text(cfg.read_text() + "hosts: [pc.example.ts.net, '*']\n")
    client = TestClient(create_app(cfg))
    assert client.get("/slate/api/projects", headers={"host": "pc.example.ts.net"}).status_code == 200
    assert client.get("/slate/api/projects", headers={"host": "evil.example"}).status_code == 400
    cfg.unlink()
    assert client.get("/slate/api/projects").json() == []
    cfg.write_text("projects: [")
    assert "can't be read" in client.get("/slate/api/projects").json()["detail"]


def test_adding_and_removing_repos(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("one", "two", "three"):
        (tmp_path / "code" / name / ".git").mkdir(parents=True)
    (tmp_path / "code" / "three" / "docs" / "ideas").mkdir(parents=True)
    cfg = tmp_path / "config.yaml"
    cfg.write_text("# mine\nprojects:\n  - {name: one, path: ~/code/one/docs/ideas}\n\n# names\nhosts: [x.y]\n")
    client = TestClient(create_app(cfg))
    api, page = "/slate/api/projects", {"X-Slate": "1"}

    def add(folder, name="", headers=page):
        return client.post(api, json={"folder": folder, "name": name}, headers=headers)

    assert [r["name"] for r in client.get("/slate/api/nearby").json()] == ["three", "two"]
    before = cfg.read_text()
    assert add("~/code/two", headers={}).status_code == 403
    for folder, name, why in [("/etc", "", "home directory"), ("~/nope", "", "not exist"),
                              ("code/two", "", "full path"), ("", "", "Fill in"),
                              ("~/code/two", "one", "already is"), ("~/code/one", "z", "already shown"),
                              ("~/../../etc", "", "home directory")]:
        answer = add(folder, name)
        assert answer.status_code == 400 and why in answer.json()["detail"], folder
    assert cfg.read_text() == before

    assert add("~/code/two").json() == {"name": "two"}
    assert add("~/code/three/docs/ideas", "3: x").json() == {"name": "3: x"}
    assert [p["folder"] for p in client.get(api).json()] == [
        f"~/code/{n}/docs/ideas" for n in ("one", "two", "three")]
    assert client.delete(api, params={"name": "two"}).status_code == 403
    for name in ("two", "3: x"):
        assert client.delete(api, params={"name": name}, headers=page).status_code == 200
    assert cfg.read_text() == before   # comments and hosts are kept
    client.delete(api, params={"name": "one"}, headers=page)
    assert client.get(api).json() == [] and "hosts: [x.y]" in cfg.read_text()
    assert add("~/code/two").status_code == 200
