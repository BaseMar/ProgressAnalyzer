# Architecture and data ownership

This is the maintained map of the application after cleanup stages 4–7.
Historical changes and measurements live in the [archive](archive/README.md).

## Entry points and routes

`streamlit_app.py` defaults to the public sandbox with a generated, in-memory
SQLite database scoped to the browser session. Its sidebar also exposes a
password-protected Personal workspace. `ui.access_view` stops execution before
private readers, cached inputs or views until `services.personal_access` verifies
the owner. Switching workspaces, logging out or expiring a session clears UI
state and editor drafts. A `ContextVar` binds all demo readers and writers to
the sandbox engine without changing process environment variables.
`personal_app.py` reuses the renderer directly on a trusted local installation;
it is not the entry point to publish for shared hosted access.
Both entry points configure the page and render one route inside a read scope.
All routes initially share `data_loader.load_data()`. Navigation renders before
source loading, and each route lives inside a single `st.empty()` placeholder
with a route-specific container key. Replacing this block clears the previous
page before slow source loading or rendering, preventing old charts and controls
from remaining under the new route. `ui.loading_view` displays a full-screen
loading overlay during startup, route changes and Overview/Analysis tab changes. Nested
loading scopes share one screen and update its stage; stable placeholder slots
keep route replacement consistent across reruns. Ordinary form and filter reruns
do not open the overlay. It follows actual work without artificial delays or
percentage estimates. Cleanup removes it on completion; a script-state CSS guard
also hides it when Streamlit interrupts cleanup during a stop or rerun. Reduced
motion preferences disable animations. Cache lifetimes and authentication
boundaries are unchanged.

Loading styles live in `ui/styles/loading.css` and are delivered in the same
`st.html` delta as the screen markup. The backdrop is opaque immediately; it has
no opacity transition. While the screen is active, scoped styles hide the sidebar,
collapsed sidebar control, Streamlit header, toolbar and running-status widget.
Those controls return on completion or script interruption.

| Route | Presentation and calculation ownership |
| --- | --- |
| Overview | `OverviewView`, `NextWorkoutView`, `TrainingInsightsView`; prepared recommendations and recent observations |
| Analysis | `AnalysisView`; full recorded exercise history, plan consistency, muscle allocation and measurement timelines |
| Plan | `TrainingPlanView`; versioned routine drafts and training-block configuration |
| History | `HistoryView`, `PlanScheduleView`; entry/import, linking, replacements, set/load corrections and measurement entry |

Overview and Analysis use stateful native `st.tabs(on_change="rerun")`, defaulting
to Progress, and check `.open` before computing the selected tab. Overview does
not read plans or prepare recommendations while Progress is open; Next workout
does not compute the recorded-progress report. Remembered tab choices survive
navigation and widget cleanup. Analysis rankings reuse the loaded
exercise metric series through pure `metrics/progress_ranking.py`; their immutable
window evidence lives in `models/progress_ranking.py`. No extra source reads are
introduced. Exercise choices come from the full recorded catalog, while chart inputs
follow one shared Analysis period selector above the tabs. Optional measure,
load-convention and unit controls render inline within their relevant tab;
there is no Filters expander. Separate remembered area/exercise IDs survive
Streamlit widget cleanup across navigation; explicit Overview exercise links
take precedence. An empty filtered exercise is retained with a recovery action.

The muscle heat map uses native `st.html` with styles scoped to its named region
and a container-width breakpoint. It stays in normal document flow, so the
set-allocation chart follows it without retaining an old iframe viewport height
after switching between narrow and wide screens. Labels remain escaped; the
renderer does not enable JavaScript.

