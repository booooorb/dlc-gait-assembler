"""Resolve the DeepLabCut interpreter and construct Conda commands."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from dlc_gait_assembly.shared.infrastructure.packaged_resource_reader import resource_path

DEEPLABCUT_ENV_NAME = "DEEPLABCUT"
DEEPLABCUT_ENVIRONMENT_FILE = "DEEPLABCUT.yaml"
DEEPLABCUT_PROBE_CODE = "from deeplabcut import analyze_videos; print('DeepLabCut is ready.')"
DEEPLABCUT_LAUNCH_CODE = "from deeplabcut import launch_dlc; launch_dlc()"
DEEPLABCUT_PIP_ARGUMENTS = (
    "-m", "pip", "install", "--no-input", "--no-user", "deeplabcut[gui,modelzoo,wandb]~=3.0.3"
)
# The manual workspace contains a deeplabcut output folder Python can import as a namespace package.
DEEPLABCUT_PYTHON_OPTIONS = ("-I", "-u")
POSIX_CONDA_PROFILE_CANDIDATES = (
    "$HOME/anaconda3/etc/profile.d/conda.sh",
    "$HOME/miniconda3/etc/profile.d/conda.sh",
    "/opt/anaconda3/etc/profile.d/conda.sh",
    "/opt/miniconda3/etc/profile.d/conda.sh",
)
WINDOWS_CONDA_BAT_CANDIDATES = (
    "%USERPROFILE%\\miniforge3\\condabin\\conda.bat",
    "%USERPROFILE%\\anaconda3\\condabin\\conda.bat",
    "%USERPROFILE%\\miniconda3\\condabin\\conda.bat",
    "%LOCALAPPDATA%\\miniforge3\\condabin\\conda.bat",
    "%LOCALAPPDATA%\\anaconda3\\condabin\\conda.bat",
    "%LOCALAPPDATA%\\miniconda3\\condabin\\conda.bat",
    "C:\\ProgramData\\miniforge3\\condabin\\conda.bat",
    "C:\\ProgramData\\anaconda3\\condabin\\conda.bat",
    "C:\\ProgramData\\miniconda3\\condabin\\conda.bat",
)


def deeplabcut_environment_file(project_root: Path) -> Path:
    return resource_path("environments", "DEEPLABCUT.yaml")


def deeplabcut_analysis_arguments(
    script_path: Path, request_path: Path, platform: str | None = None
) -> tuple[str, ...]:
    return deeplabcut_python_arguments(
        str(script_path.expanduser().resolve()),
        "--run-request",
        str(request_path.expanduser().resolve()),
        platform=platform,
    )


def deeplabcut_python_arguments(
    *arguments: str, platform: str | None = None, shell: str = "/bin/bash"
) -> tuple[str, ...]:
    if is_windows(platform):
        conda = windows_conda_executable()
        prefix = windows_deeplabcut_prefix(conda)
        python = prefix / "python.exe" if prefix is not None else None
        if python is None or not python.is_file():
            raise FileNotFoundError(
                "Could not find Python in the DEEPLABCUT environment. Run install-dlc in the DeepLabCut console."
            )
        # Keep Conda activation for DLLs and environment variables, and bypass Windows PATH lookup for Python.
        return (
            conda, "run", "-p", str(prefix), "--no-capture-output", str(python), *DEEPLABCUT_PYTHON_OPTIONS, *arguments
        )
    return (shell, "-lc", posix_conda_command(deeplabcut_run_display(*arguments)))


def windows_deeplabcut_prefix(conda: str) -> Path | None:
    try:
        result = subprocess.run(
            [conda, "info", "--json"],
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        envs_dirs = json.loads(result.stdout)["envs_dirs"]
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        raise RuntimeError(f"Conda could not list its environment directories.\n{detail}") from exc
    except (subprocess.TimeoutExpired, ValueError, KeyError) as exc:
        raise RuntimeError(f"Conda could not list its environment directories. {exc}") from exc
    for envs_dir in envs_dirs:
        prefix = Path(envs_dir) / DEEPLABCUT_ENV_NAME
        if prefix.is_dir():
            return prefix
    return None


def windows_conda_executable() -> str:
    configured = os.environ.get("CONDA_EXE")
    if configured and Path(configured).suffix.casefold() == ".exe" and Path(configured).is_file():
        return configured
    executable = shutil.which("conda.exe")
    if executable:
        return executable
    batch = shutil.which("conda.bat")
    candidates = ([batch] if batch else []) + [os.path.expandvars(path) for path in WINDOWS_CONDA_BAT_CANDIDATES]
    for candidate in candidates:
        executable_path = Path(candidate).parent.parent / "Scripts" / "conda.exe"
        if executable_path.is_file():
            return str(executable_path)
    raise RuntimeError("Conda could not be found. Launch the app from a prompt with the gait-assembler environment active.")


def deeplabcut_install_arguments(
    environment_file: Path, platform: str | None = None
) -> tuple[str, tuple[str, ...]] | None:
    environment_file = Path(environment_file).expanduser().resolve()
    if is_windows(platform):
        conda = windows_conda_executable()
        prefix = windows_deeplabcut_prefix(conda)
        # Most failed installs already have Python and pip. Repair the Python packages directly.
        if prefix is not None and (prefix / "python.exe").is_file():
            if (prefix / "Lib" / "site-packages" / "pip" / "__main__.py").is_file():
                return None
        action = "create" if prefix is None else "update"
        target = ("-n", DEEPLABCUT_ENV_NAME) if prefix is None else ("-p", str(prefix))
        arguments = ("env", action, *target, "-f", str(environment_file))
        return subprocess.list2cmdline(("conda", *arguments)), (conda, *arguments)
    file_argument = shlex.quote(str(environment_file))
    create_args = f"env create -f {file_argument}"
    update_args = f"env update -f {file_argument}"
    display = f"conda {create_args} || conda {update_args}"
    return display, ("/bin/zsh", "-lc", posix_conda_command(display))


def deeplabcut_run_display(*python_arguments: str) -> str:
    command = ("conda", "run", "-n", DEEPLABCUT_ENV_NAME, "--no-capture-output", "python")
    return shlex.join((*command, *DEEPLABCUT_PYTHON_OPTIONS, *python_arguments))


def posix_conda_command(command: str) -> str:
    source_attempts = " || ".join(
        f'{{ [ -f "{candidate}" ] && . "{candidate}"; }}' for candidate in POSIX_CONDA_PROFILE_CANDIDATES
    )
    return f"command -v conda >/dev/null 2>&1 || {{ {source_attempts}; }}; {command}"


def is_windows(platform: str | None) -> bool:
    value = platform or sys.platform
    return value.startswith("win")
