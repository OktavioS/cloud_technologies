import asyncio
import os
import random
import signal
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

SENSOR_TYPES = {
    "temperature": {"prefix": "temp", "unit": "°C", "base": 21.0, "step": 0.15, "anomaly": 120.0},
    "humidity": {"prefix": "hum", "unit": "%", "base": 45.0, "step": 0.4, "anomaly": 140.0},
    "illumination": {"prefix": "lux", "unit": "lx", "base": 400.0, "step": 12.0, "anomaly": 95000.0},
}


def env_str(name, default=None):
    value = os.getenv(name, default)
    if value is None or value == "":
        sys.exit(f"config error: {name} is required")
    return value


def env_int(name, default, low=None, high=None):
    try:
        value = int(os.getenv(name) or default)
    except ValueError:
        sys.exit(f"config error: {name} must be an integer")
    if (low is not None and value < low) or (high is not None and value > high):
        sys.exit(f"config error: {name}={value} must be in [{low}, {high}]")
    return value


def env_float(name, default):
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        sys.exit(f"config error: {name} must be a number")


@dataclass
class Config:
    target_url: str
    api_key: str
    sensors_per_type: int
    intervals_ms: dict
    duration_s: int
    report_every_s: int
    anomaly_rate: float
    base_lat: float
    base_lon: float
    timeout_s: float
    max_in_flight: int

    @classmethod
    def from_env(cls):
        default_interval = env_int("INTERVAL_MS", 100, 20, 100)
        intervals = {
            t: env_int(f"INTERVAL_MS_{t.upper()}", default_interval, 20, 100) for t in SENSOR_TYPES
        }
        return cls(
            target_url=env_str("TARGET_URL"),
            api_key=env_str("API_KEY"),
            sensors_per_type=env_int("SENSORS_PER_TYPE", 1, 1, 50),
            intervals_ms=intervals,
            duration_s=env_int("DURATION_SECONDS", 300, 0, 3600),
            report_every_s=env_int("REPORT_EVERY_SECONDS", 5, 1, 60),
            anomaly_rate=env_float("ANOMALY_RATE", 0.01),
            base_lat=env_float("BASE_LAT", 50.4501),
            base_lon=env_float("BASE_LON", 30.5234),
            timeout_s=env_float("TIMEOUT_SECONDS", 5),
            max_in_flight=env_int("MAX_IN_FLIGHT", 200, 1, 2000),
        )


@dataclass
class Stats:
    sent: int = 0
    accepted: int = 0
    rejected: int = 0
    server_errors: int = 0
    network_errors: int = 0
    by_type: dict = field(default_factory=lambda: {t: 0 for t in SENSOR_TYPES})

    @property
    def errors(self):
        return self.rejected + self.server_errors + self.network_errors


class Sensor:
    def __init__(self, sensor_type, index, cfg):
        spec = SENSOR_TYPES[sensor_type]
        self.sensor_type = sensor_type
        self.sensor_id = f"{spec['prefix']}-{index:03d}"
        self.unit = spec["unit"]
        self.base = spec["base"]
        self.step = spec["step"]
        self.anomaly = spec["anomaly"]
        self.anomaly_rate = cfg.anomaly_rate
        self.interval = cfg.intervals_ms[sensor_type] / 1000
        self.value = self.base + random.uniform(-self.step * 10, self.step * 10)
        self.lat = round(cfg.base_lat + random.uniform(-0.05, 0.05), 6)
        self.lon = round(cfg.base_lon + random.uniform(-0.05, 0.05), 6)

    def read(self):
        self.value += random.gauss(0, self.step) + (self.base - self.value) * 0.01
        if self.sensor_type == "humidity":
            self.value = min(max(self.value, 0.0), 100.0)
        if self.sensor_type == "illumination":
            self.value = max(self.value, 0.0)
        value = self.anomaly if random.random() < self.anomaly_rate else self.value
        return {
            "sensor_id": self.sensor_id,
            "sensor_type": self.sensor_type,
            "value": round(value, 2),
            "unit": self.unit,
            "location": {"lat": self.lat, "lon": self.lon},
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        }


