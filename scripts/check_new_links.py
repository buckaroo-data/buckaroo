#!/usr/bin/env python3
"""Check the links a change adds to the docs.

The full docs link check (`pytest --check-links`) fails whenever any external
site is down or rate-limits the CI runner, whatever the PR changed. This script
looks only at URLs on lines the change adds, so a PR fails for the links it
introduces and not for ones that were already there.

A URL counts as new when it is on an added line and on no removed line of the
same diff, so a paragraph that is reflowed or moved keeps its links. Only the
published docs are checked: docs/source, docs/example-notebooks and README.md.

Each new URL gets one of three verdicts:

  ok          a 2xx answer (redirects are followed)
  broken      404, 410 or another 4xx that means "this page is not there", or a
              host name that does not resolve. Fails the check.
  unverified  401, 403, 408, 429, 5xx after retries, timeouts, connection and
              TLS errors. The site may be blocking automated clients or be down;
              that says nothing about the link, so it is reported as a warning.

Usage:
    python scripts/check_new_links.py --base origin/main    # on a branch
    python scripts/check_new_links.py --base HEAD^1         # in CI: the first parent
                                                            # of the PR merge commit
"""

from __future__ import annotations

import argparse
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

# Published docs: directories and single files whose added links get checked.
LINK_DIRS = ("docs/source/", "docs/example-notebooks/")
LINK_FILES = ("README.md",)
LINK_SUFFIXES = (".rst", ".md", ".ipynb")

# Hosts that are placeholders in examples, not links to follow.
IGNORED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "example.com", "example.org", "example.net"}

USER_AGENT = "Mozilla/5.0 (compatible; buckaroo-docs-link-check; +https://github.com/buckaroo-data/buckaroo)"

# Anything up to whitespace, a quote, a bracket or a backslash (ipynb stores text as JSON, so a
# URL is followed by \n or \"). Trailing punctuation and unbalanced ")" are trimmed afterwards.
URL_RE = re.compile(r"https?://[^\s<>\"'`\\\[\]|^]+")


# ---------------------------------------------------------------------------
# Finding new URLs
# ---------------------------------------------------------------------------


def _clean(url: str) -> str:
    while True:
        stripped = url.rstrip(".,;:!?*")
        if stripped.endswith(")") and stripped.count(")") > stripped.count("("):
            stripped = stripped[:-1]
        if stripped == url:
            return url
        url = stripped


def extract_urls(text: str) -> list[str]:
    """http(s) URLs in a line of rst, markdown or notebook JSON."""
    return [_clean(m.group(0)) for m in URL_RE.finditer(text)]


def _is_placeholder(url: str) -> bool:
    if any(c in url for c in "{}$"):
        return True
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host or "." not in host and host not in IGNORED_HOSTS:
        return True
    return host in IGNORED_HOSTS or host.endswith(".localhost") or any(host.endswith("." + h) for h in IGNORED_HOSTS)


def in_scope(path: str) -> bool:
    return path.endswith(LINK_SUFFIXES) and (path in LINK_FILES or path.startswith(LINK_DIRS))


def _diff_path(header_line: str, prefix: str) -> str | None:
    """The path in a '--- a/path' or '+++ b/path' header, None for /dev/null."""
    path = header_line[4:].split("\t")[0]
    if path == "/dev/null":
        return None
    return path[2:] if path.startswith(prefix) else path


def new_urls_from_diff(diff_text: str) -> dict[str, list[str]]:
    """URLs on added lines (and on no removed line) of a unified diff, with the files adding them."""
    added: dict[str, set[str]] = {}
    removed: set[str] = set()
    old_ok = new_ok = False
    new_path = ""
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            old_ok = new_ok = False
        elif not in_hunk:
            if line.startswith("--- "):
                old_path = _diff_path(line, "a/")
                old_ok = old_path is not None and in_scope(old_path)
            elif line.startswith("+++ "):
                path = _diff_path(line, "b/")
                new_ok = path is not None and in_scope(path)
                new_path = path or ""
            elif line.startswith("@@"):
                in_hunk = True
        elif line.startswith("@@"):
            continue
        elif line.startswith("+") and new_ok:
            for url in extract_urls(line[1:]):
                added.setdefault(url, set()).add(new_path)
        elif line.startswith("-") and old_ok:
            removed.update(extract_urls(line[1:]))
    return {url: sorted(files) for url, files in added.items() if url not in removed and not _is_placeholder(url)}


