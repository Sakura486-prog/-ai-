"""Per-run explicit steering; no file, system-wide keylog or provider of its own."""
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
import re
from threading import Lock

_SECRET=re.compile(r"\bsk-[a-z0-9_-]{16,}\b|(?:api.?key|密码|验证码|口令|密钥)\s*[:=：]\s*\S+",re.I)


class SteeringInterrupted(RuntimeError):
    """A specific decision lost permission before commit; no click was sent."""


@dataclass(frozen=True)
class Ticket:
    epoch:int
    notes:tuple
    dialogue:tuple=()


def safe_reply(value):
    if not isinstance(value,str):
        return ""
    s=" ".join(value.split())
    return _SECRET.sub("[已省略敏感内容]",s)[:155]


class RunSteering:
    def __init__(self):
        self._lock=Lock()
        self._epoch=0
        self._phase="running"
        self._notes=deque(maxlen=4)
        self._dialogue=deque(maxlen=6)

    def state(self):
        with self._lock:
            return self._phase,self._epoch

    def pause(self,ticket=None):
        with self._lock:
            if ticket is not None and (self._phase!="running" or self._epoch!=ticket.epoch):
                raise SteeringInterrupted("旧决定未发送")
            if self._phase=="closed":
                return None
            if self._phase!="editing":
                self._epoch+=1
                self._phase="editing"
            return self._epoch

    def submit(self,text=""):
        text=text.strip()
        if len(text)>260:
            raise ValueError("一条指令最多 260 字。")
        if _SECRET.search(text):
            raise ValueError("中途指令里不要放密码、验证码或 API Key。")
        with self._lock:
            if self._phase!="editing":
                return None
            if text:
                self._notes.append(text)
                self._dialogue.append(("用户",text))
            self._epoch+=1
            self._phase="waiting"
            return self._epoch

    def inject(self,text):
        '''Issue an in-run cue atomically; a past uncommitted click cannot survive.'''
        text=text.strip()
        if not text or len(text)>260: raise ValueError("一条指令须为 1 至 260 字。")
        if _SECRET.search(text): raise ValueError("指令里不要放密码、验证码或 API Key。")
        with self._lock:
            if self._phase=="closed": return None
            self._epoch+=1
            self._notes.append(text)
            self._dialogue.append(("用户",text))
            self._phase="waiting"
            return self._epoch

    def ticket(self, ready):
        with self._lock:
            if self._phase=="waiting" and ready:
                self._phase="running"
            if self._phase!="running":
                return None
            return Ticket(self._epoch,tuple(self._notes),tuple(self._dialogue))

    def model_note(self,epoch,text):
        msg=safe_reply(text)
        if not msg:
            return False
        with self._lock:
            if self._phase=="closed" or self._epoch!=epoch:
                return False
            item=("模型",msg)
            if not self._dialogue or self._dialogue[-1]!=item:
                self._dialogue.append(item)
            return True

    def current(self,ticket):
        if ticket is None:
            return False
        with self._lock:
            return self._phase=="running" and self._epoch==ticket.epoch

    @contextmanager
    def commit(self,ticket):
        # Only cover the tiny input-commit or event enqueue, not inference,
        # device polling, shell commands, or mouse-down holds.
        with self._lock:
            if ticket is None or self._phase!="running" or self._epoch!=ticket.epoch:
                raise SteeringInterrupted("旧决定未发送")
            yield

    def close(self):
        with self._lock:
            self._phase="closed"
            self._notes.clear()
            self._dialogue.clear()

