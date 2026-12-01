-- Verify synthetic identities without requiring the entire live database
-- to stay empty. Additional stations, users, and history are allowed.
DO $$
DECLARE station_count INTEGER; charger_count INTEGER; user_count INTEGER;
BEGIN
    SELECT count(*) INTO station_count FROM stations WHERE name IN
      ('Downtown Charging Hub','University Charging Station','Central EV Charging Hub');
    SELECT count(*) INTO charger_count FROM chargers c JOIN stations s USING (station_id)
      WHERE s.name IN ('Downtown Charging Hub','University Charging Station','Central EV Charging Hub');
    SELECT count(*) INTO user_count FROM users u JOIN generate_series(1,20) n
      ON u.user_id = n AND u.email = 'driver' || n || '@example.com';
    IF station_count <> 3 OR charger_count <> 6 OR user_count <> 20 THEN
        RAISE EXCEPTION 'Demo seed verification failed: sample stations %, chargers %, users % (expected 3, 6, 20). Existing data was preserved. Inspect IDs/data; setup will not overwrite users.',
            station_count, charger_count, user_count;
    END IF;
END $$;
SELECT 'demo seed verified: 3 stations, 6 chargers, 20 users' AS result;