`ExerciseView.render()` shows recorded session means, followed by visible sections
for eligible estimated-strength history and then the latest per-set comparison.
`ui/exercise_progress_view.py` owns the two sections below the history charts.
No extra view selector or panel state is used. Comparisons receive
the already loaded full `MetricsInput` and the selected month; pure
`metrics.recorded_progress.compare_recorded_exercise` reuses Overview's history
selection and comparison rules, keeping the preceding session available across
month boundaries and retaining incomplete latest records. `InsightSet.unit`
preserves seconds even when a timed set is classified as deload or invalid.
Strength history reuses the existing per-session metric estimates and ranking
windows. No plan reads, source writes or new database queries are introduced.
Only recorded history exposes local load/unit filters; the other sections assess
complete executions or one coherent strength convention in the selected period.
Overview history links open the exercise page. `BodyMetricsView.render()` has one active display path.
History calls the existing body-measurement form for entry.
`metrics.utils.dates.to_date` is the shared date utility.

Overview and Analysis use `section_header` for their major content sections.
Each title has the same labelled rule and accessible level-two heading. Styles
scoped to these routes give subsequent sections a 40 px top margin, plus the
native 16 px block gap, with no extra top margin on the first section. Exercise
history uses these separators in place of standalone dividers; muscle allocation
uses the same spacing rather than additional padding on its containers.

Plan consistency passes its existing period-filtered `compute_plan_performance`
output and version block settings to pure `metrics/plan_patterns.py`.
`summarize_recurring_deviations` selects recent ordinary linked dates, separates
plan-position/actual-exercise histories and prescription segments, and returns
patterns with per-check assessed counts and source session/date/unknown evidence.
`PlanAdherenceView` renders one table below Weekly execution. No new source reads,
saved metrics, schema changes or progression decisions are introduced.

## Boundaries

```mermaid
flowchart TD
    UI[Streamlit views] --> Facade[DataManager]
    Facade --> Services[Application services]
    Facade --> DB[Database readers and writers]
    Services --> DB
    Services --> Metrics[Pure calculations]
    DB --> Mapper[Row mapping]
    Mapper --> Models[Domain models]
    Metrics --> Models
```

Views own widgets, navigation and presentation. `DataManager` provides the
UI-facing API, chooses the configured engine and invalidates cached
input after successful writes. SQL belongs to `db/`. An explicit
`DataManager(engine=...)` supports isolated callers without loading database
configuration. Existing zero-argument construction remains supported.

`services/` coordinates reads and decisions; it does not contain Streamlit
widgets or database statements. `db/` owns query construction and transactions.
`mapper.py` converts rows into domain objects without opening connections.
`metrics/` and `models/` do not import storage, application services or UI modules.
Architecture tests protect these calculation/model boundaries.

## Prepared recommendation inputs

[`services/recommendations.py`](../services/recommendations.py) has three main
operations:

1. `prepare_plan_context` loads the plan creation timestamp, version snapshots
   and scheduled occurrences. Its linked history supplies approved alternative
   choices and shares the existing plan performance reader. The supplied
   versions must belong to the selected plan.
2. `PlanReadContext.prepare_workout` selects an actual scheduled workout from
   that context. It returns a `PreparedWorkout` with the same history, versions,
   preview window and explicit evidence cutoff. The immutable types live in
   [`models/plan_context.py`](../models/plan_context.py).
3. `recommend_prepared_workout` re-resolves the selected plan occurrence in the
   current read scope. Plan and effective-version creation timestamps guard
   against reused IDs. Removed or superseded occurrences require a fresh selection.
   A newly linked occurrence returns the recorded-state guard.
4. Both routes build the same `UpcomingContext`, then use the raw vNext history
   adapter, history selection, set measurement, historical assessment and the
   pure decision resolver. An approved alternative supplies its own identity and
   optional verified weight step. Legacy policy arguments are rejected.

Overview's **Next workout** prepares one context covering its history and four-week
preview window. Workout selection, ordinary targets and alternative previews
share those inputs. Future preview slots do not extend the evidence cutoff or
admit future logs.

