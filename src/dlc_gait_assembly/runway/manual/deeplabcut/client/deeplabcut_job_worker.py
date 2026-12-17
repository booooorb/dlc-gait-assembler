"""Translate an injected command session's output and completion into Qt signals."""

from PySide6.QtCore import QThread, Signal


class DeepLabCutJobWorker(QThread):
    output_received = Signal(str)
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, session, prepare_command, parent=None, *, terminal_command=None):
        super().__init__(parent)
        self.session = session
        self.prepare_command = prepare_command
        self.terminal_command = terminal_command

    def run(self):
        try:
            display, command = self.prepare_command()
            if self.terminal_command is not None and display != self.terminal_command:
                self.output_received.emit(display + "\n")
            self.completed.emit(self.session.run(command, self.output_received.emit))
        except Exception as exc:
            self.failed.emit(str(exc))

    def send_input(self, text):
        self.session.write(text + "\n")

    def cancel(self):
        self.session.cancel()