def log(message):
    print(f"{datetime.now().strftime('%H:%M:%S')} {message}", flush=True)


async def send(client, cfg, stats, sensor, semaphore, last_errors):
    payload = sensor.read()
    async with semaphore:
        stats.sent += 1
        stats.by_type[sensor.sensor_type] += 1
        try:
            response = await client.post(cfg.target_url, json=payload)
        except httpx.HTTPError as exc:
            stats.network_errors += 1
            last_errors.append(f"network: {type(exc).__name__}")
            return
    if response.status_code < 300:
        stats.accepted += 1
    elif response.status_code < 500:
        stats.rejected += 1
        last_errors.append(f"{response.status_code}: {response.text[:200]}")
    else:
        stats.server_errors += 1
        last_errors.append(f"{response.status_code}: {response.text[:200]}")


async def run_sensor(sensor, client, cfg, stats, semaphore, stop, tasks, last_errors):
    next_at = time.monotonic() + random.uniform(0, sensor.interval)
    while not stop.is_set():
        delay = next_at - time.monotonic()
        if delay > 0:
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
                break
            except asyncio.TimeoutError:
                pass
        next_at += sensor.interval
        task = asyncio.create_task(send(client, cfg, stats, sensor, semaphore, last_errors))
        tasks.add(task)
        task.add_done_callback(tasks.discard)


async def reporter(cfg, stats, stop, started, last_errors):
    previous = 0
    previous_at = started
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=cfg.report_every_s)
        except asyncio.TimeoutError:
            pass
        now = time.monotonic()
        elapsed = now - started
        rate = (stats.sent - previous) / max(now - previous_at, 0.001)
        previous, previous_at = stats.sent, now
        log(
            f"t={elapsed:5.0f}s sent={stats.sent} ok={stats.accepted} errors={stats.errors} "
            f"(4xx={stats.rejected} 5xx={stats.server_errors} net={stats.network_errors}) rate={rate:.1f}/s"
        )
        if last_errors:
            log(f"  last error {last_errors[-1]}")
            last_errors.clear()


async def main():
    cfg = Config.from_env()
    stats = Stats()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass

    sensors = [Sensor(t, i, cfg) for t in SENSOR_TYPES for i in range(1, cfg.sensors_per_type + 1)]
    expected = sum(1000 / cfg.intervals_ms[s.sensor_type] for s in sensors)
    log(f"target={cfg.target_url} sensors={len(sensors)} intervals_ms={cfg.intervals_ms} expected≈{expected:.0f}/s")
    log(f"duration={'until Ctrl+C' if cfg.duration_s == 0 else str(cfg.duration_s) + 's'} sensors: " + ", ".join(s.sensor_id for s in sensors))

    limits = httpx.Limits(max_connections=cfg.max_in_flight, max_keepalive_connections=cfg.max_in_flight)
    headers = {"x-api-key": cfg.api_key, "content-type": "application/json"}
    semaphore = asyncio.Semaphore(cfg.max_in_flight)
    tasks = set()
    last_errors = []
    started = time.monotonic()

    async with httpx.AsyncClient(headers=headers, timeout=cfg.timeout_s, limits=limits) as client:
        workers = [
            asyncio.create_task(run_sensor(s, client, cfg, stats, semaphore, stop, tasks, last_errors)) for s in sensors
        ]
        report = asyncio.create_task(reporter(cfg, stats, stop, started, last_errors))
        try:
            if cfg.duration_s:
                await asyncio.wait_for(stop.wait(), timeout=cfg.duration_s)
            else:
                await stop.wait()
        except asyncio.TimeoutError:
            pass
        finally:
            stop.set()
            await asyncio.gather(*workers, return_exceptions=True)
            if tasks:
                await asyncio.wait(tasks, timeout=cfg.timeout_s + 1)
            await report

    elapsed = time.monotonic() - started
    log(
        f"DONE in {elapsed:.0f}s: sent={stats.sent} ok={stats.accepted} errors={stats.errors} "
        f"(4xx={stats.rejected} 5xx={stats.server_errors} net={stats.network_errors}) by_type={stats.by_type}"
    )
    return 0 if stats.errors == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        pass
