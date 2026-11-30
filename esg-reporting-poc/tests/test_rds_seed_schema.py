"""The seed Lambda splits schema.sql into statements: every piece must be a complete CREATE statement."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lambda"))
from rds_seed import handler  # noqa: E402


def test_schema_splits_into_create_statements_only():
    stmts = handler.statements((ROOT / "lambda" / "rds_seed" / "schema.sql").read_text())
    assert all(s.upper().startswith("CREATE ") for s in stmts), [s[:60] for s in stmts if not s.upper().startswith("CREATE ")]
    names = [s.split("(")[0].split()[-1] for s in stmts if s.upper().startswith("CREATE TABLE")]
    assert "esg.data_adjustment" in names and len(names) == 10
    assert len(stmts) == 11  # schema + 10 tables


def test_semicolon_in_a_comment_does_not_split():
    assert handler.statements("-- a; b\nCREATE TABLE x (a INT);\n-- c; d\nCREATE TABLE y (b INT)") == ["CREATE TABLE x (a INT)", "CREATE TABLE y (b INT)"]
