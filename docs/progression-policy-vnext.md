# Approved future recommendation policy

**Status.** Approved future policy. This specification incorporates the owner's
Phase 4.1 resolutions for C01–C25. Implementation is pending.
[Deployed recommendation rules](progression-rules.md) describe the current
application. The [implementation audit](recommendation-engine-implementation-audit.md)
records deployed behavior, approved resolutions and remaining implementation work.

## Purpose and boundaries

RIR means repetitions in reserve. Produce deterministic, explainable
recommendations from recorded history, the active prescription, training phase,
analysis date and validated policy configuration. Use immutable policy and
domain models and pure, independently testable calculation components. A
recommendation is prospective and conditional on the plan and evidence.
Calculation must leave plans, records and database state untouched. Keep
existing application entry, import, plan, history and preview workflows.

The thresholds below are application rules. Repetitions, reserve and nominal
load are observations or estimates of specific quantities. The engine provides
no physiological diagnosis, numeric fatigue or confidence score, prediction of
success, or inferred training load from e1RM. It requires no machine learning,
LLM decisions, background service or new infrastructure.

Reuse Session Provenance, exact-ID matching, scheduling and cache-freshness
infrastructure. Keep deployed routing and the active rules version through
Phase 4.10. Integrate the future engine through the public service in Phase 4.11
and validate semantic changes at the Phase 4.12 release gate. The approved
implementation scope leaves database schemas, persisted configuration formats,
authentication and backup operations unchanged. New persistence or a change to
product policy requires separate owner approval. Use conservative manual
outcomes when capabilities or evidence cannot support an automatic target.

## 3.1 History selection

| Parameter | Approved value |
| --- | --- |
| Maximum comparable executions in an analytical window | 5 |
| Maximum history age measured at `as_of` | 56 days inclusive |
| Maximum gap between consecutive executions | 21 days inclusive |
| Maximum gap from latest ordinary execution to scheduled workout for automatic continuation | 21 days inclusive |
| Minimum reliable executions to establish a baseline | 1 |
| Minimum executions for trend assessment | 3 |

Select by exact actual exercise ID, including confirmed alternatives under their
own ID. Exclude observations after `as_of`. History older than 56 days at
`as_of` may remain visible for information. It contributes neither automatic
progression evidence nor provisional targets. Evaluate the continuation gap
separately against the scheduled workout date. An execution exactly 56 days
before `as_of` is in the age window, but cannot support automatic continuation
when the scheduled workout is more than 21 days after that execution. (C01)

Order genuine observations by actual execution date and start time. Deduplicate
by actual session and occurrence identity. Count at most one observation per
calendar date toward progression, regression or plateau confirmations. Keep
weaker or incompatible same-day observations visible and apply their effect on
continuity. Selecting the most favorable same-day result cannot preserve a
confirmation sequence. Stable IDs may break display-order ties, while tied or
unknown start times leave actual chronology unproven. (C02)

Preserve Session Provenance, historical prescription snapshots and explicit
matches to exercise positions. Reject ambiguous repeated exercise occurrences,
preserve compatible history across administrative changes and keep different
exercises separate.

| Evidence | Permitted use |
| --- | --- |
| Comparable Execution | A reliably attributed observation with compatible unit, load convention, prescription and training context. Known normal and historically established ordinary unconfigured observations may support ordinary progression, regression and plateau. A comparable set can exist within an incomplete execution. |
| Reference Execution | A trustworthy observation with limited evidence or a context unsuitable for direct comparison. Unknown historical phase and incompatible prescriptions can inform provisional targets and explanations. They cannot independently confirm progression. Known deloads belong in their own phase. |
| Excluded Evidence | Invalid, irrelevant or unusably ambiguous evidence. Exclusion from a decision still leaves relevant interruptions and limitations visible. |

Keep relevant omissions, incomplete executions and incompatible observations as
continuity barriers. Establish omission relevance from reliable plan identity,
assignment, position and provenance, including detached and cross-plan history.
An unrelated workout supplies no omission, and exact catalog identity alone
cannot establish cross-plan relevance. An intervening relevant observation
cannot be dropped to form consecutive confirmations. (C03)

