from __future__ import annotations
from dlc_gait_assembly.app.app_bootstrap import create_automatic_workspace
import os
from pathlib import Path, PureWindowsPath
import json
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QPushButton
from dlc_gait_assembly.shared.client.qt_circular_progress import CircularProgressIndicator
from dlc_gait_assembly.shared.infrastructure.windows_filesystem_paths import windows_filesystem_path
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_project_reader import (
    select_deeplabcut_model,
    validate_deeplabcut_project,
)
from dlc_gait_assembly.runway.manual.gait_analysis.infrastructure.gait_settings_manifest_store import (
    write_analysis_manifest,
)
from dlc_gait_assembly.runway.manual.knee_correction.infrastructure.knee_settings_manifest_store import (
    write_knee_analysis_manifest,
)
from dlc_gait_assembly.runway.automatic.profiles.infrastructure.automatic_profile_repository import (
    AutomatedProfileStore,
)
from dlc_gait_assembly.runway.automatic.profiles.infrastructure.automatic_profile_asset_store import (
    regions_from_processing_manifest,
)
from dlc_gait_assembly.runway.manual.knee_correction.business.knee_correction_contracts import KneeCorrectionSettings
from dlc_gait_assembly.runway.manual.gait_analysis.business.alma.alma_analysis_settings import AlmaSettings


def _profile_sources(tmp_path: Path, suffix: str = "", *, task: str = "fixture") -> dict:
    calibration = tmp_path / f"conversion_factor_map{suffix}.json"
    calibration.write_text(f'''{{"calibration": "{suffix or "first"}"}}''', encoding="utf-8")
    models = {}
    project_name = f"{task}Jan1"
    for region in ("Front", "Rear"):
        shuffle = 1 if region == "Front" else 7
        shuffle_name = f"{project_name}-trainset95shuffle{shuffle}"
        model = tmp_path / f"model_{region.lower()}{suffix}"
        model.mkdir()
        (model / "config.yaml").write_text(
            f"Task: {json.dumps(task)}\ndate: Jan1\niteration: 0\nTrainingFraction: [0.95]\n", encoding="utf-8"
        )
        train_folder = model / "dlc-models-pytorch" / "iteration-0" / shuffle_name / "train"
        train_folder.mkdir(parents=True)
        (train_folder / "pytorch_config.yaml").write_text("model: fixture\n", encoding="utf-8")
        (train_folder / "snapshot-1.pt").write_text(f"weights-{region.lower()}-{suffix or 'first'}", encoding="utf-8")
        metadata_folder = model / "training-datasets" / "iteration-0" / f"UnaugmentedDataSet_{project_name}"
        metadata_folder.mkdir(parents=True)
        (metadata_folder / "metadata.yaml").write_text(
            f"shuffles:\n  {shuffle_name}:\n    train_fraction: 0.95\n    index: {shuffle}\n    engine: pytorch\n",
            encoding="utf-8",
        )
        videos_folder = model / "videos"
        videos_folder.mkdir()
        (videos_folder / "training.mp4").write_text("not packaged", encoding="utf-8")
        models[region] = model
    manifest = tmp_path / f"processing_manifest{suffix}.json"
    manifest.write_text(
        json.dumps({"operations": {"crop_regions": [{"name": "Front", "rect": {}}, {"name": "Rear", "rect": {}}]}}),
        encoding="utf-8",
    )
    analysis_manifest = write_analysis_manifest(
        tmp_path / f"analysis_manifest{suffix}.json", AlmaSettings(frame_rate=240.0)
    )
    knee_manifest = write_knee_analysis_manifest(
        tmp_path / f"knee_analysis_manifest{suffix}.json",
        KneeCorrectionSettings(hip_knee_length_cm=1.5, knee_ankle_length_cm=1.7, pixels_per_cm=42.0),
    )
    return {
        "analysis_manifest": analysis_manifest,
        "calibration_map": calibration,
        "deeplabcut_models": models,
        "knee_manifest": knee_manifest,
        "processing_manifest": manifest,
    }


def _save(store: AutomatedProfileStore, name: str, sources: dict, profile_id: str | None = None):
    return store.save(
        name,
        sources["processing_manifest"],
        sources["calibration_map"],
        sources["deeplabcut_models"],
        profile_id,
        analysis_manifest=sources["analysis_manifest"],
        knee_manifest=sources["knee_manifest"],
    )


