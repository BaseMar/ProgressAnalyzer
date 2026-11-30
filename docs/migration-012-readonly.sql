-- Run with psql against the independently verified project using TLS verify-full.
-- Keep output private. This audit supports both the pre-012 and post-012 schema.
\set ON_ERROR_STOP on
\set pa_tables 'body_composition,body_measurements,exercise_history_load_settings,exercise_load_profiles,exercise_muscle_map,exercises,recommendation_starting_loads,schema_migrations,training_plan_days,training_plan_exercise_lineage,training_plan_exercise_matches,training_plan_exercises,training_plan_progression,training_plan_session_links,training_plan_versions,training_plans,workout_exercises,workout_sessions,workout_set_classifications,workout_set_loads,workout_set_load_originals,workout_sets'
\set pa_backfill 'schema_migrations,training_plan_days,training_plan_exercise_lineage,training_plan_exercise_matches,training_plan_exercises,training_plan_progression,training_plan_session_links,training_plan_versions,training_plans,workout_sessions'

BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
-- Abort before inspecting application objects if the current transaction is writable.
SELECT 1 / (current_setting('transaction_read_only') = 'on')::int AS read_only_guard;
SET LOCAL statement_timeout = '20s';

SELECT EXISTS (SELECT FROM public.schema_migrations WHERE revision = '012_session_provenance') AS pa_has_012
\gset
\if :pa_has_012
    \set pa_tables :pa_tables ',workout_session_provenance'
\endif

SELECT current_database() AS database, current_schema() AS schema,
       current_user AS migration_role, current_setting('server_version') AS server_version,
       current_setting('transaction_read_only') AS read_only, pg_is_in_recovery() AS replica,
       (SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()) AS backend_tls,
       r.rolsuper, r.rolbypassrls,
       has_database_privilege(current_database(), 'CONNECT') AS database_connect,
       has_schema_privilege('public', 'USAGE') AS schema_usage,
       has_schema_privilege('public', 'CREATE') AS schema_create
FROM pg_roles r WHERE r.rolname = current_user;

WITH expected AS (
    SELECT unnest(string_to_array(:'pa_tables', ',')) AS name
), app AS MATERIALIZED (
    SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
)
SELECT e.name AS app_table, c.oid IS NOT NULL AS present,
       c.relowner = r.oid AS directly_owned,
       r.rolsuper OR pg_has_role(r.oid, c.relowner, 'USAGE') AS owner_rights,
       c.relrowsecurity AS rls_enabled, c.relforcerowsecurity AS force_rls,
       row_security_active(c.oid) AS rls_applies_to_role,
       has_table_privilege(c.oid, 'SELECT') AS can_select
FROM expected e LEFT JOIN app c ON c.relname::text = e.name
CROSS JOIN LATERAL (SELECT oid, rolsuper FROM pg_roles WHERE rolname = current_user) r
ORDER BY e.name;

WITH app AS MATERIALIZED (
    SELECT c.oid, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
      AND c.relname::text = ANY(string_to_array(:'pa_tables', ','))
), seq AS MATERIALIZED (
    SELECT DISTINCT s.oid, s.relname, s.relowner, s.relacl
    FROM pg_depend d JOIN app ON app.oid = d.refobjid
    JOIN pg_class s ON s.oid = d.objid
    JOIN pg_namespace n ON n.oid = s.relnamespace
    WHERE n.nspname = 'public' AND s.relkind = 'S' AND d.deptype IN ('a', 'i')
      AND d.classid = 'pg_class'::regclass AND d.refclassid = 'pg_class'::regclass
)
SELECT s.relname AS app_sequence, s.relowner = r.oid AS directly_owned,
       r.rolsuper OR pg_has_role(r.oid, s.relowner, 'USAGE') AS owner_rights,
       EXISTS (SELECT FROM aclexplode(coalesce(s.relacl, acldefault('s', s.relowner))) a
               WHERE a.grantee = 0) AS public_grants
FROM seq s CROSS JOIN LATERAL (SELECT oid, rolsuper FROM pg_roles WHERE rolname = current_user) r
ORDER BY s.relname;

