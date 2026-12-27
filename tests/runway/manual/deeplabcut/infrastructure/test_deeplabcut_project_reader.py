"""Reopen both iterations of projects affected by wrapped video keys."""

import pytest
import yaml

from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_project_reader import (
    original_deeplabcut_config,
    read_project_yaml,
    select_deeplabcut_model,
)


def _project_config(iteration):
    return (
        f"Task: Side\ndate: Jan1\niteration: {iteration}\nTrainingFraction: [0.95]\n"
        "scorer: tester\nbodyparts: [hip, knee]\nvideo_sets:\n"
        "  C:\\Recordings\\original.mp4:\n    crop: 0, 640, 0, 480\n"
    )


def _trained_iteration(root, iteration):
    model = root / "dlc-models-pytorch" / f"iteration-{iteration}" / "SideJan1-trainset95shuffle1"
    train = model / "train"
    train.mkdir(parents=True)
    (train / "pytorch_config.yaml").write_text("model: fixture\n")
    (train / "snapshot-1.pt").write_bytes(b"weights")
    (model / "test").mkdir()
    (model / "test" / "pose_cfg.yaml").write_text("net_type: resnet_50\n")


@pytest.mark.parametrize("first", [0, 1])
def test_reselect_original_and_tuned_config_recovers_wrapped_paths(tmp_path, first):
    (tmp_path / "labeled-data").mkdir()
    configs = (tmp_path / "config.yaml", tmp_path / "config.gait-refinement-abc-1.yaml")
    long_path = r"C:\Users\name\Documents\DLC Projects\My Project\videos\gait-refinement-1234567890abcdef.mp4"
    video_sets = (
        "  C:\\Users\\name\\Documents\\DLC Projects\\My \n"
        "    Project\\videos\\gait-refinement-1234567890abcdef.mp4:\n"
        "    crop: 0, 640, 0, 480\n"
    )
    for iteration, config in enumerate(configs):
        _trained_iteration(tmp_path, iteration)
        content = _project_config(iteration) + video_sets
        config.write_bytes(content.replace("\n", "\r\n").encode())
        with pytest.raises(yaml.YAMLError):
            yaml.safe_load(config.read_bytes())

    for index in (first, 1 - first):
        path = configs[index]
        before = path.read_bytes()
        model = select_deeplabcut_model(path)
        assert model.config_path == path.resolve()
        assert model.training_identity == (index, 0.95, 1)
        repaired = yaml.safe_load(path.read_bytes())
        assert repaired["iteration"] == index
        assert set(repaired["video_sets"]) == {r"C:\Recordings\original.mp4", long_path}
        assert repaired["video_sets"][long_path]["crop"] == "0, 640, 0, 480"
        assert select_deeplabcut_model(path) == model
        backup, = tmp_path.glob(f"{path.name}.*.bak")
        assert backup.read_bytes() == before
    assert original_deeplabcut_config(configs[1]) == configs[0]


def test_unrelated_yaml_damage_is_reported_and_preserved(tmp_path):
    config = tmp_path / "config.yaml"
    data = _project_config(0) + "  C:\\Users\\My \n    Project\\videos\\other.mp4:\n    crop: 0, 64, 0, 48\n"
    config.write_bytes(data.encode())
    with pytest.raises(ValueError, match="line .*column"):
        read_project_yaml(config)
    assert config.read_bytes() == data.encode()
    assert not list(tmp_path.glob("*.bak"))


def test_invalid_repaired_config_keeps_original_bytes(tmp_path):
    path = tmp_path / "config.gait-refinement-test.yaml"
    data = (
        _project_config(1) + "  /Users/test/Gait \n    project/videos/gait-refinement-1234567890abcdef.mp4:\n"
        "    crop: 0, 64, 0, 48\nbroken: [\n"
    )
    path.write_bytes(data.encode())
    with pytest.raises(ValueError, match="Could not read DeepLabCut YAML"):
        read_project_yaml(path)
    assert path.read_bytes() == data.encode()
    assert not list(tmp_path.glob("*.bak"))


def test_valid_config_with_explicit_multiline_key_is_preserved(tmp_path):
    path = tmp_path / "config.yaml"
    data = (
        _project_config(0) + "  ? /Users/test/Gait \n    project/videos/gait-refinement-1234567890abcdef.mp4\n"
        "  : crop: 0, 64, 0, 48\n"
    )
    path.write_bytes(data.encode())
    assert len(read_project_yaml(path)["video_sets"]) == 2
    assert path.read_bytes() == data.encode()
    assert not list(tmp_path.glob("*.bak"))