Overview's **Progress** receives the already cached `MetricsInput` from the entry
point. `metrics/recorded_progress.py` compares the latest two recorded sessions
per catalog exercise, selecting latest results within 28 actual days while keeping
older preceding evidence. It does not read plan contexts or issue extra database
queries. It works without plans, links or plan storage; the active-plan selector
lives in Next workout. Recorded sources have no invented schedule or prescription
(`InsightSource` plan fields are `None`). `metrics/training_insights.py` retains
its separate plan-specific rules for plan-context observations.

The next-workout view uses the prepared workout's target identities.
`metrics/recommendation_history.py` owns the pure selection of confirmed alternatives.
The public exercise wrapper exposes the authoritative `ExerciseDecision` and
the ordered nullable `required_goals` projection. The compatibility `goals`
returns supported entries. Cards and TXT use the ordered slot entries for
partial targets and keep plan bounds separate. Next Workout passes the accepted
preview to Copy Workout and Training Insights. Training Insights associates a
target with a compatible cited occurrence. Partial editing re-reads the current
decision before applying the in-memory selection. Complete ordinary starting loads
use the existing save path and payload format.

Contexts are immutable. The pure calculation functions accept snapshots for
deterministic comparisons. The public service treats a prepared workout as a
selection and keeps its explicit `as_of` cutoff. A new standalone service call
re-reads storage. Repeated calls in one unchanged render share cached plan and
history data, including calls made for an alternative exercise.

## Recorded history and mapping

`models/load_profile.py` and pure `metrics/load_profiles.py` define exercise
conventions. `db/load_profiles.py` resolves saved profiles, cutoff-limited
explicit history and catalog defaults. `services/load_resolution.py` prepares
canonical per-set snapshots before a DataManager workout write; `db/workout_sessions`
saves snapshots and remembered profiles in the same transaction. Existing
per-set details override defaults. No load-type selectors are required in manual
entry or TXT import; occasional profile corrections live in History.

Migration 011 stores exercise profiles and per-set original/normalized snapshots.
`db/normalize_load_history.py` offers a read-only audit and a separate atomic,
idempotent application. It does not reinterpret positive unknown bodyweight kg,
overwrite explicit snapshots, or normalize future records. All calculation,
recommendation and UI readers then consume the same persisted load metadata.
Original snapshots permit guarded restoration without clobbering later edits.
The migration runner reapplies access hardening after later schema additions.

[`db/recorded_workouts.py`](../db/recorded_workouts.py) owns recorded-exercise
table descriptions and `load_recorded_exercises`. The reader accepts a
caller-owned connection, session IDs and an optional exact exercise-ID filter.
It reads working/warm-up corrections and optional explicit load snapshots,
without making plan matches or choosing progression evidence.

Plan adherence, usable starting-load history and raw recommendation references
share that reader with distinct selection policies:

| Consumer | Selection policy |
| --- | --- |
| Plan adherence/performance | Linked sessions and explicit exercise confirmations |
| Recommendation evidence and starting-load history | Exact exercise across plans and relevant omissions from the selected plan, with known deloads excluded |
| Manual-start references | Entries in the latest raw session, including unlinked records |

`mapper.map_recorded_exercises` groups the returned rows and delegates each set
to `map_workout_set`. It preserves repeated exercise entries, empty entries,
per-set loads, missing RIR, timed sets and correction flags. `data_loader`
assembles `MetricsInput` through the same row mappers and one shared input cache.

## Workout persistence and shared dates

[`db/workout_sessions.py`](../db/workout_sessions.py) owns complete workout
entry/import persistence. All exercises, sets, load snapshots and explicit
classifications are written in one transaction. Same-day appending, ID/name
resolution and rollback behavior retain their existing contracts. `DataManager`
delegates to it and refreshes the shared input cache only after success.

DataFrame readers for exercise mappings and raw workout-exercise identities
live in `db/queries.py`, including the optional-mapping fallback for older schemas.
`DataManager` delegates SQL, transaction control and row mapping to their owners.

