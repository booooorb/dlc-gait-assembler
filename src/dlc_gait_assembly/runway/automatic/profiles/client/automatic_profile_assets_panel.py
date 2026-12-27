"""Select processing, calibration, knee, and gait manifests for a profile draft."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
)

from dlc_gait_assembly.runway.automatic.profiles.business.automatic_profile_contracts import (
    DEFAULT_FINE_TUNE_EPOCHS,
    MAX_FINE_TUNE_EPOCHS,
)
from dlc_gait_assembly.shared.client.qt_input_behaviors import set_tooltip
from dlc_gait_assembly.shared.infrastructure.packaged_resource_reader import resource_path


class AutomaticProfileAssetsPanel:
    """AutomaticProfileAssetsPanel operates on its explicitly supplied AutomatedPipelineProfilesWidget view."""

    def __init__(self, view):
        self.view = view

    def _set_manifest_source(self, path: Path) -> bool:
        path = path.expanduser().resolve()
        try:
            regions = self.view.profile_use_cases.processing_regions(path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self.view, "Could not read regions", str(exc))
            return False
        previous_models = self.view.profile_state.model_sources
        self.view.profile_state.manifest_source = path
        self.view.profile_state.regions = regions
        self.view.profile_state.model_sources = {region: previous_models.get(region) for region in regions}
        self.view.profile_state.model_shuffles = {
            region: shuffle for region, shuffle in self.view.profile_state.model_shuffles.items() if region in regions
        }
        self._refresh_paths()
        self.view.profile_models._render_model_rows()
        self.view.status_label.setText(f"{len(regions)} video regions detected")
        return True

    def _profile_stage_options_changed(self, _checked: bool = False) -> None:
        self._apply_profile_stage_option_state()
        self._refresh_paths()
        self.view.status_label.clear()
        workflow = getattr(self.view, "workflow_controller", None)
        if workflow is not None and not workflow.loading:
            workflow.save()

    def _apply_profile_stage_option_state(self) -> None:
        gait_enabled = self.view.include_gait_analysis_button.isChecked()
        knee_enabled = self.view.include_knee_correction_button.isChecked()
        for widget in (
            self.view.calibration_path_label,
            self.view.open_calibration_settings_button,
            self.view.analysis_manifest_path_label,
            self.view.open_gait_settings_button,
        ):
            widget.setEnabled(gait_enabled)
        for widget in (
            self.view.knee_manifest_path_label,
            self.view.open_knee_settings_button,
        ):
            widget.setEnabled(knee_enabled)

    def _set_analysis_manifest_source(self, path: Path) -> bool:
        path = path.expanduser().resolve()
        try:
            self.view.profile_use_cases.inspect_gait_settings(path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self.view, "Could not load gait settings", str(exc))
            return False
        self.view.profile_state.analysis_manifest_source = path
        self.view.include_gait_analysis_button.setChecked(True)
        self._refresh_paths()
        self.view.status_label.setText("Gait settings selected")
        return True

    def _set_knee_manifest_source(self, path: Path) -> bool:
        path = path.expanduser().resolve()
        try:
            self.view.profile_use_cases.inspect_knee_settings(path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self.view, "Could not load knee settings", str(exc))
            return False
        self.view.profile_state.knee_manifest_source = path
        self.view.include_knee_correction_button.setChecked(True)
        self._refresh_paths()
        self.view.status_label.setText("Knee settings selected")
        return True

    def _refresh_paths(self) -> None:
        gait_enabled = self.view.include_gait_analysis_button.isChecked()
        knee_enabled = self.view.include_knee_correction_button.isChecked()
        for label, path, enabled, missing in (
            (self.view.manifest_path_label, self.view.profile_state.manifest_source, True, "Not configured"),
            (self.view.calibration_path_label, self.view.profile_state.calibration_source, gait_enabled, "From gait settings"),
            (self.view.analysis_manifest_path_label, self.view.profile_state.analysis_manifest_source, gait_enabled, "Not configured"),
            (self.view.knee_manifest_path_label, self.view.profile_state.knee_manifest_source, knee_enabled, "Not configured"),
        ):
            label.setText("Excluded" if not enabled else "Saved" if path else missing)
            label.setToolTip("Open the corresponding tool and save the workflow to apply its settings.")
        if self.view.profile_state.regions:
            self.view.regions_label.setText("Detected regions: " + " → ".join(self.view.profile_state.regions))
        else:
            self.view.regions_label.clear()
        self.view.regions_label.setVisible(bool(self.view.profile_state.regions))
        self.view.profile_readiness._refresh_profile_readiness()


def build_automatic_stage_switches(self, calibration_content):
    calibration_content.addWidget(self._field_label("Included analysis stages"))
    self.include_gait_analysis_button = QCheckBox("Gait analysis")
    self.include_gait_analysis_button.setObjectName("ProfileStageToggle")
    self.include_gait_analysis_button.setChecked(True)
    set_tooltip(self.include_gait_analysis_button, 'Include stickplot generation and final gait parameter extraction in this profile.')
    self.include_knee_correction_button = QCheckBox("Knee correction")
    self.include_knee_correction_button.setObjectName("ProfileStageToggle")
    self.include_knee_correction_button.setChecked(False)
    set_tooltip(self.include_knee_correction_button, 'Include knee-coordinate correction before stickplot or gait analysis.')
    off_icon = resource_path("icons", "stage-switch-off.svg").as_posix()
    on_icon = resource_path("icons", "stage-switch-on.svg").as_posix()
    switches = QHBoxLayout()
    for switch in (self.include_gait_analysis_button, self.include_knee_correction_button):
        switch.setStyleSheet(f"""
            QCheckBox {{ spacing: 6px; padding: 3px 0; }}
            QCheckBox::indicator {{ width: 34px; height: 18px; image: url("{off_icon}"); }}
            QCheckBox::indicator:checked {{ image: url("{on_icon}"); }}
        """)
        switches.addWidget(switch)
    switches.addStretch(1)
    calibration_content.addLayout(switches)


def build_automatic_analysis_assets(self, calibration_content):
    calibration_content.addWidget(self._field_label("Shared calibration map (optional)"))
    calibration_row = QHBoxLayout()
    self.calibration_path_label = self._path_label()
    calibration_row.addWidget(self.calibration_path_label, 1)
    self.open_calibration_settings_button = QPushButton("Edit calibration")
    self.open_calibration_settings_button.setObjectName("OpenManualToolButton")
    self.open_calibration_settings_button.setToolTip("Edit the calibration used by this workflow.")
    calibration_row.addWidget(self.open_calibration_settings_button)
    calibration_content.addLayout(calibration_row)
    calibration_content.addSpacing(4)
    calibration_content.addWidget(self._field_label("Gait settings"))
    analysis_row = QHBoxLayout()
    self.analysis_manifest_path_label = self._path_label()
    analysis_row.addWidget(self.analysis_manifest_path_label, 1)
    self.open_gait_settings_button = QPushButton("Edit gait settings")
    self.open_gait_settings_button.setObjectName("OpenManualToolButton")
    self.open_gait_settings_button.setToolTip("Edit gait analysis settings, then save the workflow.")
    analysis_row.addWidget(self.open_gait_settings_button)
    calibration_content.addLayout(analysis_row)
    calibration_content.addSpacing(4)
    calibration_content.addWidget(self._field_label("Knee settings"))
    knee_row = QHBoxLayout()
    self.knee_manifest_path_label = self._path_label()
    knee_row.addWidget(self.knee_manifest_path_label, 1)
    self.open_knee_settings_button = QPushButton("Edit knee settings")
    self.open_knee_settings_button.setObjectName("OpenManualToolButton")
    self.open_knee_settings_button.setToolTip("Edit knee correction settings, then save the workflow. Automation uses the Left tab.")
    knee_row.addWidget(self.open_knee_settings_button)
    calibration_content.addLayout(knee_row)



def build_automatic_processing_asset(self, manifest_content):
    manifest_content.addWidget(self._field_label("Video settings"))
    manifest_row = QHBoxLayout()
    self.manifest_path_label = self._path_label()
    manifest_row.addWidget(self.manifest_path_label, 1)
    self.open_video_settings_button = QPushButton("Edit video settings")
    self.open_video_settings_button.setObjectName("OpenManualToolButton")
    self.open_video_settings_button.setToolTip("Edit video regions, trimming and enhancements, then save the workflow.")
    manifest_row.addWidget(self.open_video_settings_button)
    manifest_content.addLayout(manifest_row)
    self.regions_label = QLabel()
    self.regions_label.hide()
    self.regions_label.setObjectName("DetectedRegionsLabel")
    self.regions_label.setWordWrap(True)
    manifest_content.addWidget(self.regions_label)


def build_automatic_labeled_video_settings(self, layout):
    layout.addWidget(self._field_label("Labeled video settings"))
    row = QHBoxLayout()
    label = QLabel("Minimum marker confidence")
    self.labeled_video_confidence_spin = QDoubleSpinBox()
    self.labeled_video_confidence_spin.setDecimals(2)
    self.labeled_video_confidence_spin.setRange(-0.01, 1.0)
    self.labeled_video_confidence_spin.setSpecialValueText("Model default")
    self.labeled_video_confidence_spin.setSingleStep(0.01)
    self.labeled_video_confidence_spin.setValue(self.labeled_video_confidence_spin.minimum())
    self.labeled_video_confidence_spin.setAccessibleName("Labeled video minimum marker confidence")
    label.setBuddy(self.labeled_video_confidence_spin)
    set_tooltip(
        self.labeled_video_confidence_spin,
        "Hide markers below this confidence in generated labeled videos. "
        "Model default uses each DeepLabCut model's cutoff. Gait and knee filters use their own settings.",
    )
    row.addWidget(label)
    row.addWidget(self.labeled_video_confidence_spin)
    row.addStretch()
    layout.addLayout(row)

    layout.addWidget(self._field_label("Model fine-tuning"))
    training_row = QHBoxLayout()
    epoch_label = QLabel("Training epochs")
    self.fine_tune_epochs_spin = QSpinBox()
    self.fine_tune_epochs_spin.setRange(1, MAX_FINE_TUNE_EPOCHS)
    self.fine_tune_epochs_spin.setValue(DEFAULT_FINE_TUNE_EPOCHS)
    self.fine_tune_epochs_spin.setAccessibleName("Model fine-tuning epochs")
    self.fine_tune_epochs_spin.setToolTip("Used when you save corrected labels and fine-tune during Batch Run.")
    epoch_label.setBuddy(self.fine_tune_epochs_spin)
    training_row.addWidget(epoch_label)
    training_row.addWidget(self.fine_tune_epochs_spin)
    training_row.addStretch()
    layout.addLayout(training_row)
