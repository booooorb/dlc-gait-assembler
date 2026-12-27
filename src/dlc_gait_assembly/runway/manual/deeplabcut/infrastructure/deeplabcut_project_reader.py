"""Inspect project configuration, training metadata, and required model files."""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

import yaml

from dlc_gait_assembly.runway.manual.deeplabcut.business.deeplabcut_job_contracts import DlcTrainedModel
from dlc_gait_assembly.runway.manual.deeplabcut.business.deeplabcut_project_rules import (
    shuffle_metadata_entries,
    training_dataset_identity,
)
from dlc_gait_assembly.shared.infrastructure.windows_filesystem_paths import windows_filesystem_path

DLC_MODEL_FOLDER_NAMES = ("dlc-models-pytorch", "dlc-models")
DLC_TRAINING_DATASET_FOLDER_NAME = "training-datasets"
SOURCE_PROJECT_FILENAME = "source_project.json"
MODEL_LAYOUTS = (
    ("pytorch", DLC_MODEL_FOLDER_NAMES[0], "pytorch_config.yaml", ("*.pt", "*.pth")),
    ("tensorflow", DLC_MODEL_FOLDER_NAMES[1], "pose_cfg.yaml", ("*.index", "*.h5")),
)


def resolve_deeplabcut_config(model_path: str | Path) -> Path:
    """Resolve a saved model file/folder to one unambiguous DLC config.yaml."""
    candidate = Path(model_path).expanduser().resolve()
    if candidate.is_file() and (candidate.name.casefold() == "config.yaml" or is_refined_config(candidate)):
        return candidate
    if candidate.is_file():
        for parent in candidate.parents:
            config = parent / "config.yaml"
            if config.is_file():
                return config
    search_root = candidate if candidate.is_dir() else candidate.parent
    direct = search_root / "config.yaml"
    if direct.is_file():
        return direct
    configs = sorted(search_root.rglob("config.yaml")) if search_root.exists() else []
    if len(configs) == 1:
        return configs[0]
    if not configs:
        raise FileNotFoundError(f'No DeepLabCut config.yaml was found in "{candidate.name}".')
    raise ValueError(f'"{candidate.name}" contains multiple DeepLabCut projects. Select one project folder.')


def is_refined_config(path):
    name = path.name.casefold()
    return name.startswith("config.gait-refinement-") and name.endswith(".yaml")


def deeplabcut_source_reference(config_path):
    """Retain provenance when copying a trained model, even if its source drive is offline."""
    source_file = config_path.with_name(SOURCE_PROJECT_FILENAME)
    if source_file.is_file():
        return Path(json.loads(source_file.read_text(encoding="utf-8"))["config"])
    if (config_path.parent / "labeled-data").is_dir():
        return config_path.with_name("config.yaml") if is_refined_config(config_path) else config_path
    config = read_project_yaml(config_path)
    project_path = config.get("project_path")
    return Path(project_path) / "config.yaml" if project_path else config_path


def original_deeplabcut_config(config_path):
    origin = deeplabcut_source_reference(config_path)
    if not origin.is_file() or not (origin.parent / "labeled-data").is_dir():
        raise FileNotFoundError(
            f"The original DLC training project is unavailable at {origin.parent}. "
            "Restore access to the source project to write labels there."
        )
    config = read_project_yaml(windows_filesystem_path(config_path))
    candidate = read_project_yaml(windows_filesystem_path(origin))
    if any(candidate.get(key) != config.get(key) for key in ("Task", "date", "scorer")):
        raise ValueError(f"The source DLC project at {origin.parent} differs from the Batch Run model.")
    return origin


def validate_deeplabcut_project(model_path: str | Path, shuffle: int | None = None) -> Path:
    return select_deeplabcut_model(model_path, shuffle).config_path


def select_deeplabcut_model(model_path: str | Path, shuffle: int | None = None) -> DlcTrainedModel:
    choices = deeplabcut_model_choices(model_path)
    for model in choices:
        if shuffle is None or model.shuffle == shuffle:
            return model
    raise ValueError(f'Shuffle {shuffle} is unavailable in "{choices[0].config_path}".')


def deeplabcut_model_choices(model_path: str | Path) -> tuple[DlcTrainedModel, ...]:
    """Prefer registered shuffles and recover unambiguous inference models from disk."""
    config_path = resolve_deeplabcut_config(model_path)
    config_file = windows_filesystem_path(config_path)
    project_root = config_file.parent
    if not any((project_root / folder).is_dir() for folder in DLC_MODEL_FOLDER_NAMES):
        raise FileNotFoundError(f'No complete trained model was found next to "{config_path}".')

    config = read_project_yaml(config_file)
    identity = training_dataset_identity(config) if isinstance(config, dict) else None
    if identity is None:
        raise ValueError(f'Check Task, date, iteration and TrainingFraction in "{config_path}".')
    iteration, project_name, fractions = identity
    iteration_folder = f"iteration-{iteration}"
    trained = {}
    for percent, shuffle, engine, folder in trained_shuffles(project_root, iteration_folder, project_name):
        trained.setdefault((percent, shuffle), {})[engine] = folder
    if not trained:
        raise FileNotFoundError(f'No complete trained model for {iteration_folder} was found next to "{config_path}".')

    dataset = project_root / DLC_TRAINING_DATASET_FOLDER_NAME / iteration_folder / f"UnaugmentedDataSet_{project_name}"
    metadata_path = dataset / "metadata.yaml"
    metadata_exists = metadata_path.is_file()
    metadata = {}
    if metadata_exists:
        try:
            metadata = shuffle_metadata_entries(read_project_yaml(metadata_path))
        except (OSError, ValueError):
            # Inference can still identify the engine from complete model files.
            pass
    percent_counts = Counter(int(100 * fraction) for fraction in set(fractions))
    shuffles = sorted(trained, key=lambda item: (item[1] != 1, item[1]))
    choices = {}
    recovered = {}
    for trainingsetindex, fraction in enumerate(fractions):
        for percent, shuffle in shuffles:
            if percent != int(100 * fraction):
                continue
            engines = trained[percent, shuffle]
            registered = metadata.get((fraction, shuffle))
            if not metadata_exists and "tensorflow" in engines:
                documentation = dataset / f"Documentation_data-{config['Task']}_{percent}shuffle{shuffle}.pickle"
                if documentation.is_file():
                    registered = "tensorflow"
            if registered in engines:
                choices.setdefault(shuffle, DlcTrainedModel(config_path, iteration, fraction, trainingsetindex, shuffle))
            elif (
                engines.keys() == {"pytorch"} and percent_counts[percent] == 1
                and has_pytorch_inference_files(engines["pytorch"])
            ):
                recovered.setdefault(shuffle, DlcTrainedModel(
                    config_path, iteration, fraction, trainingsetindex, shuffle, engine_override="pytorch",
                ))

    for shuffle, model in recovered.items():
        choices.setdefault(shuffle, model)
    if choices:
        return tuple(choices.values())
    raise ValueError(
        f'No trained shuffle in "{config_path}" can be identified for the configured TrainingFraction. '
        f'Check the model folders for {iteration_folder} or restore "{dataset.relative_to(project_root)}".'
    )