def test_profile_store_copies_replaces_and_deletes_owned_assets(tmp_path):
    store = AutomatedProfileStore(tmp_path / "profiles")
    first_sources = _profile_sources(tmp_path)
    profile = _save(store, "Mouse treadmill", first_sources)
    assert profile.name == "Mouse treadmill"
    assert profile.calibration_map.read_text(encoding="utf-8") == '{"calibration": "first"}'
    stored_weights = next(profile.deeplabcut_models["Front"].rglob("snapshot-1.pt"))
    assert stored_weights.read_text(encoding="utf-8") == "weights-front-first"
    assert next(profile.deeplabcut_models["Front"].rglob("metadata.yaml")).is_file()
    assert not (profile.deeplabcut_models["Front"] / "videos").exists()
    assert set(profile.deeplabcut_models) == {"Front", "Rear"}
    assert profile.processing_manifest.name == "processing_manifest.json"
    assert profile.analysis_manifest is not None
    assert profile.analysis_manifest.name == "analysis_manifest.json"
    assert profile.knee_manifest is not None
    assert profile.knee_manifest.name == "knee_analysis_manifest.json"
    assert first_sources["calibration_map"].exists()
    assert all(path.exists() for path in first_sources["deeplabcut_models"].values())
    assert [saved.id for saved in store.list_profiles()] == [profile.id]
    replacement_sources = _profile_sources(tmp_path, "_new")
    replacement = _save(store, "Mouse treadmill updated", replacement_sources, profile.id)
    assert replacement.id == profile.id
    assert replacement.name == "Mouse treadmill updated"
    assert replacement.calibration_map.read_text(encoding="utf-8") == '{"calibration": "_new"}'
    assert not profile.calibration_map.exists()
    store.delete(profile.id)
    assert store.list_profiles() == []


@pytest.mark.parametrize("task", ["fixture", "singlevideo double "])
def test_profile_store_packages_complete_project_when_config_file_is_selected(tmp_path, task):
    store = AutomatedProfileStore(tmp_path / "profiles")
    sources = _profile_sources(tmp_path, task=task)
    sources["deeplabcut_models"] = {
        region: model / "config.yaml" for (region, model) in sources["deeplabcut_models"].items()
    }
    profile = _save(store, "Config selections", sources)
    for stored_project in profile.deeplabcut_models.values():
        assert validate_deeplabcut_project(stored_project) == stored_project / "config.yaml"
        assert next(stored_project.rglob("pytorch_config.yaml")).is_file()
        assert next(stored_project.rglob("snapshot-1.pt")).is_file()
        assert next(stored_project.rglob("metadata.yaml")).is_file()


@pytest.mark.parametrize("metadata_text", [
    None,
    "shuffles: {}\n",
    "shuffles: [",
    "shuffles:\n  obsolete:\n    train_fraction: 0.8\n    index: 2\n    engine: pytorch\n",
    "shuffles:\n  fixtureJan1-trainset95shuffle1:\n    train_fraction: '0.95'\n    index: 1\n    engine: pytorch\n",
])
def test_profile_store_recovers_pytorch_shuffle_from_files(tmp_path, metadata_text):
    store = AutomatedProfileStore(tmp_path / "profiles")
    sources = _profile_sources(tmp_path)
    model = sources["deeplabcut_models"]["Front"]
    metadata = next(model.rglob("metadata.yaml"))
    if metadata_text is None:
        metadata.unlink()
    else:
        metadata.write_text(metadata_text, encoding="utf-8")
    pose = next(model.rglob("pytorch_config.yaml")).parent.parent / "test" / "pose_cfg.yaml"
    pose.parent.mkdir()
    pose.write_text("net_type: resnet_50\n", encoding="utf-8")

    profile = _save(store, "Recovered shuffle", sources)
    stored = profile.deeplabcut_models["Front"]
    selected = select_deeplabcut_model(stored, 1)
    assert selected.training_identity == (0, 0.95, 1)
    assert selected.engine_override == "pytorch"
    assert select_deeplabcut_model(profile.deeplabcut_models["Rear"]).engine_override is None
    for path in (metadata, stored / metadata.relative_to(model)):
        assert (path.read_text(encoding="utf-8") if path.is_file() else None) == metadata_text


