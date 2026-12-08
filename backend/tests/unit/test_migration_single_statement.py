from __future__ import annotations

import ast
import pathlib
import re

import pytest

_VERSIONS_DIR = pathlib.Path(__file__).resolve().parents[2] / "alembic" / "versions"
_STATEMENT_TUPLES = ("_UPGRADE_STATEMENTS", "_DOWNGRADE_STATEMENTS")


def _strip_dollar_blocks(sql: str) -> str:
    # Remove $$...$$ and $tag$...$tag$ blocks so internal PL/pgSQL semicolons are ignored.
    return re.sub(r"\$([a-zA-Z_]*)\$.*?\$\1\$", " ", sql, flags=re.DOTALL)


def _literal_statements(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    constants: dict[str, str] = {}
    statements: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign | ast.Assign):
            continue
        targets = [node.target] if isinstance(node, ast.AnnAssign) else node.targets
        names = [t.id for t in targets if isinstance(t, ast.Name)]
        if node.value is None or not names:
            continue
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            constants[names[0]] = node.value.value
            continue
        if names[0] in _STATEMENT_TUPLES and isinstance(node.value, ast.Tuple):
            for element in node.value.elts:
                if isinstance(element, ast.Constant) and isinstance(element.value, str):
                    statements.append(element.value)
                elif isinstance(element, ast.JoinedStr):
                    # f-strings only interpolate module-level string constants
                    rendered = "".join(
                        str(part.value)
                        if isinstance(part, ast.Constant)
                        else constants[part.value.id]
                        if isinstance(part, ast.FormattedValue)
                        and isinstance(part.value, ast.Name)
                        else ""
                        for part in element.values
                    )
                    statements.append(rendered)
    return statements


@pytest.mark.parametrize(
    "migration",
    sorted(p for p in _VERSIONS_DIR.glob("*.py") if p.name != "__init__.py"),
    ids=lambda p: p.name,
)
def test_migration_statements_are_single_commands(migration: pathlib.Path) -> None:
    statements = _literal_statements(migration)
    assert statements, f"{migration.name} must declare _UPGRADE_STATEMENTS"
    for idx, stmt in enumerate(statements):
        stripped = _strip_dollar_blocks(stmt).strip()
        non_empty_parts = [part for part in stripped.split(";") if part.strip()]
        assert len(non_empty_parts) == 1, (
            f"{migration.name} statement #{idx} has multiple SQL commands: {stmt!r}"
        )