Distinguish known normal, known deload, ordinary unconfigured and genuinely
unknown historical training. Historically established absence of a configured
block allows full ordinary evidence when the source context is reliable.
Genuinely unknown phase stays reference-only. Use historical source context for
classification and leave stored `unknown` provenance unchanged. Current or
future plan settings cannot establish a historical phase. (C05)

## 3.2 Set performance and reserve

Evaluate each working set independently. For repetition exercises,
`rir_delta = actual_rir - target_rir`. Use `capacity = reps + actual_rir` as
auxiliary evidence at comparable loads. It estimates capacity and cannot
independently authorize a weight increase.

- Retain validated purpose inference and explicit working or warm-up labels.
  Explicit purpose outranks inference. Validation still applies.
- Exclude warm-ups. Use inferred light and low-effort sets only as limited
  reference. Unknown or incomplete observations have limited evidential use.
  Invalid values are excluded. Deload sets remain in their own phase.
- Treat missing RIR as unknown. Do not impute it or turn it into zero. Missing
  RIR blocks progression for that set and common-load progression. Reliable
  independent sets can still qualify.
- Low RIR blocks automatic repetition progression for the affected set.
  Explicit valid working sets at RIR 4–5 can qualify. For an explicit working
  set above RIR 5, require two earlier compatible executions within the
  approved history window with reliable RIR at most 5 that independently
  support the proposed step. The high-RIR observation cannot authorize the
  increase by itself. Preserve its recorded RIR and purpose. Other
  confirmation and continuity requirements still apply. (C06)
- Timed sets use duration without repetition-based RIR.

Carry stable recorded set IDs and original ordinals in recommendation
evidence. A set ID identifies one observation. Establish working-slot identity
across workouts separately and require unambiguous attribution. Repetitions,
similar loads and compacted working-set order alone cannot establish a missing
middle slot. Ambiguous slots remain provisional or manual. Independently
attributed, genuinely performed sets may retain continuity despite gaps in
other slots. (C04)

An extra working set with unambiguous attribution does not by itself
invalidate the required sets. An ambiguous extra prevents complete
confirmation. Set-local invalid measurements exclude that set and prevent
common-load confirmation. Independently reliable sets may still qualify.
Critical identity, unit, occurrence-attribution or context ambiguity blocks
the affected exercise or comparison scope. Keep warm-ups excluded and raw
data intact. Validation exclusions must preserve relevant interruptions.
(C25)

## 3.3 Repetition progression

Preserve double progression. Add at most one repetition in one eligible set
per exercise execution. Keep that set's load and planned RIR unchanged, preserve
individually supported targets in other sets and stay at or below the current
maximum. Resolve a load or a repetition increase in a decision.

Additional reserve of at least one RIR above the target can support a controlled
attempt from one reliable execution when higher-priority gates permit it. At
exactly the target RIR, require at least three consecutive comparable executions
of that set at the same load, non-decreasing repetitions and reserve at or above
target. Stable history can qualify unless persistent plateau or another
restriction applies. Low or missing RIR and provisional older-source targets
cannot independently progress.

Choose by reliable compatible evidence, absence of applicable restrictions,
greatest reliable additional RIR, then earlier working-set position.

**Phase 3.12 amendment.** Below the planned minimum, allow a controlled attempt
after at least three consecutive stable or improving comparable executions if
the latest set has additional reserve and no higher-priority restriction. For a
minimum of 8 at RIR 2, three comparable observations of 6 at RIR 3 can support
trying 7 at the same load, if the other gates pass. Label the achieved 6,
recommended 7 and planned minimum of 8 distinctly.

When a below-minimum result fails the controlled progression gate, retain
the reliable recorded quantity as a provisional target. Retain above-maximum
performance in history and cap ordinary prospective targets at the current
maximum. Present recorded quantities, targets and plan bounds separately.
(C07)

## 3.4 External-load progression and equalization