[`metrics/utils/dates.py`](../metrics/utils/dates.py) owns `to_date`. Measurement
timelines, period selection and data filters use this utility directly. It accepts
native dates, datetimes, pandas timestamps and ISO strings.

## Cache lifetime and invalidation

| Data | Lifetime | Refresh rule |
| --- | --- | --- |
| Personal database engine | Streamlit resource lifetime | Existing resource-cache behavior |
| Public demo engine | Browser-session resource lifetime | Reset discards the sandbox; session release disposes the engine |
| Mapped workout/body input and joined sets | `load_data()` cache keyed by database scope, at most 300 seconds and 128 entries | Successful application writes clear this cache before returning; demo reset clears its entry |
| Plans, schedule inputs, linked history and confirmations | Current read scope only | Every render starts fresh; writes invalidate the active scope immediately |
| Schema availability | Current read scope only | Re-read on the next render; DDL invalidates the active scope |
| Heatmap assets/HTML | Existing argument-keyed cache | Unchanged; input changes select the corresponding cached result |

Input invalidation covers workout entry/import/deletion, plan revisions, session
assignment/removal, exercise confirmations, set classifications, explicit load
corrections, measurements, catalog additions and saved manual starting loads.
Failed operations do not discard the shared input cache. `add_full_session()`
delegates to the same invalidating workout writer rather than invalidating twice.

Each sandbox has a random cache identity, so global input caching cannot return
personal or another session's rows. Context bindings unwind on reruns and errors.
Demo engine release uses Streamlit's session-scoped resource cleanup; no
temporary database files or credentials are needed. See [mode ownership](public-demo.md).

Owner sessions stay in server-side Streamlit session state and are checked on
every rerun. Idle expiry is 30 minutes, with a 12-hour absolute lifetime;
changing the configured verifier revokes previous sessions on their next rerun.
Plaintext form input is cleared in its submit callback. A process-wide limiter
reserves attempts before hashing, including concurrent submissions and new tabs.
It retains only short-lived, keyed peer digests, with five attempts per peer
and thirty overall in sixty seconds. Restarting the process clears these limits.

Read scopes use a `ContextVar`, with engine identity, the committed application
write generation and service arguments in their keys. Nested services reuse the scope; exit, early return and exceptions
discard it. Results are never retained between reruns or shared between concurrent
render contexts. Callers treat the returned collections as read-only.

`shared_read_connection` groups source-table loading and linked-plan history reads
into short-lived transactions. Nested readers borrow the connection without
checking it out or closing it again. Each group releases it before views render
widgets or perform writes. This reduces transaction round trips without retaining
connections or snapshots between renders. Unknown caller-owned adapters keep
their existing transaction semantics. The optional muscle-map reader uses a
savepoint so its fallback cannot abort the other source reads on PostgreSQL.

Active-plan selectors in Overview and Analysis use `load_training_plan_names`,
which reads only the latest saved names. Full version readers fetch days,
prescriptions, optional lineage and block settings with one joined query after
selecting the version rows. Linked-plan targets join lineage in the same query.
The cache lifetime and write invalidation rules above still apply.

SQLAlchemy listeners invalidate scoped reads before writes and again when a
written transaction commits or rolls back. Closing an ordinary read connection
does not clear the scope. Listeners are installed once before the application
engine is published, and consult the current context rather than retaining a
user's cache. They are not attached/detached on every render while other threads
may be executing queries. Caller-owned transaction adapters remain supported.

Completed writes through `DataManager` invalidate active scopes using the same
engine on their next read. Raw SQL executed through that engine in the same
scope uses transaction invalidation. Changes made through another engine,
process, or external database client are picked up on a new read scope. An
in-flight render is a reuse boundary, not a serializable database transaction.
Outside `DataManager`, the separate `load_data` cache also needs explicit
clearing or its five-minute expiry.

## Data model

