import json
import os
import re
from collections import defaultdict
from datetime import datetime

import boto3

import db
from rules import evaluate

SENSOR_TYPES = {"temperature", "humidity", "illumination", "camera"}
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")
LOG_EACH = os.getenv("LOG_EACH", "true") == "true"
RETRY_DELAY_SECONDS = int(os.getenv("RETRY_DELAY_SECONDS", "0"))
sqs = boto3.client("sqs")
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
        datetime.fromisoformat(measured_at.replace("Z", "+00:00"))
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
    }


def previous_value(sensor_id, measured_at):
    found = db.rows(db.execute(PREVIOUS_SQL, [
        db.param("sensor_id", sensor_id),
        db.param("measured_at", db.to_db_timestamp(measured_at), "TIMESTAMP"),
    ]))
    return found[0]["value"] if found else None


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
        f"failed={len(failures)} statuses={dict(statuses)}",
        flush=True,
    )
    retry_soon(records, failed)
    return {"batchItemFailures": [{"itemIdentifier": m} for m in failures]}
