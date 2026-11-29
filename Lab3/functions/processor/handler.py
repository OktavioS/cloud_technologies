import json
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

import db
from rules import evaluate

SENSOR_TYPES = {"temperature", "humidity", "illumination", "camera"}
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")
LOG_EACH = os.getenv("LOG_EACH", "true") == "true"
RETRY_DELAY_SECONDS = int(os.getenv("RETRY_DELAY_SECONDS", "0"))
RAW_TABLE = os.getenv("RAW_TABLE", "")
RAW_TTL_SECONDS = int(os.getenv("RAW_TTL_DAYS", "30")) * 86400
BUCKET = os.getenv("BUCKET", "")
sqs = boto3.client("sqs")
s3 = boto3.client("s3")
raw_table = boto3.resource("dynamodb").Table(RAW_TABLE) if RAW_TABLE else None
COLUMNS = (
    "sensor_id", "sensor_type", "value", "unit", "lat", "lon", "measured_at", "status",
    "normalized_value", "normalized_unit", "delta", "note", "object_key", "message_id",
)

PREVIOUS_SQL = """
SELECT value FROM readings
WHERE sensor_id = :sensor_id AND measured_at < :measured_at AND status = 'ok'
ORDER BY measured_at DESC
LIMIT 1
"""


def parse(record):
    body = json.loads(record["body"])
    if not isinstance(body, dict):
        raise ValueError("body is not a JSON object")
    sensor_id = body["sensor_id"]
    sensor_type = body["sensor_type"]
    value = body["value"]
    location = body["location"]
    measured_at = body["measured_at"]
    if not isinstance(sensor_id, str) or not sensor_id:
        raise ValueError("sensor_id must be a non-empty string")
    if sensor_type not in SENSOR_TYPES:
        raise ValueError(f"unknown sensor_type {sensor_type!r}")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be a number")
    if not isinstance(measured_at, str) or not ISO_UTC.match(measured_at):
        raise ValueError("measured_at must be ISO 8601 UTC")
    try:
        moment = datetime.fromisoformat(measured_at.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"measured_at {measured_at!r} is not a real date/time")
    return {
        "sensor_id": sensor_id,
        "sensor_type": sensor_type,
        "value": float(value),
        "unit": str(body["unit"]),
        "lat": float(location["lat"]),
        "lon": float(location["lon"]),
        "measured_at": measured_at,
        "object_key": body.get("object_key"),
        "message_id": record["messageId"],
        "sort_key": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "raw": record["body"],
    }


def previous_value(sensor_id, measured_at):
    found = db.rows(db.execute(PREVIOUS_SQL, [
        db.param("sensor_id", sensor_id),
        db.param("measured_at", db.to_db_timestamp(measured_at), "TIMESTAMP"),
    ]))
    return found[0]["value"] if found else None


def put_raw(row):
    item = {
        "sensor_id": row["sensor_id"],
        "measured_at": row["sort_key"],
        "measured_at_original": row["measured_at"],
        "sensor_type": row["sensor_type"],
        "value": Decimal(str(row["value"])),
        "unit": row["unit"],
        "location": {"lat": Decimal(str(row["lat"])), "lon": Decimal(str(row["lon"]))},
        "message_id": row["message_id"],
        "received_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "expires_at": int(time.time()) + RAW_TTL_SECONDS,
        "raw": row["raw"],
    }
    if row["object_key"]:
        item["object_key"] = row["object_key"]
    try:
        raw_table.put_item(Item=item, ConditionExpression="attribute_not_exists(sensor_id)")
        return "new"
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return "duplicate"
        print(f"FAIL raw message={row['message_id']} reason={exc}", flush=True)
        return "failed"


