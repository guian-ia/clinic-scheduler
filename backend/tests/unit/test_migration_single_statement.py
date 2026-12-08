from __future__ import annotations

import ast
import pathlib
import re


def _strip_dollar_blocks(sql: str) -> str:
    # Remove $$...$$ and $tag$...$tag$ blocks so internal PL/pgSQL semicolons are ignored.
    return re.sub(r"\$([a-zA-Z_]*)\$.*?\$\1\$", " ", sql, flags=re.DOTALL)


def test_initial_migration_statements_are_single_commands() -> None:
    migration_path = (
        pathlib.Path(__file__).resolve().parents[2]
        / "alembic"
        / "versions"
        / "0001_initial_schema.py"
    )
    tree = ast.parse(migration_path.read_text(encoding="utf-8"))

    statements: list[str] = []
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "_UPGRADE_STATEMENTS"
            and node.value is not None
        ):
            evaluated = ast.literal_eval(node.value)
            assert isinstance(evaluated, tuple)
            statements.extend(str(item) for item in evaluated)

    assert len(statements) > 20
    for idx, stmt in enumerate(statements):
        stripped = _strip_dollar_blocks(stmt).strip()
        non_empty_parts = [part for part in stripped.split(";") if part.strip()]
        assert len(non_empty_parts) == 1, f"Statement #{idx} has multiple SQL commands: {stmt!r}"