def test_workflow_folder_can_move_to_another_profile_store(tmp_path):
    store = AutomatedProfileStore(tmp_path / "profiles")
    profile = _save(store, "Move this project", _profile_sources(tmp_path))
    folder = store.profile_folder(profile.id)
    other_store = AutomatedProfileStore(tmp_path / "Other workspace" / "profiles")
    other_store.root.mkdir(parents=True)
    moved = folder.rename(other_store.root / folder.name)

    with pytest.raises(FileNotFoundError, match="saved project folder is missing"):
        store.profile_folder(profile.id)
    assert other_store.profile_folder(profile.id) == moved
    reopened = other_store.load(profile.id)
    assert reopened.name == profile.name
    for asset in (reopened.processing_manifest, reopened.calibration_map, reopened.analysis_manifest, reopened.knee_manifest):
        assert moved in asset.parents and asset.is_file()
    for model in reopened.deeplabcut_models.values():
        assert moved in model.parents
        assert validate_deeplabcut_project(model).is_file()


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (r"C:\gait\models", r"\\?\C:\gait\models"),
        (r"\\server\share\models", r"\\?\UNC\server\share\models"),
        (r"\\?\C:\gait\models", r"\\?\C:\gait\models"),
    ],
)
def test_windows_model_filesystem_path(path, expected):
    assert windows_filesystem_path(PureWindowsPath(path)) == PureWindowsPath(expected)


def test_profile_store_copies_and_removes_long_deeplabcut_model_paths(tmp_path):
    store = AutomatedProfileStore(tmp_path / "profiles")
    sources = _profile_sources(tmp_path)
    model = sources["deeplabcut_models"]["Front"]
    snapshot = next(model.rglob("snapshot-1.pt"))
    long_snapshot = snapshot.with_name(f"snapshot-{'1' * 135}.pt")
    windows_filesystem_path(snapshot).rename(windows_filesystem_path(long_snapshot))
    profile = None
    try:
        profile = _save(store, "Long model paths", sources)
        stored_model = profile.deeplabcut_models["Front"]
        stored_snapshot = stored_model / long_snapshot.relative_to(model)
        assert len(str(stored_snapshot)) >= 260
        assert windows_filesystem_path(stored_snapshot).read_text(encoding="utf-8") == "weights-front-first"
        assert validate_deeplabcut_project(stored_model) == stored_model / "config.yaml"

        replaced_profile = store.save(
            profile.name,
            profile.processing_manifest,
            profile.calibration_map,
            profile.deeplabcut_models,
            profile_id=profile.id,
            analysis_manifest=profile.analysis_manifest,
            knee_manifest=profile.knee_manifest,
        )
        assert replaced_profile.deeplabcut_models["Front"] == stored_model
        assert windows_filesystem_path(stored_snapshot).is_file()
        assert not list(store.root.glob(".*.backup"))
    finally:
        windows_filesystem_path(long_snapshot).unlink(missing_ok=True)
        if profile is not None:
            store.delete(profile.id)
    assert not store.list_profiles()


def test_profile_store_rejects_duplicate_names(tmp_path):
    store = AutomatedProfileStore(tmp_path / "profiles")
    _save(store, "Treadmill", _profile_sources(tmp_path))
    with pytest.raises(ValueError, match="already exists"):
        _save(store, "treadmill", _profile_sources(tmp_path, "_other"))


def test_saving_a_profile_reuses_owned_weights_and_save_as_keeps_copies_independent(tmp_path):
    store = AutomatedProfileStore(tmp_path / "profiles")
    profile = _save(store, "Study", _profile_sources(tmp_path))
    original_weight = next(profile.deeplabcut_models["Front"].rglob("snapshot-*.pt"))
    inode = original_weight.stat().st_ino
    saved = store.save(profile.name, profile.processing_manifest, profile.calibration_map,
        profile.deeplabcut_models, profile_id=profile.id, analysis_manifest=profile.analysis_manifest)
    saved_weight = next(saved.deeplabcut_models["Front"].rglob("snapshot-*.pt"))
    assert saved_weight.stat().st_ino == inode
    copied = store.save("Study copy", saved.processing_manifest, saved.calibration_map,
        saved.deeplabcut_models, analysis_manifest=saved.analysis_manifest)
    copied_weight = next(copied.deeplabcut_models["Front"].rglob("snapshot-*.pt"))
    assert copied_weight.stat().st_ino != inode
    copied_weight.write_text("different weights")
    assert saved_weight.read_text() == "weights-front-first"


