CREATE TABLE IF NOT EXISTS readings (
    id               BIGSERIAL PRIMARY KEY,
    sensor_id        TEXT             NOT NULL,
    sensor_type      TEXT             NOT NULL CHECK (sensor_type IN ('temperature', 'humidity', 'illumination', 'camera')),
    value            DOUBLE PRECISION NOT NULL,
    unit             TEXT             NOT NULL,
    lat              DOUBLE PRECISION NOT NULL,
    lon              DOUBLE PRECISION NOT NULL,
    measured_at      TIMESTAMPTZ      NOT NULL,
    status           TEXT             NOT NULL CHECK (status IN ('ok', 'out_of_range', 'anomaly', 'bad_unit')),
    normalized_value DOUBLE PRECISION,
    normalized_unit  TEXT,
    delta            DOUBLE PRECISION,
    note             TEXT,
    object_key       TEXT,
    message_id       TEXT             NOT NULL,
    processed_at     TIMESTAMPTZ      NOT NULL DEFAULT now(),
    CONSTRAINT readings_sensor_time_uq UNIQUE (sensor_id, measured_at)
);

ALTER TABLE readings DROP CONSTRAINT IF EXISTS readings_status_check;

ALTER TABLE readings ADD CONSTRAINT readings_status_check
    CHECK (status IN ('ok', 'out_of_range', 'anomaly', 'bad_unit', 'missing_object'));
