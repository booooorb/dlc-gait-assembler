from __future__ import annotations
from dlc_gait_assembly.app.app_bootstrap import (
    create_automatic_run,
    create_video_processing_use_cases,
    create_knee_correction_use_cases,
)
from dlc_gait_assembly.runway.automatic.runs.business.automatic_run_coordinator import AutomatedPipelineRun
from dlc_gait_assembly.runway.automatic.runs.business.automatic_run_coordinator import execute_automatic_run
from dlc_gait_assembly.runway.automatic.runs.business.automatic_execution_control import (
    AutomaticExecutionControl, AutomaticExecutionEvents, AutomaticRunCancelled,
)
from dlc_gait_assembly.runway.automatic.business.automatic_execution_contracts import AutomaticReviewDecision
from dlc_gait_assembly.runway.automatic.business.automatic_stage_definitions import AutomatedStage
from dlc_gait_assembly.runway.automatic.runs.infrastructure.automatic_run_storage import AutomaticRunStorage
from dlc_gait_assembly.runway.automatic.runs.infrastructure.automatic_run_checkpoint_store import (
    export_run_labels,
    list_saved_automatic_runs,
)
from dlc_gait_assembly.runway.automatic.runs.business.stages.automatic_knee_correction_stage import (
    execute_knee_correction,
)
from dlc_gait_assembly.runway.automatic.runs.business.stages.automatic_deeplabcut_analysis_stage import (
    execute_deeplabcut_analysis,
)
from dlc_gait_assembly.runway.manual.gait_analysis.infrastructure.gait_scientific_runtime_executor import (
    run_alma_gait_analysis,
)
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest
from dlc_gait_assembly.runway.manual.gait_analysis.infrastructure.gait_settings_manifest_store import (
    write_analysis_manifest,
)
from dlc_gait_assembly.runway.manual.video_processing.infrastructure.video_settings_manifest_store import (
    write_video_settings_manifest,
)
from dlc_gait_assembly.runway.manual.knee_correction.business.knee_correction_contracts import KneeCorrectionSettings
from dlc_gait_assembly.runway.manual.knee_correction.infrastructure.knee_settings_manifest_store import (
    write_knee_analysis_manifest,
)
from dlc_gait_assembly.runway.automatic.profiles.business.automatic_profile_contracts import AutomatedPipelineProfile
from dlc_gait_assembly.runway.manual.video_processing.business.video_region_geometry import CropRegion
from dlc_gait_assembly.runway.manual.video_processing.business.video_region_geometry import NormalizedRect
from dlc_gait_assembly.runway.manual.gait_analysis.business.gait_analysis_contracts import AlmaRunResult
from dlc_gait_assembly.runway.manual.gait_analysis.business.alma.alma_analysis_settings import AlmaSettings
from dlc_gait_assembly.runway.manual.gait_analysis.business.gait_coordinate_contracts import AlmaViewCsvSet
from dlc_gait_assembly.runway.manual.deeplabcut.business.deeplabcut_job_contracts import DlcAnalysisResult
from dlc_gait_assembly.runway.manual.deeplabcut.business.deeplabcut_job_contracts import DlcAnalysisJob
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_progress_parser import (
    DlcProgressParser as _DlcProgressParser,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_bridge_entry import (
    run_request as _run_request,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_project_reader import (
    resolve_deeplabcut_config,
    select_deeplabcut_model,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_project_reader import (
    validate_deeplabcut_project,
)
from dlc_gait_assembly.runway.manual.video_processing.business.video_processing_contracts import ProcessingOptions
from dlc_gait_assembly.runway.manual.video_processing.business.video_processing_contracts import ProcessingResult
from dlc_gait_assembly.shared.infrastructure.windows_filesystem_paths import windows_filesystem_path


def test_automated_pipeline_hands_outputs_through_all_six_stages(tmp_path, monkeypatch, automatic_adapters):
    regions = ("Left view", "Right view", "Bottom view")
    processing_manifest = tmp_path / "video_settings.json"
    write_video_settings_manifest(
        processing_manifest,
        ProcessingOptions(
            crop_enabled=True,
            crop_regions=tuple(
                CropRegion(name, NormalizedRect(index / 4, 0, 0.2, 0.8)) for (index, name) in enumerate(regions)
            ),
        ),
    )
    analysis_manifest = tmp_path / "gait_settings.json"
    write_analysis_manifest(analysis_manifest, AlmaSettings(input_mode="Multi side view"))
    calibration_map = tmp_path / "calibration.csv"
    calibration_map.write_text("fixture", encoding="utf-8")
    models = {}
    for region in regions:
        model = tmp_path / f"model_{region.split()[0].lower()}"
        model.mkdir()
        (model / "config.yaml").write_text("Task: fixture\n", encoding="utf-8")
        models[region] = model
    profile = AutomatedPipelineProfile(
        id="a" * 32,
        name="Three views",
        processing_manifest=processing_manifest,
        calibration_map=calibration_map,
        deeplabcut_models=models,
        analysis_manifest=analysis_manifest,
    )
    videos = [tmp_path / "mouse_1.mp4", tmp_path / "mouse_2.mp4"]
    for video in videos:
        video.write_bytes(b"fixture")

    def fake_process(input_path, output_dir, options, *, feedback=None):
        results = []
        for region in options.effective_crop_regions():
            output = Path(output_dir) / region.name.replace(" ", "_") / f"{Path(input_path).stem}_processed.mp4"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"video")
            results.append(ProcessingResult(Path(input_path), output, [], crop_region_name=region.name))
        return results

    def fake_dlc(jobs, output_folder, progress_callback=None):
        results = []
        for index, job in enumerate(jobs, start=1):
            region_name = job.region.replace(" ", "_")
            analysis_folder = Path(output_folder) / "analyzed_videos" / region_name
            analysis_folder.mkdir(parents=True, exist_ok=True)
            csvs = []
            h5s = []
            for video in job.video_paths:
                csv_path = analysis_folder / f"{video.stem}DLC_fixture.csv"
                h5_path = analysis_folder / f"{video.stem}DLC_fixture.h5"
                csv_path.write_text("coordinates", encoding="utf-8")
                h5_path.write_bytes(b"coordinates")
                csvs.append(csv_path)
                h5s.append(h5_path)
            results.append(DlcAnalysisResult(job.region, job.video_paths, tuple(csvs), tuple(h5s), ()))
            if progress_callback is not None:
                progress_callback(index, len(jobs), job.region)
        return results

    def fake_create_labeled(jobs, analysis_results, output_folder, progress_callback=None):
        completed = []
        for index, (job, result) in enumerate(zip(jobs, analysis_results), start=1):
            labeled_folder = Path(output_folder) / "labeled_videos" / job.region.replace(" ", "_")
            labeled_folder.mkdir(parents=True, exist_ok=True)
            overlays = []
            for video in job.video_paths:
                overlay = labeled_folder / f"{video.stem}DLC_fixture_labeled.mp4"
                overlay.write_bytes(b"video")
                overlays.append(overlay)
            completed.append(
                DlcAnalysisResult(result.region, result.video_paths, result.csv_paths, result.h5_paths, tuple(overlays))
            )
            if progress_callback is not None:
                progress_callback(index, len(jobs), job.region)
        return completed

    alma_calls = []

    def fake_alma(inputs, output_folder, settings, progress_callback=None):
        assert all(isinstance(item, AlmaViewCsvSet) for item in inputs)
        assert all(item.left_csv.is_file() for item in inputs)
        assert settings.calibration_method == "reference"
        assert settings.calibration_map_path is None
        alma_calls.append((tuple(inputs), settings))
        Path(output_folder).mkdir(parents=True, exist_ok=True)
        results = []
        for index, item in enumerate(inputs, start=1):
            suffix = ".svg" if settings.generate_stickplot else ".csv"
            output = Path(output_folder) / f"{item.name}{suffix}"
            output.write_text("result", encoding="utf-8")
            results.append(AlmaRunResult(item.left_csv, (output,)))
            if progress_callback is not None:
                progress_callback(index, len(inputs), item.name)
        return results

    monkeypatch.setattr(automatic_adapters.operations.video, "process_outputs", fake_process)
    monkeypatch.setattr(automatic_adapters.operations, "deeplabcut_analysis", fake_dlc)
    monkeypatch.setattr(automatic_adapters.operations, "labeled_videos", fake_create_labeled)
    monkeypatch.setattr(automatic_adapters.operations, "gait", fake_alma)
    monkeypatch.setattr(automatic_adapters.operations, "stickplots", fake_alma)
    run = create_automatic_run(
        profile,
        videos,
        tmp_path,
        tmp_path / "runs",
        operations=automatic_adapters.operations,
        storage=automatic_adapters.storage,
    )
    for stage in range(6):
        run.run_stage(stage)
    result = run.result()
    assert len(result.processed_videos) == 6
    assert len(result.coordinate_csvs) == 6
    assert len(result.labeled_videos) == 6
    assert len(result.stickplots) == 2
    assert len(result.analysis_outputs) == 2
    assert len(alma_calls) == 2
    assert alma_calls[0][1].generate_stickplot is True
    assert alma_calls[0][1].generate_alma_representations is False
    assert alma_calls[0][1].generate_rustlab1_parameters is False
    assert alma_calls[0][1].stroke_analysis_enabled is False
    assert alma_calls[1][1].generate_stickplot is False
    assert alma_calls[1][1].generate_alma_representations is True
    assert len(run.review_artifacts(0).items) == 6
    assert len(run.review_artifacts(3).items) == 6
    assert len(run.review_artifacts(4).items) == 2
    assert result.output_manifest.is_file()
    manifest = json.loads(result.output_manifest.read_text(encoding="utf-8"))
    assert Path(manifest["folders"]["analyzed_videos"]) == run.analyzed_videos_folder
    assert Path(manifest["folders"]["labeled_videos"]) == run.labeled_videos_folder
    assert all(run.analyzed_videos_folder in path.parents for path in result.coordinate_csvs)
    assert all(run.labeled_videos_folder in path.parents for path in result.labeled_videos)


def test_deeplabcut_config_resolution_requires_one_project(tmp_path):
    project = tmp_path / "model"
    project.mkdir()
    config = project / "config.yaml"
    config.write_text("Task: fixture\ndate: Jan1\niteration: 0\nTrainingFraction: [0.95]\n", encoding="utf-8")
    assert resolve_deeplabcut_config(project) == config
    assert resolve_deeplabcut_config(config) == config
    second = project / "nested" / "config.yaml"
    second.parent.mkdir()
    second.write_text("Task: second\n", encoding="utf-8")
    config.unlink()
    assert resolve_deeplabcut_config(project) == second
    (project / "other" / "config.yaml").parent.mkdir()
    (project / "other" / "config.yaml").write_text("Task: other\n", encoding="utf-8")
    try:
        resolve_deeplabcut_config(project)
    except ValueError as exc:
        assert "multiple DeepLabCut projects" in str(exc)
    else:
        raise AssertionError("Expected an ambiguous model folder to be rejected")


@pytest.mark.parametrize("cutoff", [None, 0.0, 0.83])
@pytest.mark.parametrize("engine_override", [None, "pytorch"])
def test_deeplabcut_bridge_separates_analyzed_data_and_labeled_videos(tmp_path, monkeypatch, cutoff, engine_override):
    video = tmp_path / "mouse.mp4"
    video.write_bytes(b"video")
    analysis_folder = tmp_path / "run" / "analyzed_videos" / "Bottom"
    labeled_folder = tmp_path / "run" / "labeled_videos" / "Bottom"
    result_path = tmp_path / "result.json"
    request_path = tmp_path / "request.json"
    request_path.write_text(
        json.dumps(
            {
                "operation": "analyze",
                "jobs": [
                    {
                        "region": "Bottom",
                        "config_path": str(tmp_path / "config.yaml"),
                        "shuffle": 7,
                        "trainingsetindex": 1,
                        "engine_override": engine_override,
                        "video_paths": [str(video)],
                        "analysis_folder": str(analysis_folder),
                    }
                ],
                "result_path": str(result_path),
            }
        ),
        encoding="utf-8",
    )

    def fake_analyze(_config, videos, destfolder, save_as_csv, shuffle, trainingsetindex, engine=None):
        assert save_as_csv is True
        assert (shuffle, trainingsetindex) == (7, 1)
        assert engine == engine_override
        destination = Path(destfolder)
        for source in videos:
            stem = Path(source).stem
            (destination / f"{stem}DLC_fixture.csv").write_text("csv", encoding="utf-8")
            (destination / f"{stem}DLC_fixture.h5").write_bytes(b"h5")

    def fake_create_labeled(_config, videos, destfolder, shuffle, trainingsetindex, pcutoff=None, engine=None):
        assert pcutoff == cutoff
        assert (shuffle, trainingsetindex) == (7, 1)
        assert engine == engine_override
        destination = Path(destfolder)
        for source in videos:
            (destination / f"{Path(source).stem}DLC_fixture_labeled.mp4").write_bytes(b"labeled")

    fake_deeplabcut = SimpleNamespace(
        analyze_videos=fake_analyze, create_labeled_video=fake_create_labeled, Engine=lambda engine: engine
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setitem(sys.modules, "deeplabcut", fake_deeplabcut)
    _run_request(request_path)
    analyzed = json.loads(result_path.read_text(encoding="utf-8"))["results"][0]
    assert len(analyzed["csv_paths"]) == 1
    assert len(analyzed["h5_paths"]) == 1
    assert analyzed["labeled_video_paths"] == []
    assert Path(analyzed["csv_paths"][0]).parent == analysis_folder
    request_path.write_text(
        json.dumps(
            {
                "operation": "create_labeled_videos",
                "jobs": [
                    {
                        "region": "Bottom",
                        "config_path": str(tmp_path / "config.yaml"),
                        "shuffle": 7,
                        "trainingsetindex": 1,
                        "engine_override": engine_override,
                        "video_paths": [str(video)],
                        "analysis_folder": str(analysis_folder),
                        "labeled_videos_folder": str(labeled_folder),
                        "csv_paths": analyzed["csv_paths"],
                        "h5_paths": analyzed["h5_paths"],
                        "pcutoff": cutoff,
                    }
                ],
                "result_path": str(result_path),
            }
        ),
        encoding="utf-8",
    )
    _run_request(request_path)
    labeled = json.loads(result_path.read_text(encoding="utf-8"))["results"][0]
    assert len(labeled["labeled_video_paths"]) == 1
    assert Path(labeled["labeled_video_paths"][0]).parent == labeled_folder
    assert not list(analysis_folder.glob("*_labeled.mp4"))


def test_run_continues_other_videos_and_reopens_at_the_last_checkpoint(tmp_path, monkeypatch, automatic_adapters):
    videos = [tmp_path / "first.mp4", tmp_path / "second.mp4"]
    for video in videos:
        video.write_bytes(b"source video")
    manifest = write_video_settings_manifest(tmp_path / "video.json", ProcessingOptions())
    profile = AutomatedPipelineProfile(
        "resume", "Resume test", manifest, None, {"Full frame": tmp_path / "model"},
        gait_analysis_enabled=False, labeled_video_confidence=0.83,
    )
    root = tmp_path / "runs"
    processed = []
    analyses = []
    rendered = []
    reviews = []

    def process(source, destination, _options, **_kwargs):
        processed.append(source.name)
        output = destination / f"{source.stem}_processed.mp4"
        if processed == ["first.mp4"]:
            output.write_bytes(b"partial")
            raise RuntimeError("recording temporarily unreadable")
        output.write_bytes(b"processed")
        return [SimpleNamespace(crop_region_name=None, output_path=output)]

    def analyze(jobs, output, _progress):
        job, = jobs
        analyses.append(job.video_paths)
        folder = output / "analyzed_videos"
        csvs = tuple(folder / f"{path.stem}DLC_fixture.csv" for path in job.video_paths)
        h5s = tuple(path.with_suffix(".h5") for path in csvs)
        for path in (*csvs, *h5s):
            path.write_bytes(b"coordinates")
        return [DlcAnalysisResult(job.region, job.video_paths, csvs, h5s, ())]

    def label(jobs, results, output, _progress):
        job, = jobs
        result, = results
        assert job.labeled_video_confidence == 0.83
        assert all(path.read_bytes() == b"coordinates" for path in result.h5_paths)
        rendered.append(job.region)
        labels = tuple(output / "labeled_videos" / f"{path.stem}_labeled.mp4" for path in job.video_paths)
        staged_label = windows_filesystem_path(output / "analyzed_videos") / f"{'x' * 200}_labeled.mp4"
        if len(rendered) == 1:
            labels[0].write_bytes(b"partial label")
            staged_label.write_bytes(b"partial label beside coordinates")
            raise RuntimeError("renderer failed")
        assert not labels[0].exists()
        assert not staged_label.exists()
        for path in labels:
            path.write_bytes(b"labeled")
        return [DlcAnalysisResult(job.region, job.video_paths, result.csv_paths, result.h5_paths, labels)]

    def make_run(folder=None):
        return create_automatic_run(
            profile if folder is None else None, videos if folder is None else [], tmp_path, root,
            operations=automatic_adapters.operations, storage=automatic_adapters.storage, resume_folder=folder,
        )

    def execute(run, *, pause_at_labels=False):
        control = AutomaticExecutionControl()

        def review(stage, artifacts):
            reviews.append(stage)
            assert all(item.path.is_file() for item in artifacts.items)
            if stage == AutomatedStage.LABELED_VIDEOS and pause_at_labels:
                control.request_cancel()
            else:
                control.decide_review(AutomaticReviewDecision.APPROVE)

        def ignore(*_args):
            pass

        return execute_automatic_run(run, AutomaticExecutionEvents(ignore, ignore, ignore, ignore, review), control)

    monkeypatch.setattr(automatic_adapters.operations.video, "process_outputs", process)
    monkeypatch.setattr(automatic_adapters.operations, "deeplabcut_analysis", analyze)
    monkeypatch.setattr(automatic_adapters.operations, "labeled_videos", label)
    first_run = make_run()
    with pytest.raises(RuntimeError, match="recording temporarily unreadable"):
        execute(first_run)
    assert processed == ["first.mp4", "second.mp4"]
    folder = first_run.output_folder
    # Resume from run-owned settings, even if the original workflow was removed.
    manifest.unlink()
    with pytest.raises(RuntimeError, match="renderer failed"):
        execute(make_run(folder))
    failed, = list_saved_automatic_runs(root)
    assert (failed.status, failed.stage, failed.message) == ("failed", AutomatedStage.LABELED_VIDEOS, "renderer failed")
    assert failed.output_folder == folder
    assert processed == ["first.mp4", "second.mp4", "first.mp4"]
    assert [path.name for path in analyses[0]] == ["first_processed.mp4", "second_processed.mp4"]

    with pytest.raises(AutomaticRunCancelled):
        execute(make_run(folder), pause_at_labels=True)
    paused, = list_saved_automatic_runs(root)
    assert paused.status == "paused"
    result = execute(make_run(folder))
    assert result.output_folder == folder
    assert len(result.labeled_videos) == 2
    assert len(analyses) == 1
    assert len(rendered) == 2
    assert reviews == [0, 3, 3]
    complete, = list_saved_automatic_runs(root)
    assert complete.status == "complete"
    assert not complete.can_resume


def test_resume_writes_and_reviews_long_stickplot_and_gait_paths(tmp_path, monkeypatch, automatic_adapters, alma_fixtures_dir):
    import shutil

    from dlc_gait_assembly.runway.automatic.review.infrastructure import automatic_review_artifact_reader
    from dlc_gait_assembly.runway.automatic.runs.infrastructure import automatic_run_storage
    from dlc_gait_assembly.runway.manual.gait_analysis.infrastructure import gait_preview_writer, gait_result_writer
    from dlc_gait_assembly.runway.manual.gait_analysis.infrastructure.gait_scientific_runtime_executor import (
        run_alma_gait_analysis_in_process,
    )

    video = tmp_path / ("mouse_" + "recording_segment-" * 3 + "processed.mp4")
    video.touch()
    csv = tmp_path / f"{video.stem}DLC_Resnet50_right (mirror)Sep6shuffle1_snapshot_best-230.csv"
    shutil.copyfile(alma_fixtures_dir / "alma_edge_cases_filtered.csv", windows_filesystem_path(csv))
    h5 = csv.with_suffix(".h5")
    windows_filesystem_path(h5).touch()
    labeled = tmp_path / "labeled.mp4"
    labeled.touch()
    profile = AutomatedPipelineProfile(
        "pilot", "Right side pilot", write_video_settings_manifest(tmp_path / "video.json", ProcessingOptions()),
        None, {"Right": tmp_path / "model"},
        write_analysis_manifest(tmp_path / "gait.json", AlmaSettings(
            input_mode="Single side view", analysis_type="Spontaneous walking", pixels_per_cm=50.0,
            likelihood_threshold=0.0, output_format="alma",
        )),
    )
    automatic_adapters.operations.gait = run_alma_gait_analysis_in_process
    output_root = tmp_path / "runs" / ("x" * 60)
    run = create_automatic_run(profile, [video], tmp_path, output_root, **vars(automatic_adapters))
    run.processed_sources[0] = {"Right": [video]}
    run.dlc_results = [DlcAnalysisResult("Right", (video,), (csv,), (h5,), (labeled,))]
    run.analysis_csvs_by_region = {"Right": [csv]}
    run.completed_stages.update(stage for stage in AutomatedStage if stage < AutomatedStage.STICKPLOT)
    run.approved_reviews.update((AutomatedStage.VIDEO_PROCESSING, AutomatedStage.LABELED_VIDEOS))
    run.save_status("failed", AutomatedStage.STICKPLOT)

    # Route run artifact I/O to a separate folder to emulate paths that need the Win32 prefix on any host.
    filesystem_root = tmp_path / "artifacts"

    def filesystem_path(path):
        if path.is_relative_to(run.output_folder):
            path = filesystem_root / path.relative_to(run.output_folder)
        return windows_filesystem_path(path)

    for module in (gait_preview_writer, gait_result_writer, automatic_review_artifact_reader, automatic_run_storage):
        monkeypatch.setattr(module, "windows_filesystem_path", filesystem_path)
    for folder in (run.stickplots_folder, run.gait_analysis_folder):
        filesystem_path(folder).mkdir(parents=True)
    stickplot = run.stickplots_folder / f"001_{csv.stem}_side_stickplot.svg"
    assert len(str(stickplot)) >= 260
    filesystem_path(stickplot).write_bytes(b"partial stickplot")

    control = AutomaticExecutionControl()
    reader = automatic_review_artifact_reader.AutomaticReviewArtifactReader()
    reviews = []

    def review(stage, artifacts):
        reviews.append(stage)
        item, = artifacts.items
        assert item.path == stickplot
        assert reader.exists(item.path)
        assert b"<svg" in reader.image_bytes(item.path)
        control.decide_review(AutomaticReviewDecision.APPROVE)

    def ignore(*_args):
        pass

    resumed = create_automatic_run(None, [], tmp_path, resume_folder=run.output_folder, **vars(automatic_adapters))
    result = execute_automatic_run(resumed, AutomaticExecutionEvents(ignore, ignore, ignore, ignore, review), control)
    assert reviews == [AutomatedStage.STICKPLOT]
    assert result.stickplots == (stickplot,)
    assert {path.suffix for path in result.analysis_outputs} == {".csv", ".svg"}
    assert all(path.is_relative_to(run.gait_analysis_folder) for path in result.analysis_outputs)
    assert all(filesystem_path(path).is_file() for path in result.analysis_outputs)
    partial, = filesystem_path(run.output_folder).glob(".partial/stickplot_*/04_stickplots/*.svg")
    assert partial.read_bytes() == b"partial stickplot"


def test_retry_restores_raw_coordinates_if_knee_checkpoint_was_interrupted(
    tmp_path, monkeypatch, automatic_adapters
):
    source = tmp_path / "video.mp4"
    source.write_bytes(b"video")
    profile = AutomatedPipelineProfile(
        "knee", "Knee resume", write_video_settings_manifest(tmp_path / "video.json", ProcessingOptions()),
        None, {"Full frame": tmp_path / "model"},
        knee_manifest=write_knee_analysis_manifest(
            tmp_path / "knee.json",
            KneeCorrectionSettings(hip_knee_length_cm=1.5, knee_ankle_length_cm=1.7, pixels_per_cm=42.0),
        ),
        gait_analysis_enabled=False, knee_correction_enabled=True,
    )
    storage = automatic_adapters.storage
    run = create_automatic_run(
        profile, [source], tmp_path, tmp_path / "runs", operations=automatic_adapters.operations, storage=storage,
    )
    processed = run.processed_videos_folder / "video_processed.mp4"
    processed.write_bytes(b"processed")
    csv = run.analyzed_videos_folder / "video_processedDLC_fixture.csv"
    h5 = csv.with_suffix(".h5")
    for path in (csv, h5):
        path.write_bytes(b"original")
    run.processed_sources[0] = {"Full frame": [processed]}
    run.dlc_jobs = run.build_dlc_jobs()
    run.dlc_results = [DlcAnalysisResult("Full frame", (processed,), (csv,), (h5,), ())]
    run.analysis_csvs_by_region = {"Full frame": [csv]}
    run.completed_stages.update((AutomatedStage.VIDEO_PROCESSING, AutomatedStage.DEEPLABCUT_ANALYSIS))
    run.save_status("running", AutomatedStage.DEEPLABCUT_ANALYSIS)

    def correct(pair, folder, _settings):
        assert pair.csv_path.read_bytes() == pair.h5_path.read_bytes() == b"original"
        folder.mkdir(parents=True)
        output_csv = folder / csv.name
        output_h5 = folder / h5.name
        for path in (output_csv, output_h5):
            path.write_bytes(b"corrected")
        return SimpleNamespace(output_csv=output_csv, output_h5=output_h5)

    save_checkpoint = storage.write_checkpoint

    def fail_completion_checkpoint(run):
        if AutomatedStage.KNEE_CORRECTION in run.completed_stages:
            raise OSError("checkpoint interrupted")
        save_checkpoint(run)

    monkeypatch.setattr(automatic_adapters.operations.knee, "correct_pair", correct)
    monkeypatch.setattr(storage, "write_checkpoint", fail_completion_checkpoint)
    with pytest.raises(OSError, match="checkpoint interrupted"):
        run.run_stage(AutomatedStage.KNEE_CORRECTION)
    assert h5.read_bytes() == b"corrected"
    monkeypatch.setattr(storage, "write_checkpoint", save_checkpoint)
    resumed = create_automatic_run(
        None, [], tmp_path, operations=automatic_adapters.operations, storage=storage,
        resume_folder=run.output_folder,
    )
    resumed.run_stage(AutomatedStage.KNEE_CORRECTION)
    assert h5.read_bytes() == b"corrected"
    assert not (resumed.knee_correction_folder / "work").exists()


def test_deeplabcut_project_validation_accepts_snapshot_selection(tmp_path):
    project = tmp_path / "model"
    train = project / "dlc-models-pytorch" / "iteration-0" / "fixtureJan1-trainset95shuffle7" / "train"
    train.mkdir(parents=True)
    config = project / "config.yaml"
    config.write_text("Task: fixture\ndate: Jan1\niteration: 0\nTrainingFraction: [0.95]\n", encoding="utf-8")
    (train / "pytorch_config.yaml").write_text("model: fixture\n", encoding="utf-8")
    snapshot = train / "snapshot-10.pt"
    snapshot.write_text("weights", encoding="utf-8")
    metadata = project / "training-datasets" / "iteration-0" / "UnaugmentedDataSet_fixtureJan1" / "metadata.yaml"
    metadata.parent.mkdir(parents=True)
    metadata.write_text(
        "shuffles:\n  fixtureJan1-trainset95shuffle7:\n    train_fraction: 0.95\n    index: 7\n    engine: pytorch\n",
        encoding="utf-8",
    )
    assert validate_deeplabcut_project(snapshot) == config
    assert select_deeplabcut_model(snapshot).shuffle == 7


def test_deeplabcut_project_validation_rejects_config_without_trained_model(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("Task: fixture\n", encoding="utf-8")
    try:
        validate_deeplabcut_project(config)
    except FileNotFoundError as exc:
        assert "no complete trained model" in str(exc).casefold()
    else:
        raise AssertionError("Expected an incomplete DeepLabCut project to be rejected")


def test_deeplabcut_project_validation_rejects_incomplete_model_with_empty_metadata(tmp_path):
    project = tmp_path / "model"
    train = project / "dlc-models-pytorch" / "iteration-0" / "fixtureJan1-trainset95shuffle1" / "train"
    train.mkdir(parents=True)
    config = project / "config.yaml"
    config.write_text("Task: fixture\ndate: Jan1\niteration: 0\nTrainingFraction: [0.95]\n", encoding="utf-8")
    (train / "pytorch_config.yaml").write_text("model: fixture\n", encoding="utf-8")
    (train / "snapshot-10.pt").write_text("weights", encoding="utf-8")
    metadata = project / "training-datasets" / "iteration-0" / "UnaugmentedDataSet_fixtureJan1" / "metadata.yaml"
    metadata.parent.mkdir(parents=True)
    metadata.write_text("shuffles: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="can be identified for the configured TrainingFraction"):
        validate_deeplabcut_project(project)


@pytest.mark.parametrize("conflict", ["engine", "fraction"])
def test_deeplabcut_project_validation_rejects_ambiguous_recovery(tmp_path, conflict):
    project = tmp_path / "model"
    train = project / "dlc-models-pytorch" / "iteration-0" / "fixtureJan1-trainset95shuffle1" / "train"
    train.mkdir(parents=True)
    config = project / "config.yaml"
    fractions = [0.95, 0.951] if conflict == "fraction" else [0.95]
    config.write_text(f"Task: fixture\ndate: Jan1\niteration: 0\nTrainingFraction: {fractions}\n", encoding="utf-8")
    (train / "pytorch_config.yaml").write_text("model: fixture\n", encoding="utf-8")
    (train / "snapshot-10.pt").write_text("weights", encoding="utf-8")
    test = train.parent / "test"
    test.mkdir()
    (test / "pose_cfg.yaml").write_text("net_type: resnet_50\n", encoding="utf-8")
    if conflict == "engine":
        tensorflow = project / "dlc-models" / "iteration-0" / train.parent.name / "train"
        tensorflow.mkdir(parents=True)
        (tensorflow / "pose_cfg.yaml").write_text("net_type: resnet_50\n", encoding="utf-8")
        (tensorflow / "snapshot-10.index").write_bytes(b"index")
    metadata = project / "training-datasets" / "iteration-0" / "UnaugmentedDataSet_fixtureJan1" / "metadata.yaml"
    metadata.parent.mkdir(parents=True)
    metadata.write_text(
        "shuffles:\n  fixtureJan1-trainset95shuffle2:\n    train_fraction: 0.95\n    index: 2\n    engine: pytorch\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="can be identified for the configured TrainingFraction"):
        validate_deeplabcut_project(project)


def test_deeplabcut_progress_parser_reports_analysis_and_label_rendering():
    analysis_updates = []
    parser = _DlcProgressParser(2, lambda current, total, message: analysis_updates.append((current, total, message)))
    parser.feed("Starting to analyze /videos/first.mp4\n")
    parser.feed(" 50%|#####     | 50/100 [00:01<00:01, 40.0it/s]\r")
    parser.feed("Starting to analyze /videos/second.mp4\n")
    parser.feed("100%|##########| 100/100 [00:02<00:00, 40.0it/s]\r")
    parser.finish()
    label_updates = []
    label_parser = _DlcProgressParser(
        2, lambda current, total, message: label_updates.append((current, total, message)), phase="labels"
    )
    label_parser.feed("Starting to process video: /videos/first.mp4\n")
    label_parser.feed(" 50%|#####     | 50/100 [00:01<00:01, 40.0it/s]\r")
    label_parser.feed("Starting to process video: /videos/second.mp4\n")
    label_parser.finish()
    assert [current for (current, _total, _message) in analysis_updates] == sorted(
        current for (current, _total, _message) in analysis_updates
    )
    assert analysis_updates[-1][0] == analysis_updates[-1][1] == 1000
    assert label_updates[-1][0] == label_updates[-1][1] == 1000
    assert any("Analyzing video 1 of 2: first.mp4" in message for (_, _, message) in analysis_updates)
    assert any("Creating labeled video 1 of 2" in message for (_, _, message) in label_updates)


def test_deeplabcut_progress_parser_combines_detector_and_pose_passes():
    updates = []
    parser = _DlcProgressParser(1, lambda current, total, message: updates.append((current, total, message)))
    parser.feed("Starting to analyze /videos/multianimal.mp4\n")
    parser.feed("Running detector with batch size 8\n")
    parser.feed("100%|##########| 100/100 [00:02<00:00, 40.0it/s]\r")
    detector_value = updates[-1][0]
    parser.feed("Running pose prediction with batch size 8\n")
    parser.feed("  0%|          | 0/100 [00:00<?, ?it/s]\r")
    parser.feed("100%|##########| 100/100 [00:02<00:00, 40.0it/s]\r")
    values = [current for (current, _total, _message) in updates]
    assert values == sorted(values)
    assert detector_value < updates[-1][0] == 1000


def test_three_view_knee_stage_leaves_bottom_coordinates_unchanged(tmp_path, monkeypatch, automatic_adapters):
    dlc_results = []
    for region in ("Left hindlimb", "Right hindlimb", "Bottom view"):
        slug = region.split()[0].lower()
        video = tmp_path / f"mouse_{slug}_processed.mp4"
        csv_path = tmp_path / f"{video.stem}DLC_fixture.csv"
        h5_path = tmp_path / f"{video.stem}DLC_fixture.h5"
        csv_path.write_text(f"raw {region}", encoding="utf-8")
        h5_path.write_bytes(f"raw {region}".encode())
        dlc_results.append(DlcAnalysisResult(region, (video,), (csv_path,), (h5_path,), ()))
    run = AutomatedPipelineRun.__new__(AutomatedPipelineRun)
    run.operations = automatic_adapters.operations
    run.storage = automatic_adapters.storage
    run.profile = SimpleNamespace(knee_manifest=tmp_path / "knee.json")
    run.output_folder = tmp_path / "run"
    run.dlc_results = dlc_results
    run.analysis_csvs_by_region = {}
    corrected_regions = []
    monkeypatch.setattr(automatic_adapters.storage, "knee_settings", lambda _path: object())

    def fake_correct(pair, output_folder, settings):
        corrected_regions.append(Path(output_folder).name)
        output_csv = Path(output_folder) / f"{pair.stem}_knee_corrected.csv"
        output_h5 = Path(output_folder) / f"{pair.stem}_knee_corrected.h5"
        output_csv.parent.mkdir(parents=True, exist_ok=True)
        output_csv.write_text(f"corrected {pair.stem}", encoding="utf-8")
        output_h5.write_bytes(f"corrected {pair.stem}".encode())
        return SimpleNamespace(output_csv=output_csv, output_h5=output_h5)

    monkeypatch.setattr(automatic_adapters.operations.knee, "correct_pair", fake_correct)
    execute_knee_correction(run, None)
    assert len(corrected_regions) == 2
    for result in dlc_results[:2]:
        assert result.csv_paths[0].read_text(encoding="utf-8").startswith("corrected")
        assert result.h5_paths[0].read_bytes().startswith(b"corrected")
    assert run.analysis_csvs_by_region["Bottom view"] == list(dlc_results[2].csv_paths)
    assert dlc_results[2].csv_paths[0].read_text(encoding="utf-8") == "raw Bottom view"
    assert dlc_results[2].h5_paths[0].read_bytes() == b"raw Bottom view"
    assert (run.output_folder / "03_knee_correction" / "correction_manifest.json").is_file()


def test_knee_and_gait_stages_can_be_independently_disabled(tmp_path, monkeypatch, automatic_adapters):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fixture")
    processing_manifest = write_video_settings_manifest(tmp_path / "video.json", ProcessingOptions())
    profile = AutomatedPipelineProfile(
        id="b" * 32,
        name="Selective run",
        processing_manifest=processing_manifest,
        calibration_map=tmp_path / "calibration.json",
        deeplabcut_models={"Full frame": tmp_path / "model"},
        analysis_manifest=tmp_path / "analysis.json",
        knee_manifest=tmp_path / "knee.json",
    )
    run = create_automatic_run(
        profile,
        [video],
        tmp_path,
        tmp_path / "runs",
        enable_knee_correction=False,
        enable_gait_analysis=False,
        operations=automatic_adapters.operations,
        storage=automatic_adapters.storage,
    )
    monkeypatch.setattr(
        automatic_adapters.operations.knee,
        "correct_pair",
        lambda _callback: (_ for _ in ()).throw(AssertionError("knee stage ran")),
    )
    monkeypatch.setattr(
        automatic_adapters.operations, "gait", lambda _callback: (_ for _ in ()).throw(AssertionError("gait stage ran"))
    )
    messages = []
    run.run_stage(2, lambda current, total, message: messages.append(message))
    run.run_stage(4, lambda current, total, message: messages.append(message))
    assert run.stage_enabled(2) is False
    assert run.stage_enabled(4) is False
    assert messages == [
        "Knee correction disabled for this run; skipped",
        "Gait analysis disabled for this run; skipped",
    ]


def test_profile_without_analysis_assets_skips_stickplot_and_gait_stages(tmp_path, automatic_adapters):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fixture")
    processing_manifest = write_video_settings_manifest(tmp_path / "video.json", ProcessingOptions())
    profile = AutomatedPipelineProfile(
        id="c" * 32,
        name="Tracking only",
        processing_manifest=processing_manifest,
        calibration_map=None,
        deeplabcut_models={"Full frame": tmp_path / "model"},
        gait_analysis_enabled=False,
        knee_correction_enabled=False,
    )
    run = create_automatic_run(
        profile,
        [video],
        tmp_path,
        tmp_path / "runs",
        operations=automatic_adapters.operations,
        storage=automatic_adapters.storage,
    )
    assert run.stage_enabled(3) is True
    assert run.stage_enabled(4) is False
    assert run.stage_enabled(5) is False
    assert run.stage_skip_reason(4) == "Gait analysis excluded from this profile"


def test_pipeline_run_rejects_incomplete_inputs_before_creating_outputs(tmp_path, automatic_adapters):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fixture")
    incomplete = AutomatedPipelineProfile(
        id="d" * 32,
        name="Incomplete",
        processing_manifest=None,
        calibration_map=None,
        deeplabcut_models={},
        gait_analysis_enabled=False,
    )
    with pytest.raises(ValueError, match="Configure and save video settings"):
        create_automatic_run(
            incomplete,
            [video],
            tmp_path,
            tmp_path / "runs",
            operations=automatic_adapters.operations,
            storage=automatic_adapters.storage,
        )
    stale = AutomatedPipelineProfile(
        id="0" * 32,
        name="Stale manifest",
        processing_manifest=tmp_path / "missing-video.json",
        calibration_map=None,
        deeplabcut_models={},
        gait_analysis_enabled=False,
    )
    with pytest.raises(FileNotFoundError, match="Saved video settings no longer exist"):
        create_automatic_run(
            stale,
            [video],
            tmp_path,
            tmp_path / "runs",
            operations=automatic_adapters.operations,
            storage=automatic_adapters.storage,
        )
    profile = AutomatedPipelineProfile(
        id="e" * 32,
        name="Duplicate sources",
        processing_manifest=tmp_path / "video.json",
        calibration_map=None,
        deeplabcut_models={"Full frame": tmp_path / "model"},
        gait_analysis_enabled=False,
    )
    with pytest.raises(ValueError, match="only be added"):
        create_automatic_run(
            profile,
            [video, video],
            tmp_path,
            tmp_path / "runs",
            operations=automatic_adapters.operations,
            storage=automatic_adapters.storage,
        )
    assert not (tmp_path / "runs").exists()


def test_pipeline_run_rejects_out_of_order_and_repeated_stages(tmp_path, automatic_adapters):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fixture")
    manifest = write_video_settings_manifest(tmp_path / "video.json", ProcessingOptions())
    profile = AutomatedPipelineProfile(
        id="f" * 32,
        name="Stage ordering",
        processing_manifest=manifest,
        calibration_map=None,
        deeplabcut_models={"Full frame": tmp_path / "model"},
        gait_analysis_enabled=False,
    )
    run = create_automatic_run(
        profile,
        [video],
        tmp_path,
        tmp_path / "runs",
        operations=automatic_adapters.operations,
        storage=automatic_adapters.storage,
    )
    with pytest.raises(RuntimeError, match="Video Processing before Deeplabcut Analysis"):
        run.run_stage(1)
    run._completed_stages.add(AutomatedStage.VIDEO_PROCESSING)
    with pytest.raises(RuntimeError, match="already run"):
        run.run_stage(0)


def test_pipeline_rejects_deeplabcut_results_for_the_wrong_region(tmp_path, monkeypatch, automatic_adapters):
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fixture")
    manifest = write_video_settings_manifest(tmp_path / "video.json", ProcessingOptions())
    profile = AutomatedPipelineProfile(
        id="1" * 32,
        name="DLC validation",
        processing_manifest=manifest,
        calibration_map=None,
        deeplabcut_models={"Full frame": tmp_path / "model"},
        gait_analysis_enabled=False,
    )
    run = create_automatic_run(
        profile,
        [video],
        tmp_path,
        tmp_path / "runs",
        operations=automatic_adapters.operations,
        storage=automatic_adapters.storage,
    )
    processed = tmp_path / "source_processed.mp4"
    processed.write_bytes(b"video")
    run.processed_sources = {0: {"Full frame": [processed]}}
    monkeypatch.setattr(
        automatic_adapters.operations,
        "deeplabcut_analysis",
        lambda *_args, **_kwargs: [DlcAnalysisResult("Wrong view", (processed,), (), (), ())],
    )
    with pytest.raises(RuntimeError, match="do not match the configured regions"):
        execute_deeplabcut_analysis(run, None)


def test_multiview_csvs_follow_processed_video_order_instead_of_filename_sort(tmp_path, automatic_adapters):
    run = AutomatedPipelineRun.__new__(AutomatedPipelineRun)
    run.operations = automatic_adapters.operations
    run.storage = automatic_adapters.storage
    run.analysis_csvs_by_region = {}
    run.dlc_jobs = []
    for region in ("Left view", "Right view", "Bottom view"):
        slug = region.split()[0]
        videos = (tmp_path / f"zeta_processed_{slug}.mp4", tmp_path / f"alpha_processed_{slug}.mp4")
        csvs = []
        for video in reversed(videos):
            csv_path = tmp_path / f"{video.stem}DLC_fixture.csv"
            csv_path.write_text("coordinates", encoding="utf-8")
            csvs.append(csv_path)
        run.dlc_jobs.append(DlcAnalysisJob(region, tmp_path / "model", videos))
        run.analysis_csvs_by_region[region] = csvs
    inputs = run._alma_inputs("Multi side view")
    assert [item.name for item in inputs] == ["zeta_processed_Left", "alpha_processed_Left"]
    assert inputs[0].left_csv.name.startswith("zeta_processed_Left")
    assert inputs[0].right_csv.name.startswith("zeta_processed_Right")
    assert inputs[0].bottom_csv.name.startswith("zeta_processed_Bottom")


def test_knee_correction_preparation_failure_leaves_all_coordinates_unchanged(
    tmp_path, monkeypatch, automatic_adapters
):
    videos = (tmp_path / "first_processed.mp4", tmp_path / "second_processed.mp4")
    csvs = tuple(tmp_path / f"{video.stem}DLC_fixture.csv" for video in videos)
    h5s = tuple(tmp_path / f"{video.stem}DLC_fixture.h5" for video in videos)
    for index, (csv_path, h5_path) in enumerate(zip(csvs, h5s, strict=True), start=1):
        csv_path.write_text(f"original csv {index}", encoding="utf-8")
        h5_path.write_bytes(f"original h5 {index}".encode())
    run = AutomatedPipelineRun.__new__(AutomatedPipelineRun)
    run.operations = automatic_adapters.operations
    run.storage = automatic_adapters.storage
    run.profile = SimpleNamespace(knee_manifest=tmp_path / "knee.json")
    run.output_folder = tmp_path / "run"
    run.knee_correction_folder = run.output_folder / "03_knee_correction"
    run.dlc_results = [DlcAnalysisResult("Side view", videos, csvs, h5s, ())]
    run.analysis_csvs_by_region = {"Side view": list(csvs)}
    monkeypatch.setattr(automatic_adapters.storage, "knee_settings", lambda _path: object())
    calls = 0

    def fail_second_pair(pair, output_folder, _settings):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("simulated correction failure")
        output_folder.mkdir(parents=True, exist_ok=True)
        output_csv = output_folder / f"{pair.stem}.csv"
        output_h5 = output_folder / f"{pair.stem}.h5"
        output_csv.write_text("corrected csv", encoding="utf-8")
        output_h5.write_bytes(b"corrected h5")
        return SimpleNamespace(output_csv=output_csv, output_h5=output_h5)

    monkeypatch.setattr(automatic_adapters.operations.knee, "correct_pair", fail_second_pair)
    with pytest.raises(RuntimeError, match="simulated correction failure"):
        execute_knee_correction(run, None)
    assert [path.read_text(encoding="utf-8") for path in csvs] == ["original csv 1", "original csv 2"]
    assert [path.read_bytes() for path in h5s] == [b"original h5 1", b"original h5 2"]
    assert not (run.knee_correction_folder / "work").exists()
    assert not (run.knee_correction_folder / "correction_manifest.json").exists()


@pytest.fixture
def automatic_adapters():
    from dlc_gait_assembly.runway.manual.gait_analysis.infrastructure.gait_preview_writer import (
        write_gait_stickplot_previews,
    )

    return SimpleNamespace(
        operations=SimpleNamespace(
            video=create_video_processing_use_cases(),
            knee=create_knee_correction_use_cases(),
            gait=run_alma_gait_analysis,
            stickplots=write_gait_stickplot_previews,
            deeplabcut_analysis=create_deeplabcut_analysis().analyze,
            labeled_videos=create_deeplabcut_analysis().create_labeled_videos,
        ),
        storage=AutomaticRunStorage(),
    )


from dlc_gait_assembly.app.app_bootstrap import create_deeplabcut_analysis


@pytest.mark.parametrize(
    "review_at,fine_tune,fail_first_training,fail_first_save",
    [
        (AutomatedStage.LABELED_VIDEOS, False, False, False),
        (AutomatedStage.LABELED_VIDEOS, False, False, True),
        (AutomatedStage.STICKPLOT, False, False, False),
        (AutomatedStage.STICKPLOT, True, False, False),
        (AutomatedStage.STICKPLOT, True, True, False),
    ],
)
def test_label_correction_replays_the_right_batch_stages(
    tmp_path, monkeypatch, automatic_adapters, review_at, fine_tune, fail_first_training, fail_first_save
):
    from dataclasses import replace

    import pandas as pd

    from dlc_gait_assembly.runway.automatic.review.business.automatic_label_correction import LabelCorrection, LabelEdit
    from dlc_gait_assembly.runway.automatic.review.infrastructure.automatic_label_artifacts import load_label_artifacts
    from dlc_gait_assembly.shared.infrastructure.coordinate_csv_codec import read_dlc_csv
    from dlc_gait_assembly.shared.infrastructure.coordinate_h5_codec import read_dlc_h5

    videos = [tmp_path / "mouse1.mp4", tmp_path / "mouse2.mp4"]
    for video in videos:
        video.touch()
    model = tmp_path / "config.yaml"
    model.write_text("Task: demo\ncropping: false\n")
    tuned = tmp_path / "config.gait-refinement-test.yaml"
    tuned.write_text(model.read_text())
    processing = write_video_settings_manifest(tmp_path / "video.json", ProcessingOptions())
    gait = write_analysis_manifest(tmp_path / "gait.json", AlmaSettings(input_mode="Single side view"))
    profile = AutomatedPipelineProfile(
        "test", "Corrections", processing, None, {"Full frame": model}, gait, fine_tune_epochs=4
    )
    columns = pd.MultiIndex.from_product(
        [["DLC_fixture"], ["hip", "knee", "ankle"], ["x", "y", "likelihood"]],
        names=["scorer", "bodyparts", "coords"],
    )
    predictions = pd.DataFrame([[5, 10, 0.9, 15, 10, 0.14, 25, 10, 0.95]], columns=columns)
    calls = {"process": [], "analyze": [], "label": [], "plot": [], "train": [], "save": []}
    label_folder = tmp_path / "labeled-data" / "corrected-recording"

    def process(source, output_folder, options, **kwargs):
        calls["process"].append(source)
        output = output_folder / f"{source.stem}_processed.mp4"
        output.touch()
        return [SimpleNamespace(crop_region_name=None, output_path=output)]

    def analyze(jobs, output_folder, progress):
        job, = jobs
        calls["analyze"].append((job.model_path, job.video_paths))
        csvs = []
        h5s = []
        for path in job.video_paths:
            csv = output_folder / "analyzed_videos" / f"{path.stem}DLC_fixture.csv"
            h5 = csv.with_suffix(".h5")
            predictions.to_csv(csv)
            predictions.to_hdf(h5, key="df_with_missing")
            csvs.append(csv)
            h5s.append(h5)
        return [DlcAnalysisResult(job.region, job.video_paths, tuple(csvs), tuple(h5s), ())]

    def label(jobs, results, output_folder, progress):
        result, = results
        calls["label"].append(read_dlc_h5(result.h5_paths[0])[0].iloc[0].tolist())
        outputs = tuple(output_folder / "labeled_videos" / f"{csv.stem}_labeled.mp4" for csv in result.csv_paths)
        for path in outputs:
            path.touch()
        return [replace(result, labeled_video_paths=outputs)]

    def plot(inputs, output_folder, settings, progress):
        calls["plot"].append(inputs)
        results = []
        for item in inputs:
            preview = output_folder / f"{item.stem}.svg"
            preview.write_text("<svg/>")
            results.append(AlmaRunResult(item, (preview,)))
        return results

    def train(sources, edits, epochs, revision, progress):
        calls["train"].append((sources, edits, epochs, revision))
        if fail_first_training and len(calls["train"]) == 1:
            raise RuntimeError("Temporary training failure")
        return {"Full frame": tuned}

    def save_project_labels(sources, edits, progress):
        calls["save"].append(edits)
        assert len(sources) == 2
        if progress is not None:
            assert not calls["train"]
        if fail_first_save and len(calls["save"]) == 1:
            raise PermissionError("Source project is read-only")
        return (label_folder,)

    monkeypatch.setattr(automatic_adapters.operations.video, "process_outputs", process)
    for name, operation in {"deeplabcut_analysis": analyze, "labeled_videos": label, "stickplots": plot,
                            "fine_tune": train, "save_project_labels": save_project_labels, "gait": plot}.items():
        monkeypatch.setattr(automatic_adapters.operations, name, operation, raising=False)

    def make_run(folder=None):
        return create_automatic_run(
            profile if folder is None else None, videos, tmp_path, tmp_path / "runs",
            operations=automatic_adapters.operations, storage=automatic_adapters.storage, resume_folder=folder,
        )

    run = make_run()
    control = AutomaticExecutionControl()
    edits = ()
    resumed_draft = False
    paused_after_application = False

    def review(stage, request):
        nonlocal edits, paused_after_application
        if request.label_error:
            assert request.label_error == "Temporary training failure"
            assert request.label_draft == calls["train"][0][1]
            control.decide_review(
                AutomaticReviewDecision.CORRECT_LABELS, LabelCorrection(request.label_draft, True)
            )
        elif request.project_label_error:
            assert request.project_label_error == "Source project is read-only"
            assert request.label_draft == edits
            assert not request.project_label_folders
            if resumed_draft:
                control.decide_review(AutomaticReviewDecision.CORRECT_LABELS, LabelCorrection(edits, False))
            else:
                control.request_cancel()
        elif stage == review_at and not edits:
            first, second = request.label_sources
            assert first.video != second.video
            assert request.fine_tune_epochs == 4
            edits = (
                LabelEdit(first.region, first.video, 0, ("knee",), (18.0, 12.0)),
                LabelEdit(first.region, first.video, 0, ("ankle",), None),
            )
            control.decide_review(AutomaticReviewDecision.CORRECT_LABELS, LabelCorrection(edits, False))
        elif request.label_draft:
            assert stage == review_at and request.label_draft == edits
            assert request.project_label_folders == (label_folder,)
            assert run.status == "review" and not run.label_edits
            assert len(calls["analyze"]) == len(calls["label"]) == 1
            assert len(calls["plot"]) == int(review_at == AutomatedStage.STICKPLOT)
            assert not calls["train"]
            assert read_dlc_h5(request.label_sources[0].h5)[0].iloc[0, 3] == 15.0
            if not resumed_draft:
                control.request_cancel()
            elif fine_tune:
                control.decide_review(AutomaticReviewDecision.CORRECT_LABELS, LabelCorrection(request.label_draft, True))
            else:
                control.decide_review(AutomaticReviewDecision.APPROVE)
        elif stage == AutomatedStage.LABELED_VIDEOS and run.label_edits and not paused_after_application:
            paused_after_application = True
            control.request_cancel()
        else:
            control.decide_review(AutomaticReviewDecision.APPROVE)

    def quiet(*_):
        pass
    events = AutomaticExecutionEvents(quiet, quiet, quiet, quiet, review)
    with pytest.raises(AutomaticRunCancelled):
        execute_automatic_run(run, events, control)
    assert not paused_after_application
    run = make_run(run.output_folder)
    assert run.pending_label_edits == edits
    saved_run, = list_saved_automatic_runs(tmp_path / "runs")
    assert saved_run.corrected_frames == 1
    if not fail_first_save:
        assert saved_run.project_label_folders == (label_folder,)
    resumed_draft = True
    control = AutomaticExecutionControl()
    with pytest.raises(AutomaticRunCancelled):
        execute_automatic_run(run, events, control)
    assert paused_after_application
    assert calls["save"] == [edits] * (1 + int(fail_first_save))

    assert len(calls["process"]) == 2
    assert len(calls["analyze"]) == int(fine_tune) + 1
    assert len(calls["label"]) == 2
    if fine_tune:
        assert calls["analyze"][-1] == (tuned, calls["analyze"][0][1])
        assert calls["train"][0][2] == 4
        assert len(calls["train"]) == 1 + int(fail_first_training)
        assert calls["train"][0][3] == calls["train"][-1][3]
    else:
        assert not calls["train"]
    assert calls["label"][-1][3:6] == [18.0, 12.0, 1.0]
    assert pd.isna(calls["label"][-1][6])

    run = make_run(run.output_folder)
    assert not run.pending_label_edits
    first, second = run.label_sources()
    edited, raw, _ = load_label_artifacts(first)
    pd.testing.assert_frame_equal(read_dlc_csv(first.csv), edited)
    assert edited.iloc[0, 3] == 18.0 and raw.iloc[0, 3] == 15.0
    assert load_label_artifacts(second)[0].iloc[0, 3] == 15.0
    control = AutomaticExecutionControl()
    result = execute_automatic_run(run, events, control)
    assert len(result.stickplots) == 2
    assert len(calls["label"]) == 2
    completed, = list_saved_automatic_runs(tmp_path / "runs")
    assert not completed.can_resume and completed.corrected_frames == 1
    training_count = len(calls["train"])
    assert export_run_labels(completed.output_folder, save_project_labels) == (label_folder,)
    assert len(calls["train"]) == training_count
    assert calls["save"][-1] == edits
