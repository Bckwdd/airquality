PRAGMA foreign_keys = ON;

BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS stations (
    dev_eui TEXT PRIMARY KEY COLLATE NOCASE,
    name TEXT NOT NULL,
    latitude REAL NOT NULL CHECK (latitude BETWEEN -90.0 AND 90.0),
    longitude REAL NOT NULL CHECK (longitude BETWEEN -180.0 AND 180.0)
);

CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dev_eui TEXT NOT NULL COLLATE NOCASE,
    measured_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    pm1 REAL CHECK (pm1 IS NULL OR pm1 >= 0.0),
    pm25 REAL CHECK (pm25 IS NULL OR pm25 >= 0.0),
    pm10 REAL CHECK (pm10 IS NULL OR pm10 >= 0.0),
    temperature REAL,
    humidity REAL CHECK (humidity IS NULL OR humidity BETWEEN 0.0 AND 100.0),
    FOREIGN KEY (dev_eui) REFERENCES stations(dev_eui)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    UNIQUE (dev_eui, measured_at)
);

CREATE INDEX IF NOT EXISTS idx_measurements_station_measured
    ON measurements (dev_eui, measured_at DESC);
CREATE INDEX IF NOT EXISTS idx_measurements_received
    ON measurements (received_at);
CREATE INDEX IF NOT EXISTS idx_measurements_measured_received
    ON measurements (measured_at, received_at);

DELETE FROM measurements;
DELETE FROM stations;
DELETE FROM sqlite_sequence WHERE name = 'measurements';

INSERT INTO stations (dev_eui, name, latitude, longitude) VALUES
    ('1000000000000000', 'S0', 50.4359035, 30.4413493),
    ('1000000000000001', 'S1', 50.4359035, 30.4625283),
    ('1000000000000002', 'S2', 50.4493933, 30.4413493),
    ('1000000000000003', 'S3', 50.4359035, 30.4201703),
    ('1000000000000004', 'S4', 50.4224137, 30.4413493);

WITH RECURSIVE
measurement_minutes(minute) AS (
    SELECT 0
    UNION ALL
    SELECT minute + 5
    FROM measurement_minutes
    WHERE minute < 1435
),
station_offsets(dev_eui, spatial_offset) AS (
    VALUES
        ('1000000000000000',  0.0),
        ('1000000000000001',  3.0),
        ('1000000000000002',  1.0),
        ('1000000000000003', -3.0),
        ('1000000000000004', -1.0)
),
time_parts AS (
    SELECT
        minute,
        minute % 240 AS block_minute,
        CASE minute / 240
            WHEN 0 THEN 50.0
            WHEN 1 THEN 60.0
            WHEN 2 THEN 55.0
            WHEN 3 THEN 65.0
            WHEN 4 THEN 45.0
            ELSE 70.0
        END AS peak
    FROM measurement_minutes
),
base_concentrations AS (
    SELECT
        minute,
        CASE
            WHEN block_minute <= 60 THEN 20.0
            WHEN block_minute <= 120
                THEN 20.0 + 10.0 * (block_minute - 60) / 60.0
            WHEN block_minute <= 180
                THEN 30.0 + (peak - 30.0) * (block_minute - 120) / 60.0
            ELSE peak + (20.0 - peak) * (block_minute - 180) / 60.0
        END AS pm25_base
    FROM time_parts
),
synthetic_values AS (
    SELECT
        station_offsets.dev_eui,
        base_concentrations.minute,
        base_concentrations.pm25_base + station_offsets.spatial_offset AS pm25
    FROM base_concentrations
    CROSS JOIN station_offsets
)
INSERT INTO measurements (
    dev_eui,
    measured_at,
    received_at,
    pm1,
    pm25,
    pm10,
    temperature,
    humidity
)
SELECT
    dev_eui,
    strftime(
        '%Y-%m-%dT%H:%M:%S.000000Z',
        '2026-12-01T00:00:00Z',
        printf('+%d minutes', minute)
    ),
    strftime(
        '%Y-%m-%dT%H:%M:%S.000000Z',
        '2026-12-01T00:00:00Z',
        printf('+%d minutes', minute),
        '+10 seconds'
    ),
    0.65 * pm25,
    pm25,
    1.35 * pm25,
    NULL,
    NULL
FROM synthetic_values
ORDER BY minute, dev_eui;

COMMIT;