def _restore_wrapped_video_keys(content):
    """Undo the old refinement writer's line breaks in plain video path keys."""
    lines = content.splitlines(keepends=True)
    restored = []
    in_video_sets = False
    for index, line in enumerate(lines):
        if line.strip() and not line.startswith((" ", "#")):
            in_video_sets = line.split("#", 1)[0].strip() == "video_sets:"
        if not in_video_sets or not re.match(r"^  (?:[A-Za-z]:[\\/]|/|\\\\)", line):
            continue
        if line.rstrip().endswith(":"):
            continue
        # A YAML simple key cannot span lines. Explicit '? path' keys are valid and left intact.
        parts = [line[2:].rstrip()]
        for end in range(index + 1, len(lines)):
            continuation = lines[end]
            if not continuation.startswith("    ") or not continuation.strip():
                break
            part = continuation.strip()
            if re.search(r":(?:\s|$)", part) and not part.endswith(":"):
                break
            parts.append(part)
            if part.endswith(":"):
                video = " ".join(parts)[:-1]
                if not re.search(r"[\\/]videos[\\/]gait-refinement-[0-9a-f]{16}\.\w+$", video):
                    break
                newline = continuation[len(continuation.rstrip("\r\n")):]
                lines[index] = f"  {json.dumps(video, ensure_ascii=False)}:{newline}"
                lines[index + 1:end + 1] = [""] * (end - index)
                restored.append(video)
                break
    return "".join(lines), restored


def _recover_refinement_config(path, original, content):
    repaired, paths = _restore_wrapped_video_keys(content)
    if not paths or len(paths) != len(set(paths)):
        return None
    config = yaml.safe_load(repaired)
    if not isinstance(config, dict) or training_dataset_identity(config) is None:
        return None
    videos = config.get("video_sets")
    if not isinstance(videos, dict) or any(
        not isinstance(videos.get(video), dict) or "crop" not in videos[video] for video in paths
    ):
        return None
    # DeepLabCut itself opens the selected file again in a separate environment.
    # Preserve the exact original bytes and replace only after the repaired file parses.
    with NamedTemporaryFile(dir=path.parent, prefix=f"{path.name}.", suffix=".bak", delete=False) as backup:
        backup.write(original)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(repaired.encode("utf-8"))
    try:
        shutil.copymode(path, temporary)
        if path.read_bytes() != original:
            raise ValueError(f'The project config changed during recovery. Reopen "{path}".')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return config


def read_project_yaml(path):
    original = path.read_bytes()
    try:
        content = original.decode("utf-8")
        try:
            return yaml.safe_load(content)
        except yaml.YAMLError:
            if path.name.casefold() == "config.yaml" or is_refined_config(path):
                recovered = _recover_refinement_config(path, original, content)
                if recovered is not None:
                    return recovered
            raise
    except (UnicodeError, yaml.YAMLError) as exc:
        mark = getattr(exc, "problem_mark", None)
        location = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        reason = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        raise ValueError(f'Could not read DeepLabCut YAML in "{path}"{location}. {reason}') from exc


def trained_shuffles(root, iteration_folder, project_name):
    pattern = re.compile(rf"{re.escape(project_name)}-trainset(\d+)shuffle(\d+)")
    for engine, folder, model_config, weight_patterns in MODEL_LAYOUTS:
        for model in (root / folder / iteration_folder).glob("*"):
            match = pattern.fullmatch(model.name)
            train = model / "train"
            if match and (train / model_config).is_file() and any(
                weight.is_file() for glob in weight_patterns for weight in train.glob(glob)
            ):
                percent, shuffle = map(int, match.groups())
                yield percent, shuffle, engine, model


def has_pytorch_inference_files(folder: Path) -> bool:
    if not (folder / "test" / "pose_cfg.yaml").is_file():
        return False
    train = folder / "train"
    return any(
        path.is_file() and path.stat().st_size > 0
        for pattern in ("snapshot-*.pt", "snapshot-*.pth") for path in train.glob(pattern)
        if re.fullmatch(r"snapshot-(?:best-)?\d+", path.stem)
    )


class DeepLabCutProjectReader:
    select_model = staticmethod(select_deeplabcut_model)
