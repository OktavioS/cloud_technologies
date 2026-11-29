import json
import os
import time

import boto3
from botocore.exceptions import ClientError

CLUSTER_ARN = os.environ["DB_CLUSTER_ARN"]
SECRET_ARN = os.environ["DB_SECRET_ARN"]
DB_NAME = os.environ["DB_NAME"]
RESUME_RETRIES = int(os.getenv("DB_RESUME_RETRIES", "12"))

client = boto3.client("rds-data")


def param(name, value, hint=None):
    if value is None:
        field = {"isNull": True}
    elif isinstance(value, bool):
        field = {"booleanValue": value}
    elif isinstance(value, int):
        field = {"longValue": value}
    elif isinstance(value, float):
        field = {"doubleValue": value}
    else:
        field = {"stringValue": str(value)}
    item = {"name": name, "value": field}
    if hint:
        item["typeHint"] = hint
    return item


def to_db_timestamp(iso_utc):
    return iso_utc.replace("T", " ").rstrip("Z")


def execute(sql, params=None):
    for attempt in range(RESUME_RETRIES):
        try:
            return client.execute_statement(
                resourceArn=CLUSTER_ARN,
                secretArn=SECRET_ARN,
                database=DB_NAME,
                sql=sql,
                parameters=params or [],
                formatRecordsAs="JSON",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "DatabaseResumingException" or attempt == RESUME_RETRIES - 1:
                raise
            print(f"database is resuming, retry {attempt + 1}", flush=True)
            time.sleep(2.5)


def rows(result):
    return json.loads(result.get("formattedRecords") or "[]")
