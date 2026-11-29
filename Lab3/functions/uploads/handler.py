import json
import os
import re
import uuid
from datetime import datetime, timezone

import boto3
from botocore.config import Config

BUCKET = os.environ["BUCKET"]
URL_TTL_SECONDS = int(os.getenv("UPLOAD_URL_TTL_SECONDS", "300"))
MAX_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(1024 * 1024)))
SENSOR_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
CONTENT_TYPES = {"image/jpeg": "jpg"}

REGION = os.environ.get("AWS_REGION", "eu-north-1")
s3 = boto3.client(
    "s3",
    region_name=REGION,
    endpoint_url=f"https://s3.{REGION}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "body": json.dumps(body),
    }


def handler(event, context):
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return response(400, {"message": "body must be JSON"})
    sensor_id = body.get("sensor_id", "")
    content_type = body.get("content_type", "image/jpeg")
    if not isinstance(sensor_id, str) or not SENSOR_ID.match(sensor_id):
        return response(400, {"message": "sensor_id must match ^[A-Za-z0-9_-]{1,64}$"})
    if content_type not in CONTENT_TYPES:
        return response(400, {"message": f"content_type must be one of {', '.join(CONTENT_TYPES)}"})

    now = datetime.now(timezone.utc)
    key = f"camera/{sensor_id}/{now:%Y/%m/%d}/{now:%H%M%S}-{uuid.uuid4().hex[:12]}.{CONTENT_TYPES[content_type]}"
    upload = s3.generate_presigned_post(
        Bucket=BUCKET,
        Key=key,
        Fields={"Content-Type": content_type},
        Conditions=[
            {"Content-Type": content_type},
            ["content-length-range", 1, MAX_BYTES],
        ],
        ExpiresIn=URL_TTL_SECONDS,
    )
    print(f"upload url issued sensor={sensor_id} key={key} ttl={URL_TTL_SECONDS}s max_bytes={MAX_BYTES}", flush=True)
    return response(201, {
        "object_key": key,
        "upload": {"url": upload["url"], "fields": upload["fields"]},
        "expires_in": URL_TTL_SECONDS,
        "max_bytes": MAX_BYTES,
    })
