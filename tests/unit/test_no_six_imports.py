"""Architectural test: buckaroo's source must not import ``six``.

``six`` is not a declared dependency of buckaroo. It used to be installed
transitively (pandas -> python-dateutil -> six), but python-dateutil 4.0.0
dropped that requirement, so a fresh ``pip install buckaroo`` no longer
gets it and ``import buckaroo`` fails with ``No module named 'six'``.
Jobs that install from ``uv.lock`` still see dateutil 2.9 and keep ``six``,
which is why this only shows up in lockfile-free installs (wheel smoke
tests, ``uvx``).

This test parses every module under ``buckaroo/`` and asserts none of them
import ``six``. Python 3 equivalents exist for everything ``six`` offers.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest


_PKG_ROOT = Path(__file__).resolve().parents[2] / "buckaroo"


def _python_sources():
    for path in _PKG_ROOT.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        yield path


def _imports_six(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] == "six" for alias in node.names):
                yield node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and (node.module or "").split(".")[0] == "six":
                yield node.lineno


def test_no_six_imports_in_source():
    offenders: list[tuple[Path, int]] = []
    for path in _python_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for lineno in _imports_six(tree):
            offenders.append((path.relative_to(_PKG_ROOT.parent), lineno))
    if offenders:
        formatted = "\n".join(f"  {p}:{n}" for p, n in offenders)
        pytest.fail(
            "buckaroo/ source must not import six (not a declared dependency; "
            "python-dateutil 4 no longer pulls it in):\n" + formatted)
