-- Optional repair for older DEMO databases created before users were seeded.
-- Does not overwrite existing users or delete any data. Reserved synthetic
-- email collisions abort the transaction rather than changing another user.
-- Repeating the script is safe when IDs 1-20 are the expected demo users.
BEGIN;

INSERT INTO users (user_id, name, email)
SELECT n, 'Driver ' || n, 'driver' || n || '@example.com'
FROM generate_series(1, 20) AS n
ON CONFLICT (user_id) DO NOTHING;

-- Keep normal SERIAL inserts above the highest allocated identifier.
SELECT setval(
    pg_get_serial_sequence('users', 'user_id'),
    GREATEST((SELECT MAX(user_id) FROM users),
             (SELECT last_value FROM users_user_id_seq)),
    true
);

COMMIT;