WITH app AS MATERIALIZED (
    SELECT c.oid, c.relowner, c.relacl
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
      AND c.relname::text = ANY(string_to_array(:'pa_tables', ','))
), seq AS MATERIALIZED (
    SELECT DISTINCT s.oid
    FROM pg_depend d JOIN app ON app.oid = d.refobjid
    JOIN pg_class s ON s.oid = d.objid
    JOIN pg_namespace n ON n.oid = s.relnamespace
    WHERE n.nspname = 'public' AND s.relkind = 'S' AND d.deptype IN ('a', 'i')
      AND d.classid = 'pg_class'::regclass AND d.refclassid = 'pg_class'::regclass
)
SELECT r.rolname AS api_role,
       (SELECT count(*) FROM app a WHERE
           has_table_privilege(r.oid, a.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
           OR has_any_column_privilege(r.oid, a.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
       ) AS accessible_app_tables,
       (SELECT count(*) FROM seq s WHERE has_sequence_privilege(r.oid, s.oid, 'USAGE,SELECT,UPDATE')) AS accessible_app_sequences
FROM pg_roles r WHERE r.rolname IN ('anon', 'authenticated', 'service_role')
ORDER BY r.rolname;

WITH app AS MATERIALIZED (
    SELECT c.oid, c.relowner, c.relacl
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
      AND c.relname::text = ANY(string_to_array(:'pa_tables', ','))
)
SELECT count(*) AS app_tables_with_public_grants
FROM app a
WHERE EXISTS (SELECT FROM aclexplode(coalesce(a.relacl, acldefault('r', a.relowner))) p
              WHERE p.grantee = 0)
   OR EXISTS (
       SELECT FROM pg_attribute c
       CROSS JOIN LATERAL aclexplode(c.attacl) p
       WHERE c.attrelid = a.oid AND c.attnum > 0 AND NOT c.attisdropped AND p.grantee = 0
   );

WITH sources AS (
    SELECT unnest(string_to_array(:'pa_backfill', ',')) AS name
), app AS MATERIALIZED (
    SELECT c.oid, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
)
SELECT bool_and(coalesce(has_table_privilege(c.oid, 'SELECT') AND NOT row_security_active(c.oid), false))
           AS backfill_sources_readable_without_rls_filtering,
       has_table_privilege('public.schema_migrations', 'INSERT')
           OR has_column_privilege('public.schema_migrations', 'revision', 'INSERT') AS ledger_insert,
       has_table_privilege('public.workout_sessions', 'REFERENCES')
           OR has_column_privilege('public.workout_sessions', 'session_id', 'REFERENCES') AS session_key_references
FROM sources s LEFT JOIN app c ON c.relname::text = s.name;

WITH expected(revision) AS (VALUES
    ('001_training_plans'), ('002_plan_session_links'), ('003_exercise_matches'),
    ('004_set_classifications'), ('005_progression_settings'), ('006_set_loads'),
    ('007_recommendation_lineage'), ('008_starting_loads'), ('009_exercise_history_load_settings'),
    ('010_application_access_security'), ('011_exercise_load_profiles'), ('012_session_provenance')
), applied AS (SELECT revision FROM public.schema_migrations)
SELECT ARRAY(SELECT revision FROM applied ORDER BY revision) AS applied,
       ARRAY(SELECT revision FROM expected EXCEPT SELECT revision FROM applied ORDER BY revision) AS pending,
       ARRAY(SELECT revision FROM applied EXCEPT SELECT revision FROM expected ORDER BY revision) AS unknown_applied,
       ARRAY(SELECT revision FROM expected EXCEPT SELECT revision FROM applied ORDER BY revision)
           = ARRAY['012_session_provenance']
           AND NOT EXISTS (SELECT revision FROM applied EXCEPT SELECT revision FROM expected)
           AS sole_pending_012;

SELECT to_regclass('public.workout_session_provenance') IS NOT NULL AS provenance_relation_exists,
       CASE WHEN has_table_privilege('public.training_plan_session_links', 'SELECT')
                    AND NOT row_security_active('public.training_plan_session_links'::regclass)
            THEN (SELECT count(*) FROM public.training_plan_session_links) END AS linked_sessions;

\if :pa_has_012
    SELECT count(l.session_id) AS links, count(p.session_id) AS snapshots,
           count(*) FILTER (WHERE p.session_id IS NULL) AS missing_snapshots,
           count(*) FILTER (WHERE l.session_id IS NULL) AS unexpected_snapshots
    FROM public.training_plan_session_links l
    FULL JOIN public.workout_session_provenance p USING (session_id);
\endif

ROLLBACK;
