"""One progress reporter per build, shared by the worker and its status page."""

import sys
from dataclasses import dataclass
from time import monotonic

LOG_INTERVAL = 15


@dataclass(frozen=True)
class Status:
    message: str
    done: int = 0
    total: int = 0


class Progress:
    def __init__(self):
        self.started = monotonic()
        self.status = Status("Начинаем сборку")
        self.duration = None
        self._stage = None
        self._last_log = self.started

    @property
    def elapsed(self):
        return self.duration if self.duration is not None else int(monotonic() - self.started)

    def report(self, stage, detail="", *, done=0, total=0):
        # Publish a complete message on every update, even between log entries.
        if total:
            detail = f"{done} из {total}"
        self.status = Status(f"{stage} · {detail}" if detail else stage, done, total)
        now = monotonic()
        if stage != self._stage or now - self._last_log >= LOG_INTERVAL:
            print(f"[{self.elapsed} с] {self.status.message}", file=sys.stderr, flush=True)
            self._stage = stage
            self._last_log = now

    def finish(self):
        self.duration = self.elapsed
        self.report("Номер готов")


def quiet(stage, detail="", *, done=0, total=0):
    """Library callers can render individual editions without console output."""
