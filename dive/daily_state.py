"""Per-device crash journal. Stores checkpoints, not screenshots, IDs or credentials."""

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path


class Ledger:
    def __init__(self, directory, source, now=time.time):
        self.dir = Path(directory)
        self.file = self.dir / ("daily-" + source + ".json")
        self.lock = self.dir / ("daily-" + source + ".lock")
        self.now = now

    @contextmanager
    def acquire(self):
        import msvcrt

        self.dir.mkdir(parents=True, exist_ok=True)
        with self.lock.open("a+b") as f:
            if self.lock.stat().st_size == 0:
                f.write(b"1")
                f.flush()
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("已有一键日常正在运行；不会同时控制游戏") from exc
            try:
                yield self
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

    def load(self):
        if not self.file.exists():
            return {}
        try:
            data = json.loads(self.file.read_text("utf-8"))
            if data.get("version") != 1:
                raise ValueError("版本")
            if data.get("complete"):
                return {}
            if not data.get("pending") and self.now() - data["updated"] > 6 * 3600:
                return {}
            return data
        except (TypeError, ValueError, KeyError, OSError) as exc:
            raise RuntimeError(
                "日常进度记录无法读取，未操作；请核对后移走 " + self.file.name
            ) from exc

    def report(self, data):
        self._write(
            self.file.with_suffix(".summary.json"), dict(data, updated=self.now())
        )

    def last_report(self):
        path = self.file.with_suffix(".summary.json")
        return json.loads(path.read_text("utf-8")) if path.exists() else None

    def save(self, data):
        self._write(self.file, dict(data, version=1, updated=self.now()))

    def _write(self, path, data):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)


def for_device(dev):
    import hashlib

    name = dev.kind
    if name == "ADB":
        # Only a short digest of the connection name goes into the file name.
        name += "-" + hashlib.sha256(dev.serial.encode()).hexdigest()[:12]
    return Ledger(Path(__file__).resolve().parent.parent / "run-state", name)