A **session** contains performed **exercises**, and each exercise contains
**sets**. The catalog maps exercises to muscle groups. Optional side tables
store explicit load details and set-purpose corrections.

Plans have dated versions, so an old session can be interpreted against the
prescription that applied then. Body measurements form independent time series;
they do not need a workout on the same date.

<details>
<summary>Core database relationships</summary>

```mermaid
erDiagram
    workout_sessions ||--o{ workout_exercises : contains
    exercises ||--o{ workout_exercises : identifies
    workout_exercises ||--o{ workout_sets : has
    exercises ||--o{ exercise_muscle_map : targets
    workout_sets ||--o| workout_set_loads : load_details
    workout_sets ||--o| workout_set_classifications : correction
    training_plans ||--|{ training_plan_versions : versions
    training_plan_versions ||--o{ training_plan_days : workouts
    training_plan_days ||--o{ training_plan_exercises : prescribes
    training_plan_versions ||--o| training_plan_progression : block_settings
```

| Tables | Stored information |
| --- | --- |
| `workout_sessions`, `workout_exercises`, `workout_sets` | Dates, performed exercises, reps/time, weight and RIR. |
| `workout_set_loads` | Explicit load type, per-set body mass and assistance. Added weight stays in `workout_sets`. |
| `workout_set_classifications` | Optional Working / Warm-up exceptions. |
| `exercises`, `exercise_muscle_map` | Catalog and muscle roles/factors. |
| `training_plans`, `training_plan_versions` | Stable plan identity and dated snapshots. |
| `training_plan_days`, `training_plan_exercises` | Named weekdays, order, sets, ranges, unit, RIR and weight step. |
| `training_plan_progression` | Versioned block start and length. No row means unconfigured. |
| `training_plan_session_links`, `training_plan_exercise_matches` | Planned-slot assignments and session-specific replacements. |
| `workout_session_provenance` | Historical workout, planned positions and prescriptions, explicit recorded-exercise matches, and training phase kept independently of the calendar link. |
| `training_plan_exercise_lineage` | Stable history keys for plan positions across compatible revisions. |
| `recommendation_starting_loads` | Remembered manual fallback values, separate from performed sets. |
| `exercise_history_load_settings` | Exercise-specific confirmations of legacy body-mass conventions. |
| `schema_migrations` | Applied additive migration revisions. |
| `body_composition`, `body_measurements` | Weight/composition and body circumferences over time. |

Versions append a complete snapshot. Each starts after the previous version's
start date and cannot be backdated. Future versions do not alter earlier dates.
Multiple workouts may share a weekday; an exercise may have different targets
in different workouts.

Developer entry points:
`DataManager.save_training_plan(draft, plan_id=...)` appends a revision;
`load_training_plans()` lists latest snapshots, including future ones;
`load_effective_training_plan(plan_id, on_date)` resolves a particular date.
Draft types live in `models/training_plan.py`.

</details>

Migration 012 adds one provenance row per established session assignment. It
backfills existing links and copies source identifiers, the plan's creation
timestamp, and target metadata. The timestamp distinguishes plans if SQLite
reuses a numeric ID. The snapshot survives plan deletion
because it has no foreign keys to removable plan versions or positions. Live links supply
their current explicit matches. Unlinking and plan deletion retain the latest
source snapshot in the same transaction. Relinking replaces the snapshot, and
clearing incorrect retained context makes an unlinked session's source unknown.
Deleting the recorded session cascades to its provenance. Native backups preserve
the table. No workout data or historical links are rewritten by the migration.

## Public recommendation API and compatibility

`DataManager.load_workout_recommendations(plan_id, day_id, scheduled_date, as_of=...)`
returns immutable `WorkoutRecommendation` and per-exercise targets, including
dates, block phase, source IDs, limitations and the rules version.
`services.recommendations` coordinates the active vNext pipeline. The branch
reports `history-driven-2026-12-vnext`. The v3 path in
`scripts.legacy_recommendations` serves tests and synthetic comparison only.

