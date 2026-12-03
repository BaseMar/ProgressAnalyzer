"""Progress first, with a separate, visible home for copying the next workout."""

import logging
from dataclasses import replace
from datetime import date, timedelta

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from metrics.recorded_progress import compute_recorded_progress
from metrics.training_insights import compute_training_insights
from ui.loading_view import loading_screen
from ui.next_workout_view import NextWorkoutView
from ui.training_insights_view import render_training_insights
from ui.utils.active_plan import select_active_plan
from ui.utils.ui_helpers import section_header

logger = logging.getLogger(__name__)


class OverviewView:
    def __init__(self, manager, exercise_names=None, *, input_data):
        self.dm = manager
        self.names = exercise_names or {}
        self.input_data = input_data

    def render(self, *, as_of=None):
        as_of = as_of or date.today()
        start = as_of - timedelta(days=27)
        topics = ["Progress", "Next workout"]
        if st.session_state.get("overview_tab") not in topics:
            saved = st.session_state.get("overview_active_tab")
            st.session_state["overview_tab"] = saved if saved in topics else "Progress"
        with st.container(key="overview_tabs"):
            tabs = st.tabs(topics, key="overview_tab", on_change="rerun")
        st.session_state["overview_active_tab"] = st.session_state["overview_tab"]
        for topic, tab in zip(topics, tabs):
            if tab.open:
                with (
                    tab,
                    loading_screen(
                        f"Loading {topic}",
                        "Preparing recorded progress"
                        if topic == "Progress"
                        else "Preparing workout targets",
                        enabled=st.session_state.get("_loaded_overview_topic") != topic,
                    ),
                ):
                    if topic == "Progress":
                        result = self._render_progress(start, as_of)
                    else:
                        result = self._render_next_workout(as_of)
                st.session_state["_loaded_overview_topic"] = topic
                return result

    def _render_next_workout(self, as_of):
        try:
            if not self.dm.adherence_storage_ready():
                st.info(
                    "Plan analysis needs setup. Your recorded sessions are available in History."
                )
                return None, ()
            plans = self.dm.load_training_plan_names()
            with st.container(key="overview_plan_filter"):
                plan_id = select_active_plan(plans)
            if plan_id is None:
                st.info(
                    "Start with a Training Plan. Add exercises and training days to receive progression targets."
                )
                return None, ()
            versions = self.dm.load_training_plan_versions(plan_id)
            if not versions:
                st.info("Save a plan version to receive targets for your next workout.")
                return None, ()
            start = as_of - timedelta(days=27)
            preview_end = max(
                as_of, min(version.draft.effective_from for version in versions)
            ) + timedelta(days=28)
            context = self.dm.prepare_plan_context(
                plan_id, start, preview_end, as_of=as_of, versions=versions
            )
            versions = context.versions
            history = context.history
        except SQLAlchemyError:
            logger.exception("Unable to load current plan overview")
            st.error(
                "The plan overview could not be loaded. Your recorded sessions remain available in History."
            )
            return None, ()
        preview = NextWorkoutView(self.dm, self.names).render(
            plan_id, versions, context=context, history=history, as_of=as_of
        )
        if preview is not None and any(item.goals for item in preview.recommendation.exercises):
            report = compute_training_insights(
                history,
                as_of=as_of,
                start=start,
                preview=preview,
                settings_by_version={
                    version.version_id: version.draft.progression for version in versions
                },
            )
            targets = tuple(item for item in report.annotations if item.recommendation is not None)
            if targets:
                with st.expander("Training Insights"):
                    render_training_insights(
                        replace(
                            report,
                            annotations=targets,
                            highlighted_annotations=tuple(
                                item for item in report.highlighted_annotations if item in targets
                            ),
                        ),
                        self.names,
                    )
        return plan_id, versions

    def _render_progress(self, start, as_of):
        report = compute_recorded_progress(self.input_data, as_of=as_of, start=start)
        with st.container(key="overview_progress_summary"):
            section_header("Your progress", first=True)
            counts = report.exercise_progress
            with st.container(key="overview_progress_kpis"):
                improving, unchanged, lower = st.columns(3)
                for column, label, value, explanation in (
                    (
                        improving,
                        "Improving exercises",
                        counts.improving,
                        "More reps or seconds at unchanged per-set loads and, for repetitions, the same recorded RIR.",
                    ),
                    (
                        unchanged,
                        "No clear change",
                        counts.unchanged,
                        "The same total reps or seconds under comparable conditions. This does not diagnose a plateau.",
                    ),
                    (
                        lower,
                        "Lower results",
                        counts.lower,
                        "Fewer reps or seconds under comparable conditions. One result does not establish regression or fatigue.",
                    ),
                ):
                    column.metric(label, value if counts.compared else "\u2014", help=explanation)
            if not counts.compared and counts.unassessed:
                st.caption(
                    "A comparison needs two recorded results with the same working set count, loads and actual RIR (repetitions in reserve). Timed work does not need RIR. Plan targets and session links do not affect these counts."
                )
            if not counts.compared and not counts.unassessed:
                st.info(
                    "No exercises recorded in the last 28 days. Import a workout TXT or enter a workout in History to start tracking progress."
                )
        with st.container(key="overview_progress_insights"):
            render_training_insights(report, self.names, show_target_actions=False)
