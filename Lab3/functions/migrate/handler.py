from pathlib import Path

import db

SCHEMA = Path(__file__).with_name("schema.sql")


def handler(event, context):
    statements = [s.strip() for s in SCHEMA.read_text(encoding="utf-8").split(";") if s.strip()]
    for statement in statements:
        db.execute(statement)
        print(f"applied: {statement.splitlines()[0]}", flush=True)
    return {"applied": len(statements)}
