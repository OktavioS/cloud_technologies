import json
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from botocore.config import Config
from boto3.dynamodb.conditions import Key

import db

SENSOR_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
DEFAULT_WINDOW = timedelta(hours=24)
SOURCES = ("sql", "nosql")
RAW_TABLE = os.getenv("RAW_TABLE", "")
raw_table = boto3.resource("dynamodb").Table(RAW_TABLE) if RAW_TABLE else None
BUCKET = os.getenv("BUCKET", "")
IMAGE_URL_TTL_SECONDS = int(os.getenv("IMAGE_URL_TTL_SECONDS", "900"))
REGION = os.environ.get("AWS_REGION", "eu-north-1")
s3 = boto3.client(
    "s3",
    region_name=REGION,
    endpoint_url=f"https://s3.{REGION}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)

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

    source = query.get("source", "sql")
    if source not in SOURCES:
        raise BadRequest(f"'source' must be one of {', '.join(SOURCES)}")
    if source == "nosql" and raw_table is None:
        raise BadRequest("NoSQL store is not configured")
    return sensor_id, from_ts, to_ts, limit, source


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


def plain(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def sort_key(value):
    return value.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def from_sql(sensor_id, from_ts, to_ts, limit):
    rows = db.rows(db.execute(HISTORY_SQL, [
        db.param("sensor_id", sensor_id),
        db.param("from_ts", db_time(from_ts), "TIMESTAMP"),
        db.param("to_ts", db_time(to_ts), "TIMESTAMP"),
        db.param("limit", limit),
    ]))
    return [item(r) for r in rows]


def from_nosql(sensor_id, from_ts, to_ts, limit):
    condition = Key("sensor_id").eq(sensor_id) & Key("measured_at").between(sort_key(from_ts), sort_key(to_ts))
    items, start = [], None
    while len(items) < limit:
        kwargs = {"KeyConditionExpression": condition, "ScanIndexForward": False, "Limit": limit - len(items)}
        if start:
            kwargs["ExclusiveStartKey"] = start
        page = raw_table.query(**kwargs)
        items.extend(page["Items"])
        start = page.get("LastEvaluatedKey")
        if not start:
            break
    return [
        {
            "measured_at": i["measured_at_original"],
            "sensor_type": i["sensor_type"],
            "value": plain(i["value"]),
            "unit": i["unit"],
            "location": plain(i["location"]),
            "object_key": i.get("object_key"),
            "message_id": i["message_id"],
            "received_at": i["received_at"],
        }
        for i in items
    ]


def add_image_urls(items):
    for entry in items:
        if entry.get("object_key") and BUCKET:
            entry["image_url"] = s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": BUCKET, "Key": entry["object_key"]},
                ExpiresIn=IMAGE_URL_TTL_SECONDS,
            )
            entry["image_url_expires_in"] = IMAGE_URL_TTL_SECONDS
    return items


def handler(event, context):
    try:
        sensor_id, from_ts, to_ts, limit, source = parse_query(event)
    except BadRequest as exc:
        return response(400, {"message": str(exc)})

    reader = from_nosql if source == "nosql" else from_sql
    result = add_image_urls(reader(sensor_id, from_ts, to_ts, limit))
    print(f"history source={source} sensor={sensor_id} from={from_ts.isoformat()} to={to_ts.isoformat()} limit={limit} rows={len(result)}", flush=True)
    return response(200, result)
