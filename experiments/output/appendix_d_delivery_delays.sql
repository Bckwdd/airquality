DROP TABLE IF EXISTS experiment_delivery_delays;

CREATE TABLE experiment_delivery_delays (
    delay_minutes INTEGER NOT NULL,
    delayed_station TEXT NOT NULL,
    dev_eui TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (delay_minutes, dev_eui)
);

INSERT INTO experiment_delivery_delays (
    delay_minutes, delayed_station, dev_eui
) VALUES
(5, 'S0', '1000000000000000'),
(5, 'S1', '1000000000000001'),
(5, 'S2', '1000000000000002'),
(5, 'S3', '1000000000000003'),
(5, 'S4', '1000000000000004'),
(20, 'S0', '1000000000000000'),
(20, 'S1', '1000000000000001'),
(20, 'S2', '1000000000000002'),
(20, 'S3', '1000000000000003'),
(20, 'S4', '1000000000000004'),
(40, 'S0', '1000000000000000'),
(40, 'S1', '1000000000000001'),
(40, 'S2', '1000000000000002'),
(40, 'S3', '1000000000000003'),
(40, 'S4', '1000000000000004');

-- Example for applying a 5 minute delay to station S0:
UPDATE measurements
SET received_at = strftime(
    '%Y-%m-%dT%H:%M:%S.000000Z',
    measured_at,
    '+5 minutes',
    '+10 seconds'
)
WHERE dev_eui = '1000000000000000';
