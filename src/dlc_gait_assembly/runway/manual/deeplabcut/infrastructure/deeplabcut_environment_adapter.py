"""Build platform commands, resolve terminal directories, and manage manual DLC artifacts."""

import shlex
import subprocess
import sys
from pathlib import Path

from dlc_gait_assembly.runway.manual.deeplabcut.business.deeplabcut_environment_use_cases import (
    DEEPLABCUT_CHECK_COMMAND,
    DEEPLABCUT_INSTALL_COMMAND,
    DEEPLABCUT_LAUNCH_COMMAND,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_conda_commands import (
    DEEPLABCUT_LAUNCH_CODE,
    DEEPLABCUT_PIP_ARGUMENTS,
    DEEPLABCUT_PROBE_CODE,
    deeplabcut_environment_file,
    deeplabcut_install_arguments,
    deeplabcut_python_arguments,
    deeplabcut_run_display,
)
from dlc_gait_assembly.runway.manual.deeplabcut.infrastructure.deeplabcut_output_organizer import (
    organize_manual_deeplabcut_outputs,
)
from dlc_gait_assembly.shared.business.external_command_contracts import ExternalCommand
from dlc_gait_assembly.shared.infrastructure.external_process_runner import ExternalProcessSession
from dlc_gait_assembly.shared.infrastructure.workspace_path_resolver import manual_pipeline_output_folders


class DeepLabCutEnvironmentAdapter:
    def __init__(self):
        self.folders = manual_pipeline_output_folders()
        self.recipe = deeplabcut_environment_file(None)
        self.installable = self.recipe.is_file()
        self.cwd = self.folders.root

    def prepare(self, command, cwd):
        if command == DEEPLABCUT_INSTALL_COMMAND:
            if not self.installable:
                raise FileNotFoundError(f"DeepLabCut environment file was not found at {self.recipe}.")
            bootstrap = deeplabcut_install_arguments(self.recipe, platform=sys.platform)
            if bootstrap is not None:
                display, arguments = bootstrap
                yield display, ExternalCommand(arguments, cwd)
            yield self._python_command(DEEPLABCUT_PIP_ARGUMENTS, cwd)
            yield self._python_command(("-c", DEEPLABCUT_PROBE_CODE), cwd)
            return
        if command in {DEEPLABCUT_LAUNCH_COMMAND, DEEPLABCUT_CHECK_COMMAND}:
            code = DEEPLABCUT_LAUNCH_CODE if command == DEEPLABCUT_LAUNCH_COMMAND else DEEPLABCUT_PROBE_CODE
            yield self._python_command(("-c", code), cwd)
            return
        windows = sys.platform.startswith("win")
        arguments = ("cmd.exe", "/d", "/s", "/c", command) if windows else ("/bin/zsh", "-lc", command)
        yield command, ExternalCommand(arguments, cwd)

    def _python_command(self, python_arguments, cwd):
        arguments = deeplabcut_python_arguments(*python_arguments, platform=sys.platform, shell="/bin/zsh")
        display = (
            subprocess.list2cmdline(arguments) if sys.platform.startswith("win")
            else deeplabcut_run_display(*python_arguments)
        )
        return display, ExternalCommand(arguments, cwd)

    def change_directory(self, command, cwd):
        if sys.platform.startswith("win"):
            # The built-in cd command takes a single path, including spaces and backslashes.
            directory = command[2:].strip() or None
            if directory and directory.startswith('"') and directory.endswith('"'):
                directory = directory[1:-1]
        else:
            parts = shlex.split(command)
            if len(parts) > 2:
                raise ValueError("cd: expected one directory")
            directory = parts[1] if len(parts) == 2 else None
        target = Path.home() if directory is None else Path(directory).expanduser()
        target = (cwd / target).resolve() if not target.is_absolute() else target.resolve()
        if not target.is_dir():
            raise FileNotFoundError(f"cd: no such directory: {target}")
        return target

    def organize_outputs(self):
        return organize_manual_deeplabcut_outputs(self.folders)

    def session(self):
        return ExternalProcessSession()
