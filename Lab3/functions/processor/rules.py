LUX_PER_FOOT_CANDLE = 10.764

EXPECTED_UNITS = {
    "temperature": {"°C", "C", "celsius"},
    "humidity": {"%", "percent"},
    "illumination": {"lx", "lux"},
}

TEMPERATURE_RANGE = (-40.0, 60.0)
HUMIDITY_RANGE = (0.0, 100.0)
HUMIDITY_MAX_JUMP = 10.0
ILLUMINATION_MAX = 100000.0
ILLUMINATION_MAX_JUMP = 5000.0


def evaluate(reading, previous):
    kind = reading["sensor_type"]
    value = reading["value"]
    delta = None if previous is None else round(value - previous, 4)
    result = {"status": "ok", "normalized_value": None, "normalized_unit": None, "delta": delta, "note": None}

    if kind in EXPECTED_UNITS and reading["unit"] not in EXPECTED_UNITS[kind]:
        result.update(status="bad_unit", note=f"unexpected unit {reading['unit']!r}")
        return result

    if kind == "temperature":
        result.update(normalized_value=round(value * 9 / 5 + 32, 2), normalized_unit="°F")
        low, high = TEMPERATURE_RANGE
        if not low <= value <= high:
            result.update(status="out_of_range", note=f"outside {low}..{high} °C")

    elif kind == "humidity":
        result.update(normalized_value=round(value / 100, 4), normalized_unit="ratio")
        low, high = HUMIDITY_RANGE
        if not low <= value <= high:
            result.update(status="out_of_range", note=f"outside {low}..{high} %")
        elif delta is not None and abs(delta) > HUMIDITY_MAX_JUMP:
            result.update(status="anomaly", note=f"jump {delta:+.1f} % from previous")

    elif kind == "illumination":
        result.update(normalized_value=round(value / LUX_PER_FOOT_CANDLE, 2), normalized_unit="fc")
        if not 0 <= value <= ILLUMINATION_MAX:
            result.update(status="out_of_range", note=f"outside 0..{ILLUMINATION_MAX:.0f} lx")
        elif delta is not None and abs(delta) > ILLUMINATION_MAX_JUMP:
            result.update(status="anomaly", note=f"jump {delta:+.0f} lx from previous")

    return result
