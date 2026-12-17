"""Translate an injected command session's output and completion into Qt signals."""

from PySide6.QtCore import QThread, Signal


class DeepLabCutJobWorker(QThread):
    output_received = Signal(str)
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, session, execute, parent=None):
        super().__init__(parent)
        self.session = session
        self.execute = execute

    def run(self):
        try:
            self.completed.emit(self.execute(self.session, self.output_received.emit))
        except Exception as exc:
            self.failed.emit(str(exc))

    def send_input(self, text):
        self.session.write(text + "\n")

    def cancel(self):
        self.session.cancel()
