# Recommendation engine implementation audit

**Status.** The active service uses `history-driven-2026-12-vnext`. See the
[active rules](progression-rules.md) and [Phase 6.1 validation](#phase-61-validation-and-documentation)
for the deployed behavior and latest checks.

**Phase 4.1 baseline.** The original specification audit reviewed
`13aa3d9ec6437d0936264650ac4abd0b75848c43` on `main`, when the deployed
version was `double-progression-2026-11-v3`. The owner approved the
[vNext policy](progression-policy-vnext.md), including C01–C25 and the expected
change categories SD01–SD09. The sections below preserve the baseline findings
and subsequent implementation records.

## Executive findings

- The Phase 4.1 engine usually decided from one latest execution. Configurable
  multi-session common-load confirmation and a possible-plateau notice exist.
  Neither supplies the approved per-set continuity, regression or persistent
  plateau model.
- Phase 2A import, matching and omission protections, Phase 2B Session
  Provenance and prepared-input freshness, and Phase 2C presentation parity
  provide reusable infrastructure and regression constraints.
- Existing persisted observations can support the core history engine. Stable
  set evidence IDs are available in the database and must be carried through
  the recommendation path. Set-to-set identity across executions and evidence
  reliability must still be established.
- Actual assistance and equipment capabilities are separate. The schema can
  describe many recorded settings. It lacks explicit assistance increments,
  arbitrary equipment settings and intentional set-load programming. Unknown
  capability keeps relevant branches manual. Phase 4 can accept verified
  settings through an optional in-memory capability contract. Persistent
  authoring would require separate approval.
- The owner approved the evidence, progression, phase and presentation rules
  in the clarification register. Unavailable capabilities and ambiguous
  evidence still limit automation. The roadmap treats each approved resolution
  as a dependency to implement and verify.

## Current execution path

1. [Overview](../ui/overview_view.py) chooses an active plan and an analysis
   date. [NextWorkoutView](../ui/next_workout_view.py) chooses an unlinked future
   occurrence and calls the [DataManager façade](../data_manager.py).
2. [Recommendation services](../services/recommendations.py) read the current
   plan versions and linked plan performance into an immutable
   [PlanReadContext](../models/plan_context.py). The prepared entry point reads
   current inputs again using that selection and validates version identity.
   The service reads exact-ID records and passes active version settings,
   substitutes and their equipment steps to the pure engine.
3. [Recorded-set readers](../db/recorded_workouts.py) and
   [mappers](../mapper.py) combine raw sets, explicit purpose and explicit load
   snapshots. [History reconstruction](../db/exercise_starting_history.py)
   joins those records with live or retained Session Provenance.
   [Recommendation history](../metrics/recommendation_history.py) merges the
   exact-ID stream with applicable linked omissions and interprets sets.
4. [Recommendation orchestration](../metrics/recommendations.py) partitions
   by phase and validates the selected execution. It delegates ordinary rules
   to [session_decision](../metrics/progression_rules.py), performs configured
   common-load confirmation and an optional plateau check, and constructs an
   exercise-level recommendation. The service can overlay history-derived
   starting targets for ordinary or unconfigured phases.
5. The view overlays eligible manual defaults using a distinct workflow. The
   same presented result supplies card rows and the [workout note](../metrics/workout_template.py).
   [Training insights](../metrics/training_insights.py) optionally re-use
   a numeric preview when that preview cites the observed row and context.
   [TXT import](../ui/sidebar_upload.py) ignores `Target:`, `Plan:` and
   `Cel:` as reference lines, keeping actual result, assistance and RIR
   data independent.

The engine calculation is read-only. The present interactive manual editor
may deliberately save a complete set of defaults through the separate
[starting-load store](../db/starting_loads.py). Treat that save as a user
workflow and keep it outside engine calculation and performed evidence.

### Component audit and ownership

| Component and primary entry points | Deployed responsibility and contracts | Future change, risk and ownership |
| --- | --- | --- |
| [`models/progression.py`](../models/progression.py) `ProgressionPolicy`, `DeloadPolicy`, `SetGoal`, `ExerciseRecommendation`, `WorkoutRecommendation` | Frozen policies and immutable targets. Default one confirmation, 21-day history gap, 10% increase, four plateau exposures, five-second increment. A set goal carries load, assistance, unit and range. Evidence IDs and RIR band are exercise-level. | Add validated bounded policies and explicit per-set actions, evidence, status and confidence in isolated models. Keep existing field meanings and compatibility. Avoid positional constructor breakage and update exhaustive renderers before new actions become public. 4.2, 4.10, 4.11. |
| [`db/recorded_workouts.py`](../db/recorded_workouts.py), [`mapper.py`](../mapper.py), [`models/workout_set.py`](../models/workout_set.py) | Query includes `set_id`, exercise occurrence, set number, raw values, explicit purpose and load. The mapped set carries occurrence and set number but drops the DB set primary key. | Carry the stable ID in recommendation evidence while preserving input constructors and old analytics shapes. The composite occurrence/set ordinal can describe a source within a snapshot. Across sessions it is not a matching proof. 4.3–4.4. |
| [`db/exercise_starting_history.py`](../db/exercise_starting_history.py) `load_exercise_starting_history` | Exact-ID record read at a date cutoff, chronologically sorted, current or retained prescription support, excludes known deloads, includes retained omissions for the matching plan identity. Reads all eligible past rows at present. | Supply a bounded candidate envelope with provenance, relevant interruptions and phase information as required. Limit analytical windows after identity and relevance classification. A raw SQL `LIMIT 5` can erase decisive events. Keep legacy reference queries separate where needed. 4.3. |
| [`db/plan_adherence.py`](../db/plan_adherence.py), [`metrics/plan_adherence.py`](../metrics/plan_adherence.py), [`metrics/plan_performance.py`](../metrics/plan_performance.py) | Plan coverage, working-set allocation and observed comparison. Explicit matches reserve the occurrence. Unmatched coverage can consume matching catalog sets in plan order. `comparison_context` uses lineage or workout metadata plus position, IDs and prescription. `_target_result` caps selected output and flattens values without raw set ID/ordinal. | Reuse scheduling, explicit matching and coverage information. Keep the strict analytics context and coverage metrics stable. Give vNext separate matching and reliability evidence rather than treating coverage allocation or packed arrays as proof of stable set slots. 4.3–4.4, 4.11. |
| [`models/training_plan.py`](../models/training_plan.py), [`db/training_plans.py`](../db/training_plans.py), [`db/plan_schedule.py`](../db/plan_schedule.py) | Versioned plan drafts and effective-dated slots supply counts, unit, bounds, RIR and one scalar increment per exercise position. Saved lineage can survive revisions. Link assignment belongs to the selected effective version. | Reuse plan resolution and version safeguards. Preserve original targets as archived context. Supply any approved equipment or set-role metadata through an explicit adapter. Keep calendar, lineup and set-role changes distinct. 4.3, 4.9, 4.11. |
| [`metrics/recommendation_history.py`](../metrics/recommendation_history.py) `recommendation_history`, `exercise_history_observations`, `with_recorded_baselines` | Uses exact ID and current unit. Keeps a contiguous suffix of the latest prescription, disambiguates a repeat via exact local lineage/position, and merges omissions for the current scope. Some unknown source prescriptions are projected for evaluation against current targets, flagged in the service path. Position is intentionally relaxed after attribution. | Preserve actual/source versus upcoming prescription separately. Classify chronology barriers before filtering, distinguish reference-only records, handle position adaptation and cap analytical windows. A differing source unit or incompatible slot must remain visible if relevant. Preserve confirmed replacements. 4.3. |
| [`metrics/set_interpretation.py`](../metrics/set_interpretation.py) `interpret_sets` and [meaning model](../models/set_interpretation.py) | Explicit purpose, load/RIR validity, known timed/deload context, RIR 0–3 inference, 4–5 light or earlier lighter warm-up, RIR above 5 inferred low-effort. Explicit working has evidence eligibility if RIR is present. | Reuse interpretation and its sources for analytics and coverage. Apply a separate evidence grade after interpretation. Add validated numeric/slot rules and verification eligibility for explicit RIR >5 without rewriting labels. Preserve unknown versus zero. 4.4. |
| [`metrics/load_metrics.py`](../metrics/load_metrics.py), [`models/set_load.py`](../models/set_load.py), [profiles](../models/load_profile.py), [entry resolution](../services/load_resolution.py) | Snapshots distinguish external/bodyweight/assisted and nominal totals. `same_loads` uses convention and near-equal nominal total, not an independently matching setting vector plus bounded mass spread. Profiles and name suggestions guide entry; logged snapshots take priority. | Reuse load parsing, validation and nominal formula. Add recommendation-specific setting identity, bounded body-mass spread, available-step checks and conditional nominal proposals. Preserve legacy raw values and keep existing descriptive analytics stable. 4.4, 4.7, 4.8. |
| [`metrics/recommendations.py`](../metrics/recommendations.py) `recommend_normal_workout`, `recommend_workout` | Selects current ordinary history, uses `_evidence_problem` at exercise level, can repeat safe latest sets, calls a one-session rule, may attach plateau evidence and separately resolves scheduled deload or prior ordinary return. | Introduce immutable per-set assessments and typed decisions, versioned resolver, critical and severe gates across phase branches. Preserve direct and prepared service compatibility and avoid combining fallback with fresh progression. 4.5, 4.9–4.11. |
| [`metrics/progression_rules.py`](../metrics/progression_rules.py) `session_decision`, `repeat_goals`, `weight_step_problem` | Current one-execution calculations and explanations. Earliest below maximum gets a rep after all-set reserve checks. First failed minimum can reduce. All eligible lighter sets can move multiple increments. Timed rules clamp then increase without a history-window gate. | Reuse safe decimal step and goal concepts as appropriate. Write isolated decision rules with independent set eligibility, confirmation, evidenced range handling and an explicit step/setting contract. Retain shipped implementation until integration. 4.6–4.8. |
| [`metrics/history_starting_loads.py`](../metrics/history_starting_loads.py), [`db/recommendation_references.py`](../db/recommendation_references.py) | Post-processing and raw references for the newest exact-ID observation. Safe starting-load suggestions can cap later heavier trials, keep prior convention and surface older/missing reserve. An unusable latest entry or omission is not hidden by picking an older success. | Preserve raw History reference workflow. Move recommendation-source provenance and provisional per-slot sourcing into analysis. Do not let an existing final overlay replace a severe/manual resolver decision or turn an older reference into a performed confirmation. 4.3–4.4, 4.10–4.11. |
| [`metrics/training_block.py`](../metrics/training_block.py), [`db/training_context.py`](../db/training_context.py), [Session Provenance](../db/session_provenance.py) | Versioned block calendars and flags, moved-deload handling, source phase, and existing load-only repetition deload. Known deload records stay out of ordinary history. | Reuse calendar and stored lineage, add source-context and severe assessment at the recommendation boundary, add quantity-based deload and return precedence. Stored phase stays separate from the current schedule. 4.3, 4.9. |
| [`db/starting_loads.py`](../db/starting_loads.py), [`ui/manual_start.py`](../ui/manual_start.py) | Defaults use scoped hash keys and load/type/assistance JSON. Only normal/unconfigured manual reasons qualify. Store validates one load entry for every planned set; the editor currently opens for wholly empty goals. Complete selections replace goals for preview. | Keep complete persistence. Add preview-only choices scoped to eligible unresolved slots, invalidated by context changes. Keep other targets and evidence and exclude manual defaults from confirmations. No partial persistence or deload editor. 4.10–4.11. |
| [`services/recommendations.py`](../services/recommendations.py), [`models/plan_context.py`](../models/plan_context.py), [`db/read_cache.py`](../db/read_cache.py), [`db/progression.py`](../db/progression.py) | Public direct, prepared and ordinary compatibility entry points. Render-local reads, engine/parameter keying, invalidation for committed writes, selection/version recheck. Existing normal wrapper translates workout results. | Adapt once behind these services and keep both entry paths identical for the same snapshot. Include policy/configuration in cache keys where used. Preserve rollback and stale-selection behavior. Verify query shape and performance before enabling new logic. 4.11. |
| [`ui/next_workout_view.py`](../ui/next_workout_view.py), [`ui/utils/recommendation_sets.py`](../ui/utils/recommendation_sets.py), [`metrics/workout_template.py`](../metrics/workout_template.py), [shared recommendation text](../metrics/utils/recommendation_text.py), [analytical consumers](../metrics/training_insights.py) | Phase-aware unavailable text, all/partial rows, assistance and unknown/zero formatting, timed plan-floor explanation, shared copy and preview. Action labels are keyed by action; insights can join only a preview that cites matching evidence. | Extend presentation once per shared contract, retain the reference-only headers and actual input fields, keep unavailable deload guard, and clearly distinguish provisional targets, evidence and confidence. Update action labels, style and insight filters to avoid missing or misranking new actions. 4.10–4.11. |

### Session Provenance and chronology

[Migration 012](../db/migrations/v012_session_provenance.py) and its writer
store original plan ID and creation timestamp, version/day, scheduled slot,
phase and ordered target snapshots. Target fields include stable lineage,
planned position, planned exercise ID, unit, set count, bounds, target RIR and
explicitly matched recorded exercise occurrence when one exists. They lack
equipment capabilities and persistent cross-session set-role identifiers.
Actual performed dates and start times still come from the recorded session.

Assigned sessions use the live link for their actual saved plan version.
Unassigning or replacing links and deleting a plan preserve resolvable original
context in the same transaction. The detached reader uses plan creation time
with the ID to distinguish a reused numerical plan identity. Explicit matching
and clearing/relinking remain the correction mechanisms. An unlinked historical
record with no recoverable assignment has unknown prescription/phase. Avoid
projecting the active plan into the source provenance or silently assigning it
an ordinary phase.

`source_phase` labels known deload from the saved scheduled or performed
calendar. A plan without saved block settings yields historical `unknown`,
even when the record was linked to a known prescription. The existing pure
workout path can also substitute current settings for missing version settings.
The future source adapter must classify from historical evidence. Reliable
historical absence of block settings establishes ordinary unconfigured
training without rewriting stored `unknown` provenance. Genuinely unknown
phase remains reference-only. The exact-ID reader can recover matching records
across plans, but relevant omissions are mainly represented by selected-plan
coverage and retained snapshots for that plan identity. Apply the approved
assignment, position and source-provenance checks to establish detached or
cross-plan relevance. Absence from an unrelated workout never becomes an
omission.

SQL history reads order by date, time and ID, with deterministic treatment
when start time is absent. Plan performance uses a separately loaded session
order. The optional common-load confirmation and plateau checks currently
require distinct dates. The approved policy preserves distinct same-day
observations and counts at most one per date in confirmations without
discarding unfavorable evidence. Display-order IDs cannot resolve uncertain
actual chronology. Merge duplicate candidates from linked and exact-ID inputs
by real session and occurrence identity before building decision windows.

### Verified examples from the deployed calculation

The following were executed in a clean committed-code export using existing
synthetic fixtures with an 8–12 prescription, target repetitions in reserve
(RIR) 2 and 2.5 kg equipment step unless stated otherwise.

| Recorded input | Observed current action and targets | Approved direction |
| --- | --- | --- |
| One complete 60 kg × 12/12/12, RIR 2 throughout | `increase_weight / upper_range_confirmed`, 62.5 kg × 8/8/8 | Wait for two complete compatible confirmations. |
| One complete 60/55/55 kg × 12/12/12, RIR 2 throughout | `equalize_weight / equalize_loads`, 60 kg × 12/8/8 | Two qualifiers, deliberate pattern guard, only first eligible lighter setting by one step. |
| One 60 kg × 10/9/8, RIR 2 throughout | `increase_reps / one_more_rep`, 11/9/8 | At exact reserve, require three consecutive compatible observations for the selected set. |
| Same quantities, explicitly working set 1 at RIR 6 | `increase_reps / one_more_rep`, 11/9/8 | RIR above 5 needs two earlier reliable, independently supporting executions at RIR ≤5, with other confirmation gates intact. |
| Same quantities, RIR 1/3/2 | `maintain / rir_below_target`, 10/9/8 | With otherwise reliable evidence and no exercise-wide restriction, consider set 2 independently. |
| First 60/55/55 kg × 12/8/10 with RIR 2/0/2 | `reduce_weight / minimum_not_met`, set 2 goes to 52.5 kg | One failure without a reliable regression baseline cannot authorize reduction. |
| Timed 30–60 s, 5 kg × 20/45 s | `maintain / time_below_range`, targets 30/45 s | Retain 20 s provisionally with separate plan minimum; history determines later addition. |

These examples establish current behavior and the intended difference. They
are not executions of the future engine.

## Approved-policy coverage

| Phase 3 | Coverage at the baseline | Main difference |
| --- | --- | --- |
| [3.1 History](progression-policy-vnext.md#31-history-selection) | Partial. ID, cutoff, stable ordering inputs, provenance, latest/interruption controls. | Five/56-day policy, evidence grades, real per-set continuity and no incompatible evidence skipping. |
| [3.2 Set level](progression-policy-vnext.md#32-set-performance-and-reserve) | Partial. Explicit purpose, inference, missing RIR and timed semantics. | Per-set eligibility, capacity and explicit high-RIR verification. |
| [3.3 Repetitions](progression-policy-vnext.md#33-repetition-progression) | Partial. One set, one rep, upper ceiling; first eligible under an all-set gate. | Thresholds from single reserve or three observations, independent set selection, below-minimum amendment. |
| [3.4 External load](progression-policy-vnext.md#34-external-load-progression-and-equalization) | Partial. Decimal increment and increase cap; optional count. | Two required complete settings, one lighter set/step, equipment and deliberate programming guard. |
| [3.5 Regression](progression-policy-vnext.md#35-regression-and-repeated-failure) | Absent as a confirmed trend assessment. First bad minimum can reduce. | Median, confirmation, severe precedence, 10% limit and repeated poor baseline branch. |
| [3.6 Plateau](progression-policy-vnext.md#36-plateau) | Partial. Informational four-exposure repetition heuristic. | Calendar thresholds, medians, timed and per-set flags, persistent restrictions and ceiling. |
| [3.7 Changes and missing data](progression-policy-vnext.md#37-prescription-changes-gaps-and-missing-data) | Partial. New range, history gaps, omitted exercise, snapshot and manual choices. | Accurate adaptation, per-set historical source and partial manual settings; position restart. |
| [3.8 Bodyweight](progression-policy-vnext.md#38-bodyweight-and-assisted-exercises) | Partial. Load snapshots, manual settings and basic rep progression. | Mass tolerance across window, setting-aware comparison and known step changes. |
| [3.9 Timed](progression-policy-vnext.md#39-timed-work) | Partial. Seconds, RIR-free, increment and manual ceiling. | Three observations, 20% cap, recorded below-floor target, time-load progress and duration trends. |
| [3.10 Deload](progression-policy-vnext.md#310-deload-and-return) | Partial. Scheduled load reduction and ordinary return; Phase 2C guard. | Quantity deloads, source reliability, high ordinary RIR and severe regression gates. |
| [3.11 Priority](progression-policy-vnext.md#311-decision-priority) | Partial. Validation, phase and an exercise decision. | Explicit ordered resolver with per-set and whole-exercise restrictions and secondary evidence. |
| [3.12 Contract](progression-policy-vnext.md#312-recommendation-contract-and-confidence) | Partial. Immutable exercise output and prospective goals. | Per-set evidence and actions, status, confidence, resolution reasons and eventual rules version. |

The below-minimum repetition and repeated-start-failure amendments are covered
in rows 3.3 and 3.5. Confidence and explanations must be introduced without
changing the meaning of existing fields used by preview and TXT output.

## Data model and persistence

| Evidence or capability | Persisted evidence and boundary | Smallest future treatment |
| --- | --- | --- |
| Exercise, occurrence, session and date | Catalog ID, `workout_exercise_id`, `session_id`, recorded date, optional start time. No reliable start time can be reconstructed when missing. | Existing fields and derived stable chronology. Preserve exact identity, no name matching in the decision engine. Handle time absence explicitly. |
| Historical prescription and phase | Versioned plan and position lineage, matched occurrence and Session Provenance snapshots. Old records may lack assignment, phase, or both. Snapshots do not capture equipment capabilities. | Existing fields and a derived pair of source and upcoming contexts. Keep unknown values unknown. Default any future material equipment profile inference to unavailable unless documented evidence exists. |
| Individual set identity | `set_id` and unique `(workout_exercise_id, set_number)` in the base schema. No independent role/working-slot ID across sessions. Import can compact incomplete result lines. Warm-ups also occupy recorded ordinals. | Carry current IDs/ordinals through an in-memory observation. Match proven working positions conservatively. Recorded-relative position alone cannot recover a missing middle slot. Durable roles or blank-slot intent would require explicit capture and separate persistence approval if needed. |
| Measurement, purpose and RIR | Repetitions, optional duration and RIR, explicit purpose or absence. The deployed mapper/interpretation and unit filter derive useful views; partially invalid historical inputs still require runtime checks. | Existing fields and derived quality, provenance, RIR-delta and capacity or duration. Retain valid zero values; eligibility can differ between coverage, direct comparison and a prospective target. |
| Explicit load, body mass and assistance | `workout_set_loads` stores convention, body mass and assistance, joined to set weight. [Load profiles and normalization](../db/migrations/v011_exercise_load_profiles.py) retain input/legacy mode and corrections. Assisted performed snapshots require positive or unknown assistance; unassisted snapshots can have zero. | Existing fields and derived setting vectors, nominal totals and baseline mass spread. Existing verified mappings can resolve legacy conventions. Never infer numeric band assistance or future mass. |
| Equipment step and supported settings | One optional positive `weight_increment` per planned exercise and a transient replacement step in the view/service. No recorded minimal/maximal setting, verified irregular stack, or separate assistance cadence. The UI's assistance input step is a widget increment. | Use the optional in-memory capability contract. Keep regular weight and verified assistance increments separate, and use membership checks for any verified setting list. Unsupported proposals stay manual. Durable capabilities are outside Phase 4 scope. |
| Intentional mixed programming | Different recorded loads, but one set count/range/RIR per planned exercise. No deliberate top-set/back-off or invariant mixed-load attribute. | Default to unknown intent. Require explicitly established incidental differences and a non-ascending sequence for equalization. Carry intent in memory. Persistent intent or role-specific prescriptions would require separate storage and provenance approval. |
| Relevant omission and incompleteness | Linked coverage plus retained targets permit an omitted-exercise event when the planned exercise has no observation. There is no explicit missing-set row. Unrelated calendar entries or absent exact-ID exercises are not evidence of omission. | Derived interruption events with source plan/position and a no-sets marker. Keep ambiguity visible; use separate per-set provenance for partial targets. No synthesized `WorkoutSet` rows. |
| Manual starting settings | [Migration 008](../db/migrations/v008_starting_loads.py) stores a scoped key and complete ordered loads/type/assistance. It does not carry per-set slot IDs or which values were calculated. | Keep existing complete defaults. Partial choices are preview-only and invalidate on context changes. The approved scope includes no persisted per-slot overrides. |
| Decisions, status, confidence and evidence | No recommendation table required. Current result uses session IDs and immutable set goals; historical performance is stored independently. | Derive per-set evidence IDs, assessment windows, restrictions, target status and two confidence axes in memory. Use `set_id` in durable source references where present. Keep derivation out of migrations and write paths. |

The core engine can be developed against existing fields and read-only adapters.
Persisted equipment capabilities, intent and stronger set-role capture are
outside the approved scope and require separate approval. Legacy records
cannot be backfilled safely by guessing equipment increments, intent, missing
slots or historical phase. The approved Phase 4 scope leaves schemas and
persisted configuration formats unchanged.

### Public contracts and parity

- Keep direct, prepared and existing ordinary service entry points. Use the
  same effective-date, exact-ID and as-of inputs throughout. A prepared
  selection identifies an occurrence; it is not a perpetual recommendation
  snapshot. Continue rejecting invalidated selections and rereading current
  scoped inputs.
- Keep read-cache lifetime and invalidation from [architecture](architecture.md).
  Recommendation options must be deterministic, validated and represented in
  any affected cache key. Avoid mixing configurations, engines or browser
  modes. Verify committed versus rolled-back mutations and corrected provenance.
  Never put a newly derived candidate into a persistent cache.
- Current `RecommendationAction` includes the existing rep/time/weight,
  equalization, maintain, deload and insufficient-data actions. For an interim
  adapter, reasons can retain backward-facing labels for baseline establishment
  or manual review if their logical actions remain distinguishable. Assistance
  decrease/increase are materially different from external weight actions.
  Plan for distinct logical values. Translate deliberately where clients
  require the old enum. Audit exhaustive label dictionaries, CSS action keys,
  workout focus and analytics filters before widening the public action field.
- Keep supported SQL dialects. Normalize dates and null start-time order
  explicitly, verify inclusive bounds, use stable tie-breakers and canonical
  step arithmetic, and ensure repeated calls and fallback branches do not
  write data. PostgreSQL and SQLite should yield the same decisions when fed
  equivalent normalized evidence.

## Policy clarification register

All 25 entries are resolved and owner approval is complete. The final
column distinguishes newly approved clarifications from previously approved
rules that the owner reaffirmed. This register retains the deployed findings
and examples. The linked policy sections govern implementation.

| Issue | Concrete example | Deployed behavior | Approved resolution and implementation impact | Resolution status |
| --- | --- | --- | --- | --- |
| [C01](progression-policy-vnext.md#31-history-selection) · 3.1/3.7 age anchor and boundaries | As-of June 10, upcoming June 24, source April 15. Age is 56 days as-of and 70 days by the workout. A 21-day gap and a 22-day gap also need distinct outcomes. | Exact-ID read has no 56-day cutoff. Latest-gap check uses the upcoming date and rejects greater than 21. | Age uses `as_of` (56 days inclusive). Continuation uses the scheduled workout date (21 days inclusive), independently of the age check. Consecutive gaps also allow exactly 21 days. Evidence older than the age window is informational only, with no automatic progression or provisional targets. | Resolved. Owner-approved clarification. |
| [C02](progression-policy-vnext.md#31-history-selection) · 3.1/3.4 same-day and unknown times | Two different sessions on one date at 09:00 and 17:00. Another session has unknown time; a duplicated session arrives from two queries. | Time/ID sorting exists. Multi-confirmation and plateau checks require distinct calendar dates. | Preserve all genuine sessions and occurrences, deduplicating by their real IDs. Count at most one observation per date in confirmations. Weaker or incompatible same-day evidence remains visible and can interrupt continuity. Stable IDs break display ties only. | Resolved. Owner-approved clarification. |
| [C03](progression-policy-vnext.md#31-history-selection) · 3.1/3.7 interruptions and relevance | Two ceiling successes bracket a relevant incompatible-unit event or omission. An unrelated routine falls on the same dates. | Selected-plan linked omissions can block. Some different-unit records are filtered before continuity. Raw unrelated lack of an exercise is not an omission. | Evaluate barriers using reliable plan identity, assignment, position and provenance, including detached and cross-plan evidence. Exact catalog ID alone cannot establish a cross-plan omission. Unrelated absence supplies no omission. | Resolved. Owner-approved clarification. |
| [C04](progression-policy-vnext.md#32-set-performance-and-reserve) · 3.1–3.2/3.7 set identity | Prior working slots 1/2/3. Latest record contains a warm-up and two working results. Slot 2 may have been skipped. | Pack by recorded set number after filtering; do not recover absent positions. | Carry set ID and the original ordinal for provenance. Determine slot continuity independently and require unambiguous attribution. Similar loads, repetitions and compacted order alone cannot locate a missing middle slot. Ambiguous slots remain provisional or manual while independently established slots remain usable. | Resolved. Owner-approved clarification. |
| [C05](progression-policy-vnext.md#31-history-selection) · 3.1/3.10 unknown historical phase | Several linked sessions have saved target snapshots but a plan never configured a block. | `source_phase` returns unknown. Ordinary engine can still advance compatible unconfigured/unlinked histories; some pure callers substitute upcoming settings when historical settings are absent. | Separate known normal, known deload, reliably established ordinary unconfigured and genuinely unknown phase. Reliable historical absence of a configured block permits full ordinary evidence. Unknown phase stays reference-only. Current or future settings supply no history and stored unknown provenance stays intact. | Resolved. Owner-approved clarification. |
| [C06](progression-policy-vnext.md#32-set-performance-and-reserve) · 3.2 high RIR verification | One explicitly working set achieves 10 at RIR 6. Another achieves 10 at RIR 5. | Both can supply ordinary progression when other checks pass. Inferred RIR above 5 is low effort. | Above-5 RIR requires two earlier compatible in-window executions with reliable RIR at most 5 that independently support the step. Retain observed RIR and purpose. Apply normal confirmation and continuity gates as well. | Resolved. Owner-approved clarification. |
| [C07](progression-policy-vnext.md#33-repetition-progression) · 3.3/3.7 provisional and out-of-range reps | Minimum 8, maximum 12. Three 6@3 logs might qualify for 7. A logged 13 can support ceiling confirmation. A 6@3 from an older missing-slot fallback cannot. | Below-minimum high-reserve case uses plan ranges. Above-ceiling targets are clamped in ordinary calculation. | Keep actual quantities. Retain a reliable below-minimum value provisionally when controlled progression does not qualify. Keep recorded over-ceiling values and cap ordinary prospective targets at the plan maximum. Label the plan minimum separately. | Resolved. Owner-approved clarification. |
| [C08](progression-policy-vnext.md#36-plateau) · 3.3/3.5/3.6 repetitions/RIR trade-offs | 10@3 to 11@2 retains capacity. 10@2 to 9@4 adds one capacity unit while repetitions fall. | Latest reserve drives the decision. Possible plateau uses total repetitions and a specialized repeated reserve check. | Evaluate repetitions, reserve and capacity separately. Opposing signals require both latest comparable executions to gain at least one capacity unit over the applicable earlier median, with reserve at or above target. Otherwise mark the trend ambiguous, rather than improved or plateaued. Preserve regression priority and independent rep gates. | Resolved. Owner-approved clarification. |
| [C09](progression-policy-vnext.md#minimum-failure-and-establishment) · 3.5 repeated minimum failure predicate | At 8 minimum/RIR 2, compare 8@2, 7@2, 8@1, 7@3 and 9@1. Missing RIR is separate. | First 7@2 or 8@1 reduces with a supported step. 8@2 succeeds, 7@3 is below range and 9@1 holds. | After validation, failure means below the minimum with RIR at most target, or at the minimum with RIR below target. At 8 and RIR 2, 7@2, 7@1 and 8@1 fail; 7@3, 8@2 and 9@1 do not. Missing or invalid RIR confirms neither result. The other reduction gates still apply. | Resolved. Owner-approved clarification. |
| [C10](progression-policy-vnext.md#35-regression-and-repeated-failure) · 3.5 historical median | Baseline capacities 11/12/14 followed by 9/9; two latest baseline values give 13, all three give 12. | No such median. | Use all eligible contiguous comparable predecessors immediately before the decline. Require at least two for a single assessment and use the two or three before the latest pair for persistence. The median remains fixed across that pair, including the severity check. Exclude the first decline from the shared baseline. | Resolved. Owner-approved clarification. |
| [C11](progression-policy-vnext.md#regression-outcomes) · 3.5/3.11 severe versus persistent | At 60 kg, minimum 9 and RIR 2, two 10@2 baselines are followed by 9@1 then 7@1. Capacities are 12/12 then 10/8. The last drop is 4 capacity units and 33.3%. | No severe override. Each new minimum failure may reduce on the spot. | Severe regression requires manual review ahead of reduction. Capacities 10/10 against 12/12 may qualify for a reduction when both attempts fail the minimum gate and all other gates pass. Capacities 10/8 require review. A supported 2.5 kg reduction from 60 kg would give 57.5 kg for the non-severe example. | Resolved. Previously approved rule reaffirmed. |
| [C12](progression-policy-vnext.md#minimum-failure-and-establishment) · 3.5/3.7 repeated failure without baseline | First two reliably logged attempts fail the minimum-and-reserve test. No earlier reliable baseline. Attempts may also use changed load settings. | Reduces on the first qualifying bad minimum. No repeated establishment state. | Require manual review after two consecutive qualifying failures without a reliable baseline. A manual load change permits continuity when exercise, unit, prescription and context are compatible. A genuine reliable success at the minimum and required reserve ends the sequence. Missing or incompatible evidence contributes no confirmation. | Resolved. Owner-approved clarification. |
| [C13](progression-policy-vnext.md#36-plateau) · 3.6 plateau and insufficient span | 10/11/10/11 reps at equal RIR over 14 days has equal earliest/latest medians. With five records on days 0/7/9/12/15, the full window spans 15 days but the latest four span 8. | Any increase in totals across a pair can suppress the heuristic. No date-span floor or persistent block. | Use the latest four consecutive eligible executions over at least 14 days or the latest five over at least 21. The example spans 8 days for the latest four and 15 for the latest five, so neither qualifies. Apply C08, exclude ceiling-only sets and require sufficient evidence from all remaining required sets to confirm exercise-level plateau. | Resolved. Owner-approved clarification. |
| [C14](progression-policy-vnext.md#37-prescription-changes-gaps-and-missing-data) · 3.1/3.7 changes to original or target prescription | Rename Monday workout to Thursday vs move slot 2 to slot 1, or move across plans with lineage unavailable. 60 kg × 12/10/8 becomes an 8-rep ceiling. | Relaxed position matching can preserve direct progression; changed prescriptions reuse in-range sets and use the whole range for out-of-range sets. | Preserve administrative continuity across plans, but adapt and reverify changed positions or material changes to preceding exercises. Lower ranges cap reliable quantities; supported higher ranges use provisional targets; unsupported ones require manual load selection. Higher RIR needs reliable support, lower RIR retains supported quantities provisionally. Uncertain material context stays reference-only or manual. | Resolved. Owner-approved clarification. |
| [C15](progression-policy-vnext.md#34-external-load-progression-and-equalization) · 3.1/3.4/3.5 comparison at different loads | 60 kg × 10@2 versus 62.5 kg × 9@2, or matching total bodyweight load where assistance and added load changed. | Context suffix can include load changes. Specific old confirmation and plateau gate `same_loads`, using nominal totals. | A different setting resets direct trends, regression, plateau and confirmations. Retain contextual reference information without normalizing different settings via e1RM or capacity. | Resolved. Previously approved rule reaffirmed. |
| [C16](progression-policy-vnext.md#38-bodyweight-and-assisted-exercises) · 3.8 legacy conventions and mass tolerance | Latest mass 80 kg. Spread 0.8 kg is on the boundary, 0.9 kg exceeds it although adjacent differences are smaller. A legacy 80 kg value may mean a weight setting or body mass. | Near-equal nominal totals are compared, explicit snapshots or known legacy settings are needed for bodyweight semantics. | Match settings first; test the full set-level spread against the inclusive latest-reference tolerance (1%, capped at 1 kg). Keep original snapshots. Missing mass blocks comparisons that require it and complete automatic load changes. Independent supported sets may still qualify. Preserve unknown and unverified legacy values. | Resolved. Owner-approved clarification. |
| [C17](progression-policy-vnext.md#34-external-load-progression-and-equalization) · 3.4/3.8/3.9 equipment and intentional loads | 60/55/55 can be incidental or prescribed back-off. 60/50/55 includes a late rise below the anchor. An assisted machine may have a 5 kg step while the plan's weight increment is 2.5 kg. | May equalize descending or below-anchor mixed sequences without knowing intent. Weight increment is the only exercise-level step. Assistance is manually entered. | Use an optional in-memory capability contract, with separate verified assistance steps, applicable weight steps, available-setting membership and explicit intent. Equalization requires incidental intent and a non-ascending sequence. Any within-sequence rise rules it out. Unknown capability stays manual. Phase 4 adds no equipment persistence or schema changes. | Resolved. Owner-approved clarification. |
| [C18](progression-policy-vnext.md#38-bodyweight-and-assisted-exercises) · 3.8 assisted boundary | At 80 kg body mass with 5 kg assistance, the next reduction in assistance would reach zero. With 40 kg assistance a 5 kg reduction would increase nominal load 12.5%. | Assistance changes are manual. Imported explicit assisted sets require positive or unknown assistance; saved target defaults allow zero. | Keep assistance non-negative and within nominal-load percentage limits. Zero assistance requires manual confirmation. An unassisted or different variant requires a fresh compatible baseline. | Resolved. Previously approved rule reaffirmed. |
| [C19](progression-policy-vnext.md#39-timed-work) · 3.9 timed ordering/limits | 4 s gives floor(4 × 20%) = 0. A stable set and an improving set each qualify. A ceiling set has an unknown equipment step. | Adds up to five seconds to the first eligible set after one execution. No 20% cap/ranked median. Ceiling is manual. | Compare first and last at three executions; use the first-two and last-two medians at four or five. Divide the change by the earlier median. Prefer improving, then stable, then greater relative improvement, then earlier set. No progression at zero increment. Only common timed load progression changes all required sets together and resets their durations. Individual regression reductions remain available and the two-second plateau signal stays separate. | Resolved. Owner-approved clarification. |
| [C20](progression-policy-vnext.md#310-deload-and-return) · 3.10 deload quantity rounding and RIR | At ten repetitions, 6 and 7 both satisfy 30–40%; at two, neither positive integer does. Ordinary RIR 4–5 overlaps the default deload band. | No automatic timed/assisted quantity deload. Repetition-based external deload gives the configured band even with a high ordinary RIR. | Choose the smallest supported reduction within inclusive 30–40%. Use seven for ten repetitions and manual review for two. Ordinary RIR at least 4 requires manual review unless a compatible explicit deload reserve policy exists. Never force less reserve than prescribed ordinarily. | Resolved. Owner-approved clarification. |
| [C21](progression-policy-vnext.md#310-deload-and-return) · 3.10/3.11 unresolved regression and return | Pre-deload history includes severe decline, followed by one lighter deload and an upcoming ordinary session. | Preserves ordinary history and avoids a first return increase when reusing it. No severe gate or explicit resolved state. | Block automatic targets while severe regression is unresolved. A genuine ordinary execution must meet the minimum and reserve; at the same load it must also clear the severe condition, or at a changed load it must establish a new compatible baseline. Manual selections and deloads cannot resolve it. Recompute without persistent status and use baseline review when evidence has expired. | Resolved. Owner-approved clarification. |
| [C22](progression-policy-vnext.md#311-decision-priority) · 3.11 masking and secondary notices | Set 1 persistent plateau, set 2 additional reserve, no exercise restriction. Contrast with set 1 confirmed temporary regression. | A single low/missing RIR can block the exercise. Possible plateau changes cited exercise IDs rather than explicit secondary restriction evidence. | Apply set-local plateau to the affected set only. Confirmed historical regression suspends exercise-wide increases. Preserve secondary notices with independent evidence beside the primary decision. | Resolved. Previously approved rule reaffirmed. |
| [C23](progression-policy-vnext.md#312-recommendation-contract-and-confidence) · 3.12 confidence and statuses | Severe regression is well established but no automatic target is available. Another exercise has two established targets and one earlier provisional fallback. | No separate statuses or confidence fields. | Assign High target confidence to complete, sufficient, unambiguous evidence for the rule. Assign Medium to one-execution reserve attempts, material inference uncertainty and reference-mass-conditional bodyweight changes. Provisional, adapted, manual and absent targets are Low; an unavailable required target is Manual / Low. Overall confidence cannot exceed the weakest required set. A well-supported manual review can have High decision confidence. | Resolved. Owner-approved clarification. |
| [C24](progression-policy-vnext.md#37-prescription-changes-gaps-and-missing-data) · 3.7/3.12 partial manual setup | New fourth set has no load, three existing targets have evidence. User chooses a default only for set 4. | Empty-only UI, complete-payload storage and context key. A partial recommendation with goals does not open the editor. | Retain complete manual-start persistence. Resolve eligible partial slots in preview only. Keep other targets, statuses and evidence. Invalidate on prescription, source evidence, actual exercise or applicable settings changes. Manual selections remain Manual / Low and cannot become evidence. No partial persistence or deload manual-start editor. | Resolved. Owner-approved clarification. |
| [C25](progression-policy-vnext.md#32-set-performance-and-reserve) · 3.1/3.2 reliability and completeness | Three planned sets are logged, plus an extra valid working set. Another session has one invalid critical value and otherwise reliable independent sets. | Coverage caps assigned sets, so surplus sets may sit outside displayed results. Invalid/mixed inputs can block the entire exercise depending on path. | An unambiguous extra alone does not block complete confirmation; an ambiguous extra does. Set-local invalidity excludes that set and blocks common-load confirmation. Critical identity, unit, occurrence or context ambiguity blocks the affected scope. Preserve warm-up exclusion, relevant interruptions and all raw data. | Resolved. Owner-approved clarification. |

The supplied lower-range adaptation still yields 60 kg × 8/8/8 from
60 kg × 12/10/8 when the source evidence supports the settings and reserve.
It stays provisional. The severe-regression example distinguishes review
from reduction without changing the approved thresholds.

## Phased implementation roadmap

The owner approved isolated immutable contracts and pure, independently
testable rules. Reuse existing Session Provenance, exact-ID matching,
scheduling and cache freshness. Preserve deployed routing and the rules
version through 4.10. Use a test-only adapter for side-by-side comparison on
synthetic inputs. Switch public services and change the rules version in 4.11,
then review semantic differences in 4.12. The approved scope leaves schemas,
persisted configuration formats, authentication and backup operations
unchanged and requires no new infrastructure, ML or LLM-based decisions.
Use manual outcomes for unsupported equipment or ambiguous evidence.

### Phase 4.2 model foundation

The internal [`models/progression_vnext/`](../models/progression_vnext/) package
implements immutable contracts. The deployed service and its rules version
continue to use the existing models. Coverage below describes values and
validation at construction. The next section describes the separate history
component. Performance assessment, recommendation rules, priority resolution,
explanation generation and integration remain future work.

| Approved policy | Contract and boundary |
| --- | --- |
| 3.1–3.10 approved parameters | [Policy groups](../models/progression_vnext/policy.py) hold the approved numeric defaults and fixed invariants. The aggregate checks count and span feasibility across groups. Alternate in-memory inputs can exercise validation. There are no user settings or persisted policy values. |
| C01–C05, C14 and C25 source identity | [Context](../models/progression_vnext/context.py) separates the original and upcoming prescription, historical and scheduled phase, lineage/position and date anchors. An unknown source prescription or exercise order remains absent. [Evidence](../models/progression_vnext/evidence.py) carries recorded IDs and ordinals separately from attributed working slots and distinguishes observations from omissions. |
| C04, C06 and C25 per-set evidence | Raw sets can retain missing, zero and invalid scalars. A valid snapshot can reuse `SetLoad`. A classified set keeps the observation and its existing `SetInterpretation`; attribution and evidence class are supplied by later components. Missing slots are separate from performed sets. |
| C15–C19 load capability | `EquipmentCapabilities` accepts separate optional weight and assistance increments, verified settings and explicit intent. Unknown and a verified empty availability set are distinct; a known zero is a valid setting. No settings are inferred or selected here. |
| C08–C13 and C22 independent observations | [Assessment](../models/progression_vnext/assessment.py) carries baseline and window evidence, metrics, trend, regression, plateau, ceiling, minimum failure and eligible paths. Restrictions retain set or exercise scope and their own evidence. The models do not infer those states. |
| C22–C24 decisions and confidence | [Results](../models/progression_vnext/recommendation.py) carry the primary decision, ordered required-slot entries, per-set actions, RIR bands, restrictions and secondary notices. The policy value travels with the result. Unavailable slots are Manual / Low. Overall target confidence is the weakest required-set confidence; decision confidence is independent. |

`SetLoad`, `SetInterpretation` and `SetGoal` are reused for compatible data.
The new prescription type separates plan fields from equipment and lineage.
The new raw load type preserves historical values that cannot be represented
as a validated `SetLoad`. Neither type changes the deployed constructors or
snapshot formats. Passing a known phase to a model does not reconstruct that
phase from a schedule.

### Phase 4.3 history selection

The internal history path is callable independently of the deployed engine.
It has no UI, public recommendation service, or database write dependency.

| Component | Responsibility and evidence boundary |
| --- | --- |
| [Read adapter](../db/vnext_history.py) | `load_history_candidates` reads recorded exact-ID occurrences, including confirmed substitutes under their actual IDs, and discovers potential omissions from live assignments and retained Session Provenance within the analytical age cutoff. The [shared raw query](../db/recorded_workouts.py) exposes stored set IDs and ordinals before the deployed mapper runs. Existing readers and cache invalidation remain in place. |
| [Pure selector](../metrics/vnext_history.py) and [history contracts](../models/progression_vnext/history.py) | `select_history` returns the ordered evidence envelope, ordinary context window, separately accessible deload evidence, structural confirmation dates, continuity reasons and scheduled continuation gap. Reference-only and excluded records remain visible in their original date groups. |
| [Structural set coverage](../metrics/vnext_history_sets.py) | Reuses the existing set-purpose interpreter where its inputs are safe. Keeps raw measurements and source identities intact. An optional `RecordedSet.slot_hint` carries independently established attribution. The database supplies no persistent working-slot hints. A conflicting retained assignment can produce an ambiguous coverage event without performed sets or a claim of confirmed omission. |

- **C01–C02, chronology and bounds.** The 56-day age check uses `as_of`, the
  21-day continuation check uses the scheduled workout date, and adjacent relevant
  date groups have a separate inclusive 21-day gap. Future events are omitted.
  Genuine same-day executions are retained. The candidate dates count once
  each and require established chronology within a multi-session day. All
  same-day evidence is available to later analyzers, which must consider each
  relevant observation before confirming a date. A day group that would cross
  the five-execution window is left out in full. Source identity drives
  deduplication and conflicting snapshots remain explicitly excluded.
- **C03, C05 and C14, provenance and interruption.** A verified lineage
  relationship or the same saved position within the same plan generation can
  establish a relevant omission. Exact exercise ID alone can establish which
  actual work to read, but cannot establish an omission. Original plan
  generation, version, prescription and planned order remain separate from
  upcoming context. A verified original version without block settings can
  establish ordinary unconfigured training. Detached snapshots without that
  proof retain unknown phase. Incompatible contexts, ambiguous coverage,
  relevant omissions and known deloads remain visible and interrupt ordinary
  continuity. Administrative changes alone do not change comparability.
- **C04, C15–C16 and C25, incomplete or incompatible sets.** The selector only
  marks coverage complete when every required working slot is established and
  structurally supported. Unresolved extras prevent complete confirmation.
  Missing slots stay separate from performed sets. Trusted partial slots can
  survive independently. The ordinary context window can contain different
  settings as context, while marked load breaks interrupt structural
  confirmation dates. Bodyweight comparison remains pending and retains the
  original per-set mass, added load and assistance.

This addresses the Phase 4.2 review findings at the selection boundary.
Unknown original prescriptions remain reference-only, incomplete slots do
not become complete executions, and raw values such as NaN are retained
without using numeric equality to deduplicate observations.

The history dates are structural candidates and establish no progression.
Missing historical order and unresolved attribution stay unresolved when the
original data cannot establish them. Phase 4.4 consumes this evidence as
described below.

Phase 4.3 validation ran on Python 3.12.2 in a clean committed-code export
with the scoped source and tests overlaid. The SQLite-only full suite passed
993 tests and skipped 56 PostgreSQL cases. The full suite with isolated
PostgreSQL 17.12 passed all 1,049 tests with zero skips, including all 47 new
history cases. The 10 frozen semantic baseline tests passed unchanged.

### Phase 4.4 set-level performance analysis

[`assess_history`](../metrics/vnext_performance.py) consumes the existing
`HistorySelection` without fetching or writing data. It returns an immutable
[`PerformanceAnalysis`](../models/progression_vnext/performance.py) with the
input history, measured date groups, the latest relevant day and observation
when chronology is known, and one assessment per required working slot.
The component is separate from the deployed recommendation and analytics routes.

| Approved rules | Internal behavior and limits |
| --- | --- |
| 3.2, 3.3, C06–C09 | [Set measurements](../metrics/vnext_set_measurement.py) distinguish valid, missing and invalid observations. For applicable working sets, the analyzer reports actual repetitions, range position, RIR delta and estimated capacity, with separate minimum failure and attainment. Below-minimum and above-ceiling results retain their recorded values. Local quantity paths expose their required history counts without awarding confirmations. An explicit set above the high-RIR threshold retains its restriction even when enough earlier dates with potentially corroborating evidence exist. |
| 3.9 timed work | Duration is measured directly in seconds. Timed observations omit repetition-based reserve and capacity. The minimum-failure predicate uses valid duration and the saved source minimum. Measured values outside the planned range remain visible. |
| C04 and C25 | The [vNext structural adapter](../metrics/vnext_history_sets.py) can use explicit purpose to establish a slot in a complete ordinal sequence even when a value fails validation. The affected value remains excluded. It also retains valid timed observations with unused repetition or RIR fields. Windows use only genuinely attributed observations. A local interruption stops the affected slot, while assignment, context, phase, omission and chronology barriers apply to the exercise. |
| C15–C16 | Each direct comparison uses the same verified convention, added-load setting and assistance setting. Nominal load uses known recorded components. Bodyweight comparisons use the spread of all selected mass snapshots against the inclusive tolerance around that slot's latest recorded reference mass. Missing mass can prevent comparisons while leaving single-observation reserve available. Non-positive nominal load is a common-load prerequisite failure. |
| 3.1 and 3.7 | A slot window is a contiguous suffix of the relevant dated observations. Age, date gaps, chronology and the five-execution bound apply before adopting a day. Distinct observations on one date stay in the same group. The upcoming continuation gap is a separate exercise restriction. A trustworthy older set for a proven missing slot is labeled provisional with its exact source, and contributes neither a new observation nor a local progression path. |

Set restrictions describe local measurement or quantity limits. The separate
common-load list reports failures in required-slot coverage, reserve and loading
prerequisites. Exercise restrictions carry shared context or chronology limits.
Deload observations retain their recorded values and phase without evaluation
against the ordinary prescription's reserve or minimum.
Structural completeness remains available on the original evidence. Analytical
completeness describes usable required-slot measurements in the latest day.
Neither establishes progression.

Phase 4.5 consumes these grouped comparison windows and original references
for direct, fixed-setting assessments. The measured date groups expose
minimum-failure and attainment signals on either side of a setting change.
Missing attribution remains unresolved, and proposal-specific high-RIR
verification belongs to the later progression rule.

Validation on Python 3.12.2 used a clean committed-code export with the five
scoped source and test files overlaid. All 88 new cases passed. The focused
history, model and recommendation regressions passed 383 tests with 22
PostgreSQL-only skips. Load and plan-performance analytics passed 38 tests.
The full SQLite-only suite passed 1,081 tests with 56 PostgreSQL-only skips.
With isolated PostgreSQL 17.12 and psycopg2, the full suite passed 1,137 tests
with zero skips. All 10 frozen semantic baseline tests passed unchanged.

### Phase 4.5 regression, trend and plateau

[`analyze_set_history`](../metrics/vnext_history_assessment.py) consumes an
immutable `PerformanceAnalysis` and returns
[`HistoryAnalysis`](../models/progression_vnext/history_assessment.py).
It keeps the original measured evidence, adds findings and restrictions per
required slot, and aggregates exercise-wide restrictions. It runs without
database access and has no call path from the deployed engine.

| Approved rules | Internal evidence contract |
| --- | --- |
| C02, C10–C11 and 3.5 | [Regression](../metrics/vnext_regression.py) compares the latest observation with the exact median of all eligible predecessors. Persistence uses one frozen median from the two or three observations before the recent declines. Both declines are checked for severity. Each comparison exposes its baseline, observed value, absolute and relative drops, and original source IDs. A zero baseline yields no relative drop. |
| C09 and C12 | The two recent minimum-failure signals are separate from regression. [Establishment](../metrics/vnext_regression_lifecycle.py) can confirm two qualifying consecutive failures without an established baseline, and it recognizes performed minimum attainment. Cross-setting continuity requires a caller-confirmed transition between actual recorded sets. Stored manual defaults and changed weights alone cannot establish intent. |
| C08, C13 and C22 | [Trend and plateau](../metrics/vnext_trend.py) expose earlier and later quantity, reserve and capacity medians. Conflicting repetition and reserve signals need the approved two-date corroboration. Short repetition histories report a direction only when the observed changes agree. Plateau uses the latest four dates over at least 14 days or the latest five over at least 21 days. Reliable ceiling-only slots stay out of exercise aggregation. |
| 3.9 and C19 | Timed evidence uses durations without repetition reserve. Regression requires both 5 seconds and 10%, and severity requires both 10 seconds and 25%. A two-second median increase meets the timed plateau improvement threshold. The duration windows remain available for Phase 4.8. |
| C15–C16, C21 and C25 | The lifecycle reuses the bounded Phase 4.4 window selector at each in-age ordinary endpoint. A later reference median, a setting change, or a deload cannot erase a severe finding. Same-setting recovery requires recorded attainment and clearance against the frozen baseline within the applicable comparison limits. Recovery at a changed setting requires evidence of the deliberate transition and genuine attainment at a compatible new baseline. |

Same-day groups preserve every performed observation. A single observation
from each date is considered in each comparison variant, and the categorical
finding is confirmed only when the admissible variants agree. Disagreements
stay visible. Tied or unknown chronology cannot establish a definite latest
observation. Opposing repetition and reserve changes in the later
observations remain visible even if they cancel in the group medians.

Confirmed regression restricts automatic difficulty increases for the exercise.
An unresolved severe finding adds the broader automatic-target restriction
for ordinary training, deload preparation and return. Persistent set plateau
restricts the affected slot. Persistent exercise plateau requires sufficient
evidence across all required slots with remaining potential. Possible
plateau remains informational. Independent findings keep their own source
references even when a broader restriction applies.

The current data has no provenance for deliberate historical setting changes.
The internal transition input accepts only source pairs and is empty by
default. Expired and incompatible context can produce a baseline-review
limitation, but cannot supply new regression evidence or prove recovery.
Where a current compatible baseline is available, the coverage limitation
remains visible alongside the current finding. Phase 4.6 can consume
the updated `SetAssessment`, comparison trials, and scoped restrictions.
The separate failure evidence supplies one prerequisite for later reduction
decisions. Changes to targets, loads, volume or schedules belong to later phases.

Validation on Python 3.12.2 used a clean committed-code export with the seven
scoped source and test files overlaid. All 71 new cases passed. The focused
suite passed 492 tests with 22 PostgreSQL-only skips. The full SQLite-only suite
passed 1,152 tests with 56 PostgreSQL-only skips. With disposable PostgreSQL
17.12 and psycopg2, the full suite passed 1,208 tests with zero skips. All 10
frozen semantic baseline tests passed unchanged. An earlier concurrent run
hit an existing Streamlit test's three-second timeout. The case passed in
isolation and on the subsequent full runs.

### Phase 4.6 ordinary repetition and external-load proposals

[`propose_ordinary_progression`](../metrics/vnext_ordinary_proposals.py)
consumes `HistoryAnalysis` and returns immutable
[`OrdinaryProposals`](../models/progression_vnext/proposal.py). The result
keeps actual observations, per-slot maintenance or provisional sources,
confirmation dates, ranked repetition alternatives, and the affected
targets of at most one ordinary change. It preserves the original
restrictions, evidence and secondary findings for Phase 4.10. The deployed
recommendation service has no call path to this component.

| Approved rules | Proposal implementation |
| --- | --- |
| 3.2–3.3, C06–C08 | [Repetition proposals](../metrics/vnext_repetition.py) retain the recorded setting and planned reserve. One reliable execution with additional reserve can support one added repetition. Exact reserve needs the latest three consecutive comparable dates with non-decreasing repetitions and adequate reserve. Below the minimum, three stable or improving dates and the latest additional reserve can support one added repetition toward the floor. Earlier fallback targets remain provisional. |
| C06 and C02 | [Corroboration](../metrics/vnext_proposal_evidence.py) requires recorded witnesses on two earlier dates for explicit working reserve above the threshold. For repetitions each witness must already attain the proposed quantity with sufficient reserve, or support the same one-repetition attempt through recorded additional reserve. For load, each witness comes from a complete ceiling-qualified execution at the matching vector. High readings do not count as independent witnesses. Same-day records remain visible, and contradictory records interrupt the witness search. Ranking uses the reliably supported reserve and earlier slot as the tie-breaker. |
| 3.4, C15 and C25 | [External-load proposals](../metrics/vnext_external_load.py) confirm actual complete executions on two consecutive dates, at matching required-slot load vectors, at ceiling and at or above planned reserve. Weak, incomplete or incompatible observations interrupt confirmation. The structural coverage guard preserves unambiguously extra sets and rejects ambiguous extras. Each accepted change uses one available step. Exact normalized arithmetic enforces the inclusive percentage cap. |
| C17 | Equalization requires verified incidental mixed-load intent and a non-increasing vector. The first lighter slot with a supported step no higher than the first-set anchor changes. Other slots keep their supported targets. Unknown intent, deliberate programming and adjacent rises rule out this path. |
| 3.5, C09–C12, C21–C22 | Reduction requires non-severe persistence, repeated minimum failure and an attained same-setting baseline in the shared pre-decline evidence. Each affected slot needs its own positive available downward step within the cap. A reduction prevents concurrent increases. Severe and severe-history review conditions withhold automatic targets. Confirmed regression blocks increases while the affected-slot reduction check remains separate. Persistent plateau restricts its applicable scope. |
| 3.7 and C14 | Supported maintenance keeps recorded settings and caps only prospective above-ceiling quantities. Below-floor quantities and older missing-slot sources stay provisional. Unknown quantities or unavailable settings remain unresolved. Material order and prescription changes carry their source evidence into deferred context adaptation. |

Bodyweight and assisted sets can supply ordinary repetition evidence at their
verified recorded settings. Their setting changes belong to Phase 4.7. Timed
work belongs to Phase 4.8. Known deload and return cases are handed off to
Phase 4.9. The ordinary scope only opens after a known deload when a later
compatible complete ordinary execution establishes a recorded baseline. Phase
4.10 owns final context adaptation, decision priority across domains, confidence,
notices and explanations. The proposal layer selects a single compatible
ordinary change while retaining the evidence for that later resolution.

The Phase 4.5 follow-up workflow ran successfully on the starting revision
`a00f835323f8a62aa8b55a40fe008ed7845845fb`. Python 3.11 and 3.12 each
passed 1,213 tests, and Docker Compose acceptance passed.
[GitHub Actions run 46867899887](https://github.com/BaseMar/ProgressAnalyzer/actions/runs/46867899887)

Phase 4.6 validation ran on Python 3.12.2 in a clean committed-code export
with the six scoped source and test files overlaid. All 104 new cases
passed. The focused suite passed 625 tests with 22 PostgreSQL-only skips.
The full SQLite-only suite passed 1,261 tests with 56 PostgreSQL-only skips.
With disposable PostgreSQL 17.12 and psycopg2, the full suite passed 1,317
tests with zero skips. All 10 frozen semantic baseline tests passed unchanged.

### Phase 4.7 weighted-bodyweight and assistance changes

The existing [ordinary proposal entry point](../metrics/vnext_ordinary_proposals.py)
selects the branch from the verified recorded convention and applies its
existing phase and restriction gates. The
[complete load confirmation helper](../metrics/vnext_load_confirmation.py)
serves both external and body-dependent settings. The
[bodyweight proposal module](../metrics/vnext_bodyweight_load.py) supplies
the setting arithmetic and uses the same affected-slot regression checks
as external reductions. The deployed service remains separate.

| Approved rules | Proposal implementation |
| --- | --- |
| C06, C15–C16 and C25 | Increases require two consecutive independent dates of actual complete ceiling-qualified executions with adequate reserve, one applicable convention and matching settings. The shared helper compares the full mass spread per slot at its latest recorded mass. When explicit RIR exceeds 5, earlier corroborating executions must pass the same ceiling, setting, reserve and mass checks. All accepted same-day source records remain in the evidence. |
| 3.8 and C17 | One verified added-weight step increases weighted bodyweight. One separately verified assistance step decreases assistance for assisted progression or increases it for a qualifying reduction. Availability lists are checked when supplied. Exact arithmetic applies the inclusive cap to nominal load at the recorded reference mass. |
| C18 and C21–C22 | Unsupported unweighted-to-weighted and zero-assistance transitions require manual confirmation. Unequal bodyweight settings and mixed conventions do not qualify for automatic increases or equalization. Weight and assistance reductions still qualify per slot under the persistent-regression rules. If both reduction actions qualify in one exercise, the proposal reports manual review because the policy supplies no priority for choosing between them. |
| C23 | Optional [conditional loading evidence](../models/progression_vnext/proposal.py) carries the actual reference source and original loading, exact nominal loads and relative change. The proposed setting leaves body mass unset. The evidence lets Phase 4.10 apply the Medium confidence ceiling without treating reference mass as a future observation. |

Missing capability or mass leaves the associated setting-change path
unavailable. Reliable independent repetition evidence remains usable.
Phase 4.8 owns timed progression. Phase 4.9 owns deload targets and return
handling. Phase 4.10 owns final decision resolution and confidence.

The Phase 4.6 baseline workflow passed on
`335aa79b0c0e0b6f6368fb583c58eb0d8f978274`. Both Python jobs passed
1,317 tests, and Docker Compose acceptance passed.
[GitHub Actions run 46874609049](https://github.com/BaseMar/ProgressAnalyzer/actions/runs/46874609049)

Phase 4.7 validation used Python 3.12.2 and a clean committed-code export
with the eight scoped source and test files overlaid. All 85 added cases
and 104 Phase 4.6 proposal cases passed. The focused suite passed 710 tests
with 22 PostgreSQL-only skips. The full SQLite-only suite passed 1,346 tests
with 56 PostgreSQL-only skips. With disposable PostgreSQL 17.12 and
psycopg2, the full suite passed 1,402 tests with zero skips. All 10 frozen
semantic baseline tests passed unchanged.

### Phase 4.8 timed exercise proposals

The [ordinary proposal entry point](../metrics/vnext_ordinary_proposals.py)
accepts ordinary second-based prescriptions and sends eligible slots to
the [timed proposal module](../metrics/vnext_timed.py). The shared restriction,
maintenance, setting-change and reduction paths still return one
[immutable proposal result](../models/progression_vnext/proposal.py). Timed
targets carry no repetition RIR. The deployed service remains separate.

| Approved rules | Proposal implementation |
| --- | --- |
| 3.1, 3.7, C02, C15–C16 and C25 | The duration path requires the latest three comparable independent dates in a slot's bounded window. Every observation must support a non-decreasing sequence across those dates. A weaker observation on the latest date can block an increase. Missing or invalid slots remain independently unresolved. |
| 3.9 and C19 | One slot can add the smallest of five seconds, the exact floor of 20% of its recorded duration, and the remaining room to the ceiling. The ranking stores the designated first/last comparison at three dates or first-two/last-two medians at four or five dates, along with exact evidence and relative changes. The two-second plateau threshold is separate. |
| C07 and C12 | A reliable 20-second result against a 30–60-second plan supports a provisional 20-second target. Three qualifying 20-second observations can support a provisional 24-second attempt once the other gates pass, including baseline establishment. Earlier compatible missing-slot evidence stays provisional and retains its original source. Above-ceiling results remain unchanged in history and are capped prospectively. |
| 3.8–3.9 and C17–C19 | The [shared confirmation helper](../metrics/vnext_load_confirmation.py) requires two consecutive complete dates at the duration ceiling with matching common settings. One verified step changes external weight, added weight or assistance, and resets all required durations to the lower bound. The existing conditional loading evidence applies the nominal cap at each slot's recorded reference mass. Unequal settings, mixed conventions and automatic variant transitions remain unsupported. |
| 3.5–3.6, 3.11 and C10–C13, C21–C22 | The existing historical analysis supplies timed regression and plateau findings. A qualified reduction needs non-severe persistence, repeated below-minimum failures, a reliable baseline and a supported easier step. It resets affected slots only. Severe review blocks automatic targets, confirmed regression blocks increases, and a local plateau leaves other slots eligible. Incompatible reduction actions defer to manual review. |

Candidate rankings retain every admissible comparison. An earlier median of
zero has an undefined relative change. If an undefined change or conflicting
same-day comparisons leave competing candidates without a clear leader, the
result retains the alternatives, evidence and a ranking limitation. The
separate duration confirmation evidence identifies the records used for the
attempt itself. Missing step capability leaves independently eligible
duration attempts available.

The two existing tests that crossed from a repetition history to a timed
prescription now assert adaptation deferral for incompatible units. Their
configured deload, not-started and unresolved return coverage remains in
place. Phase 4.9 owns deload target generation and return handling. Phase 4.10
owns the final decision, confidence and explanation.

The Phase 4.7 workflow passed on
`bd3ae664ee9c069b6ab1f80cafd6f2d5371e7321`. Both Python jobs passed
1,402 tests with zero skips, and Docker Compose acceptance passed.
[GitHub Actions run 46934458037](https://github.com/BaseMar/ProgressAnalyzer/actions/runs/46934458037)

Phase 4.8 validation used Python 3.12.2 and a clean committed-code export
with the scoped source and test changes overlaid. All 86 new timed cases
and all 10 frozen semantic baseline tests passed. The focused vNext and
legacy regression suite passed 822 tests with 22 PostgreSQL-only skips.
The full SQLite-only suite passed 1,432 tests with 56 PostgreSQL-only skips.
With disposable PostgreSQL 17.12 and psycopg2, the full suite passed 1,488
tests with zero skips.

### Phase 4.9 deload and ordinary return proposals

The [cycle verifier](../metrics/vnext_cycle.py) uses the existing seven-day
training-block intervals. The [vNext history reader](../db/vnext_history.py)
attaches the original version's saved block to verified historical assignments.
The [phase proposal entry point](../metrics/vnext_phase_proposals.py) consumes
`HistoryAnalysis` and returns [immutable phase evidence and targets](../models/progression_vnext/phase_proposal.py).
These components remain internal. The deployed service continues to use its
existing phase and recommendation rules.

| Approved rules | Proposal implementation |
| --- | --- |
| 3.1, 3.10, C01, C03–C05 and C14 | Cycle membership uses the original assignment, plan creation identity, version, position or lineage, and scheduled and performed dates under saved block settings. A moved deload uses its scheduled deload cycle. A workout scheduled as ordinary and performed in deload uses its performed deload cycle. A verified ordinary source has both dates in the ordinary part of its cycle. The latest possible source is selected before checking completeness, adaptation, the 56-day age limit and the separate 21-day scheduled gap. An omission, unknown or incomplete source stays visible and withholds automatic targets. |
| 3.8–3.10 and C16–C20 | External repetition deload steps down the verified weight grid to the highest available positive setting in the inclusive 30–40% reduction interval. Bodyweight and assisted repetitions and timed work choose the largest feasible positive integer quantity in that interval, keeping recorded load settings. The comparison uses actual quantities and checks any prospective ceiling cap against the same interval. One unsupported slot withholds all targets. Targets retain all required slots and carry source and exact achieved reduction. |
| C20, C24–C25 | Repetition deload uses a separate RIR 3–4 band by default. Ordinary RIR 4 or higher needs a provenance-bearing explicit alternative with a minimum at least as high as the ordinary reserve. Timed work carries no band. An unavailable deload carries neither a reserve target nor an ordinary manual-start authorization. |
| 3.5–3.6, 3.10–3.11 and C21–C22 | The phase handler consumes unresolved severe regression and expired-evidence review restrictions. A configured return can reuse the last compatible ordinary source without an increase. A recorded, complete ordinary workout meeting its minimum and reserve establishes the fresh baseline after the boundary and any applicable severe recovery. History resets direct repetition, duration, common-load, regression and plateau comparisons at the boundary, while keeping earlier evidence available for C21. |

The previous configured deload interval creates a return boundary even when
no deload workout was recorded. A verified moved deload can shift the
boundary. An omitted or unrelated deload remains visible without shifting it.
Mixed-phase records on the moved-deload date remain a comparison barrier.
The next date can establish a return when the other criteria pass.

Retained provenance establishes the stored phase independently of current
settings. If the original version is gone, it can no longer prove the saved
cycle. Changed block settings and unresolved assignments require review where
history cannot establish the relevant cycle. The earlier vNext return test
now checks that an unverified historical deload cannot be cleared based on a
later date alone. Verified return and reset paths have separate coverage.

Phase 4.10 can consume the phase kind, source and boundary, target or
limitation evidence, reserve band and fresh-baseline status. Phase 4.11 must
populate the upcoming block from the scheduled version, preserve its original
scheduled date for moved workouts, and supply position and equipment context
through the existing inputs. Explicit reserve alternatives are accepted only
as provenance-bearing in-memory inputs. No new configuration is persisted.

The Phase 4.8 workflow passed on
`607ec5ab7a497cc4cbf4265a269069c12e6190b0`. Both Python jobs passed
1,488 tests with zero skips, and Docker Compose acceptance passed.
[GitHub Actions run 46940334486](https://github.com/BaseMar/ProgressAnalyzer/actions/runs/46940334486)

Phase 4.9 validation used Python 3.12.2 and a clean committed-code export
with the scoped source and tests overlaid. All 83 pure phase cases and the
10 frozen semantic baseline cases passed. The focused vNext and legacy
suite passed 916 tests with 24 PostgreSQL-only skips. The full SQLite-only
suite passed 1,517 tests with 58 PostgreSQL-only skips. With disposable
PostgreSQL 17.12 and psycopg2, the full suite passed 1,575 tests with zero
skips. The revision-date fixture was then made independent of the wall clock,
and its focused SQLite suite passed.

### Phase 4.10 internal decision resolution

[The resolver](../metrics/vnext_decision.py) accepts `HistoryAnalysis` and an
optional provenance-bearing deload reserve override. It consumes the existing
ordinary and phase builders and returns one [immutable exercise decision](../models/progression_vnext/recommendation.py)
with one ordered entry for every required slot. Numeric targets carry exact
quantities, the original load convention, applicable reserve and source
references. These are internal results. Next Workout, Copy Workout and
Training Insights still use the deployed service.

| Approved rules | Resolver behavior |
| --- | --- |
| 3.11, C21–C22 | Check identity, attribution, unit and proposal consistency first. Resolve phase and baseline under the severe-history restriction. Within ordinary training, qualified persistent-regression reductions come before increases. Unqualified persistent or temporary regression and exercise plateau restrict increases. Supported setting changes precede repetition or duration changes. Preserve compatible maintenance and independent slots, including an eligible slot beside a slot-local plateau. |
| 3.7 and C14 | [Adaptation](../metrics/vnext_adaptation.py) uses the latest attributable occurrence and its saved prescription. Cap supported quantities for a lower range. Higher ranges and increased reserve require demonstrated support. Preserve corresponding slots and leave newly required or unsupported slots unresolved. Correspondence after a material order change requires verified lineage or position. Administrative changes alone preserve direct history. |
| 3.10, C20–C21 | Complete deload carries the phase reserve band, per-set reduction dimension and exact fraction, source cycle and freshness. Unavailable deload carries no ordinary target or manual-start authorization. First ordinary return carries provisional baseline targets and no performed confirmation. |
| 3.12 and C23 | High target confidence requires reliable, sufficient evidence for the rule. One-record reserve attempts, material inference or reserve uncertainty, and conditional reference-mass changes are Medium where supported. Adapted, provisional, manual and unavailable targets are Low. Overall target confidence equals the weakest slot. Decision confidence can be High for a well-supported review or restriction. |
| 3.7 and C24 | [Partial preview](../metrics/vnext_manual_preview.py) exposes eligible unresolved ordinary slots when another target is supported. It preserves those other targets, validates exercise, unit, quantity and equipment, and scopes selection to the current decision and evidence content. A correction under the same record ID invalidates a stale preview. |

[The explanation vocabulary](../metrics/vnext_decision_text.py) preserves
proposal reason codes and adds resolver-specific ones for critical conflicts,
context changes and target availability. `insufficient_data` covers missing
or unverifiable baseline evidence. `establish_baseline` covers omitted or stale
ordinary evidence, supported adaptations and a first return. `manual_review`
covers critical conflicts, severe history, unsupported settings and unresolved
adaptations. `maintain` requires independently supported targets.

Evidence roles remain separate. Common-load confirmation and high-RIR
corroboration keep their own sources. Timed decisions keep the qualifying
dates and the designated ranking medians. Regression carries the shared
baseline and recorded minimum failures. Phase metadata identifies the original
cycle and source, and provisional targets retain their recorded source.
Advisory findings remain separate notices with their own evidence.

A preview merge takes the freshly resolved exercise decision, its scope and
the explicit selections. The scope fingerprint has a deterministic encoding
of dates, raw scalar values, context, restrictions and source contents.
Selections remain Manual / Low and are used only in the preview. The
deployed complete manual-start workflow retains its existing persistence.

Phase 4.11 must build the verified scheduled context and equipment inputs,
adapt the internal result for both public service routes, and switch the
public rules version with the routing change. It must preserve per-slot
availability, evidence and reserve in Next Workout, Copy Workout and Training
Insights. Refresh the decision after relevant edits before merging an in-memory
preview, and preserve the existing complete manual-start and TXT workflows.
Phase 4.12 must review and approve semantic differences against the frozen
baseline and validate cache freshness, read-only behavior, SQLite/PostgreSQL
parity, both supported Python versions, Ruff and Docker Compose before release.

The Phase 4.9 workflow passed on
`adfd79ca4840fa44ee420c8953c0333f0508ff76`. Both Python jobs passed
1,575 tests with zero skips, and Docker Compose acceptance passed.
[GitHub Actions run 46949706043](https://github.com/BaseMar/ProgressAnalyzer/actions/runs/46949706043)

Phase 4.10 validation used Python 3.12.2 and a clean committed-code export
with the scoped source and tests overlaid. All 87 new resolver cases and
the 10 frozen semantic baseline cases passed. The focused vNext and legacy
suite passed 1,010 tests with 24 PostgreSQL-only skips. The full SQLite-only
suite passed 1,604 tests with 58 PostgreSQL-only skips. With disposable
PostgreSQL 17.12 and psycopg2, the full suite passed 1,662 tests with zero
skips. Ruff, formatting, documentation links and diff checks passed.

### Phase 4.11 feature-branch integration

The Phase 4.10 workflow passed on
`4647507bf9e7c893c77d9b9cb52db277c7968d37`. Both Python jobs passed 1,662
tests with zero skips, and Docker Compose acceptance passed.
[GitHub Actions run 46963757944](https://github.com/BaseMar/ProgressAnalyzer/actions/runs/46963757944)

The feature branch switches the public rules identity to
`history-driven-2026-12-vnext`. [The recommendation service](../services/recommendations.py)
shares one evaluation path across direct, prepared and ordinary-only callers.
It revalidates the selected plan, version and occurrence, builds each
`UpcomingContext` with the original plan creation identity, saved block,
exercise lineage, order, working prescription and both dates, then runs the
[raw history reader](../db/vnext_history.py), history selection, set measurement,
historical assessment and decision resolver. Linked and retained source context
stays distinct from the upcoming context. Malformed raw sets reach the analyzer
even if they cannot be mapped in the alternative-selection snapshot. A deload
with known distinct lineage in another workout remains visible without blocking
the current workout's return across plan versions. Missing lineage still requires
conservative review.

The configured external or added-weight increment and an explicitly entered
replacement increment are the available equipment inputs. The application has
no verified assistance increment, available setting inventories, incidental
programming intent, deload reserve override or manual setting-change provenance.
Rules that need those inputs remain limited. Custom active policy uses
`VNextPolicy`. Explicit legacy policy arguments are rejected.

[The public exercise wrapper](../models/progression.py) carries the immutable
decision and ordered nullable required goals. The existing compact goals
projection contains supported goals. Next Workout, Copy Workout and Training
Insights use the accepted preview. The TXT parser still reads only performed
fields. Copy Workout is unavailable for an exercise with multiple load
conventions because the format applies one convention per exercise block.

Complete ordinary starting loads retain their existing JSON format and atomic
upsert. Verified leading positions with compatible legacy no-history keys can
read saved starts when the save timestamp follows creation of their uniquely
identified plan. Shared lineage, reused IDs and unverified preceding exercise
context require re-selection. New keys record material context and equipment.
Partial previews are in-memory only. They validate a fresh decision before merging
eligible unresolved slots and invalidate on source corrections even when a set
keeps its ID. Severe, critical and phase restrictions continue to apply.

The existing read scope caches equivalent inputs. Prepared selection is checked
again before evaluation. Explicit refresh and caller-owned transaction adapters
use isolated read scopes. Related writes retain the existing cache invalidation
mechanisms. The adapter shares connections and batch-reads sets for each selected
exercise. Cold work grows with the number of exercises and distinct evidence
scopes. Evaluation, formatting and preview produce no stored recommendations.

The frozen v3 fixture continues to use the explicit
[legacy comparison route](../scripts/legacy_recommendations.py). Application
routes use vNext exclusively. Run
`python -m scripts.compare_recommendations --output phase411-comparison.json`
against synthetic records for both results, per-slot evidence and candidate
SD01–SD09 tags. Use `--benchmark` for the read-only counts and timings. Category
tags help review the concrete changes. Phase 4.12 still owns classification and
approval of every changed output and the release gate.

The synthetic comparison records 48 changed exercise decisions across eight
scenarios. Controlled ordinary examples include the one-ceiling hold, a
reserve-backed repetition increase, persistent-regression reduction, persistent
plateau, a provisional 20-second hold and weighted-bodyweight progression.
The historical workload also includes unresolved unlinked occurrences,
unverified return baselines and outside-gap phase sources. Two independent
captures were byte-identical. Every row has at least one candidate category.
The fixture does not exercise verified incidental equipment programming.

Validation used Python 3.12.2 in a committed-code export with the scoped
changes overlaid. The SQLite-only suite passed 1,634 tests with 84
PostgreSQL-only skips. The full suite with disposable PostgreSQL 17.12 passed
1,718 tests with zero skips. All 53 integration cases passed when both database
backends were enabled. The focused vNext suite passed 703 tests with 35
PostgreSQL-only skips, and the 10 frozen baseline tests passed unchanged.
Ruff lint, formatting of all 258 Python files, compilation, local documentation
links and whitespace checks passed. Docker was unavailable locally.

On the six-exercise synthetic SQLite preview, plan preparation used 15 queries
in 53.339 ms. The first prepared evaluation used 31 queries in 357.698 ms.
An equivalent warm evaluation used zero queries in 0.464 ms. The cold direct
route used 46 queries in 408.939 ms. The SQL probe and database fingerprint
verified read-only operation.

### Phase 4.12 SD02 engine-level validation

The [SD02 regression test](../tests/test_vnext_engine_integration.py) uses the
same two linked synthetic executions for v3 and all three vNext runs. Each
execution records external loads of 60/55/55 kg for 12 repetitions per set at
RIR 2. The prescription is 3 sets of 8–12 reps at RIR 2 with a verified 2.5 kg
increment. The vNext engine receives explicit intent for the incidental and
deliberate back-off runs. The application service supplies unknown intent, and
its result matches the unknown control.

| Synthetic vNext intent | v3 action and ordered targets | vNext action and ordered targets |
| --- | --- | --- |
| Incidental (engine-level) | `equalize_weight` · 60 kg × 12, 60 kg × 8, 60 kg × 8 | `equalize_weight` · 60 kg × 12, 57.5 kg × 8, 55 kg × 12 |
| Deliberate back-off (engine-level) | `equalize_weight` · 60 kg × 12, 60 kg × 8, 60 kg × 8 | `maintain` · 60 kg × 12, 55 kg × 12, 55 kg × 12 |
| Unknown (matches the application service) | `equalize_weight` · 60 kg × 12, 60 kg × 8, 60 kg × 8 | `maintain` · 60 kg × 12, 55 kg × 12, 55 kg × 12 |

Both engines retain target RIR 2. v3 gives `equalize_loads` and cites session
2 (9 November 2026) in all cases. With incidental intent, vNext gives
`incidental_external_load_equalization` with confirmation from session 1,
occurrence 11, sets 101–103 (2 November), and session 2, occurrence 21, sets
201–203 (9 November). The changed second slot cites sets 102 and 202.
Unchanged slots cite sets 201 and 203. In the deliberate and unknown cases,
vNext gives `supported_recorded_maintenance` and cites sets 201–203. The proposal
stage records `incidental_mixed_load_intent_unverified` against all six sets.
These results support [§3.4 and C17](progression-policy-vnext.md#34-external-load-progression-and-equalization).
Owner approval of the concrete release differences remains a separate gate.

### Phase 4.12 paired SD08 and SD09 validation

The [integration tests](../tests/test_vnext_engine_integration.py) use linked,
explicitly working sets with verified external-load settings. Each comparison
evaluates the same records through the active and explicit legacy routes.
These cases supplement the original eight-scenario capture.

| Case and preview date | v3 result | vNext result and evidence |
| --- | --- | --- |
| SD08 · 9 November 2026 · only set count changes from three to four | `maintain` / `changed_set_count`. 60 kg × 12/10/8 at RIR 2, then a legacy 8–12 rep entry at unknown weight. Cites S1 (2 November). | `establish_baseline` / `adapted_prescription_baseline`. 60 kg × 12/10/8 at RIR 2, each Provisional / Low with its own source from S1/O11, sets 101/102/103 respectively. Slot 4 is unavailable, Manual / Low, with `new_required_set` and no recorded set reference. |
| SD09 · 7 December 2026 · configured deload after two ordinary ceiling sessions | `deload` / `scheduled_deload`. 40 kg × 12/12 at RIR 3–4. Cites the latest ordinary execution S2 (30 November). | `deload` / `supported_deload_source`. The same targets and reserve, with a weight reduction of exactly one third. Cites S2/O21, sets 201/202. |
| SD09 · 14 December · first ordinary return after the performed deload | `maintain` / `resume_after_deload`. 60 kg × 12/12 at RIR 2, citing S2. | `establish_baseline` / `first_ordinary_baseline`. The same quantities, weights and reserve, Provisional / Low, from sets 201/202. The boundary cites the performed deload S3/O31 (7 December). The return preview supplies no fresh performed baseline. |
| SD09 · 21 December · after one ordinary ceiling execution on 14 December | `increase_weight` / `upper_range_confirmed`. 62.5 kg × 8/8 at RIR 2, citing S4. | `maintain` / `supported_recorded_maintenance`. 60 kg × 12/12 at RIR 2 from S4/O41, sets 401/402. The ordinary confirmation window contains only S4. The pre-deload ceiling records and S3 remain available in history. S3 remains phase-boundary evidence. |

These target outcomes follow [§3.7](progression-policy-vnext.md#37-prescription-changes-gaps-and-missing-data)
and [§3.10](progression-policy-vnext.md#310-deload-and-return). The first-return
result keeps its `target_reserve_missing` notices and exact evidence for
performed deload sets 301 and 302. Because both notices cite verified historical
deload sources, Next Workout says, “The target reserve for this historical
deload could not be verified.” The ordinary missing-target wording still reads,
“The prescription does not establish a target reserve.” The return targets
retain RIR 2 from the ordinary source. The notice follow-up changed only
these two explanation strings in the paired comparison. The original
eight-scenario capture remained byte-identical.

Validation in an isolated export used SQLite and disposable PostgreSQL 17.12.
The new pairs passed four cases across both backends. The broader focused
suite passed 669 tests, the cache and provenance suite passed 42, and all 10
frozen v3 baseline checks passed. The original eight-scenario comparison still
matched the cross-version-fix capture byte for byte.

The six-exercise synthetic SQLite benchmark reported 15 queries / 90.508 ms
to prepare, 31 / 356.731 ms for the first prepared evaluation, 0 / 0.452 ms
for an equivalent warm evaluation, and 46 / 508.573 ms for a cold direct
evaluation. The read-only probe enforced read-only SQL and the protected-table
fingerprints matched. On a separate one-exercise fixture in one read scope,
correcting source set 101 from 10 to 11 reps changed the held prepared target
from 11 to 12 reps after commit (20 queries). The direct route agreed. A
subsequent rolled-back correction left the target at 12 reps (20 queries).
All targets retained source set 101 and read evaluations left the
database fingerprints unchanged.

### Phase 5 UI and recommendation explainability

- **5.1** Audited ordinary targets, deload, first return, partial targets and
  blocked targets in Next Workout and the related previews.
- **5.2** Added source dates to recommendation cards
  ([PR #5](https://github.com/BaseMar/ProgressAnalyzer/pull/5)).
- **5.3** Cleared missing-target warnings for sets filled manually in the preview
  ([PR #6](https://github.com/BaseMar/ProgressAnalyzer/pull/6)).
- **5.4** Explained rep caps for affected sets and labeled capped maintenance
  targets **Plan limit** ([PR #7](https://github.com/BaseMar/ProgressAnalyzer/pull/7)).

The final copy pass shortened source labels and first-return guidance and
grouped repeated low-RIR warnings by set. The [user guide](user-guide.md#read-the-next-target)
describes the card. The recommendation policy, target values, set statuses
and Copy preview format were preserved.

### Implementation gates

| Phase and objective | Prerequisites | Likely owners, contract and exclusions | Tests, exit and integration dependency |
| --- | --- | --- | --- |
| 4.2 · Policy and domain models | Approved Phase 4.1 specification, including C23 confidence mapping and C17 in-memory capability boundaries. | `models/progression.py` or adjacent internal types. Validated versioned policy, immutable observations, prescriptions, capability inputs, source references, individual decisions and target status. Scope is types and validation. | Validate default and boundary settings, freeze object semantics, exercise positional/public compatibility. Exit when later pure rules share one contract and the deployed engine remains the default. |
| 4.3 · History selection engine | 4.2 contracts; approved C01–C05, C14–C16 and C25 evidence rules. | Implemented internally in `db/vnext_history.py`, `metrics/vnext_history.py` and `metrics/vnext_history_sets.py`. Uses the existing Session Provenance and read-cache infrastructure. | 5/56/21 boundaries, order across SQLite/PostgreSQL, duplicate/tied/missing times, alternate/retained matches, gaps, future data, relevant vs unrelated omissions. Phase 4.4 can consume the immutable results without changing public routing. |
| 4.4 · Set-level performance analyzer | 4.2–4.3; approved C04, C06–C09, C15–C16 and C25 set rules. | Implemented internally in `metrics/vnext_performance.py`, `metrics/vnext_set_measurement.py` and `models/progression_vnext/performance.py`. Shares existing purpose and load semantics and leaves deployed analytics untouched. | Validated measurement state, reserve and minimum boundaries, timed work, nominal-load components and mass spread, per-slot continuity and provisional identity. Phase 4.5 receives measured groups and independent comparison windows. |
| 4.5 · Regression and plateau analyzer | 4.4; approved C08–C13, C19 and C21 regression, plateau and timed evidence rules. | Implemented internally through `metrics/vnext_history_assessment.py`, with exact comparisons, baseline establishment, severe history and designated plateau windows. | Capacity 2/4/25%, timed 5 s/10% and 10 s/25%, frozen median, repeated start failure, median/span thresholds and independent-set flags. Phase 4.6 receives evidence and scoped restrictions for its proposal rules. |
| 4.6 · Rep and external-load progression | 4.4–4.5; approved C06–C12, C14–C17 and C21–C25 progression rules. | Implemented internally through `metrics/vnext_ordinary_proposals.py` with independent repetition and complete external-load evidence, equipment steps, equalization and qualified reduction. | One versus three and one versus two histories, high-RIR corroboration, reserve ranking, interruptions, 10% boundaries, affected-set resets and phase handoffs. Later phases receive immutable proposals without deployed routing changes. |
| 4.7 · Bodyweight and assisted progression | 4.4–4.6; approved C16–C18 and the in-memory capability contract. | Implemented internally in `metrics/vnext_bodyweight_load.py` with shared complete confirmation and one ordinary proposal output. | Full-window mass tolerance, both assistance directions, verified equipment steps, nominal limits and variant boundaries. Conditional evidence is available for later confidence assignment. |
| 4.8 · Timed exercise engine | 4.4–4.5; equipment contracts from 4.6–4.7 and approved C19. | Implemented internally in `metrics/vnext_timed.py` and the shared ordinary proposal entry point. Duration and common-load confirmations use their own seconds-based prerequisites. | Three-date qualification, bounded one-slot increments, median ranking and provisional targets, common-setting limits, and regression reductions. Phase 4.9 receives the existing phase deferrals and Phase 4.10 receives timed proposal evidence. |
| 4.9 · Deload and return engine | 4.3–4.5; unit/load contracts from 4.7–4.8 and approved C05, C20 and C21. | Implemented internally in `metrics/vnext_cycle.py` and `metrics/vnext_phase_proposals.py`. Uses saved block context, exact source evidence and the existing safety assessment. | Verified cycle and source, feasible 30–40% settings or quantities, reserve limits, restriction priority and fresh ordinary confirmations. Phase 4.10 receives immutable phase proposals and evidence. |
| 4.10 · Decision resolver and evidence | 4.2–4.9; approved C22–C24 restriction, confidence and preview rules. | Implemented internally in `metrics/vnext_decision.py`, with C14 adaptation, evidence-driven text and C24 preview helpers. | Priority collisions, independent slots, phase and context limits, confidence, deterministic evidence and preview invalidation. Phase 4.11 receives complete immutable exercise decisions. |
| 4.11 · Engine integration | 4.10 and approved C24 preview-only workflow. Use the approved in-memory capabilities and existing schema/configuration formats. | `services/recommendations.py`, prepared/direct/ordinary adapters, starting-load integration, shared UI, note and insights. Introduce the new rules version at the single approved switch. Build adapters for callers and preserve repository boundaries. | Same inputs from both service routes, cache commits/rollbacks, manual scope, read-only database fingerprints, Streamlit rendering and TXT round trips. Exit with end-to-end parity and no regression of the Phase 2 guards. |
| 4.12 · Semantic validation and release gate | Integrated 4.11 and owner-approved SD01–SD09 categories. Actual differences still require review. | Synthetic baseline tooling, invariant and integration suites, maintained docs. Compare and classify every diff before any approved reference update. Release and any migration require separate approval. | Complete SQLite/PostgreSQL suites for supported Python versions, Ruff/format, Docker Compose, persistence parity, reproducibility and query/performance measurements. Exit only with reviewed acceptance evidence and explicit release scope. |

## Test impact and semantic validation

### Preserve existing invariants

| Scope | Existing evidence and future invariant |
| --- | --- |
| Phase 2A import correctness | Keep normalized/exact catalog identity handling, per-group set purpose, positional RIR including zero/blank, and correct episode/coverage links. Keep incomplete relevant ones visible. [Import evidence suite](../tests/test_import_evidence_integrity.py), [TXT parser suite](../tests/test_sidebar_upload.py). |
| Phase 2B provenance and freshness | Preserve unlink, relink, plan deletion, unknown historical provenance, exact alternatives and repeated-position safeguards. Retain populated and moved deload handling, prepared-input revalidation and invalidation. [Provenance](../tests/test_recommendation_provenance.py), [read cache](../tests/test_read_cache.py), [schedule](../tests/test_plan_schedule.py). |
| Phase 2C presentation | Keep partial assistance, load type, zero and unknown, planned versus performed values, absent targets, RIR bands and the unavailable deload editor guard. The current timed floor is an intentional policy change later, while semantic parity remains invariant. [Next workout](../tests/test_next_workout_view.py), [note round trip](../tests/test_workout_template.py), [manual start](../tests/test_manual_start.py). |
| Recorded analytics | Preserve historical load and unit semantics, set purpose inference baseline, plan-coverage vs progression semantics, recorded trend/volume and muscle/measurement metrics. Prospective signals must explain the source without changing recorded measurements. [Set interpretation](../tests/test_set_interpretation.py), [set load](../tests/test_set_loads.py), [plan performance](../tests/test_plan_performance.py), [insights](../tests/test_training_insights.py). |
| Safety and determinism | No data edits during calculation, no future leakage, exact IDs, transacted writes under separate user flows, equivalent outputs on both supported engines, and independent users or workspaces. [PostgreSQL acceptance](../tests/test_postgres_progression.py), [baseline tests](../tests/test_project_baseline.py). |

### Future boundary and conflict cases

- History: 4/5/6 candidates, 55/56/57-day age, 20/21/22-day gaps,
  independent cutoff dates, same-date starts and tie-breaks, duplicate/split
  source rows, genuinely unknown versus reliably unconfigured phase and
  historical plan deletion. Include a weaker same-day execution, a relevant
  detached or cross-plan interruption, and a valid independent set beside an
  omitted slot. Confirm expired evidence cannot supply a provisional target.
- Repetition and RIR: 0, missing, target minus one, exact target, target plus
  one, explicit 4/5/6, warm-ups before and after work, extra and invalid sets.
  Verify high-RIR corroboration, valid versus ambiguous extra sets, per-set
  ranking/ties and actual versus provisional quantities. An old fallback or
  previous-load observation cannot supply a new confirmation.
- Regression and plateau: equality and immediate neighbours for every absolute,
  relative, count and span threshold. Timed examples include 50 → 45 s
  (exactly 5 s and 10%) and 40 → 30 s (exactly 10 s and 25%). Check
  opposing rep/RIR signals with only one versus two corroborating executions,
  the same frozen pre-regression median for both losses, qualifying poor starts
  at changed loads, rising versus stable slice medians, upper ceilings and
  insufficient span in the latest four despite a longer five-execution window.
- Conflicts: severe versus persistent and deload/return, confirmed temporary
  regression versus an eligible second set, independent set plateau versus
  exercise-wide block, low or missing RIR on a different set versus common-load
  and independent repetition progression. Assert primary and secondary reasons,
  appropriate evidence IDs, affected and unaffected targets and confidence.
- Equipment: exact 10% and just above/below both directions, valid small step
  and missing/unavailable equipment, anchor and one lighter setting,
  intentional or unknown mixed load, a late load rise below the anchor,
  varying added load/assistance with equal nominal
  total, mass spread at and above tolerance, non-positive nominal load,
  unassisted transition and a timed ceiling with an unsuitable load setting.
- Deload: source from relevant cycle with retained and moved contexts, 30% and
  40% edges, very small integer quantities, high ordinary reserve, exact phase
  boundary, obsolete and missing ordinary evidence. Verify that manual load
  selection and deload cannot clear severe regression, expiry requires baseline
  review, and a genuine ordinary execution can establish an appropriate return.
- Integration: active prescription on effective date, direct/prepared parity,
  cache key separation, no-write fingerprint, multiple DB backends,
  complete manual-start persistence and preview-only partial choices. Test
  invalidation for each context change, clipboard/card/insight parity including
  manual and provisional statuses, and TXT import of actuals only. Include
  same-input reruns and shuffled input order across active workflows.

### Frozen semantic reference and difference register

[The fixture](../tests/fixtures/project_baseline.json) stores reviewed hashes
and synthetic cases. [Fixture construction](../scripts/baseline_fixture.py)
uses an explicit `AS_OF` and synthetic SQLite data.
[`capture_snapshot`](../scripts/baseline_snapshot.py) creates normalized
recommendation, phase, adherence, plan-performance, recorded-exercise,
allocation and measurement sections. Recommendation serialization includes
action, reason code, RIR band, goal fields and source sessions/dates.
The [baseline tests](../tests/test_project_baseline.py) compare section digests,
reviewable goal examples, cutoff stability and read-only fingerprints.
They can be run with `python -m pytest tests/test_project_baseline.py`.
The baseline does not cover every UI string or every future per-set decision.
Retain the independent presentation tests and add future evidence/status cases
without rewriting the existing fixture to make an unreviewed failure pass.

At 4.12 capture comparable before/after synthetic payloads for the same
fixture, cutoff and prescription. The register should include scenario and
output surface, observation IDs and phases, old/new action and reason,
individual target/status/confidence changes, expected or unexpected status,
approved rule/clarification link and review evidence. Apply policy changes only
to affected assertions and confirm that every invariant stays covered.

| Difference ID | Existing behavior to retain as old-version evidence | Intended future outcome and rule | Status |
| --- | --- | --- | --- |
| [SD01](progression-policy-vnext.md#34-external-load-progression-and-equalization) | `test_one_complete_top_execution_is_sufficient` and frozen `ordinary_increase` advance after one ceiling. | One ceiling alone cannot increase common load. Two qualifying complete executions supply both evidence IDs. 3.4/3.11. | Paired `verified_ordinary` position 1 holds 60 kg × 12/12 after one ceiling, while v3 advances to 62.5 kg × 8/8. [vNext-only complete-load and evidence assertions](../tests/test_vnext_decision.py) cover two dates and per-slot confirmations. |
| [SD02](progression-policy-vnext.md#34-external-load-progression-and-equalization) | `test_accepted_progression_matrix` equalizes several lighter sets and/or several steps. | One eligible lighter set, one step, two confirmations, only explicitly established incidental differences with a non-ascending sequence. 3.4/C17. | [Engine-level evidence](#phase-412-sd02-engine-level-validation) supports all three intent cases. Owner release review pending. |
| [SD03](progression-policy-vnext.md#33-repetition-progression) | `test_first_set_below_ceiling_gets_the_additional_rep` and full-branch reserve tests use one execution at target; `rir_below_target` can block the whole exercise. | New reserve and continuity rules pick only one eligible set. A different low or missing-RIR set has a limited restriction. 3.2/3.3/3.11. | Paired `verified_ordinary` position 2 agrees on 60 kg × 11/10, with vNext citing extra reserve. [vNext-only repetition assertions](../tests/test_vnext_ordinary_proposals.py) cover three exact-reserve dates, missing reserve, corroboration and the controlled below-floor path. |
| [SD04](progression-policy-vnext.md#35-regression-and-repeated-failure) | `test_first_failure_at_minimum_reduces_only_that_set` reduces after a single failure. | Use persistent median and repeated minimum gate, with severe/manual and poor-start rules higher priority. 3.5/C09–C12. | Paired `verified_ordinary` position 3 agrees on 57.5 kg × 8/8. vNext documents both failures against the shared median. [vNext-only assessment assertions](../tests/test_vnext_history_assessment.py) cover threshold, severity and establishment cases. |
| [SD05](progression-policy-vnext.md#36-plateau) | Four flat executions may produce only a repetition plateau notice. | Per-set and exercise-level plateau, exact span and threshold, no regression masquerading as plateau, persistent restriction affects progression. 3.6. | Paired `verified_ordinary` position 4 changes 60 kg × 11/10 to 10/10 after five flat dates. [vNext-only assessment assertions](../tests/test_vnext_history_assessment.py) cover designated windows, local scope, reserve trade-offs and ceilings. |
| [SD06](progression-policy-vnext.md#39-timed-work) | Timed floor clamps 20 s to 30 s, time increases after one result, ceiling remains manual. | Provisional 20 s, three comparable durations and bounded increment, conditional time-load progression. 3.9. | Paired `verified_ordinary` position 5 changes 30/30 s to provisional 20/20 s at the same 60 kg. [vNext-only timed proposal assertions](../tests/test_vnext_timed_proposals.py) cover the increment, confirmation window, ranking and timed loading. |
| [SD07](progression-policy-vnext.md#38-bodyweight-and-assisted-exercises) | Assisted/bodyweight load changes and timed/assisted deloads are manual. | Availability-aware assisted/added-load proposals, separate quantity deloads and maintained manual outcomes for unsupported settings. 3.8/3.10. | Paired `verified_ordinary` position 6 changes +5 kg × 12/12 to +7.5 kg × 8/8, conditional on recorded 80 kg. [vNext-only load assertions](../tests/test_vnext_bodyweight_load.py) cover assistance, mass tolerance and transition limits. The application service supplies no verified assistance step. |
| [SD08](progression-policy-vnext.md#37-prescription-changes-gaps-and-missing-data) | Changed counts and empty history may use aggregate ranges, missing position may be compacted, unknown phase can support ordinary increase. | Maintain source attribution, provisional adaptation and explicit unavailable/manual gates, with genuinely unknown phase as reference and reliably established unconfigured work eligible as ordinary. 3.1/3.7/C04/C05/C24. | [Paired change in set count](#phase-412-paired-sd08-and-sd09-validation) isolates a fourth unavailable slot. Upcoming-week position 1 on 9 November documents the attribution hold. [vNext-only history assertions](../tests/test_vnext_history.py) cover chronology, phase, omissions and age/gap limits. |
| [SD09](progression-policy-vnext.md#310-deload-and-return) | Return can use recorded ordinary targets with no severe regression assessment. | Keep compatible ordinary settings only when the current evidence and safety checks allow it. Reset confirmations and prevent deload leakage. 3.10/C21. | [Paired deload, return and reset](#phase-412-paired-sd08-and-sd09-validation) confirm the fresh path, and the original later-phase rows preserve the 28/35-day gap holds. [vNext-only phase assertions](../tests/test_vnext_phase_proposals.py) cover the cross-version source fix, quantity deloads, severe priority and recovery. |

The owner approved these expected categories. Every actual difference must
trace to a specific approved rule or clarification. Review exact deltas in
the separately approved integration and release-validation process before
changing a frozen fixture or a test expectation. Existing local, Ruff and CI
results cover the deployed version. See [development tools](development-tools.md)
and the [CI workflow](../.github/workflows/tests.yml) for the usual test and
Compose entry points.

## Phase 4.1 validation record

Started on `main` at the baseline above, with an empty index and existing
`services/personal_access.py` and untracked `certs/` changes. The reusable
remote baseline for that commit is 931 passing tests on each of Python 3.11
and 3.12 with PostgreSQL integration, Ruff and Docker Compose. The local
audit used a temporary clean `git archive` export of the same commit, set
`DATABASE_URL=sqlite://`, removed `TEST_POSTGRES_URL` and `PYTHONPATH`, and
disabled dotenv loading. It excluded the working-tree authentication edit and
untracked material. The focused command used the repository's virtual
environment interpreter. Command below is a single pytest invocation.

```text
python -m pytest -o addopts= -p no:cacheprovider -q -rs tests/test_project_baseline.py tests/test_progression.py tests/test_recommendation_rules.py tests/test_recommendation_history.py tests/test_recommendation_provenance.py tests/test_import_evidence_integrity.py tests/test_set_interpretation.py tests/test_deload.py tests/test_starting_loads.py tests/test_set_loads.py tests/test_load_profiles.py tests/test_next_workout_view.py tests/test_workout_template.py tests/test_training_insights.py tests/test_manual_start.py
```

Observed result was **371 passed, 29 skipped** (43.22 s). The skipped cases
were PostgreSQL variants of provenance and import/evidence tests in the
SQLite-only run. The supplemental cache, schedule, plan and Overview command
used the same isolated Python 3.12.2 environment.

```text
python -m pytest -o addopts= -p no:cacheprovider -q -rs tests/test_read_cache.py tests/test_plan_schedule.py tests/test_plan_adherence.py tests/test_plan_performance.py tests/test_training_plans.py tests/test_overview.py
```

It returned **101 passed** (20.49 s), giving **472 passed and 29 skipped**
across both commands. The frozen fixture was preserved. Local validation
covered synthetic SQLite. PostgreSQL and Docker results above are from the
verified CI baseline. The seven deployed behavior probes used in-memory
synthetic data through the committed recommendation code.

## Phase 6.1 validation and documentation

The synthetic validation used `origin/main` at
`863c14164d1bdf57264f5eb4905b1bdcb8d73e84`, the merge of PR #8.
[The active service](../services/recommendations.py) uses `VNextPolicy` for direct
and prepared calls and publishes `history-driven-2026-12-vnext`. The
[default load policy](../models/progression_vnext/policy.py) requires two
confirmations and [the confirmation gate](../metrics/vnext_load_confirmation.py)
requires actual complete comparable executions on consecutive qualifying dates.
The historical v3 comparison continues to use its explicit legacy route.

The maintained rules had retained the v3 version, one-run common-load
increases, multi-set and multi-step equalization, single-failure reductions,
single-result duration increases and manual-only descriptions of timed and
bodyweight deloads. The old history and plateau descriptions also predated
vNext's context, age, set attribution and span limits. The updated
[rules](progression-rules.md), [Next Workout guide](user-guide.md#read-the-next-target),
[policy status](progression-policy-vnext.md) and [documentation index](README.md)
describe the active behavior. The Phase 4.1 baseline and frozen comparisons
remain historical records.

### Expected and observed results

All exercise and session identifiers below belong to synthetic fixtures.
AppTest renders the application card and Copy preview. Source dates are checked
on the card against the service's execution and set evidence. Copy preview
carries the target quantities, loads, RIR and visible set statuses.

| Scenario | Expected from the approved policy | Observed on the tested SHA | Status and reproduction |
| --- | --- | --- | --- |
| Common external load | With 2 sets of 8–12 reps, RIR 2 and a 2.5 kg step, one ceiling execution at 60 kg holds both sets. Two complete consecutive dates permit one step and reset both sets to 8. | At the same 16 Nov selection, one execution gave `maintain`, 60 kg × 12/12 at RIR 2, Established and sourced to sets 101 and 102 on 2 Nov. Two gave `increase_weight`, 62.5 kg × 8/8 at RIR 2, Established. Set 1 cited 101/201 and set 2 cited 102/202 from 2 and 9 Nov. The card showed **Repeat result** then **Increase load** and the corresponding date or dates. Copy preview agreed on both targets. | **Passed.** [Service confirmation and public routes](../tests/test_vnext_engine_integration.py#L178) and [Next Workout confirmation dates](../tests/test_next_workout_view.py#L162). The same-fixture AppTest replay is described below. |
| Barbell Squat | Cap above-ceiling ordinary targets and report the affected slots. Low RIR restricts that set. An independent set with extra reserve can gain one rep. | For 9/9/9 at 90 kg, the card showed **Plan limit**, 3 × 8 reps and RIR ≥ 3 from 27 Nov. The warning named set 3 alone. For 9/8/9 the cap named sets 1 and 3. For the mixed result 9@2, 6@4 and 8@3 at 90 kg, **Add a rep** remained primary. Set 1 was capped at 8 and retained its warning, set 2 advanced to 7, and set 3 stayed at 8. Copy preview agreed on 90 kg × 8/7/8 at RIR ≥ 3. | **Passed.** [Squat service evidence](../tests/test_vnext_engine_integration.py#L956), [maintenance AppTest](../tests/test_next_workout_view.py#L242) and [mixed-action AppTest](../tests/test_next_workout_view.py#L293). The last test adds repeatable coverage for the combination of capping and progression. |
| Dead Hang | Use seconds and preserve source identity when reading an older timed prescription with saved RIR. A single ordinary hold supplies a baseline without the three dates needed for a duration increase. | The Arm Day fixture kept its stored timed target RIR of 4. The adapter returned a seconds prescription without target RIR and preserved source sets 121/122. The service, card and note agreed on 2 × 45 s at 5 kg, Established, with 23 Nov as the card source. Copy preview retained its empty actual RIR entry field. | **Passed.** [Historical adapter](../tests/test_vnext_history_adapter.py#L219), [prepared Arm Day service](../tests/test_vnext_engine_integration.py#L332) and [Arm Day AppTest](../tests/test_next_workout_view.py#L335). |
| Deload and first return | Reduce the applicable dimension from the last qualifying ordinary session. The first return restores that ordinary baseline provisionally. Performed deload is boundary evidence and adds no ordinary confirmation. | In SD09, two ordinary ceiling sessions were followed by a 40 kg × 12/12 deload at RIR 3–4 and a provisional 60 kg × 12/12 return at RIR 2. Both cited the 30 Nov ordinary session. After recording the deload and one ordinary return, the next preview still held 60 kg. Only the return execution on 14 Dec counted toward the new ordinary window. Arm Day AppTest confirmed the separate phases and note parity for Press at 60 → 40 → 60 kg and Dead Hang at 45 → 31 → 45 s. Deload and the return cited the 23 Nov ordinary record in that fixture. | **Passed.** [Ordinary confirmation reset](../tests/test_vnext_engine_integration.py#L842), [prepared phase targets and sources](../tests/test_vnext_engine_integration.py#L332) and [Arm Day AppTest](../tests/test_next_workout_view.py#L335). |
| Incomplete set history | A set-count revision retains the attributable sets provisionally, leaves unsourced slots unavailable and permits eligible manual preview entries at their original positions. | Three recorded targets stayed 60 kg × 12/10/8 at RIR 2 with Provisional status. Set 4 started Unavailable. After **Apply to preview**, the card and note showed 55 kg × 9 reps as Manual, while earlier targets and their 2 Nov evidence were retained by the service. In the five-set AppTest, the warning disappeared for set 4 and remained for unset set 5. | **Passed.** [Service adaptation and stale preview guard](../tests/test_vnext_engine_integration.py#L550), [preview-only and clipboard assertions](../tests/test_vnext_engine_integration.py#L591) and [set-scoped warning AppTest](../tests/test_next_workout_view.py#L631). |

For the same-fixture common-load replay, initialize the in-memory SQLite
fixture with `setup` and `plan(engine, PRESS)` from the linked tests. Save
`rows(12)` as session 1 with `store_execution` on `on(0)` (2 Nov).
Evaluate `direct(engine, version, on(2))` and
`start_overview(engine, on(2), {11: "Press"})`. Add identical session 2 on
`on(1)` (9 Nov) and repeat both calls at the same `on(2)` selection.
Supplemental AppTest replays also used identical records for the service and
view comparisons of Arm Day and its phase transitions, and for the partial
preview before and after the manual entry. The synthetic database fingerprint
was stable across each preview. The PostgreSQL application database was
outside this synthetic run.

### Validation scope and remaining limits

The five scenario comparisons found no discrepancy with the approved rules.
The app's equipment and context inputs remain the constraints recorded under
[Phase 4.11 integration](#phase-411-feature-branch-integration). For example,
the public service receives neither incidental mixed-load intent nor a
verified assistance step. The [equalization comparison](../tests/test_vnext_engine_integration.py#L701)
and the [public service action scenarios](../tests/test_vnext_engine_integration.py#L226)
show the effect. The app can maintain the known targets in these cases. The
corresponding conditional engine proposals use synthetic capabilities in tests.
Any expansion of those inputs or change to the rules or frozen fixture
requires separate review.

Local validation used Python 3.12.2 and synthetic SQLite. The suite below
includes vNext, Next Workout, workout notes, Training Insights and the frozen
baseline. PostgreSQL cases require a disposable `TEST_POSTGRES_URL` and were
skipped locally.

```text
python -m pytest -p no:cacheprovider -k "vnext or next_workout_view or workout_template or training_insights or project_baseline"
```

The run returned **893 passed, 65 skipped, 838 deselected**. The mixed-action
AppTest passed on SQLite. The earlier baseline run of this same selector,
before adding the test, returned **892 passed, 64 skipped, 838 deselected**.
Ruff lint and formatting, local documentation links and anchors, and
`git diff --check` passed.

GitHub Actions for the tested `main` SHA passed 1,794 tests on each of Python
3.11 and 3.12 with PostgreSQL 16 and zero skips. Docker Compose acceptance passed.
This run covers the committed SHA. The added mixed-action AppTest and
documentation are part of the local Phase 6.1 review.
[GitHub Actions run 47629641982](https://github.com/BaseMar/ProgressAnalyzer/actions/runs/47629641982)
