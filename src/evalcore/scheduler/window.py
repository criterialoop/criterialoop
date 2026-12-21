"""Active execution time-window parsing and overnight scheduling helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta

_WINDOW_RE = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")


@dataclass(frozen=True)
class ActiveWindow:
    start: time
    end: time
    raw: str

    @classmethod
    def parse(cls, spec: str) -> ActiveWindow:
        cleaned = spec.strip()
        m = _WINDOW_RE.match(cleaned)
        if not m:
            raise ValueError(
                f"Invalid active window '{spec}'. Expected HH:MM-HH:MM (24-hour clock)."
            )
        sh, sm, eh, em = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
        if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
            raise ValueError(f"Active window hours/minutes out of range: '{spec}'")
        return cls(start=time(sh, sm), end=time(eh, em), raw=cleaned)

    def is_active(self, now: datetime) -> bool:
        t = now.time().replace(tzinfo=None)
        if self.start == self.end:
            return True
        if self.start < self.end:
            return self.start <= t < self.end
        # Midnight-crossing window, e.g. 23:00-07:30
        return t >= self.start or t < self.end

    def seconds_until_open(self, now: datetime) -> int:
        if self.is_active(now):
            return 0
        base_now = now.replace(tzinfo=None)
        today_start = datetime.combine(base_now.date(), self.start)
        if base_now < today_start:
            target = today_start
        else:
            target = today_start + timedelta(days=1)
        return max(1, int((target - base_now).total_seconds()))