def git_diff(base: str, cwd: Path | str | None = None) -> str:
    """Diff of the published docs between the merge base of `base` and HEAD, and HEAD."""
    merge_base = subprocess.run(
        ["git", "merge-base", base, "HEAD"], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()
    pathspecs = [d.rstrip("/") for d in LINK_DIRS] + list(LINK_FILES)
    return subprocess.run(["git", "diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", merge_base, "HEAD",
        "--", *pathspecs],
        cwd=cwd, check=True, capture_output=True, text=True, errors="replace").stdout


def new_urls_since(base: str, cwd: Path | str | None = None) -> dict[str, list[str]]:
    return new_urls_from_diff(git_diff(base, cwd))


# ---------------------------------------------------------------------------
# Checking a URL
# ---------------------------------------------------------------------------


@dataclass
class LinkResult:
    url: str
    verdict: str  # "ok" | "broken" | "unverified"
    detail: str = ""


@dataclass
class _Probe:
    status: int | None = None
    error: str = ""
    dns_failed: bool = False
    retry_after: str | None = None


def _fetch(url: str, method: str, timeout: float) -> _Probe:
    request = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return _Probe(status=response.status)
    except urllib.error.HTTPError as e:
        return _Probe(status=e.code, retry_after=e.headers.get("Retry-After"))
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, socket.gaierror) and reason.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA",
            None)):
            return _Probe(error="host name does not resolve", dns_failed=True)
        return _Probe(error=str(reason))
    except (TimeoutError, OSError, ValueError) as e:
        return _Probe(error=f"{type(e).__name__}: {e}")


def _probe(url: str, timeout: float) -> _Probe:
    first = _fetch(url, "HEAD", timeout)
    if first.status is None or first.status < 400:
        return first
    # some servers refuse or mishandle HEAD
    return _fetch(url, "GET", timeout)


def _classify(p: _Probe) -> tuple[str, str]:
    if p.dns_failed:
        return "broken", p.error
    if p.status is None:
        return "unverified", p.error
    if p.status < 400:
        return "ok", f"HTTP {p.status}"
    if p.status in (401, 403, 408, 429) or p.status >= 500:
        return "unverified", f"HTTP {p.status}"
    return "broken", f"HTTP {p.status}"


def _retryable(p: _Probe) -> bool:
    if p.dns_failed:
        return False
    return p.status is None or p.status in (408, 429) or p.status >= 500


def _delay(p: _Probe, attempt: int) -> float:
    if p.retry_after:
        try:
            return min(float(p.retry_after), 10.0)
        except ValueError:
            pass
    return float(min(2 ** (attempt - 1), 8))


def check_url(url: str, *, timeout: float = 15.0, attempts: int = 3, sleep=time.sleep) -> LinkResult:
    verdict, detail = "unverified", ""
    for attempt in range(1, attempts + 1):
        probe = _probe(url, timeout)
        verdict, detail = _classify(probe)
        if verdict != "unverified" or not _retryable(probe) or attempt == attempts:
            break
        sleep(_delay(probe, attempt))
    return LinkResult(url, verdict, detail)


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------


def run(base: str, *, cwd: Path | str | None = None, check=check_url, workers: int = 8) -> int:
    new_urls = new_urls_since(base, cwd=cwd)
    if not new_urls:
        print("No new links in this change.")
        return 0
    urls = sorted(new_urls)
    print(f"Checking {len(urls)} new link(s) against {base}")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(check, urls))
    counts = {"ok": 0, "broken": 0, "unverified": 0}
    for result in results:
        counts[result.verdict] += 1
        files = new_urls[result.url]
        if result.verdict == "ok":
            print(f"ok          {result.url}")
        elif result.verdict == "broken":
            print(f"::error file={files[0]}::{result.url} is broken ({result.detail}); added in {', '.join(files)}")
        else:
            print(
                f"::warning file={files[0]}::{result.url} could not be verified ({result.detail}); "
                f"added in {', '.join(files)}")
    print(f"{len(urls)} new link(s): {counts['ok']} ok, {counts['broken']} broken, {counts['unverified']} unverified")
    return 1 if counts["broken"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="origin/main", help="revision the change is compared against")
    parser.add_argument("--timeout", type=float, default=15.0, help="seconds per request")
    parser.add_argument("--attempts", type=int, default=3, help="tries per URL when the answer looks temporary")
    args = parser.parse_args(argv)

    def check(url: str) -> LinkResult:
        return check_url(url, timeout=args.timeout, attempts=args.attempts)

    return run(args.base, check=check)


if __name__ == "__main__":
    sys.exit(main())
