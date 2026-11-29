import json
import re
from datetime import datetime, timedelta, timezone

import db

SENSOR_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
DEFAULT_WINDOW = timedelta(hours=24)

HISTORY_SQL = """
SELECT
    to_char(measured_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') AS measured_at,
    sensor_type, value, unit, lat, lon, status,
    normalized_value, normalized_unit, delta, note, object_key
FROM readings
WHERE sensor_id = :sensor_id
  AND measured_at >= :from_ts
  AND measured_at <= :to_ts
ORDER BY measured_at DESC
LIMIT :limit
"""


class BadRequest(Exception):
    pass


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "body": json.dumps(body, ensure_ascii=False),
    }


def parse_time(name, raw):
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        raise BadRequest(f"'{name}' must be ISO 8601, e.g. 2026-11-29T11:30:00Z")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_query(event):
    sensor_id = (event.get("pathParameters") or {}).get("sensor_id", "")
    if not SENSOR_ID.match(sensor_id):
        raise BadRequest("sensor_id must match ^[A-Za-z0-9_-]{1,64}$")
    query = event.get("queryStringParameters") or {}

    to_ts = parse_time("to", query["to"]) if query.get("to") else datetime.now(timezone.utc)
    from_ts = parse_time("from", query["from"]) if query.get("from") else to_ts - DEFAULT_WINDOW
    if from_ts > to_ts:
        raise BadRequest("'from' must not be later than 'to'")

    try:
        limit = int(query.get("limit", DEFAULT_LIMIT))
    except ValueError:
        raise BadRequest("'limit' must be an integer")
    if not 1 <= limit <= MAX_LIMIT:
        raise BadRequest(f"'limit' must be between 1 and {MAX_LIMIT}")
    return sensor_id, from_ts, to_ts, limit


def db_time(value):
    return value.strftime("%Y-%m-%d %H:%M:%S.%f")


def item(row):
    return {
        "measured_at": row["measured_at"],
        "sensor_type": row["sensor_type"],
        "value": row["value"],
        "unit": row["unit"],
        "location": {"lat": row["lat"], "lon": row["lon"]},
        "status": row["status"],
        "normalized_value": row.get("normalized_value"),
        "normalized_unit": row.get("normalized_unit"),
        "delta": row.get("delta"),
        "note": row.get("note"),
        "object_key": row.get("object_key"),
    }


def handler(event, context):
    try:
        sensor_id, from_ts, to_ts, limit = parse_query(event)
    except BadRequest as exc:
        return response(400, {"message": str(exc)})

    rows = db.rows(db.execute(HISTORY_SQL, [
        db.param("sensor_id", sensor_id),
        db.param("from_ts", db_time(from_ts), "TIMESTAMP"),
        db.param("to_ts", db_time(to_ts), "TIMESTAMP"),
        db.param("limit", limit),
    ]))
    print(f"history sensor={sensor_id} from={from_ts.isoformat()} to={to_ts.isoformat()} limit={limit} rows={len(rows)}", flush=True)
    return response(200, [item(r) for r in rows])
