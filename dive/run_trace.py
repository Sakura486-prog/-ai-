"""Local recent run metadata; never writes frames, OCR text or a user's goal."""

from collections import deque
from datetime import datetime
import json
import os
from pathlib import Path
import time

BUILD = "0.7.3"


class Timing:
    def __init__(self):
        self.values = {}

    def add(self, part, seconds):
        counter = self.values.setdefault(part, [0, 0.0, 0.0])
        counter[0] += 1
        counter[1] += seconds
        counter[2] = max(counter[2], seconds)

    def summary(self):
        return {
            k: {"calls": c, "total_s": round(total, 3), "max_s": round(peak, 3)}
            for k, (c, total, peak) in self.values.items()
        }


class RunTrace:
    def __init__(self, source, mode, model, limit, root=None):
        self.data = {
            "build": BUILD,
            "source": source,
            "mode": mode,
            "model": model,
            "decision_limit": limit,
            "started": datetime.now().astimezone().isoformat(timespec="seconds"),
            "status": "running",
            "pid": os.getpid(),
            "stale_total": 0,
            "consecutive_stale": 0,
        }
        d = Path(root) if root else Path(__file__).resolve().parent.parent / "run-state"
        self.file = d / ("vision-" + source + ".json")
        self.route = deque(maxlen=18)
        self.history = deque(maxlen=28)
        self.write()

    def observe(self, s, k):
        code = getattr(s, "risk_code", None)
        if code:
            self.data["risk_code"] = code
        if self.route and self.route[-1] == s.page and not k:
            return
        if not self.route or self.route[-1] != s.page:
            self.route.append(s.page)
        self.data["page"] = s.page
        if k:
            self.data["target"] = str(k)[:8]

    def event(self, *, event, page, key, reason):
        self.data.update(page=page, target=key, gate=reason)
        self.history.append(
            dict(
                at=round(time.time(), 2), event=event, page=page, key=key, reason=reason
            )
        )
        if event == "stale-before-click":
            self.data["stale_total"] += 1
            self.data["consecutive_stale"] += 1
            self.write()
        elif event == "button-verified":
            self.data["consecutive_stale"] = 0

    def finish(self, success, error=None, diagnostics=None):
        if diagnostics:
            self.data.update(diagnostics)
        self.data["status"] = "complete" if success else "stopped"
        self.data["finished"] = (
            datetime.now().astimezone().isoformat(timespec="seconds")
        )
        if error is not None:
            self.data["error_type"] = type(error).__name__
            # Don't persist free-form runtime output or OCR/model text.
        self.write()

    def write(self):
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            f = self.file.with_name(f".{self.file.name}.{os.getpid()}.tmp")
            with f.open("w", encoding="utf-8") as handle:
                json.dump(
                    dict(self.data, route=list(self.route), events=list(self.history)),
                    handle,
                    ensure_ascii=False,
                    indent=1,
                )
            os.replace(f, self.file)
        except OSError:
            pass
