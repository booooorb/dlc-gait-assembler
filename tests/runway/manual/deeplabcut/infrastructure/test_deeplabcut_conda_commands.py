from __future__ import annotations

import json
import shlex
import subprocess
import sys
from types import SimpleNamespace

import pytest

from dlc_gait_assembly.runway.manual.deeplabcut.business.deeplabcut_environment_use_cases import (
    DEEPLABCUT_CHECK_COMMAND,
    DEEPLABCUT_INSTALL_COMMAND,
    DEEPLABCUT_LAUNCH_COMMAND,
    DeepLabCutEnvironmentUseCases,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure import (
    deeplabcut_conda_commands,
    deeplabcut_environment_adapter,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_conda_commands import (
    deeplabcut_analysis_arguments,
    deeplabcut_environment_file,
    deeplabcut_install_arguments,
)
from dlc_gait_assembly.shared.infrastructure.packaged_resource_reader import resource_path
from dlc_gait_assembly.shared.business.external_command_contracts import ExternalCommandResult


def test_deeplabcut_environment_recipe_is_packaged(tmp_path):
    path = deeplabcut_environment_file(tmp_path)
    assert path == resource_path("environments", "DEEPLABCUT.yaml")
    assert path.is_file()


def test_deeplabcut_install_command_accepts_explicit_recipe(tmp_path):
    environment_file = tmp_path / "imports" / "DEEPLABCUT.yaml"
    _display, (_shell, _flag, command) = deeplabcut_install_arguments(environment_file, platform="darwin")
    quoted_path = shlex.quote(str(environment_file.resolve()))
    assert f"conda env create -f {quoted_path}" in command
    assert f"conda env update -f {quoted_path}" in command


@pytest.mark.parametrize("quoted", [False, True])
def test_windows_terminal_cd_preserves_backslashes_and_spaces(tmp_path, monkeypatch, quoted):
    monkeypatch.setattr(deeplabcut_environment_adapter, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        deeplabcut_environment_adapter, "manual_pipeline_output_folders", lambda: SimpleNamespace(root=tmp_path)
    )
    name = r"Mouse data\Trials"
    target = tmp_path / name
    target.mkdir(parents=True)
    adapter = deeplabcut_environment_adapter.DeepLabCutEnvironmentAdapter()
    command = f'cd "{name}"' if quoted else f"cd {name}"
    assert adapter.change_directory(command, tmp_path) == target.resolve()


@pytest.fixture
def windows_conda(tmp_path, monkeypatch):
    conda = tmp_path / "Miniforge installation" / "conda.exe"
    conda.parent.mkdir()
    conda.touch()
    monkeypatch.setenv("CONDA_EXE", str(conda))
    envs_dir = tmp_path / "Custom environments"
    prefix = envs_dir / "DEEPLABCUT"

    def conda_info(arguments, **kwargs):
        assert arguments == [str(conda), "info", "--json"]
        return subprocess.CompletedProcess(arguments, 0, json.dumps({"envs_dirs": [str(envs_dir)]}))

    monkeypatch.setattr(deeplabcut_conda_commands, "subprocess", SimpleNamespace(
        run=conda_info, list2cmdline=subprocess.list2cmdline
    ))
    return conda, prefix


def test_deeplabcut_analysis_command_runs_request_in_named_environment(tmp_path):
    script = tmp_path / "pipeline bridge.py"
    request = tmp_path / "request file.json"
    shell, flag, command = deeplabcut_analysis_arguments(script, request, platform="darwin")
    assert (shell, flag) == ("/bin/bash", "-lc")
    assert "conda run -n DEEPLABCUT" in command
    assert f"python -I -u {shlex.quote(str(script.resolve()))} --run-request {shlex.quote(str(request.resolve()))}" in command


def test_windows_deeplabcut_analysis_uses_explicit_environment_python(tmp_path, windows_conda):
    conda, prefix = windows_conda
    prefix.mkdir(parents=True)
    python = prefix / "python.exe"
    python.touch()
    script = tmp_path / "pipeline bridge.py"
    request = tmp_path / "request file.json"

    assert deeplabcut_analysis_arguments(script, request, platform="win32") == (
        str(conda),
        "run",
        "-p",
        str(prefix),
        "--no-capture-output",
        str(python),
        "-I",
        "-u",
        str(script.resolve()),
        "--run-request",
        str(request.resolve()),
    )


def test_windows_deeplabcut_analysis_requires_python_in_target_environment(tmp_path, windows_conda):
    _, prefix = windows_conda
    prefix.mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="install-dlc"):
        deeplabcut_analysis_arguments(tmp_path / "bridge.py", tmp_path / "request.json", platform="win32")


def test_windows_probe_excludes_workspace_deeplabcut_folder(tmp_path, monkeypatch, windows_conda):
    (tmp_path / "deeplabcut").mkdir()
    conda, prefix = windows_conda
    prefix.mkdir(parents=True)
    python = prefix / "python.exe"
    python.touch()
    monkeypatch.setattr(deeplabcut_environment_adapter, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        deeplabcut_environment_adapter, "manual_pipeline_output_folders", lambda: SimpleNamespace(root=tmp_path)
    )
    adapter = deeplabcut_environment_adapter.DeepLabCutEnvironmentAdapter()
    ((_, probe),) = adapter.prepare(DEEPLABCUT_CHECK_COMMAND, tmp_path)
    ((_, launch),) = adapter.prepare(DEEPLABCUT_LAUNCH_COMMAND, tmp_path)

    conda_run = (str(conda), "run", "-p", str(prefix), "--no-capture-output", str(python), "-I", "-u", "-c")
    assert probe.arguments == (*conda_run, deeplabcut_conda_commands.DEEPLABCUT_PROBE_CODE)
    assert launch.arguments == (*conda_run, "from deeplabcut import launch_dlc; launch_dlc()")
    # Emulate the environment's Python with no site packages installed.
    result = subprocess.run(
        [sys.executable, "-S", *probe.arguments[6:]], cwd=probe.cwd, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "No module named 'deeplabcut'" in result.stderr


def test_windows_deeplabcut_install_creates_or_repairs_with_the_same_conda(tmp_path, windows_conda):
    conda, prefix = windows_conda
    recipe = tmp_path / "App files" / "DEEPLABCUT.yaml"
    _, create = deeplabcut_install_arguments(recipe, platform="win32")
    assert create == (str(conda), "env", "create", "-n", "DEEPLABCUT", "-f", str(recipe.resolve()))

    prefix.mkdir(parents=True)
    _, repair = deeplabcut_install_arguments(recipe, platform="win32")
    assert repair == (str(conda), "env", "update", "-p", str(prefix), "-f", str(recipe.resolve()))


@pytest.mark.parametrize(("pip_exit", "probe_exit"), [(0, 0), (1, 0), (0, 1)])
def test_windows_repair_installs_into_existing_python_before_checking(
    tmp_path, monkeypatch, windows_conda, pip_exit, probe_exit
):
    conda, prefix = windows_conda
    pip_module = prefix / "Lib" / "site-packages" / "pip" / "__main__.py"
    pip_module.parent.mkdir(parents=True)
    pip_module.touch()
    python = prefix / "python.exe"
    python.touch()
    monkeypatch.setattr(deeplabcut_environment_adapter, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        deeplabcut_environment_adapter, "manual_pipeline_output_folders", lambda: SimpleNamespace(root=tmp_path)
    )
    environment = DeepLabCutEnvironmentUseCases(deeplabcut_environment_adapter.DeepLabCutEnvironmentAdapter())
    executed = []

    def run(command, output):
        executed.append(command.arguments)
        return ExternalCommandResult(pip_exit if len(executed) == 1 else probe_exit, "")

    result = environment.run_command(
        DEEPLABCUT_INSTALL_COMMAND, tmp_path, SimpleNamespace(run=run), lambda _: None
    )

    conda_run = (str(conda), "run", "-p", str(prefix), "--no-capture-output", str(python), "-I", "-u")
    assert executed[0] == (*conda_run, *deeplabcut_conda_commands.DEEPLABCUT_PIP_ARGUMENTS)
    assert "--no-user" in executed[0]
    assert result.returncode == (pip_exit or probe_exit)
    if pip_exit:
        assert len(executed) == 1
    else:
        assert executed[1:] == [(*conda_run, "-c", deeplabcut_conda_commands.DEEPLABCUT_PROBE_CODE)]


def test_windows_conda_executable_can_use_a_condabin_path(tmp_path, monkeypatch):
    monkeypatch.delenv("CONDA_EXE", raising=False)
    root = tmp_path / "Miniforge installation"
    conda_bat = root / "condabin" / "conda.bat"
    conda_exe = root / "Scripts" / "conda.exe"
    conda_exe.parent.mkdir(parents=True)
    conda_exe.touch()
    monkeypatch.setattr(deeplabcut_conda_commands.shutil, "which", lambda name: {"conda.bat": str(conda_bat)}.get(name))

    assert deeplabcut_conda_commands.windows_conda_executable() == str(conda_exe)
