"""In-memory editing of eligible unfilled slots in a current workout preview."""

from dataclasses import replace

import streamlit as st

from metrics.vnext_manual_preview import ManualTargetSelection, apply_manual_preview
from models.set_load import SetLoad


def _scope(item):
    return item.decision.manual_preview if item.decision is not None else None


def _selection_fields(item, scope, key, name):
    context = item.decision.context
    plan = context.prescription
    selections = []
    with st.expander(f"Choose unresolved set targets · {name}"):
        with st.form(f"{key}_{scope.fingerprint}"):
            for entry in scope.slots:
                prefix = f"{key}_{scope.fingerprint}_{entry.number}"
                label = f"{name} · Set {entry.number}"
                load_type = entry.load_type
                if load_type is None:
                    load_type = st.selectbox(
                        f"{label} load convention",
                        ("external", "bodyweight", "assisted_bodyweight"),
                        index=None,
                        key=f"{prefix}_convention",
                        format_func=lambda value: value.replace("_", " ").capitalize(),
                    )
                quantity = st.number_input(
                    f"{label} {'duration (s)' if plan.unit == 'seconds' else 'reps'}",
                    min_value=plan.target_min,
                    max_value=plan.target_max,
                    value=plan.target_min,
                    key=f"{prefix}_quantity",
                )
                weight = st.number_input(
                    f"{label} {'external load' if load_type == 'external' else 'added load' if load_type else 'external or added load'} (kg)",
                    min_value=0.0,
                    value=None,
                    key=f"{prefix}_weight",
                )
                assistance = None
                if load_type in (None, "assisted_bodyweight"):
                    assistance = st.number_input(
                        f"{label} assistance (kg)",
                        min_value=0.0,
                        value=None,
                        key=f"{prefix}_assistance",
                    )
                if (
                    load_type
                    and weight is not None
                    and (load_type != "assisted_bodyweight" or bool(assistance))
                ):
                    selections.append(
                        ManualTargetSelection(
                            item.actual_exercise_id,
                            entry.number,
                            plan.unit,
                            quantity,
                            SetLoad(
                                load_type,
                                weight,
                                assistance_kg=assistance
                                if load_type == "assisted_bodyweight"
                                else 0,
                            ),
                        )
                    )
            submitted = st.form_submit_button("Apply to preview")
    return tuple(selections) if submitted else None


def choose_partial_targets(result, upcoming, names, refresh):
    """Revalidate accepted choices against a fresh service decision before display."""
    accepted = {}
    for item in result.exercises:
        key = f"partial_start_{upcoming.slot.day_id}_{item.scheduled_date}_{item.plan_exercise_id}"
        scope = _scope(item)
        prior = st.session_state.get(key)
        if prior is not None and prior[0] != scope:
            st.session_state.pop(key)
            st.caption("A partial target was cleared because the recommendation changed.")
            prior = None
        if scope is None:
            continue
        selected = _selection_fields(
            item,
            scope,
            key,
            names.get(item.actual_exercise_id, f"Exercise #{item.actual_exercise_id}"),
        )
        if selected:
            accepted[item.plan_exercise_id] = (key, scope, selected)
        elif prior is not None:
            accepted[item.plan_exercise_id] = (key, *prior)
    if not accepted:
        return result
    current = refresh()
    exercises = []
    for item in current.exercises:
        request = accepted.pop(item.plan_exercise_id, None)
        if request is not None:
            key, scope, selections = request
            if _scope(item) != scope:
                st.session_state.pop(key, None)
                st.caption("A partial target was cleared because the recommendation changed.")
            else:
                try:
                    decision = apply_manual_preview(item.decision, scope, selections)
                except ValueError as exc:
                    st.caption(str(exc))
                else:
                    st.session_state[key] = (scope, selections)
                    item = replace(item, decision=decision)
        exercises.append(item)
    for key, _, _ in accepted.values():
        st.session_state.pop(key, None)
    return replace(current, exercises=tuple(exercises))
