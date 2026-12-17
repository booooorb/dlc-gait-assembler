"""Repair a Windows Conda environment that has Python but no DeepLabCut."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from dlc_gait_assembly.runway.manual.deeplabcut.business.deeplabcut_environment_use_cases import (
    DEEPLABCUT_CHECK_COMMAND,
    DEEPLABCUT_INSTALL_COMMAND,
    DeepLabCutEnvironmentUseCases,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_bridge_client import run_bridge_request
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_conda_commands import (
    DEEPLABCUT_ENV_NAME,
    deeplabcut_python_arguments,
    windows_conda_executable,
    windows_deeplabcut_prefix,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_environment_adapter import (
    DeepLabCutEnvironmentAdapter,
)
from dlc_gait_assembly.shared.business.external_command_contracts import ExternalCommand


def log(message):
    print(message, end="", flush=True)


def main():
    with TemporaryDirectory(prefix="gait-dlc-install-", ignore_cleanup_errors=True) as temporary:
        root = Path(temporary)
        envs_dir = root / "Conda environments"
        prefix = envs_dir / DEEPLABCUT_ENV_NAME
        os.environ["CONDA_ENVS_PATH"] = str(envs_dir)
        os.environ["DLC_GAIT_WORKSPACE"] = str(root / "Workspace")
        os.environ["CONDA_EXE"] = str(Path(os.environ["CONDA"]) / "Scripts" / "conda.exe")
        adapter = DeepLabCutEnvironmentAdapter()
        environment = DeepLabCutEnvironmentUseCases(adapter)
        session = environment.new_session()
        conda = windows_conda_executable()
        bootstrap = ExternalCommand(
            (
                conda, "create", "--yes", "--override-channels", "-c", "conda-forge",
                "-p", str(prefix), "python=3.10", "pip",
            ),
            adapter.cwd,
        )
        assert session.run(bootstrap, log).returncode == 0
        assert windows_deeplabcut_prefix(conda) == prefix

        def run(command):
            return environment.run_command(command, adapter.cwd, session, log)

        missing = run(DEEPLABCUT_CHECK_COMMAND)
        assert missing.returncode != 0 and "No module named 'deeplabcut'" in missing.output, missing

        os.environ["PIP_USER"] = "1"
        assert run(DEEPLABCUT_INSTALL_COMMAND).returncode == 0
        assert run(DEEPLABCUT_CHECK_COMMAND).returncode == 0
        gui_check = deeplabcut_python_arguments("-c", "from deeplabcut import launch_dlc")
        assert session.run(ExternalCommand(gui_check, adapter.cwd), log).returncode == 0

        report = run_bridge_request({"operation": "analyze", "jobs": []}, 0, "analysis", "", "Analysis", None)
        assert report == {"results": []}, report
        print("Installed DeepLabCut, imported its GUI, and verified the analysis bridge on Windows.")


if __name__ == "__main__":
    main()
