"""The migrations make one line: each revision number used once, each building on the one before.
Two branches that each added a "0019" were merged once; Alembic kept one of them, so a database
that had run either one was marked current and never got the other's columns."""

from __future__ import annotations

import ast
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def _revisions() -> list[tuple[str, str, str | None]]:
    """(file, revision, down_revision) of every migration."""
    out = []
    for f in sorted(VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py")):
        vals = {}
        for node in ast.parse(f.read_text()).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                    and node.targets[0].id in ("revision", "down_revision"):
                vals[node.targets[0].id] = ast.literal_eval(node.value)
        out.append((f.name, vals["revision"], vals.get("down_revision")))
    return out


def test_each_migration_number_is_used_once_and_named_by_its_file():
    revs = _revisions()
    numbers = [r for _, r, _ in revs]
    assert len(numbers) == len(set(numbers)), sorted(n for n in numbers if numbers.count(n) > 1)
    for name, rev, _ in revs:
        assert name.startswith(rev + "_"), name


def test_the_migrations_are_one_line():
    revs = _revisions()
    parents = [down for _, _, down in revs]
    assert parents.count(None) == 1, "one first migration"
    assert len(parents) == len(set(parents)), "two migrations build on the same one"
    known = {r for _, r, _ in revs}
    assert all(p in known for p in parents if p is not None)
