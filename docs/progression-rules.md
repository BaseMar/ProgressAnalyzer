# Recommendation and progression rules

The active recommendation rules use `history-driven-2026-12-vnext`. The
[recommendation service](../services/recommendations.py) uses `VNextPolicy`
for both direct evaluations and the Next Workout preview. The
[approved vNext policy](progression-policy-vnext.md) defines the thresholds and
decision order. The [implementation audit](recommendation-engine-implementation-audit.md)
records the rollout, semantic differences and validation.

## Read the decision

Next Workout separates the plan prescription, recorded evidence and suggested
targets. RIR means repetitions in reserve. The card can show exact targets,
a mix of supported and unavailable sets, or an explanation that a target is
unavailable. The decision retains each required set's position, goal and
status, as well as the primary reason and recorded evidence.

A supported target has status **Established**, normally displayed without a
status label. **Provisional** means the available evidence supports a tentative
target that needs verification in ordinary training. **Manual** identifies a
target selected by the user. An unresolved slot appears as **Unavailable**.
See the [Next Workout guide](user-guide.md#read-the-next-target) for card labels,
source dates and the corresponding Copy preview.

## Ordinary progression

A common external load increase requires **two consecutive qualifying
executions on separate dates** at matching working loads and under compatible
prescriptions. Each required working set must reach or exceed the planned
maximum with recorded RIR at or above target. An intervening relevant failure,
incomplete workout or incompatible context interrupts confirmation. The
change is one verified equipment step, capped at a 10% increase. All affected
sets restart at the lower end of the range. A missing, unsupported or
oversized step prevents the load change.

For a prescription of 2 sets of 8–12 reps at RIR 2 with a 2.5 kg increment, one
complete 60 kg × 12/12 execution supports repeating 60 kg × 12/12. Two
consecutive complete executions at those settings and reserve can support
62.5 kg × 8/8. The increase cites both source dates. See
[external-load progression and equalization](progression-policy-vnext.md#34-external-load-progression-and-equalization).

Repetition progression can add one rep to one eligible set at its existing
load and planned RIR. One reliable execution with at least one additional RIR
can support the attempt. At exactly the planned RIR, the set needs at least
three consecutive comparable executions at the same load with non-decreasing
reps and at least the planned reserve. A controlled step toward the minimum
also needs three comparable executions and additional reserve. A reliable
below-minimum quantity can remain a provisional target. For results above the
ceiling, the prospective target is capped at the plan maximum.

A low or missing RIR reading can block progression for that set and prevent a
common-load increase. Independently eligible sets can still progress. RIR 0 is
valid. Missing RIR remains unknown. Explicit working sets above RIR 5 need
corroborating records to authorize automatic progression. See
[set performance and reserve](progression-policy-vnext.md#32-set-performance-and-reserve)
and [repetition progression](progression-policy-vnext.md#33-repetition-progression).

## Starting loads and comparability

Use the exact actual exercise and reliably attributed working slots. The
history window uses at most five comparable executions, with an inclusive
56-day age limit from the evaluation date and a maximum 21-day gap between
consecutive executions. The gap from the latest ordinary execution to the
scheduled workout also limits automatic continuation to 21 days. Recorded
execution dates and start times establish chronology. Only one confirmation
per calendar date counts, and competing same-day records can interrupt a
sequence.

Corrected set labels and confirmed matches take priority over inference.
Exclude warm-ups and invalid measurements from comparable working evidence.
Unlabelled light, low-effort or unknown-effort sets have limited use. The
importer accepts `warm-up` and `working`, including the legacy Polish aliases
`rozgrzewka` and `robocze`. RIR is an estimate, and the engine leaves the value
as recorded. Rest, technique and recovery can affect results and cannot be
inferred from a change in reps alone.

Compatible history can survive a renamed workout or a weekday or plan change.
A change in prescription, working-set structure or exercise order can require
a provisional adaptation and fresh verification. Where attribution remains
unambiguous, older compatible evidence within the permitted window can
support an individual provisional target. Relevant omissions, incomplete
executions and incompatible observations interrupt affected comparisons. A
workout unrelated to the exercise supplies no omission. Assignments,
historical prescription snapshots and retained Session Provenance preserve
context, including after unlinking. Genuine unknown phase remains
reference-only. An unlinked execution with retained compatible provenance can
still contribute eligible evidence. See [history selection](progression-policy-vnext.md#31-history-selection)
and [prescription changes, gaps and missing data](progression-policy-vnext.md#37-prescription-changes-gaps-and-missing-data).

For an eligible exercise with no usable target, **Choose starting loads** can
save a complete manual default. Recorded history takes priority when it
supports a target. When only some sets have a target, **Apply to preview** can
fill eligible unresolved slots. Partial choices affect the current preview
and can be cleared by changes to the prescription, source records or
selection. Manual choices and provisional fallback values supply no performed
confirmation.

## Regression, plateaus and gaps

An isolated low-RIR result can lead to maintenance or review. Automatic
difficulty reduction needs persistent non-severe regression with repeated
minimum failures and a verified easier setting. The reduction affects only
qualifying sets, typically by one supported step within 10%, with the
quantity reset to the plan minimum. Unresolved severe regression requires
baseline review and can withhold ordinary, deload and return targets. Without
an established baseline, two consecutive qualifying minimum failures can
also require review. See
[regression and repeated failure](progression-policy-vnext.md#35-regression-and-repeated-failure).

A possible plateau uses four qualifying executions spanning at least 14 days.
A persistent plateau uses five spanning at least 21 days. Ceiling-only sets
stay out of exercise-level plateau aggregation. A local restriction can still
leave another set eligible. Plateau findings describe recorded performance
and supply no automatic changes to set count or the deload calendar. See
[plateau](progression-policy-vnext.md#36-plateau).

## Automatic deload and return

Deload is the last week of the configured block. The engine uses the latest
reliable ordinary execution from the applicable cycle and keeps the required
set count. It chooses the smallest feasible reduction in the inclusive
30–40% range. The exercise type determines the dimension to reduce.

| Exercise | Reduced dimension | Retained target data |
| --- | --- | --- |
| External-load repetitions | Load, using the configured equipment step | Compatible recorded reps, bounded by the current ceiling |
| Bodyweight or assisted repetitions | Reps, using whole numbers | Established load or assistance setting |
| Timed work | Duration, using whole seconds | Established load setting |

For a repetition deload the default target is RIR 3–4. A planned ordinary RIR
of 4 or higher requires review in the app because it supplies no verified
override. Timed work has no repetition RIR. If the required source or a
feasible reduction is missing, the preview explains that there is no
automatic deload target. For example, 60 kg × 10/10 at a 2.5 kg step can
become 40 kg × 10/10 at RIR 3–4.

The first ordinary return can restore the last reliable ordinary targets
provisionally, subject to history, adaptation and safety checks. Deload
execution is phase evidence and ordinary confirmation starts fresh. Record a
new ordinary workout to establish that baseline. See
[deload and return](progression-policy-vnext.md#310-deload-and-return).

## Timed work, bodyweight and automation limits

- A duration increase requires three consecutive comparable non-decreasing
  results for an eligible set. Increase one set by the smallest of 5 s,
  20% of its recorded duration rounded down, and the room to the plan ceiling.
  Complete common-load changes at the duration ceiling still require two
  qualifying dates and a verified step. See
  [timed work](progression-policy-vnext.md#39-timed-work).
- Added weight, body mass and assistance are distinct. A supported
  added-weight increase requires two qualifying dates, a verified compatible
  step and a nominal-load increase within 10% at the recorded reference mass.
  Comparisons that depend on body mass also require a compatible full-window
  mass spread. An unknown convention, missing mass or missing assistance can
  restrict the comparison. Future body mass remains unknown. See
  [bodyweight and assisted exercises](progression-policy-vnext.md#38-bodyweight-and-assisted-exercises).
- Exercise-specific confirmation of legacy body-mass-only entries can support
  an additional load of 0 kg. Explicit set snapshots take priority. The history
  normalization flow retains the original logged kg. Exercise names alone
  establish no load convention.
- The deployed app supplies the configured weight increment and a replacement
  increment entered in the preview. It lacks independently verified assistance
  steps, equipment setting inventories, incidental mixed-load intent, deload
  reserve overrides and manual setting-change provenance. The approved
  equalization rule needs verified incidental intent, two complete qualifying
  dates and one feasible step for the first eligible lighter set. Practical
  mixed-load guidance in the current app uses the known per-set settings.
- Unilateral work needs consistent per-side recording. Drop sets, rest-pause
  and forced reps are outside automatic interpretation. The rules describe
  recorded performance, with technique, pain and rehabilitation outside their
  scope.

## Research context and application-specific rules

| Source | Finding and limitation |
| --- | --- |
| [ACSM 2026](https://pmc.ncbi.nlm.nih.gov/articles/PMC12965823/) | Goals and individualization matter; failure is not required. It does not prescribe this exact algorithm or an optimal RIR for every exercise. |
| [ACSM 2009](https://pubmed.ncbi.nlm.nih.gov/19204579/) | Describes 2-10% increases after exceeding target repetitions. vNext confirmation counts and equalization are application-specific. |
| [Plotkin et al. 2022](https://pmc.ncbi.nlm.nih.gov/articles/PMC9528903/) | Supports repetition and load progression, without proving superiority of this particular scheme. |
| [Russo et al., online 2025](https://doi.org/10.1080/10833196.2025.2564026) | RIR accuracy depends on conditions; there is no universal one-repetition tolerance. |
| [Bell et al. 2023](https://pmc.ncbi.nlm.nih.gov/articles/PMC10511399/) | Supports individualized deloads. Retaining sets and reducing load by 30-40% are user choices, not a mandatory protocol from this source. |
| [Senna et al. 2011](https://pubmed.ncbi.nlm.nih.gov/21993029/) | Rest duration affected repetitions; without measuring it, the cause of a particular drop cannot be established. |
| [Singer et al. 2024](https://www.frontiersin.org/journals/sports-and-active-living/articles/10.3389/fspor.2024.1429789/full) | Hypertrophy occurs with different rest intervals; the study does not establish one exact duration for all exercises. |
