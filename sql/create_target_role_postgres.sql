-- Dedicated PostgreSQL role for the TPM migration tool (the TARGET side).
-- STATUS: DRAFT FOR REVIEW. Run by a DBA (a role that owns the schemas, or a superuser) on a test database first,
-- then through the normal change-control process.
--
-- What the tool needs on the target, and nothing more:
--   * read, insert, update and delete rows in the data schemas (a window reload DELETEs its dates, COPY INSERTs;
--     the final steps UPDATE; LOCK TABLE ... SHARE ROW EXCLUSIVE needs UPDATE or DELETE)
--   * use the sequences (it moves them after a load)
--   * write its own history in the "migration" schema (create it first with sql/migration_schema.sql)
-- It does NOT get: superuser, CREATE on the database or schemas, TRUNCATE, DROP, or the right to create roles.
--
-- No password in this file. Create the role, then set the password interactively, so it is never written down:
--   psql -d tpm_migration        then        \password tpm_migrator
-- Never send the password by chat or e-mail. Staff type it on the tool's connection screen.
--
-- Run:  psql -U <dba_role> -d tpm_migration -v ON_ERROR_STOP=1 -f sql/create_target_role_postgres.sql
-- (connect to the TARGET database; edit the database name in the GRANT CONNECT line if it is not tpm_migration)

-- 1. The role: can log in, can do nothing special.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tpm_migrator') THEN
        CREATE ROLE tpm_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
                    CONNECTION LIMIT 5;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE tpm_migration TO tpm_migrator;     -- EDIT if the target database has another name

-- 2a. The logical-day function used to cut autodata into windows (utility.get_logical_day).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'utility') THEN
        GRANT USAGE ON SCHEMA utility TO tpm_migrator;
    ELSE
        RAISE NOTICE 'schema utility does not exist: autodata windows cannot be planned until it does';
    END IF;
END
$$;

-- 2. The data schemas the mappings write to, and the history schema.
DO $$
DECLARE s text;
BEGIN
    FOREACH s IN ARRAY ARRAY['analytics_historic', 'config', 'focas_core', 'master_data', 'production_core', 'migration']
    LOOP
        IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = s) THEN
            EXECUTE format('GRANT USAGE ON SCHEMA %I TO tpm_migrator', s);
            IF s = 'migration' THEN   -- the run history is never deleted by the tool
                EXECUTE format('GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA %I TO tpm_migrator', s);
            ELSE
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA %I TO tpm_migrator', s);
            END IF;
            EXECUTE format('GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA %I TO tpm_migrator', s);
        ELSE
            RAISE NOTICE 'schema % does not exist yet: nothing granted on it (run this script again after creating it)', s;
        END IF;
    END LOOP;
END
$$;

-- 3. Tables created LATER by the schema owner are covered too. Run this as the role that creates the tables
--    (default privileges belong to the creating role). Uncomment and adjust the owner role name:
-- ALTER DEFAULT PRIVILEGES FOR ROLE <schema_owner_role> IN SCHEMA master_data
--     GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO tpm_migrator;
-- (repeat for analytics_historic, config, focas_core, production_core, and for SEQUENCES: GRANT USAGE, SELECT, UPDATE)

-- 4. Safety nets that follow the role everywhere. The tool also sets these itself on every connection.
ALTER ROLE tpm_migrator SET lock_timeout = '30s';
ALTER ROLE tpm_migrator SET statement_timeout = '2h';
ALTER ROLE tpm_migrator SET idle_in_transaction_session_timeout = '30min';

-- ---- Check -----------------------------------------------------------------------------------------------
-- SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolconnlimit FROM pg_roles WHERE rolname = 'tpm_migrator';
-- SELECT has_table_privilege('tpm_migrator', 'master_data.customer_information', 'INSERT');      -- t
-- SELECT has_table_privilege('tpm_migrator', 'master_data.customer_information', 'TRUNCATE');    -- f
-- SELECT has_schema_privilege('tpm_migrator', 'master_data', 'CREATE');                          -- f

-- ---- Remove (when the migration is over) -----------------------------------------------------------------
-- REASSIGN OWNED BY tpm_migrator TO <dba_role>;  DROP OWNED BY tpm_migrator;  DROP ROLE tpm_migrator;
