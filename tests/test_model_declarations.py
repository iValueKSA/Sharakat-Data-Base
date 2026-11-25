"""Model declarations must be unambiguous and match the migrated schema."""
from __future__ import annotations

import ast
from pathlib import Path

from sqlalchemy import create_engine, inspect

from app.models import Base

ROOT = Path(__file__).resolve().parents[1]


def _class_attribute_names(node: ast.ClassDef) -> list[tuple[str, int]]:
    """Names bound directly in a class body (annotated or plain assignment)."""
    names = []
    for statement in node.body:
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            names.append((statement.target.id, statement.lineno))
        elif isinstance(statement, ast.Assign):
            names.extend((target.id, statement.lineno) for target in statement.targets if isinstance(target, ast.Name))
    return names


def test_no_model_class_declares_an_attribute_twice():
    tree = ast.parse((ROOT / "app" / "models.py").read_text(encoding="utf-8"))
    duplicates = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            seen: dict[str, int] = {}
            for name, line in _class_attribute_names(node):
                if name in seen:
                    duplicates.append(f"{node.name}.{name}: lines {seen[name]} and {line}")
                seen.setdefault(name, line)
    assert duplicates == []


def test_supersedes_document_id_matches_migration_0027(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'model.db').as_posix()}")
    Base.metadata.create_all(engine)
    inspector = inspect(engine)
    fks = [fk for fk in inspector.get_foreign_keys("opportunity_documents")
           if fk["constrained_columns"] == ["supersedes_document_id"]]
    assert len(fks) == 1
    assert fks[0]["name"] == "fk_opportunity_document_supersedes"
    assert fks[0]["referred_table"] == "opportunity_documents" and fks[0]["referred_columns"] == ["id"]
    assert (fks[0].get("options") or {}).get("ondelete") == "RESTRICT"
    index_names = {index["name"] for index in inspector.get_indexes("opportunity_documents")}
    assert "ix_opportunity_documents_supersedes_document_id" not in index_names
    assert not any("supersedes_document_id" in index["column_names"]
                   for index in inspector.get_indexes("opportunity_documents"))
    # The metadata itself, independent of the dialect.
    column = Base.metadata.tables["opportunity_documents"].c.supersedes_document_id
    assert [fk.constraint.name for fk in column.foreign_keys] == ["fk_opportunity_document_supersedes"]
    assert column.nullable is True and not column.index