Require two consecutive complete comparable executions at matching working-load
settings and compatible prescriptions. Every required working set must reach or
exceed the current upper bound at or above target RIR. Relevant intervening
failure, incompleteness or incompatibility breaks continuity. Evidence at the
previous load cannot confirm progression from the new load.

Increase one available equipment step, with a maximum relative increase of 10%,
and reset repetitions only in affected sets to the current lower bound. Missing,
invalid, unavailable or oversized steps block the load increase. They do not by
themselves block repetition progression.

For ordinary unequal working loads, require the same two complete qualifying
executions and established incidental loading differences. Raise only the
first eligible lighter set by one available step, within 10% and no higher
than the established first working-set load. Preserve other set targets.
Any rise from one working set to the next makes the sequence ascending for
equalization. Unknown intent is the default. Ascending, deliberate or unknown
mixed-load intent rules out automatic equalization. A 60/55/50 kg sequence may
qualify with explicitly established incidental intent. The sequences
60/50/55 kg and 60/55/65 kg are ineligible, as is deliberate top-set/back-off
programming. (C17)

Use an explicit, optional in-memory capability contract for applicable weight
increments, separately verified assistance increments, optional available
settings and load-programming intent. The existing expressly configured weight
increment may support compatible regular weight changes. It cannot establish
the assistance increment. Align proposed settings with a verified equipment
list when available. Synthetic inputs can supply capabilities in tests. Use
manual outcomes when capability is unsupported. No equipment-management
subsystem, database migration or new persisted configuration is in scope.

For an 8–12 prescription at RIR 2, two qualifying complete runs of
60 kg × 12/12/12 can lead to 62.5 kg × 8/8/8 with a 2.5 kg step. With an
incidental descending pattern of 60/55/55 kg and the same qualifications, raise
only set 2 to 57.5 kg and reset it to 8. Preserve set 1 and set 3. The same
recorded loads in an intentional back-off prescription do not authorize equalization.

Different loading settings reset direct trend, regression, plateau and
confirmation comparability. Keep those observations as context and avoid
normalizing settings into comparable records using e1RM or capacity. (C15)

## 3.5 Regression and repeated failure

Evaluate individual sets against a historical median at compatible loads and
contexts. Use reliable repetitions and RIR with capacity as an auxiliary
indicator. A single assessment needs at least two previous comparable
observations plus the latest. Insufficient or unreliable evidence gives unknown
regression status.

| Classification | Approved threshold or prerequisite |
| --- | --- |
| Regression | Capacity drop of at least 2 from the baseline median |
| Severe regression | Capacity drop of at least 4 **and** at least 25% |
| Persistent regression | At least two baseline observations followed by two consecutive regressed executions of the affected set, measured against the same pre-regression median |

Use all eligible contiguous comparable observations that immediately precede
the assessed decline in the selected window. A single-regression assessment
requires at least two earlier observations. For persistence, use the two or
three eligible observations before the latest two regressed executions. Use
that same pre-regression median for both confirmations, excluding the first
regressed result. Assess severity against the applicable reliable baseline,
using the same pre-regression median when evaluating persistence. Arbitrary
historical subsets cannot replace the eligible baseline. (C10)

### Minimum failure and establishment

Validate recorded values before evaluating minimum failure. Missing or invalid
RIR cannot confirm success or failure. For repetition exercises use the bounded
predicate below. (C09)

```python
minimum_failure = (
    (reps < target_min and rir <= target_rir)
    or
    (reps == target_min and rir < target_rir)
)
```

| Observation at minimum 8 and target RIR 2 | Minimum failure |
| --- | --- |
| 7@3 | False |
| 7@2 | True |
| 7@1 | True |
| 8@1 | True |
| 8@2 | False |
| 9@1 | False |

A false result does not by itself establish baseline success. Likewise, a
true result alone cannot authorize reduction. Apply the history, persistence,
equipment and priority requirements below.

