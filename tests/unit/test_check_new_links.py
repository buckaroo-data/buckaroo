"""Tests for scripts/check_new_links.py, the CI check for links a PR adds to the docs."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from check_new_links import LinkResult, check_url, extract_urls, new_urls_from_diff, new_urls_since, run  # noqa: E402


# ---------------------------------------------------------------------------
# extract_urls
# ---------------------------------------------------------------------------


def test_extract_urls_markdown_and_rst():
    text = "see [docs](https://example.org/a/b) and `site <https://foo.dev/x?y=1>`_ too"
    assert extract_urls(text) == ["https://example.org/a/b", "https://foo.dev/x?y=1"]


def test_extract_urls_notebook_json_line():
    # ipynb stores markdown cells as JSON strings: quotes are escaped, newlines are \n
    line = '    "Watch the [intro](https://youtu.be/3Tf3lnuZcj8) first.\\n",'
    assert extract_urls(line) == ["https://youtu.be/3Tf3lnuZcj8"]


def test_extract_urls_strips_trailing_punctuation():
    assert extract_urls("Go to https://foo.dev/page.") == ["https://foo.dev/page"]
    assert extract_urls("(see https://foo.dev/page), then") == ["https://foo.dev/page"]
    assert extract_urls("**https://foo.dev/page**") == ["https://foo.dev/page"]


def test_extract_urls_keeps_balanced_parentheses():
    assert extract_urls("[x](https://en.wikipedia.org/wiki/Foo_(bar))") == ["https://en.wikipedia.org/wiki/Foo_(bar)"]


def test_extract_urls_none():
    assert extract_urls("no links here, just www.foo.dev and ftp://x") == []


# ---------------------------------------------------------------------------
# new_urls_from_diff
# ---------------------------------------------------------------------------


def make_diff(path, added=(), removed=()):
    lines = [f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ b/{path}", "@@ -1,1 +1,1 @@"]
    lines += [f"-{r}" for r in removed]
    lines += [f"+{a}" for a in added]
    return "\n".join(lines) + "\n"


def test_new_urls_from_diff_reports_added_url_with_its_file():
    diff = make_diff("docs/source/using.rst", added=["See https://foo.dev/new for more"])
    assert new_urls_from_diff(diff) == {"https://foo.dev/new": ["docs/source/using.rst"]}


def test_new_urls_from_diff_ignores_diff_headers():
    diff = make_diff("docs/source/using.rst", added=["nothing here"])
    assert new_urls_from_diff(diff) == {}


def test_new_urls_from_diff_url_on_added_and_removed_lines_is_not_new():
    # a paragraph that was reflowed or moved keeps its links
    diff = make_diff("docs/source/using.rst", added=["A reflowed line with https://foo.dev/old in it"],
        removed=["The old line with https://foo.dev/old in it"])
    assert new_urls_from_diff(diff) == {}


def test_new_urls_from_diff_url_moved_between_files_is_not_new():
    diff = make_diff("docs/source/a.rst", removed=["https://foo.dev/moved"]) + make_diff(
        "docs/source/b.rst", added=["https://foo.dev/moved"])
    assert new_urls_from_diff(diff) == {}


def test_new_urls_from_diff_removed_only_is_not_new():
    diff = make_diff("docs/source/using.rst", removed=["https://foo.dev/gone"])
    assert new_urls_from_diff(diff) == {}


def test_new_urls_from_diff_only_published_doc_files():
    diff = (
        make_diff("buckaroo/foo.py", added=["# https://foo.dev/in-code"])
        + make_diff("docs/plans/idea.md", added=["https://foo.dev/in-plans"])
        + make_diff("CHANGELOG.md", added=["https://foo.dev/changelog"])
        + make_diff("docs/source/using.rst", added=["https://foo.dev/in-rst"])
        + make_diff("docs/source/articles/post.md", added=["https://foo.dev/in-article"])
        + make_diff("docs/example-notebooks/Full-tour.ipynb", added=['"[v](https://foo.dev/in-nb)\\n",'])
        + make_diff("README.md", added=["https://foo.dev/in-readme"])
    )
    assert sorted(new_urls_from_diff(diff)) == ["https://foo.dev/in-article", "https://foo.dev/in-nb",
        "https://foo.dev/in-readme", "https://foo.dev/in-rst"]


def test_new_urls_from_diff_skips_placeholder_hosts():
    diff = make_diff("docs/source/using.rst",
        added=["Open http://localhost:8700/ then", "or http://127.0.0.1:8000/x", "or https://example.com/foo",
            "or https://{host}/path", "and https://real.dev/ok"])
    assert list(new_urls_from_diff(diff)) == ["https://real.dev/ok"]


def test_new_urls_from_diff_lists_every_file_that_adds_the_url():
    diff = make_diff("docs/source/a.rst", added=["https://foo.dev/x"]) + make_diff(
        "docs/source/b.rst", added=["https://foo.dev/x"])
    assert new_urls_from_diff(diff) == {"https://foo.dev/x": ["docs/source/a.rst", "docs/source/b.rst"]}


# ---------------------------------------------------------------------------
# new_urls_since: runs git against a real repository
# ---------------------------------------------------------------------------


def git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env)


def test_new_urls_since_uses_merge_base(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    doc = tmp_path / "docs" / "source"
    doc.mkdir(parents=True)
    (doc / "using.rst").write_text("old https://foo.dev/old\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "switch", "-q", "-c", "pr")
    (doc / "using.rst").write_text("old https://foo.dev/old\nnew https://foo.dev/new\n")
    git(tmp_path, "commit", "-q", "-am", "pr change")
    # main moves on after the PR branched; its links are not the PR's
    git(tmp_path, "switch", "-q", "main")
    (doc / "other.rst").write_text("https://foo.dev/from-main\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "main moves")
    git(tmp_path, "switch", "-q", "pr")
    assert new_urls_since("main", cwd=tmp_path) == {"https://foo.dev/new": ["docs/source/using.rst"]}


# ---------------------------------------------------------------------------
# check_url: a local server answers with each status
# ---------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    hits: dict = {}

    def log_message(self, *args):
        pass

    def respond(self, head):
        path = self.path
        Handler.hits[path] = Handler.hits.get(path, 0) + 1
        n = Handler.hits[path]
        status, headers = 200, {}
        if path == "/gone":
            status = 404
        elif path == "/removed":
            status = 410
        elif path == "/limited":
            status, headers = 429, {"Retry-After": "0"}
        elif path == "/forbidden":
            status = 403
        elif path == "/flaky":
            status = 503 if n <= 2 else 200  # HEAD and the GET fallback of the first attempt
        elif path == "/no-head":
            status = 405 if head else 200
        elif path == "/redirect-ok":
            status, headers = 301, {"Location": "/ok"}
        elif path == "/redirect-gone":
            status, headers = 301, {"Location": "/gone"}
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):
        self.respond(head=True)

    def do_GET(self):
        self.respond(head=False)


@pytest.fixture
def server():
    Handler.hits = {}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def verdict(url, **kw):
    return check_url(url, sleep=lambda s: None, timeout=5, **kw).verdict


def test_check_url_ok(server):
    assert verdict(server + "/ok") == "ok"


@pytest.mark.parametrize("path", ["/gone", "/removed"])
def test_check_url_dead_page_is_broken(server, path):
    assert verdict(server + path) == "broken"


def test_check_url_rate_limited_is_unverified_after_retries(server):
    assert verdict(server + "/limited", attempts=3) == "unverified"
    assert Handler.hits["/limited"] >= 3


def test_check_url_forbidden_is_unverified(server):
    # sites that block automated clients answer 403; that says nothing about the link
    assert verdict(server + "/forbidden") == "unverified"


def test_check_url_retries_server_errors(server):
    assert verdict(server + "/flaky", attempts=3) == "ok"


def test_check_url_falls_back_to_get_when_head_is_refused(server):
    assert verdict(server + "/no-head") == "ok"


def test_check_url_follows_redirects(server):
    assert verdict(server + "/redirect-ok") == "ok"
    assert verdict(server + "/redirect-gone") == "broken"


def test_check_url_unresolvable_host_is_broken():
    assert verdict("http://buckaroo-link-check.invalid/x") == "broken"


# ---------------------------------------------------------------------------
# run: exit code and report
# ---------------------------------------------------------------------------


def fake_checker(verdicts):
    def check(url, **kw):
        return LinkResult(url, verdicts[url], f"fake {verdicts[url]}")

    return check


def make_repo_with_new_links(tmp_path, links):
    git(tmp_path, "init", "-q", "-b", "main")
    doc = tmp_path / "docs" / "source"
    doc.mkdir(parents=True)
    (doc / "using.rst").write_text("start\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "switch", "-q", "-c", "pr")
    (doc / "using.rst").write_text("start\nchanged text\n" + "".join(f"{u}\n" for u in links))
    git(tmp_path, "commit", "-q", "-am", "pr")


def test_run_fails_only_on_broken_links(tmp_path, capsys):
    links = ["https://a.dev/ok", "https://a.dev/dead", "https://a.dev/blocked"]
    make_repo_with_new_links(tmp_path, links)
    check = fake_checker({links[0]: "ok", links[1]: "broken", links[2]: "unverified"})
    assert run("main", cwd=tmp_path, check=check) == 1
    out = capsys.readouterr().out
    assert "::error file=docs/source/using.rst" in out and "https://a.dev/dead" in out
    assert "::warning file=docs/source/using.rst" in out and "https://a.dev/blocked" in out


def test_run_passes_when_links_are_ok_or_unverified(tmp_path):
    links = ["https://a.dev/ok", "https://a.dev/blocked"]
    make_repo_with_new_links(tmp_path, links)
    assert run("main", cwd=tmp_path, check=fake_checker({links[0]: "ok", links[1]: "unverified"})) == 0


def test_run_passes_with_no_new_links(tmp_path, capsys):
    make_repo_with_new_links(tmp_path, [])
    assert run("main", cwd=tmp_path, check=fake_checker({})) == 0
    assert "No new links" in capsys.readouterr().out