`db.progression` intentionally re-exports the service entry points for existing
callers. Its `load_normal_workout_recommendations` wrapper rejects deload dates.
Existing recorded-table exports in `db.plan_adherence` and the load-type export
in `ui.utils.set_load_inputs` are also intentional. New storage callers use
`db.recorded_workouts` directly. These facades do not restore the retired
aggregate metrics engine or the old input builder.

For behavior, read the [calculation rules](calculation-rules.md) and
[approved vNext recommendation policy](progression-policy-vnext.md).
For installation and explicit
migration commands, use [local setup](getting-started.md).

## Fresh-install schema and demo data

`db.schema.define_base_tables` owns the seven base catalog, workout, mapping
and body-tracking tables for new installations. `db.bootstrap` creates those
tables in an empty target schema, applies all registered migrations and
optionally calls `db.demo_data` within the same transaction. The resulting
twenty-table schema supports the normal readers, writers and views.

The bootstrap CLI requires an explicit URL and refuses existing tables/views.
Personal app startup does not initialize a database. The public sandbox calls
the same bootstrap against a new in-memory engine; the container launcher also
reuses it for empty targets. Existing direct installations continue through
`db.migrate`; their applied revisions are unchanged.
Demo values come from constants and offline exercise mappings, with dates
relative to a supplied reference date or today. No personal dataset is read.

SQLite is the local demo backend. Application connections enable foreign keys,
workout date/time parameters and body-tracking timestamps use explicit SQLAlchemy
types, and catalog writes use
PostgreSQL's table lock only on PostgreSQL. The transaction's existing read-cache
and input-cache invalidation rules still apply to both backends. Setup commands
and target selection live in [local setup](getting-started.md).
SQLite transaction and foreign-key handling follow the
[SQLAlchemy dialect guidance](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#transactions-with-sqlite-and-the-sqlite3-driver).

Migration 010 enables RLS on application tables and revokes public/Data API
privileges on those tables and their owned sequences. It also removes automatic
table/sequence grants for the migration role in the current schema. Later
migration runs recheck these controls. The backend connects as the table owner
or a role allowed to bypass RLS; browser/API roles cannot use that connection.
SQLite records the revision without executing PostgreSQL security DDL.
See [database access security](database-security.md) for Supabase settings and checks.
Typed parameters avoid Python's deprecated default SQLite date adapters and
retain the time of day and microseconds in body measurements. No global adapter
registration or stored-record conversion is required.

The muscle map uses Streamlit's native `st.iframe` with an accessible name and
content-based height. Its responsive HTML keeps the body overlay and status
panel visible when the layout stacks on a narrow screen. Dynamic muscle names
are HTML-escaped before embedding.

## Container startup

`compose.yaml` defines an application image and PostgreSQL 16 with a persistent
named volume. The app waits for database health, then `db.container_start`
prepares the database before replacing its process with Streamlit. Empty
targets reuse `db.bootstrap` and the synthetic seed; recognized installations
receive pending migrations without replacing records or regenerating examples.
Initialization uses the same transaction and migration lock as the standalone
bootstrap. Ordinary Streamlit startup outside this launcher does not initialize
or migrate databases.

`Dockerfile` installs only runtime requirements and application files, runs
without root and exposes an HTTP health check. `.dockerignore` restricts the
build context; Compose sets an internal database URL rather than inheriting
the host's application connection. The runtime image has no source bind mounts.
Commands and data-volume behavior are owned by the [Docker guide](docker.md).

## Inspect the module graph

```powershell
python scripts/project_inventory.py
python scripts/project_inventory.py --json
```

The standard-library script inspects Git-tracked Python source without importing
the application or connecting to the database. Counts describe the checkout
where it runs. Import reachability includes conditional/function imports and
literal AppTest scripts; it does not prove every branch executes. Source size
and test totals in archived reports belong to their measured commits.
