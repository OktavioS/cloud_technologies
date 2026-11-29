import os
import uuid
from collections import Counter
from typing import Literal

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

API_KEY = os.environ["API_KEY"]
LOG_EVERY = int(os.getenv("LOG_EVERY", "100"))
ISO_UTC = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$"

app = FastAPI(title="Local receiver (Lab 3 stub)")
counts = Counter()


class Location(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sensor_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    sensor_type: Literal["temperature", "humidity", "illumination", "camera"]
    value: float
    unit: str = Field(min_length=1, max_length=16)
    location: Location
    measured_at: str = Field(pattern=ISO_UTC)
    object_key: str | None = Field(default=None, min_length=1, max_length=512)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    counts["invalid"] += 1
    errors = [{"field": ".".join(str(p) for p in e["loc"][1:]), "error": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=400, content={"message": "Invalid request body", "errors": errors})


objects = {}
MAX_BYTES = 1024 * 1024


@app.middleware("http")
async def require_api_key(request: Request, call_next):
    if request.url.path in ("/readings", "/uploads") and request.headers.get("x-api-key") != API_KEY:
        counts["forbidden"] += 1
        return JSONResponse(status_code=403, content={"message": "Forbidden"})
    return await call_next(request)


@app.post("/readings", status_code=202)
async def ingest(reading: Reading):
    counts["accepted"] += 1
    counts[reading.sensor_type] += 1
    if counts["accepted"] % LOG_EVERY == 0:
        print(f"accepted={counts['accepted']} last={reading.model_dump_json()}", flush=True)
    return {"message_id": str(uuid.uuid4())}


class UploadRequest(BaseModel):
    sensor_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    content_type: Literal["image/jpeg"] = "image/jpeg"


@app.post("/uploads", status_code=201)
async def issue_upload(body: UploadRequest, request: Request):
    key = f"camera/{body.sensor_id}/{uuid.uuid4().hex[:12]}.jpg"
    return {
        "object_key": key,
        "upload": {"url": str(request.base_url) + "fake-s3", "fields": {"key": key, "Content-Type": body.content_type}},
        "expires_in": 300,
        "max_bytes": MAX_BYTES,
    }


@app.post("/fake-s3", status_code=204)
async def fake_s3(key: str = Form(...), file: UploadFile = Form(...)):
    data = await file.read()
    if len(data) > MAX_BYTES:
        return JSONResponse(status_code=400, content={"message": "EntityTooLarge"})
    objects[key] = len(data)
    counts["snapshots"] += 1
    print(f"stored {key} {len(data)} bytes", flush=True)


@app.get("/stats")
async def stats():
    return dict(counts)