def test_profile_store_rolls_back_failed_transactional_replacement(tmp_path, monkeypatch):
    store = AutomatedProfileStore(tmp_path / "profiles")
    original = _save(store, "Original profile", _profile_sources(tmp_path))
    original_rename = Path.rename

    def fail_staging_install(path: Path, target: Path):
        if path.name.endswith(".staging"):
            raise OSError("simulated install failure")
        return original_rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_staging_install)
    with pytest.raises(OSError, match="simulated install failure"):
        _save(store, "Replacement profile", _profile_sources(tmp_path, "_replacement"), original.id)
    restored = store.load(original.id)
    assert restored.name == "Original profile"
    assert restored.calibration_map.read_text(encoding="utf-8") == '{"calibration": "first"}'
    assert not list(store.root.glob(".*.staging"))
    assert not list(store.root.glob(".*.backup"))


def test_profile_store_persists_video_and_dlc_only_profile(tmp_path):
    store = AutomatedProfileStore(tmp_path / "profiles")
    sources = _profile_sources(tmp_path)
    profile = store.save(
        "DLC only",
        sources["processing_manifest"],
        None,
        sources["deeplabcut_models"],
        gait_analysis_enabled=False,
        knee_correction_enabled=False,
    )
    reloaded = store.load(profile.id)
    assert reloaded.calibration_map is None
    assert reloaded.analysis_manifest is None
    assert reloaded.knee_manifest is None
    assert reloaded.gait_analysis_enabled is False
    assert reloaded.knee_correction_enabled is False


def test_profile_store_persists_incomplete_manual_settings_snapshot(tmp_path):
    store = AutomatedProfileStore(tmp_path / "profiles")
    calibration = tmp_path / "conversion_factor_map.json"
    calibration.write_text('{"pixels_per_cm": 42}', encoding="utf-8")
    profile = store.save(
        "Partial manual settings",
        None,
        calibration,
        {},
        gait_analysis_enabled=False,
        knee_correction_enabled=False,
        allow_incomplete=True,
    )
    reloaded = store.load(profile.id)
    assert reloaded.processing_manifest is None
    assert reloaded.calibration_map is not None
    assert reloaded.calibration_map.read_text(encoding="utf-8") == '{"pixels_per_cm": 42}'
    assert reloaded.deeplabcut_models == {}


def test_manifest_regions_define_ordered_model_requirements(tmp_path):
    sources = _profile_sources(tmp_path)
    assert regions_from_processing_manifest(sources["processing_manifest"]) == ("Front", "Rear")


def test_view_model_shortcut_saves_exact_region_assignments_with_overrides(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = AutomatedProfileStore(tmp_path / "profiles")
    widget = create_automatic_workspace(store)
    sources = _profile_sources(tmp_path)
    regions = ("Left runway A", "Left runway B", "Right", "Bottom", "Overview")
    manifest = sources["processing_manifest"]
    manifest.write_text(json.dumps({"operations": {"crop_regions": [
        {"name": region, "rect": {}} for region in regions
    ]}}))
    assert widget.profile_assets._set_manifest_source(manifest)
    front = sources["deeplabcut_models"]["Front"]
    rear = sources["deeplabcut_models"]["Rear"]
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(front))
    for button in widget.view_model_buttons.values():
        assert button.isEnabled()
        button.click()
    assert widget.profile_state.model_sources["Overview"] is None
    widget.profile_models._set_model_source("Left runway B", rear)
    widget.profile_models._set_model_source("Overview", rear)
    assert widget.profile_state.model_sources == dict(zip(regions, (front, rear, front, front, rear), strict=True))
    widget.profile_name.setText("View assignments")
    widget.include_gait_analysis_button.setChecked(False)
    widget.profiles._save_profile()
    profile = store.load(widget.profile_state.current_profile_id)
    assert set(profile.deeplabcut_models) == set(regions)
    for region, source in zip(regions, ("front", "rear", "front", "front", "rear"), strict=True):
        weights = next(profile.deeplabcut_models[region].rglob("snapshot-1.pt"))
        assert weights.read_text(encoding="utf-8") == f"weights-{source}-first"
    assert not profile.gait_analysis_enabled
    widget.close()
    app.processEvents()


