"""Execute automatic stage handoffs through injected manual operations and persistence ports."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from dlc_gait_assembly.runway.automatic.business.automatic_execution_contracts import (
    AutomaticReviewDecision,
    ReviewArtifact,
    StageReview,
)
from dlc_gait_assembly.runway.automatic.business.automatic_stage_definitions import (
    AUTOMATED_STAGE_SPECS,
    AutomatedStage,
    coerce_automated_stage,
)
from dlc_gait_assembly.runway.automatic.profiles.business.automatic_profile_contracts import AutomatedPipelineProfile
from dlc_gait_assembly.runway.automatic.runs.business.automatic_execution_control import AutomaticRunCancelled
from dlc_gait_assembly.runway.automatic.runs.business.automatic_recording_pairing import (
    dlc_source_stem,
    input_name,
    label_review_sources,
    pair_dlc_result,
    view_regions,
)
from dlc_gait_assembly.runway.automatic.runs.business.automatic_run_contracts import (
    AutomatedPipelineResult,
    ProgressCallback,
)
from dlc_gait_assembly.runway.automatic.runs.business.automatic_run_plan import AutomaticRunPlan
from dlc_gait_assembly.runway.automatic.runs.business.automatic_run_preflight import preflight_automatic_run
from dlc_gait_assembly.runway.automatic.runs.business.stages.automatic_deeplabcut_analysis_stage import (
    execute_deeplabcut_analysis,
)
from dlc_gait_assembly.runway.automatic.runs.business.stages.automatic_gait_analysis_stage import execute_gait_analysis
from dlc_gait_assembly.runway.automatic.runs.business.stages.automatic_knee_correction_stage import (
    execute_knee_correction,
)
from dlc_gait_assembly.runway.automatic.runs.business.stages.automatic_labeled_video_stage import execute_labeled_video
from dlc_gait_assembly.runway.automatic.runs.business.stages.automatic_stickplot_stage import execute_stickplot
from dlc_gait_assembly.runway.automatic.runs.business.stages.automatic_video_processing_stage import (
    execute_video_processing,
)
from dlc_gait_assembly.runway.manual.deeplabcut.business.deeplabcut_job_contracts import (
    DlcAnalysisJob,
    DlcAnalysisResult,
)
from dlc_gait_assembly.runway.manual.gait_analysis.business.gait_analysis_contracts import AlmaRunResult
from dlc_gait_assembly.runway.manual.gait_analysis.business.gait_coordinate_contracts import AlmaViewCsvSet
from dlc_gait_assembly.shared.business.execution_feedback_contracts import ExecutionProgress


class AutomatedPipelineRun:
    """Stateful six-stage run whose outputs feed directly into the next stage."""

    def __init__(
        self,
        profile: AutomatedPipelineProfile | None,
        video_paths: list[str | Path],
        project_root: str | Path,
        output_root: str | Path | None = None,
        enable_knee_correction: bool = True,
        enable_gait_analysis: bool = True,
        *,
        operations,
        storage,
        resume_folder: str | Path | None = None,
    ):
        self.operations = operations
        self.storage = storage
        self.processed_sources: dict[int, dict[str, list[Path]]] = {}
        self.dlc_jobs: list[DlcAnalysisJob] = []
        self.dlc_results: list[DlcAnalysisResult] = []
        self.analysis_csvs_by_region: dict[str, list[Path]] = {}
        self.stickplot_results: list[AlmaRunResult] = []
        self.gait_results: list[AlmaRunResult] = []
        self._completed_stages: set[AutomatedStage] = set()
        self.approved_reviews: set[AutomatedStage] = set()
        self.status = "ready"
        self.current_stage = -1
        self.label_edits = ()
        self.pending_label_edits = ()
        self.pending_fine_tune = ""
        self.reset_from = None
        self.label_error = ""
        self.project_label_folders = ()
        self.project_label_error = ""

        if resume_folder is None:
            if profile is None:
                raise ValueError("Select a profile before starting automation.")
            self.profile = profile
            self.enable_knee_correction = bool(enable_knee_correction)
            self.enable_gait_analysis = bool(enable_gait_analysis)
            self.video_paths = preflight_automatic_run(
                profile,
                storage.resolve_video_paths(video_paths),
                storage,
                self.enable_knee_correction,
                self.enable_gait_analysis,
            )
        else:
            self.storage.attach(self, project_root, resume_folder)
            self.storage.restore_checkpoint(self)
            if self.status == "complete":
                raise ValueError("This run is already complete. Use Open outputs to view its results.")
            self.dlc_jobs = (
                self.build_dlc_jobs() if AutomatedStage.DEEPLABCUT_ANALYSIS in self._completed_stages else []
            )

        self.plan = AutomaticRunPlan(self.profile, self.enable_knee_correction, self.enable_gait_analysis)
        self.gait_settings = (
            self.storage.gait_settings(self.profile.analysis_manifest, self.profile.calibration_map)
            if self.plan.stage_enabled(AutomatedStage.GAIT_ANALYSIS)
            else None
        )
        if resume_folder is None:
            self.storage.allocate(self, project_root, output_root, self.profile)
            self.profile = self.storage.snapshot_profile(self, self.profile)
            self.storage.write_checkpoint(self)
        else:
            self._validate_checkpoint_artifacts()
            if AutomatedStage.KNEE_CORRECTION in self._completed_stages:
                self.storage.discard_knee_backups(self)

    @property
    def processed_by_region(self):
        by_region: dict[str, list[Path]] = {}
        for index in sorted(self.processed_sources):
            for region, paths in self.processed_sources[index].items():
                by_region.setdefault(region, []).extend(paths)
        return by_region

    @property
    def completed_stages(self):
        return self._completed_stages

    def build_dlc_jobs(self):
        return [
            DlcAnalysisJob(
                region, self.profile.deeplabcut_models[region], tuple(paths), self.profile.labeled_video_confidence,
                shuffle=self.profile.deeplabcut_shuffles.get(region),
            )
            for region, paths in self.processed_by_region.items()
        ]

    def _validate_checkpoint_artifacts(self):
        for path in (
            *(path for paths in self.processed_by_region.values() for path in paths),
            *(
                path
                for result in self.dlc_results
                for path in (*result.csv_paths, *result.h5_paths, *result.labeled_video_paths)
            ),
            *(path for result in (*self.stickplot_results, *self.gait_results) for path in result.output_files),
        ):
            if not self.storage.is_file(path):
                raise FileNotFoundError(f"Restore this file before resuming the saved run: {path}")

    def save_status(self, status, stage=None):
        self.status = status
        if stage is not None:
            self.current_stage = int(stage)
        self.storage.write_checkpoint(self)

    def record_interruption(self, status, message):
        self.storage.record_interruption(self, status, message)

    def run_stage(self, stage_index: int | AutomatedStage, progress_callback: ProgressCallback | None = None) -> None:
        stage = coerce_automated_stage(stage_index)
        stages = (
            lambda progress: execute_video_processing(self, progress),
            lambda progress: execute_deeplabcut_analysis(self, progress),
            lambda progress: execute_knee_correction(self, progress),
            lambda progress: execute_labeled_video(self, progress),
            lambda progress: execute_stickplot(self, progress),
            lambda progress: execute_gait_analysis(self, progress),
        )
        if stage in self._completed_stages:
            raise RuntimeError(f"{stage.name.replace('_', ' ').title()} has already run.")
        if not self.stage_enabled(stage):
            self._completed_stages.add(stage)
            self.save_status("running", stage)
            if progress_callback is not None:
                progress_callback(1, 1, f"{self.stage_skip_reason(stage)}; skipped")
            return
        missing_predecessors = [
            predecessor
            for predecessor in AutomatedStage
            if predecessor < stage and self.stage_enabled(predecessor) and (predecessor not in self._completed_stages)
        ]
        if missing_predecessors:
            predecessor = missing_predecessors[0]
            raise RuntimeError(
                f"Run {predecessor.name.replace('_', ' ').title()} before {stage.name.replace('_', ' ').title()}."
            )
        retrying = self.current_stage == stage
        self.save_status("running", stage)
        if retrying:
            self.storage.reset_stage_outputs(self, stage)
        stages[int(stage)](progress_callback)
        self._completed_stages.add(stage)
        status = "review" if AUTOMATED_STAGE_SPECS[stage].review_kind is not None else "running"
        self.save_status(status, stage)
        if stage is AutomatedStage.KNEE_CORRECTION:
            self.storage.discard_knee_backups(self)

    def stage_enabled(self, stage_index: int | AutomatedStage) -> bool:
        return self.plan.stage_enabled(stage_index)

    def stage_skip_reason(self, stage_index: int | AutomatedStage) -> str:
        return self.plan.stage_skip_reason(stage_index)

    def label_sources(self):
        return label_review_sources(self.dlc_results, self.profile.deeplabcut_models, self.profile.deeplabcut_shuffles)

    def label_review_settings(self):
        knee = self.profile.knee_manifest
        try:
            knee_settings = self.storage.knee_settings(knee) if knee is not None else None
        except (OSError, ValueError):
            knee_settings = None
        return {
            "label_sources": self.label_sources(),
            "knee_settings": knee_settings,
            "fine_tune_epochs": self.profile.fine_tune_epochs,
            "label_draft": self.pending_label_edits,
            "label_error": self.label_error,
            "saved_label_edits": self.label_edits,
            "project_label_folders": self.project_label_folders,
            "project_label_error": self.project_label_error,
        }

    def request_label_correction(self, correction, stage):
        if not correction.edits:
            raise ValueError("Correct at least one label before saving.")
        previous_revision = self.pending_fine_tune if correction.edits == self.pending_label_edits else ""
        self.pending_fine_tune = (previous_revision or uuid4().hex) if correction.fine_tune else ""
        self.pending_label_edits = correction.edits
        self.label_error = ""
        self.project_label_error = ""
        if not correction.fine_tune:
            self.project_label_folders = ()
        self.save_status("running" if correction.fine_tune else "review", stage)

    def save_labels_to_project(self, events, control):
        """The review checkpoint already contains the edits, including on export failure."""
        def report(current, total, message):
            control.check_cancelled()
            events.stage_progress(self.current_stage, current, total, message)

        events.log_message("Saved label corrections to this run")
        try:
            if self.operations.save_project_labels is None:
                raise RuntimeError("Saving labels to the DeepLabCut project is unavailable.")
            self.project_label_folders = self.operations.save_project_labels(
                self.label_sources(), self.pending_label_edits, ExecutionProgress(report, control.check_cancelled)
            )
        except AutomaticRunCancelled:
            raise
        except Exception as exc:
            self.project_label_error = str(exc) or type(exc).__name__
            events.log_message(f"Could not save to the DeepLabCut project. {self.project_label_error.splitlines()[0]}")
        else:
            for folder in self.project_label_folders:
                events.log_message(f"Saved corrected labels in {folder}")
        self.save_status("review", self.current_stage)

    def apply_label_draft(self, rewind=AutomatedStage.LABELED_VIDEOS):
        edits = {edit.key: edit for edit in (*self.label_edits, *self.pending_label_edits)}
        self.label_edits = tuple(edits.values())
        self.pending_label_edits = ()
        self.pending_fine_tune = ""
        self.label_error = ""
        self._completed_stages = {stage for stage in self._completed_stages if stage < rewind}
        self.approved_reviews = {stage for stage in self.approved_reviews if stage < rewind}
        self.stickplot_results = []
        self.gait_results = []
        if rewind is AutomatedStage.DEEPLABCUT_ANALYSIS:
            self.dlc_results = []
            self.dlc_jobs = []
            self.analysis_csvs_by_region = {}
        else:
            self.dlc_results = [replace(result, labeled_video_paths=()) for result in self.dlc_results]
        self.reset_from = rewind
        self.save_status("running", -1)

    def finish_label_correction(self, events, control):
        if self.pending_fine_tune and not self.label_error:
            stage = AutomatedStage(self.current_stage)
            control.current_stage = int(stage)
            title = "Fine-tuning DeepLabCut models"
            events.stage_started(int(stage), title)
            events.log_message(title)
            events.stage_progress(int(stage), 0, 100, title)

            def report(current, total, message):
                control.check_cancelled()
                events.stage_progress(int(stage), current, total, message)

            try:
                if self.operations.fine_tune is None:
                    raise RuntimeError("Model fine-tuning is unavailable.")
                tuned = self.operations.fine_tune(
                    self.label_sources(), self.pending_label_edits, self.profile.fine_tune_epochs,
                    self.pending_fine_tune, ExecutionProgress(report, control.check_cancelled),
                )
            except AutomaticRunCancelled:
                raise
            except Exception as exc:
                # Leave the original review and corrections available if training fails.
                self.label_error = str(exc) or type(exc).__name__
                events.log_message(
                    f"Fine-tuning failed. Open Correct labels for details. {self.label_error.splitlines()[0]}"
                )
                self.save_status("review", stage)
                return
            self.profile = replace(self.profile, deeplabcut_models={**self.profile.deeplabcut_models, **tuned})
            self.apply_label_draft(AutomatedStage.DEEPLABCUT_ANALYSIS)
            events.log_message("Fine-tuning complete. Running inference again on all batch videos")
        if self.reset_from is not None:
            for stage in reversed(tuple(AutomatedStage)):
                if stage >= self.reset_from:
                    control.check_cancelled()
                    self.storage.reset_stage_outputs(self, stage)
            self.reset_from = None
            self.save_status("running", -1)

    def review_artifacts(self, stage_index: int | AutomatedStage) -> StageReview:
        stage = coerce_automated_stage(stage_index)
        if stage is AutomatedStage.VIDEO_PROCESSING:
            return StageReview(
                stage=stage,
                kind="videos",
                items=tuple(
                    ReviewArtifact(path=path, title=path.name, view=region)
                    for (region, paths) in self.processed_by_region.items()
                    for path in paths
                ),
            )
        if stage is AutomatedStage.LABELED_VIDEOS:
            return StageReview(
                stage=stage,
                kind="videos",
                items=tuple(
                    ReviewArtifact(path=path, title=path.name, view=result.region)
                    for result in self.dlc_results
                    for path in result.labeled_video_paths
                ),
                **self.label_review_settings(),
            )
        if stage is AutomatedStage.STICKPLOT:
            return StageReview(
                stage=stage,
                kind="stickplots",
                items=tuple(
                    ReviewArtifact(path=path, title=path.name)
                    for result in self.stickplot_results
                    for path in result.output_files
                    if path.suffix.casefold() in {".svg", ".png", ".jpg", ".jpeg"}
                ),
                **self.label_review_settings(),
            )
        return StageReview(stage=stage, kind="none")

    def result(self) -> AutomatedPipelineResult:
        result = AutomatedPipelineResult(
            output_folder=self.output_folder,
            output_manifest=self.output_folder / "run_manifest.json",
            processed_videos=tuple(path for paths in self.processed_by_region.values() for path in paths),
            coordinate_csvs=tuple(path for paths in self.analysis_csvs_by_region.values() for path in paths),
            labeled_videos=tuple(path for result in self.dlc_results for path in result.labeled_video_paths),
            stickplots=tuple(
                path
                for result in self.stickplot_results
                for path in result.output_files
                if path.suffix.casefold() in {".svg", ".png", ".jpg", ".jpeg"}
            ),
            analysis_outputs=tuple(dict.fromkeys(path for result in self.gait_results for path in result.output_files)),
        )
        self.storage.write_manifest(self, result)
        self.save_status("complete")
        return result

    def _alma_inputs(self, input_mode: str) -> list[Path | AlmaViewCsvSet]:
        if "single" in input_mode.casefold():
            inputs = [path for region in self.analysis_csvs_by_region for path in self._ordered_region_csvs(region)]
            if not inputs:
                raise RuntimeError("No coordinate CSVs are available for gait analysis.")
            return inputs
        roles = view_regions(tuple(self.analysis_csvs_by_region))
        views = {role: self._ordered_region_csvs(region) for (role, region) in roles.items()}
        counts = {role: len(paths) for (role, paths) in views.items()}
        if not counts or not counts.get("left"):
            raise RuntimeError("No complete left/right/bottom CSV set is available.")
        if len(set(counts.values())) != 1:
            raise ValueError(
                "Left, right, and bottom views produced different CSV counts: "
                + ", ".join(f"{role}={count}" for (role, count) in counts.items())
            )
        return [
            AlmaViewCsvSet(
                name=input_name(views["left"][index], index),
                left_csv=views["left"][index],
                right_csv=views["right"][index],
                bottom_csv=views["bottom"][index],
            )
            for index in range(counts["left"])
        ]

    def _ordered_region_csvs(self, region: str) -> list[Path]:
        paths = list(self.analysis_csvs_by_region.get(region, ()))
        job = next((item for item in self.dlc_jobs if item.region == region), None)
        if job is None:
            return sorted(paths)
        remaining = set(paths)
        ordered: list[Path] = []
        for video_path in job.video_paths:
            expected_stem = video_path.stem.casefold()
            matches = [path for path in remaining if dlc_source_stem(path) == expected_stem]
            if len(matches) != 1:
                raise ValueError(
                    f'DeepLabCut coordinates for region "{region}" could not be matched unambiguously to "{video_path.name}".'
                )
            ordered.append(matches[0])
            remaining.remove(matches[0])
        if remaining:
            raise ValueError(
                f'DeepLabCut returned coordinate CSVs for region "{region}" that do not match the processed videos.'
            )
        return ordered

    def _validate_dlc_results(
        self, results: list[DlcAnalysisResult], *, require_labeled_videos: bool = False
    ) -> list[DlcAnalysisResult]:
        jobs_by_region = {job.region: job for job in self.dlc_jobs}
        result_regions = [result.region for result in results]
        if len(set(result_regions)) != len(result_regions):
            raise RuntimeError("DeepLabCut returned duplicate region results.")
        if set(result_regions) != set(jobs_by_region):
            missing = sorted(set(jobs_by_region) - set(result_regions))
            unexpected = sorted(set(result_regions) - set(jobs_by_region))
            details = []
            if missing:
                details.append("missing " + ", ".join(missing))
            if unexpected:
                details.append("unexpected " + ", ".join(unexpected))
            raise RuntimeError("DeepLabCut results do not match the configured regions: " + "; ".join(details) + ".")
        by_region = {result.region: result for result in results}
        ordered_results = [by_region[job.region] for job in self.dlc_jobs]
        for result in ordered_results:
            job = jobs_by_region[result.region]
            if result.video_paths != job.video_paths:
                raise RuntimeError(f'DeepLabCut returned the wrong video list for region "{result.region}".')
            if len(result.csv_paths) != len(job.video_paths) or len(result.h5_paths) != len(job.video_paths):
                raise RuntimeError(
                    f'DeepLabCut did not return exactly one CSV and H5 coordinate file per video for region "{result.region}".'
                )
            missing_paths = [path for path in (*result.csv_paths, *result.h5_paths) if not self.storage.is_file(path)]
            if missing_paths:
                raise RuntimeError(f"DeepLabCut reported an output that does not exist: {missing_paths[0]}")
            incomplete_pairs = [pair for pair in pair_dlc_result(result) if not pair.is_paired]
            if incomplete_pairs:
                raise RuntimeError(
                    f'DeepLabCut coordinate files could not be matched to every video for region "{result.region}".'
                )
            if require_labeled_videos:
                if len(result.labeled_video_paths) != len(job.video_paths):
                    raise RuntimeError(
                        f'DeepLabCut did not return exactly one labeled video per source video for region "{result.region}".'
                    )
                missing_labeled = [path for path in result.labeled_video_paths if not self.storage.is_file(path)]
                if missing_labeled:
                    raise RuntimeError(f"DeepLabCut reported a labeled video that does not exist: {missing_labeled[0]}")
        return ordered_results

    def _validate_alma_results(
        self, results: list[AlmaRunResult], inputs: list[Path | AlmaViewCsvSet], *, require_stickplot: bool = False
    ) -> None:
        if len(results) != len(inputs):
            raise RuntimeError("Gait analysis returned an incomplete set of results.")
        missing_outputs = [path for result in results for path in result.output_files if not self.storage.is_file(path)]
        if missing_outputs:
            raise RuntimeError(f"Gait analysis reported an output that does not exist: {missing_outputs[0]}")
        if any(not result.output_files for result in results):
            raise RuntimeError("Gait analysis did not produce outputs for every recording.")
        if require_stickplot:
            preview_suffixes = {".svg", ".png", ".jpg", ".jpeg"}
            if any(
                not any(path.suffix.casefold() in preview_suffixes for path in result.output_files)
                for result in results
            ):
                raise RuntimeError("Stickplot generation did not produce a preview for every recording.")


def execute_automatic_run(pipeline, events, control):
    """Execute stage handoffs and review gates through client-independent callbacks."""
    try:
        while True:
            control.check_cancelled()
            if getattr(pipeline, "pending_fine_tune", "") or getattr(pipeline, "reset_from", None) is not None:
                pipeline.finish_label_correction(events, control)
            if (result := _execute_saved_stages(pipeline, events, control)) is not None:
                return result
    except AutomaticRunCancelled:
        _record_interruption(pipeline, events, "paused", "")
        raise
    except Exception as exc:
        _record_interruption(pipeline, events, "failed", str(exc))
        raise


def _record_interruption(pipeline, events, status, message):
    try:
        pipeline.record_interruption(status, message)
    except (OSError, ValueError) as exc:
        events.log_message(f"Could not update the saved run status: {exc}")


def _execute_saved_stages(pipeline, events, control):
    for spec in AUTOMATED_STAGE_SPECS:
        stage = int(spec.stage)
        control.current_stage = stage
        control.check_cancelled()
        events.stage_started(stage, spec.label)
        enabled = pipeline.stage_enabled(stage)
        saved = spec.stage in pipeline.completed_stages

        def report(current, total, message, stage=stage):
            control.check_cancelled()
            events.stage_progress(stage, current, total, message)

        if not saved:
            events.log_message(f"Started {spec.label}" if enabled else pipeline.stage_skip_reason(stage))
            pipeline.run_stage(stage, ExecutionProgress(report, control.check_cancelled))
        if not enabled:
            events.stage_skipped(stage, pipeline.stage_skip_reason(stage))
            events.log_message(f"Skipped {spec.label}")
            continue
        total = len(pipeline.video_paths) if spec.stage is AutomatedStage.VIDEO_PROCESSING else 1
        events.stage_progress(stage, total, total, f"{spec.label} complete")
        events.log_message(f"Reused {spec.label} from saved run" if saved else f"Completed {spec.label}")
        control.check_cancelled()
        if spec.review_kind is not None and spec.stage not in pipeline.approved_reviews:
            if saved:
                pipeline.save_status("review", stage)
            while True:
                request = pipeline.review_artifacts(stage)
                decision = control.review(request, events.review_requested)
                if decision is not AutomaticReviewDecision.CORRECT_LABELS:
                    break
                pipeline.request_label_correction(control.correction, stage)
                if control.correction.fine_tune:
                    return None
                pipeline.save_labels_to_project(events, control)
            if request.label_draft:
                pipeline.apply_label_draft()
                events.log_message("Applying saved corrections and refreshing previews")
                return None
            pipeline.approved_reviews.add(spec.stage)
            pipeline.save_status("running", stage)
            events.log_message(f"Approved {spec.label} review")
    control.check_cancelled()
    return pipeline.result()
