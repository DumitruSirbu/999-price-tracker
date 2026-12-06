-- The dashboard runs every request as this role (SET ROLE after connecting). It can read everything and write
-- only its own two tables, so a dashboard bug cannot touch scraper data. NOLOGIN: no password to manage.
-- Idempotent; re-run at every dashboard start so tables/views added later are readable too.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dashboard_app') THEN
    CREATE ROLE dashboard_app NOLOGIN;
  END IF;
END $$;
GRANT dashboard_app TO CURRENT_USER;
GRANT USAGE ON SCHEMA public TO dashboard_app;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public FROM dashboard_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO dashboard_app;
GRANT INSERT, UPDATE, DELETE ON user_mark, match_override TO dashboard_app;
GRANT USAGE ON SEQUENCE user_mark_id_seq TO dashboard_app;