def test_profile_widget_requires_confirmation_before_replace_or_delete(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = AutomatedProfileStore(tmp_path / "profiles")
    widget = create_automatic_workspace(store)
    first_sources = _profile_sources(tmp_path)
    widget.profile_name.setText("Mouse treadmill")
    assert widget.profile_assets._set_manifest_source(first_sources["processing_manifest"])
    for region, path in first_sources["deeplabcut_models"].items():
        widget.profile_models._set_model_source(region, path)
    widget.profile_state.calibration_source = first_sources["calibration_map"]
    assert widget.profile_assets._set_analysis_manifest_source(first_sources["analysis_manifest"])
    assert widget.profile_assets._set_knee_manifest_source(first_sources["knee_manifest"])
    widget.profile_assets._refresh_paths()
    widget.profiles._save_profile()
    profile_id = widget.profile_state.current_profile_id
    assert profile_id is not None
    replacement_sources = _profile_sources(tmp_path, "_new")
    widget.profile_state.calibration_source = replacement_sources["calibration_map"]
    widget.profile_assets._refresh_paths()
    monkeypatch.setattr(widget.profiles, "_confirm_replace_profile", lambda _name: False)
    widget.profiles._save_profile()
    assert store.load(profile_id).calibration_map.read_text(encoding="utf-8") == '{"calibration": "first"}'
    monkeypatch.setattr(widget.profiles, "_confirm_replace_profile", lambda _name: True)
    widget.profiles._save_profile()
    assert store.load(profile_id).calibration_map.read_text(encoding="utf-8") == '{"calibration": "_new"}'
    monkeypatch.setattr(widget.profiles, "_confirm_delete_profile", lambda _name: False)
    widget.profiles._delete_profile()
    assert store.load(profile_id).name == "Mouse treadmill"
    monkeypatch.setattr(widget.profiles, "_confirm_delete_profile", lambda _name: True)
    widget.profiles._delete_profile()
    assert store.list_profiles() == []
    widget.close()
    app.processEvents()


def test_automation_menu_collects_supported_videos_without_running_pipeline(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = create_automatic_workspace(AutomatedProfileStore(tmp_path / "profiles"))
    first_video = tmp_path / "first.mp4"
    second_video = tmp_path / "second.avi"
    unsupported = tmp_path / "notes.txt"
    for path in (first_video, second_video, unsupported):
        path.write_bytes(b"fixture")
    assert widget.upload_videos_button.isVisibleTo(widget.video_panel)
    widget.queue._add_video_paths([first_video, second_video, unsupported, first_video])
    assert widget.video_list.count() == 2
    assert widget.upload_videos_button.isVisibleTo(widget.video_panel)
    assert widget.video_count_label.text() == "2 videos"
    assert widget.video_hover_card.isHidden()
    assert widget.run_pipeline_button.isEnabled()
    assert "Added 2 video(s)" in widget.automation_console.toPlainText()
    widget.video_list.item(0).setSelected(True)
    widget.queue._remove_selected_videos()
    assert widget.video_list.count() == 1
    widget.queue._clear_videos()
    assert widget.upload_videos_button.isVisibleTo(widget.video_panel)
    widget.close()
    app.processEvents()


def test_large_video_preview_opens_with_seek_slider(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = create_automatic_workspace(AutomatedProfileStore(tmp_path / "profiles"))
    video = (
        next(parent for parent in Path(__file__).resolve().parents if parent.name == "tests")
        / "fixtures"
        / "video"
        / "2019_09_19_RW_DRUGS_23.2099782.20190919151537.mp4"
    )
    widget.queue._add_video_paths([video])
    item = widget.video_list.item(0)
    widget.hover._start_hover_preview(item)
    assert widget._hover_preview_timer.isActive()
    assert not widget.video_hover_card.isHidden()
    assert widget.video_hover_name.text().endswith(".mp4")
    assert "fps" in widget.video_hover_details.text()
    assert not widget.video_hover_preview.pixmap().isNull()
    widget.hover._stop_hover_preview()
    assert not widget._hover_preview_timer.isActive()
    assert widget.video_hover_card.isHidden()
    widget.video_list.itemDoubleClicked.emit(item)
    dialog = widget._large_preview_dialog
    assert dialog is not None
    assert dialog.frame_slider.maximum() > 0
    assert not dialog.preview.pixmap().isNull()
    dialog.frame_slider.setValue(dialog.frame_slider.maximum() // 2)
    assert "/" in dialog.frame_label.text()
    dialog.close()
    widget._pipeline_demo_total_videos = 1
    widget.reviews._populate_pipeline_review_preview(0)
    review_item = widget.pipeline_review_video_list.item(0)
    widget.pipeline_review_video_list.itemDoubleClicked.emit(review_item)
    review_dialog = widget._large_review_dialog
    assert review_dialog is not None
    assert review_dialog.frame_slider.maximum() > 0
    review_dialog.close()
    widget.close()
    app.processEvents()


def test_large_video_preview_coalesces_dragging_and_buffers_nearby_frames(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = create_automatic_workspace(AutomatedProfileStore(tmp_path / "profiles"))
    video = (
        next(parent for parent in Path(__file__).resolve().parents if parent.name == "tests")
        / "fixtures"
        / "video"
        / "2019_09_19_RW_DRUGS_23.2099782.20190919151537.mp4"
    )
    widget.queue._add_video_paths([video])
    widget.video_list.itemDoubleClicked.emit(widget.video_list.item(0))
    dialog = widget._large_preview_dialog
    assert dialog is not None
    target = min(30, dialog.frame_slider.maximum())
    dialog.frame_slider.setSliderDown(True)
    for frame_index in range(1, target + 1):
        dialog.frame_slider.setValue(frame_index)
    QTest.qWait(15)
    assert dialog._seek_timer.isActive()
    assert dialog._pending_frame_index == target
    assert dialog.frame_label.text().startswith("1 / ")
    dialog.frame_slider.setSliderDown(False)
    assert dialog._pending_frame_index is None
    assert dialog.frame_label.text().startswith(f"{target + 1:,} / ")
    QTest.qWait(120)
    next_frame = min(target + 1, dialog.frame_slider.maximum())
    assert target in dialog._frame_cache
    assert next_frame in dialog._frame_cache
    dialog.frame_slider.setValue(next_frame)
    assert dialog._pending_frame_index is None
    assert dialog.frame_label.text().startswith(f"{next_frame + 1:,} / ")
    dialog.close()
    widget.close()
    app.processEvents()


def test_pipeline_progress_replaces_video_queue_while_running(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = create_automatic_workspace(AutomatedProfileStore(tmp_path / "profiles"))
    videos = [tmp_path / "first.mp4", tmp_path / "second.mp4"]
    for video in videos:
        video.write_bytes(b"fixture")
    widget.queue._add_video_paths(videos)
    assert widget.automation_input_stack.currentWidget() is widget.video_panel
    widget.set_pipeline_running(True)
    assert widget.automation_input_stack.currentWidget() is widget.pipeline_status_panel
    assert widget.pipeline_stage_cards[0].property("pipelineState") == "active"
    assert len(widget.pipeline_stage_progress_bars) == len(widget.pipeline_stage_cards)
    assert all(isinstance(bar, CircularProgressIndicator) for bar in widget.pipeline_stage_progress_bars)
    assert widget.pipeline_stage_progress_bars[0].value() == 0
    QTest.qWait(300)
    assert widget.pipeline_stage_cards[0].height() > widget.pipeline_stage_cards[1].height()
    assert widget.pipeline_stage_progress_bars[0].width() > widget.pipeline_stage_progress_bars[1].width()
    assert widget.pipeline_video_progress_label.text() == "0 / 2 videos processed"
    output_folder = tmp_path / "automated_run"
    output_folder.mkdir()
    widget.runs._pipeline_output_folder_ready(output_folder)
    assert not widget.open_pipeline_output_button.isHidden()
    assert widget.open_pipeline_output_button.toolTip() == str(output_folder.resolve())
    widget.set_pipeline_stage(1, progress=50, processed_videos=2, total_videos=2, status_text="Analyzing poses")
    assert widget.pipeline_stage_cards[0].property("pipelineState") == "complete"
    assert widget.pipeline_stage_cards[1].property("pipelineState") == "active"
    assert widget.pipeline_stage_status_labels[1].text() == "Analyzing poses 50%"
    assert widget.pipeline_stage_progress_bars[0].value() == 100
    assert widget.pipeline_stage_progress_bars[1].value() == 50
    assert widget.pipeline_stage_progress_bars[0]._center_text == "✓"
    assert widget.pipeline_stage_progress_bars[1]._center_text == ""
    assert not widget.pipeline_stage_progress_bars[1]._center_icon.isNull()
    QTest.qWait(300)
    assert widget.pipeline_stage_cards[1].height() > widget.pipeline_stage_cards[0].height()
    assert widget.pipeline_progress_bar.value() == 25
    assert widget.pipeline_video_progress_label.text() == "2 / 2 videos processed"
    detail = "Analyzing video 1 of 2: a_very_long_deeplabcut_video_name.mp4"
    widget.stage_progress._pipeline_stage_progressed(1, 425, 1000, detail)
    assert widget.pipeline_stage_status_labels[1].text() == "Analyzing video 1 of 2 42.5%"
    assert widget.pipeline_current_stage_label.text() == detail
    widget.complete_pipeline()
    assert widget.pipeline_progress_bar.value() == 100
    assert all(card.property("pipelineState") == "complete" for card in widget.pipeline_stage_cards)
    assert all(bar.value() == 100 for bar in widget.pipeline_stage_progress_bars)
    assert all(bar._center_text == "✓" for bar in widget.pipeline_stage_progress_bars)
    widget.set_pipeline_running(False)
    assert widget.automation_input_stack.currentWidget() is widget.video_panel
    widget.close()
    app.processEvents()


def test_run_button_plays_pipeline_ui_without_processing(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = create_automatic_workspace(AutomatedProfileStore(tmp_path / "profiles"))
    widget.profile_state.regions = ("Front", "Rear")
    widget.profile_state.model_sources = {"Front": None, "Rear": None}
    widget.run_pipeline_button.click()
    assert widget._pipeline_demo_timer.isActive()
    assert widget.automation_input_stack.currentWidget() is widget.pipeline_status_panel
    assert widget.run_pipeline_button.text() == "Stop preview"
    widget._pipeline_demo_timer.stop()
    review_stages = []
    for _ in range(150):
        if widget._pipeline_demo_complete:
            break
        if widget._pipeline_demo_waiting_for_review is not None:
            review_stage = widget._pipeline_demo_waiting_for_review
            review_stages.append(review_stage)
            if review_stage == 0:
                item_text = widget.pipeline_review_video_list.item(0).text()
                assert "Regions:" in item_text
                assert "Enhancements:" in item_text
            elif review_stage == 3:
                assert widget.pipeline_component_tabs.count() == 2
                assert widget.pipeline_component_tabs.tabText(0) == "Front"
                assert widget.pipeline_component_tabs.tabText(1) == "Rear"
                assert "_DLC.mp4" in widget.pipeline_component_video_lists["Front"].item(0).text()
            elif review_stage == 4:
                assert widget.pipeline_review_preview_stack.currentWidget() is widget.pipeline_stickplot_preview
                assert not widget.pipeline_stickplot_preview.pixmap().isNull()
                assert widget._pipeline_stickplot_path.name == "stickplot.svg"
                widget.pipeline_stickplot_preview.double_clicked.emit()
                assert widget._large_review_dialog is not None
                widget._large_review_dialog.close()
            widget.reviews._approve_pipeline_review()
        widget.demo._advance_pipeline_demo()
    assert widget._pipeline_demo_complete
    assert review_stages == [0, 3, 4]
    assert widget.pipeline_progress_bar.value() == 100
    assert widget.run_pipeline_button.text() == "Back to videos"
    console = widget.automation_console.toPlainText()
    assert "DLC analyzing videos" in console
    assert "Stickplot generation" in console
    assert "No processing was performed" in console
    widget.run_pipeline_button.click()
    assert widget.automation_input_stack.currentWidget() is widget.video_panel
    assert widget.run_pipeline_button.text() == "Run pipeline"
    widget.close()
    app.processEvents()


def test_run_button_starts_real_pipeline_when_profile_and_videos_are_ready(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = AutomatedProfileStore(tmp_path / "profiles")
    profile = _save(store, "Ready profile", _profile_sources(tmp_path))
    widget = create_automatic_workspace(store)
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fixture")
    widget.queue._add_video_paths([video])
    started = []
    monkeypatch.setattr(widget.runs, "_start_pipeline", lambda selected: started.append(selected))
    widget.run_pipeline_button.click()
    assert started == [profile]
    assert not widget._pipeline_demo_timer.isActive()
    widget.close()
    app.processEvents()


def test_run_controls_do_not_include_stage_skip_buttons(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = create_automatic_workspace(AutomatedProfileStore(tmp_path / "profiles"))
    assert not widget.findChildren(QPushButton, "PipelineOptionButton")
    assert widget.run_pipeline_button.isVisibleTo(widget)
    assert widget.open_pipeline_output_button.isVisibleTo(widget)
    widget.close()
    app.processEvents()


def test_profile_can_be_created_without_gait_or_knee_uploads(tmp_path):
    app = QApplication.instance() or QApplication([])
    store = AutomatedProfileStore(tmp_path / "profiles")
    sources = _profile_sources(tmp_path)
    widget = create_automatic_workspace(store)
    widget.profile_name.setText("Tracking only")
    assert widget.profile_assets._set_manifest_source(sources["processing_manifest"])
    for region, path in sources["deeplabcut_models"].items():
        widget.profile_models._set_model_source(region, path)
    widget.include_gait_analysis_button.setChecked(False)
    widget.profiles._save_profile()
    profile = store.load(widget.profile_state.current_profile_id)
    assert profile.calibration_map is None
    assert profile.analysis_manifest is None
    assert profile.knee_manifest is None
    assert profile.gait_analysis_enabled is False
    assert profile.knee_correction_enabled is False
    assert widget.profile_readiness_values["calibration"].text() == "Excluded"
    assert widget.profile_readiness_values["analysis"].text() == "Excluded"
    assert widget.profile_readiness_values["knee"].text() == "Excluded"
    widget.close()
    app.processEvents()


def test_rejected_pipeline_check_opens_correct_settings_and_rechecks_on_resume(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = create_automatic_workspace(AutomatedProfileStore(tmp_path / "profiles"))
    widget.run_pipeline_button.click()
    widget._pipeline_demo_timer.stop()
    for _ in range(40):
        widget.demo._advance_pipeline_demo()
        if widget._pipeline_demo_waiting_for_review is not None:
            break
    assert widget._pipeline_demo_waiting_for_review == 0
    assert widget.pipeline_review_title.text() == "Review processed videos"
    assert not widget.pipeline_review_panel.isHidden()
    assert widget.pipeline_review_description.isHidden()
    assert widget.pipeline_review_video_list.count() == 4
    assert "Regions:" in widget.pipeline_review_video_list.item(0).text()
    widget.pipeline_open_preview_button.click()
    assert widget._large_review_dialog is not None
    widget._large_review_dialog.close()
    assert not widget.run_pipeline_button.isEnabled()
    widget.reviews._reject_pipeline_review()
    assert widget._pipeline_demo_blocked_stage == 0
    assert widget.pipeline_stage_cards[0].property("pipelineState") == "blocked"
    assert widget.pipeline_stage_progress_bars[0].value() == 100
    assert widget.run_pipeline_button.text() == "Resume preview"
    widget.pipeline_change_settings_button.click()
    assert widget.workspace_stack.currentWidget() is widget.configuration_page
    assert widget.configuration_scroll.verticalScrollBar().value() == 0
    widget.configuration_section_buttons["analysis"].click()
    assert widget.configuration_scroll.verticalScrollBar().value() == min(
        widget.configuration_analysis_section.y(), widget.configuration_scroll.verticalScrollBar().maximum()
    )
    widget.configuration_section_buttons["stage"].click()
    assert widget.configuration_scroll.verticalScrollBar().value() == 0
    widget.back_to_automation_button.click()
    widget.run_pipeline_button.click()
    assert widget._pipeline_demo_stage == 0
    assert widget._pipeline_demo_timer.isActive()
    widget._pipeline_demo_timer.stop()
    for _ in range(40):
        widget.demo._advance_pipeline_demo()
        if widget._pipeline_demo_waiting_for_review is not None:
            break
    assert widget._pipeline_demo_waiting_for_review == 0
    assert "Replaying Video processing" in widget.automation_console.toPlainText()
    widget.close()
    app.processEvents()


def test_selected_profile_can_be_duplicated_under_a_new_name(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = AutomatedProfileStore(tmp_path / "profiles")
    source = _save(store, "Original", _profile_sources(tmp_path))
    widget = create_automatic_workspace(store)
    assert widget.fine_tune_epochs_spin.value() == 30
    store.save(
        source.name, source.processing_manifest, source.calibration_map, source.deeplabcut_models,
        profile_id=source.id, analysis_manifest=source.analysis_manifest, fine_tune_epochs=17,
    )
    widget.profiles._refresh_profiles(source.id)
    assert widget.fine_tune_epochs_spin.value() == 17
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("Original copy", True))
    widget.profiles._duplicate_profile()
    assert [profile.name for profile in store.list_profiles()] == ["Original", "Original copy"]
    assert widget.profile_name.text() == "Original copy"
    assert widget.fine_tune_epochs_spin.value() == 17
    assert store.list_profiles()[1].fine_tune_epochs == 17
    widget.close()
    app.processEvents()
