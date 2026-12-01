-- The setup tool supplies the psql variable pw through stdin.
SELECT NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'station_svc') AS missing \gset
\if :missing
CREATE ROLE station_svc LOGIN;
\endif
ALTER ROLE station_svc WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'pw';
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM station_svc;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM station_svc;
GRANT CONNECT ON DATABASE chargeflow TO station_svc;
GRANT USAGE ON SCHEMA public TO station_svc;
GRANT SELECT ON stations, chargers TO station_svc;
GRANT UPDATE (status) ON chargers TO station_svc;
