"""Optional, memory-only visual observations from the existing privacy-filtered preview."""
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from uuid import uuid4
import json
import os

import numpy as np
from PIL import Image

ANCHOR = (
    "多帧视觉：A 是当前决策画面，所有点击坐标仅以 A 整张图为准。"
    "B、C 只用于判断过程和短时反馈；历史图上的控件若不在 A，不要点击。"
    "缺帧表示没有可附图的证据，不代表点击失败。"
)


class FramePreference:
    def __init__(self, path=None):
        root=Path(os.environ.get("LOCALAPPDATA") or Path.home()/"AppData"/"Local")
        self.path=Path(path) if path else root/"PhantomPilot"/"vision-frames.json"

    def load(self):
        try:
            doc=json.loads(self.path.read_text("utf-8"))
            return isinstance(doc,dict) and doc.get("enabled") is True
        except (OSError,ValueError):
            return False

    def save(self, enabled):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.path.with_name(self.path.name+"."+uuid4().hex+".tmp")
        try:
            tmp.write_text(json.dumps({"enabled":bool(enabled)})+"\n",encoding="utf8")
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)


@dataclass(frozen=True)
class Sample:
    stamp: float
    picture: Image.Image
    small: np.ndarray


@dataclass(frozen=True)
class FrameBundle:
    current: Image.Image
    earlier: Sample | None
    feedback: Sample | None
    stamp: float | None
    click: float | None


def roles(image, *, local=False):
    """List of (caption, image or None) in display order for all transports."""
    if not isinstance(image,FrameBundle):
        return [("",image)]
    output=[(ANCHOR+"\nA 当前帧 · 0.00s（唯一坐标基准）",image.current)]
    prior=image.earlier
    if prior is None:
        output.append(("B 约 0.5s 前 · 无可用帧",None))
    else:
        output.append((f"B 历史帧 · 距当前 {prior.stamp-image.stamp:+.2f}s",
                       _extra(prior,local)))
    post=image.feedback
    if post is None:
        if image.click is None:
            reason="尚无本助手已发送的点击"
        else:
            reason="无可用的独立帧（捕获未到、重合或被遮蔽）"
        output.append(("C 上一击后 0–0.5s · "+reason,None))
    else:
        output.append((
            f"C 上一击反馈 · 点击后 {post.stamp-image.click:+.2f}s，距当前 {post.stamp-image.stamp:+.2f}s",
            _extra(post,local),
        ))
    return output


def _extra(sample, local):
    pic=sample.picture
    return pic.resize((448,252),Image.Resampling.LANCZOS) if local else pic


def openai_blocks(image, encode, *, local=False):
    blocks=[]
    for caption,pic in roles(image,local=local):
        if caption:
            blocks.append({"type":"text","text":caption})
        if pic is not None:
            blocks.append({"type":"image_url","image_url":{"url":encode(pic)}})
    return blocks


def fingerprint(pic):
    return np.asarray(pic.convert("L").resize((48,27),Image.Resampling.BILINEAR),dtype=np.int16)


def contrast(a,b):
    # Compare a small, changing region instead of diluting one-line toasts
    # over the whole scene. Adjacent pixels can carry the same short notice.
    if a is None or b is None:
        return 0.0
    delta=np.abs(a-b).ravel()
    n=len(delta)//12
    return float(np.partition(delta,-n)[-n:].mean())


class FrameMemory:
    """One bounded producer, one reader. Purely advisory; never delays a model turn."""
    def __init__(self):
        self._lock=Lock()
        self._recent=deque(maxlen=14)
        self._after=deque(maxlen=8)
        self._click=None
        self._before=None
        self._closed=False

    def record(self, stamp, picture):
        if stamp is None or picture is None:
            return
        thumb=picture.resize((640,360),Image.Resampling.BILINEAR)
        sample=Sample(stamp,thumb,fingerprint(thumb))
        with self._lock:
            if self._closed or (self._recent and stamp<=self._recent[-1].stamp):
                return
            self._recent.append(sample)
            if self._click is not None and 0<stamp-self._click<=.50:
                self._after.append(sample)

    def clicked(self, stamp):
        """Called only after the native left-button-down was accepted."""
        with self._lock:
            if self._closed:
                return
            self._click=stamp
            old=next((s for s in reversed(self._recent) if 0<=stamp-s.stamp<=.7),None)
            self._before=old.small if old is not None else None
            self._after=deque(
                (s for s in self._recent if 0<s.stamp-stamp<=.5),maxlen=8,
            )

    def clear(self, *, close=False):
        with self._lock:
            self._recent.clear()
            self._after.clear()
            self._click=self._before=None
            self._closed|=bool(close)

    def bundle(self, current, stamp):
        # Do not use capture frames which arrived after the current frame used
        # by the decision, even if local OCR/inspection took some time.
        with self._lock:
            if self._closed:
                return current
            past,after=tuple(self._recent),tuple(self._after)
            when,pre=self._click,self._before
        if stamp is None:
            return FrameBundle(current,None,None,None,when)
        now=fingerprint(current)
        eligible=[s for s in after if s.stamp<stamp]
        # Prefer a visibly distinct moment, rather than the last frame only.
        # When a toast vanishes before A, its contrast with A earns a bonus.
        post=max(eligible,key=lambda s:(
            contrast(s.small,pre if pre is not None else now)+.65*contrast(s.small,now),
            -abs(s.stamp-when-.30),
        ),default=None)
        candidates=[s for s in past if .24<=stamp-s.stamp<=.82
                    and (post is None or post.stamp!=s.stamp)]
        prior=min(candidates,key=lambda s:abs(stamp-s.stamp-.50),default=None)
        return FrameBundle(current,prior,post,stamp,when)