**Phase 3.12 amendment.** Without a reliable working baseline, require manual
baseline review after two consecutive qualifying minimum failures. A deliberate
manual load change between the attempts can preserve this sequence when the
exercise, unit, prescription and relevant context remain compatible. This is
an establishment-failure sequence, separate from same-load regression. A
reliable performance meeting the minimum and required reserve establishes the
baseline and ends the sequence. Missing evidence or an incompatible change
cannot supply or bridge a confirmation. (C12)

### Regression outcomes

Baseline capacities 12 and 12 followed by 10 and 10 meet the non-severe
regression threshold twice. Reduction can qualify only if both observations
also meet the minimum-failure predicate and all other gates pass. Following the
same baseline with 10 and 8 requires manual review. The latest drop is four
capacity units and 33⅓%. (C11)

- Temporary regression generally retains the load and realistic recorded
  targets, suspends automatic difficulty increases for the exercise and explains
  the observed decline.
- Persistent regression requires repeated failure to meet the planned minimum
  with required reserve before reducing difficulty. Reduce only qualifying sets
  by one available step, within 10%. Reset affected quantity targets to the plan
  floor, preserve the other targets and prohibit simultaneous automatic
  increases elsewhere in the exercise.
- Unresolved severe regression blocks automatic targets and requires manual
  review ahead of any automatic reduction. Enforce this restriction in ordinary
  progression, deload preparation and return-to-normal baseline resolution.
  Apply the recorded recovery criteria in [deload and return](#310-deload-and-return).

Expose observable performance signals. Suggestions to review recovery, rest,
technique or loading must remain qualified.

## 3.6 Plateau

A possible plateau uses the latest four eligible consecutive comparable
executions spanning at least 14 days. A persistent plateau uses the latest
five spanning at least 21 days. Respect the five-execution and 56-day age
limits. Choose the designated consecutive observations even if an alternate
subset would meet the span threshold. Compare the earliest two and latest two
medians. At least one extra repetition with preserved reserve, or at least one
estimated-capacity unit with reliable comparison, signals improvement subject
to the trade-off rule below. Confirmed regression retains priority. (C13)

Evaluate repetitions, reserve and estimated capacity separately. For opposing
changes in repetitions and reserve, require both latest comparable executions
to improve estimated capacity by at least one unit relative to the applicable
earlier median, with RIR at or above target in both. Equal estimated capacity
cannot establish improvement on its own. With insufficient corroboration the
trend is ambiguous and cannot establish improvement or plateau. Apply the
independent repetition-progression conditions separately. For a reference
median of 12 from 10@2, two later 9@4 observations at the same setting have
capacity 13 each and can corroborate improvement. With only one such later
observation, the opposing signals remain ambiguous. (C08)

- Distinguish set-level plateau, exercise-level plateau and progression ceiling.
  Reaching the upper repetition limit with sufficient reserve cannot by itself
  establish a plateau. Exclude ceiling-only sets from exercise-level plateau
  aggregation.
- Exercise-level plateau requires sufficient plateau evidence for every
  required set with remaining progression potential. An ambiguous or
  insufficient set prevents exercise-level confirmation. An independently
  supported set-level plateau remains valid. A possible plateau adds an
  informational notice. Persistent plateau restricts only the set or the
  exercise it applies to. Independent eligible sets can still progress through
  a set-only restriction.
- Plateau alone does not reduce load, add sets, edit the plan or schedule a
  deload. Recompute after new executions, and reset direct comparability after
  relevant load or prescription changes.

Five compatible observations on days 0, 7, 9, 12 and 15 fail both thresholds.
The latest four span 8 days and the latest five span 15. Frequently performed
exercises may never span 21 days in the latest five. Keep the approved window.

## 3.7 Prescription changes, gaps and missing data

Preserve compatible history across administrative edits, names, weekdays and
movement between plans. A plan ID change alone leaves compatible history
intact. A changed exercise position or a material change to preceding
exercises requires baseline adaptation and fresh verification before automatic
continuation. Reset incompatible confirmation sequences. Use reference-only
evidence or a manual outcome where material context cannot be established and
explain the limitation. Unknown source context stays reference-only. Exercise
order supplies no quantitative estimate of fatigue. (C14)

- Lower range with compatible evidence. Keep supported settings and cap
  reliable quantities at the new maximum. Treat the adapted target as
  provisional. A change from three sets
  of 8–12 to 6–8 after 60 kg × 12/10/8 at adequate RIR gives
  60 kg × 8/8/8 provisionally.
- Higher range. With demonstrated compatible evidence at that load and
  reserve, offer a provisional supported target. Otherwise require manual
  load selection. Do not predict a weight from e1RM.
- Increased target RIR. Retain a target only when reliable recorded evidence
  supports the new reserve. Otherwise require manual adaptation.
- Reduced target RIR. Retain supported historical quantities provisionally
  without automatically increasing difficulty. An arithmetic adjustment such
  as `reps + RIR - new_target_RIR` cannot prescribe an exact target.
- Changed set count. Preserve unambiguous corresponding sets. Newly required
  sets need manual starting-load selection. Removed sets remain historical.
  Reset incompatible confirmations and trends.
- Missing sets. Reuse compatible earlier evidence within the 56-day window
  only as a provisional target with exact per-set provenance. It supplies no
  new execution or confirmation. A completely omitted exercise in a relevant
  assigned or retained workout blocks automatic progression. An unrelated
  workout supplies no omission. Never assemble a synthetic completed session.
- Distinguish unknown and zero. A gap exceeding 21 days calls for baseline
  review. Do not estimate detraining from elapsed days.
- Manual selections are defaults or prospective targets and never count as
  performed evidence. Preserve complete manual-start persistence. In the
  initial version, partial selections are preview-only, limited to eligible
  unresolved slots and scoped to the current recommendation context. Preserve
  every other supported target, status and source. Invalidate the selection
  when the prescription, source evidence, actual exercise or applicable
  settings changes. Manual selections remain Manual / Low and do not count as
  confirmations. Partial persistence, a new format and an ordinary
  manual-start editor for deload are outside scope. (C24)

## 3.8 Bodyweight and assisted exercises

Use explicit load conventions. Nominal load is
`body_mass_kg + added_weight_kg - assistance_kg`. Use it as a comparison model
under compatible conditions rather than as a precise measure of resistance.
Names can guide entry UI only. A name cannot establish recorded load semantics.

For direct same-load comparisons, match actual added weight and assistance
settings first. The full maximum-to-minimum body-mass spread across all
observations used for the comparison must be at most 1% of the latest reliable
recorded reference mass, capped at 1 kg. Reset direct comparability beyond
that inclusive tolerance. With latest mass 80 kg, a spread of 0.8 kg qualifies.
A window spanning 79.1–80.0 kg is incompatible even if consecutive differences
are smaller. Keep individual set snapshots and do not average them into an
invented session mass. Missing mass blocks comparisons requiring it and
complete automatic load changes, while independently supported sets can
remain eligible. Leave unverified legacy conventions and unknown values as
recorded. (C16)

- Apply ordinary set-level repetition rules. For weighted bodyweight load
  progression, require two complete qualifying executions and add one known
  available added-load step.
- For assisted progression, require two complete qualifying executions and
  decrease assistance by one known available assistance step. For both modes,
  limit the increase to 10% of nominal load. At 80 kg body mass and 40 kg
  assistance with no added load, reducing assistance by 5 kg increases nominal
  load from 40 to 45 kg, or 12.5%, so it is prohibited.
- For regression-related reductions, use the approved confirmations and reduce
  added load or increase assistance by one supported step. Limit the decrease to
  10% of nominal load. Require manual review when a suitable easier setting is
  unavailable. Body mass is not a setting to prescribe.
- Never prescribe negative assistance. Reaching zero assistance requires
  manual confirmation. A transition to unassisted exercise or a different
  variant requires manual confirmation and a fresh compatible baseline. The
  nominal-load limit still applies. No automatic equalization of bodyweight
  or assisted settings. (C18)
- Condition nominal-load recommendations on the recorded reference mass and
  compatible conditions. Future mass is unknown. Elastic-band assistance is
  not a constant kilogram quantity. Unknown body mass, assistance, equipment
  settings, unsupported conventions or non-positive nominal load restrict
  automatic load progression. An external weight increment cannot stand in for
  an assistance step.

## 3.9 Timed work

Compare durations in seconds. Do not require repetition-based RIR or convert
seconds into repetitions or kilograms. Time progression requires three
consecutive comparable non-decreasing durations for the selected set. Increase
only one set using
`min(5, floor(current_seconds * 0.20), remaining_seconds_to_ceiling)`, never
beyond the plan maximum.

Require reliable comparable evidence and apply regression and persistent
plateau restrictions before ranking eligible sets. Compare non-overlapping
duration groups and compute relative improvement as the difference between
the later and earlier group medians divided by the earlier median. (C19)

| Comparable executions | Earlier group | Later group |
| --- | --- | --- |
| 3 | First execution | Last execution |
| 4 | First two executions | Last two executions |
| 5 | First two executions | Last two executions |

Prefer improving history, then stable history. Within the same group prefer
greater relative improvement, then earlier set position. Below the minimum,
retain the recorded duration provisionally. After three stable or improving
comparable executions, a controlled increase toward the minimum can qualify.
For a planned range of 30–60 s, one 20 s observation supports a provisional
20 s target. Three qualifying 20 s observations can support 24 s when the
other gates pass. A zero computed increment provides no increase.

Time-load progression needs two consecutive complete executions at the
planned ceiling and known compatible equipment settings. Increase the common
load across all required sets by one supported step within the relevant 10%
load-convention limit. Reset all their durations to the lower bound. Initial
scope leaves unequal timed working-load settings without automatic load
progression. Regression reductions may still affect individual qualifying
sets. Keep exercise variants and planned ranges.

Timed regression requires a drop of at least **5 s and 10%**. Severe timed
regression requires at least **10 s and 25%**. Use historical median and shared
confirmation policy. Automatic reduction needs two consecutive regressions and
repeated failure to reach the minimum. Severe regression requires manual review.
Timed plateau uses the [same window and aggregation rules](#36-plateau),
earliest and latest two-observation medians and a separate improvement
threshold of at least **2 s**. Apply the same set and exercise restrictions
as for repetitions.

## 3.10 Deload and return

Keep user-configured blocks and schedules. Regression, performance signals and
plateau do not schedule a deload. Use the last reliable ordinary execution in
the relevant cycle with its history assessment. A cycle maximum or a previous
deload is not an appropriate source. Known deloads remain excluded from
ordinary progression, regression, plateau and confirmations. Do not infer a
historical ordinary phase solely from the upcoming configuration.

| Default | Change | Retain |
| --- | --- | --- |
| All deloads | Retain 100% of planned sets | Separate phase and source provenance |
| External-load repetitions | Reduce load by 30–40% | Ordinary recorded repetitions, capped by the current maximum where applicable |
| Bodyweight and assisted repetitions | Reduce repetitions by 30–40% | Established load settings |
| Timed work | Reduce duration by 30–40% | Established load settings |

Reduce only the specified dimension. Choose the smallest achievable reduction
in the inclusive 30–40% interval. For external load, round the reduction up
to the first supported step within the interval and retain a positive
setting. For repetitions and time, choose the largest positive integer
quantity in the interval. Quantities can fall below the ordinary minimum.
Use exact or appropriately normalized threshold arithmetic. At 60 kg a
2.5 kg step permits eight increments of reduction to 40 kg, or one third. Ten
repetitions reduce to seven, a 30% drop. Two repetitions have no valid
positive integer target in the interval. If no valid quantity or supported
setting exists, require manual review. (C20)

Default repetition-based reserve is RIR 3–4. Timed deload has no RIR. High
recorded deload reserve does not force increased difficulty. An ordinary
target RIR at or above 4 requires manual review for an automatic repetition
deload unless an appropriate explicit deload reserve policy is available.
The deload target must never demand less reserve than the ordinary
prescription. If the latest relevant ordinary exercise
was omitted, is incomplete, stale or incompatible, or has unresolved severe
regression, withhold complete automatic deload targets. Preserve Phase 2C
unavailable output, including its phase-aware wording and absence of ordinary
target RIR and ordinary manual setup.

On the first ordinary workout after deload, re-use the last reliable ordinary
targets only when appropriate, subject to adaptation, gap and unresolved
regression checks. Use a fresh ordinary baseline, without an automatic increase.
Reset progression confirmations and direct regression and plateau comparisons.
Deload results never seed the new ordinary baseline.

Unresolved severe regression prevents automatic targets during ordinary
progression, deload preparation and return. Resolution requires a genuinely
recorded ordinary execution that establishes the minimum and required reserve.
At the same load it must also fall outside severe regression against the
relevant reliable baseline. A deliberately changed load requires a new,
compatible working baseline. Manual load selection and deload observations
cannot establish recovery. Recompute from available reliable evidence and
keep regression status out of persistence. If prior evidence expires, require
baseline review and leave resolution unconfirmed. (C21)

## 3.11 Decision priority

1. Critical data validation.
2. Training phase.
3. Context and baseline establishment.
4. Severe regression.
5. Persistent regression.
6. Temporary regression.
7. Persistent plateau.
8. Load progression.
9. Repetition or time progression.
10. Maintain.

Resolve one primary exercise action and retain individual set decisions,
restrictions and secondary notices. Phase and baseline handling must internally
respect critical data problems and severe regression. A lower-priority
progression action cannot override an exercise-level block. Low or missing RIR,
and persistent plateau on an individual set, do not automatically block
independent eligible sets. Confirmed historical regression suspends difficulty
increases for the exercise. Every required set must qualify for common-load
progression. Preserve secondary notices with their own actual evidence,
separately from the primary decision and its evidence. (C22)

## 3.12 Recommendation contract and confidence

Retain unit, quantity range, load convention, assistance and provenance
semantics. Output a primary action, reason code and deterministic explanation,
individual set targets/actions/reasons and set-level evidence identifiers,
exercise-level evidence, target status, target confidence, decision confidence,
notices/restrictions and a rules version. The implementation introduces the
future version at integration.

| Status | Example | Target confidence |
| --- | --- | --- |
| Established | One reliable execution with additional reserve supports a repetition attempt | Medium |
| Established | Fully confirmed progression with reliable evidence | High |
| Established | A conditional bodyweight load change depends on a recorded reference mass | Medium |
| Provisional | An earlier compatible fallback or a prescription adaptation | Low |
| Manual | A working setting requires selection, was manually selected or is unavailable for a required set | Low |

High target confidence requires complete, unambiguous and sufficient evidence
for the rule. Medium covers a reliable one-execution reserve-based attempt,
material inference uncertainty or a conditional bodyweight load change based on
reference mass. Low covers provisional or adapted targets, manual targets and
missing required targets. Classify an unavailable required target as Manual /
Low. Overall target confidence cannot exceed the lowest confidence of any
required set target. Decision confidence is independent. A well-supported
manual-review decision can have High decision confidence with Low target
confidence. Confidence is qualitative and conveys no probability of success.
(C23)

Logical actions are `increase_reps`, `increase_time`, `increase_weight`,
`reduce_weight`, `reduce_assistance`, `increase_assistance`,
`equalize_weight`, `maintain`, `deload`, `establish_baseline`,
`manual_review` and `insufficient_data`. Logical semantics take precedence
over transitional naming in existing adapters. Every explanation must refer
only to evidence used for its decision or an identified secondary observation.

## Future acceptance

The implementation must be deterministic for identical inputs, date and version.
It must prevent future leakage and fabricated history, trace every set target
and its source, enforce limits, separate phases, handle load conventions and
resolve conflicts consistently. It must leave persisted records untouched and
keep Next Workout, Copy Workout and analytical outputs consistent. Verify
SQLite and PostgreSQL, both supported Python versions, Ruff and Docker Compose.
Review intentional semantic differences against approved rules before changing
any frozen baseline in a later approved release gate.