def store_raw(rows):
    if raw_table is None or not rows:
        return {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(zip((r["message_id"] for r in rows), pool.map(put_raw, rows)))


def object_size(key):
    if not BUCKET or not key:
        return None
    try:
        return s3.head_object(Bucket=BUCKET, Key=key)["ContentLength"]
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def row_params(row, suffix):
    hints = {"measured_at": "TIMESTAMP"}
    values = dict(row, measured_at=db.to_db_timestamp(row["measured_at"]))
    return [db.param(f"{c}{suffix}", values[c], hints.get(c)) for c in COLUMNS]


def insert(rows):
    placeholders, params = [], []
    for i, row in enumerate(rows):
        placeholders.append("(" + ", ".join(f":{c}{i}" for c in COLUMNS) + ")")
        params.extend(row_params(row, i))
    sql = (
        f"INSERT INTO readings ({', '.join(COLUMNS)}) VALUES {', '.join(placeholders)} "
        "ON CONFLICT (sensor_id, measured_at) DO NOTHING RETURNING message_id"
    )
    return {r["message_id"] for r in db.rows(db.execute(sql, params))}


def queue_url(arn):
    _, _, _, region, account, name = arn.split(":")
    return f"https://sqs.{region}.amazonaws.com/{account}/{name}"


def retry_soon(records, failed_ids):
    if not RETRY_DELAY_SECONDS:
        return
    for record in records:
        if record["messageId"] not in failed_ids:
            continue
        try:
            sqs.change_message_visibility(
                QueueUrl=queue_url(record["eventSourceARN"]),
                ReceiptHandle=record["receiptHandle"],
                VisibilityTimeout=RETRY_DELAY_SECONDS,
            )
        except Exception as exc:
            print(f"could not shorten visibility for {record['messageId']}: {exc}", flush=True)


def handler(event, context):
    records = event.get("Records", [])
    failures, parsed = [], []

    for record in records:
        attempt = record.get("attributes", {}).get("ApproximateReceiveCount", "?")
        try:
            parsed.append(parse(record))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            print(f"REJECT message={record['messageId']} attempt={attempt} reason={type(exc).__name__}: {exc}", flush=True)
            failures.append(record["messageId"])

    raw_results = store_raw(parsed)
    raw_failed = {m for m, r in raw_results.items() if r == "failed"}
    failures.extend(raw_failed)
    parsed = [r for r in parsed if r["message_id"] not in raw_failed]

    for row in parsed:
        if row["sensor_type"] == "camera":
            row["object_size"] = object_size(row["object_key"])

    by_sensor = defaultdict(list)
    for row in parsed:
        by_sensor[row["sensor_id"]].append(row)

    rows = []
    for sensor_id, items in by_sensor.items():
        items.sort(key=lambda r: r["measured_at"])
        previous = previous_value(sensor_id, items[0]["measured_at"])
        for row in items:
            row.update(evaluate(row, previous))
            if row["status"] == "ok":
                previous = row["value"]
            rows.append(row)

    inserted = set()
    if rows:
        try:
            inserted = insert(rows)
        except Exception as exc:
            print(f"batch insert failed ({type(exc).__name__}: {exc}), retrying one by one", flush=True)
            for row in rows:
                try:
                    inserted |= insert([row])
                except Exception as row_exc:
                    print(f"FAIL message={row['message_id']} reason={type(row_exc).__name__}: {row_exc}", flush=True)
                    failures.append(row["message_id"])

    failed = set(failures)
    duplicates = 0
    for row in rows:
        if row["message_id"] in failed:
            continue
        is_new = row["message_id"] in inserted
        duplicates += not is_new
        if LOG_EACH:
            normalized = "" if row["normalized_value"] is None else f" = {row['normalized_value']}{row['normalized_unit']}"
            note = f" ({row['note']})" if row["note"] else ""
            print(
                f"{row['sensor_id']} {row['measured_at']} {row['value']}{row['unit']}{normalized} "
                f"-> {row['status']}{note}{'' if is_new else ' [duplicate, skipped]'}",
                flush=True,
            )

    statuses = defaultdict(int)
    for row in rows:
        statuses[row["status"]] += 1
    print(
        f"BATCH received={len(records)} inserted={len(inserted)} duplicates={duplicates} "
        f"failed={len(failures)} statuses={dict(statuses)} "
        f"raw_new={sum(r == 'new' for r in raw_results.values())} raw_duplicates={sum(r == 'duplicate' for r in raw_results.values())}",
        flush=True,
    )
    retry_soon(records, failed)
    return {"batchItemFailures": [{"itemIdentifier": m} for m in failures]}
