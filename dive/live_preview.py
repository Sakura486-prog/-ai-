"""Local-only latest-frame view of the existing Windows game capture.

No producer queue, no provider, no game input, and no persistent pixels.
Rendering runs only on the Tk thread. The worker publishes a privacy status
and a small visual reference, never a stream of frames to the UI queue.
"""
from threading import Lock
import time

from scene import BLOCKED, START, Scene, cv2, np


class LivePreview:
    def __init__(self, pull, *, clock=time.monotonic, history=None, history_allowed=None):
        self._pull=pull
        self._history=history
        self._history_allowed=history_allowed or (lambda: True)
        self._clock=clock
        self._lock=Lock()
        self._policy=("pending","",None,None)
        self._closed=False
        self._last=None
        self._seen_at=None
        self._last_view=None
        self._next=0.0
        self._redaction_seq=0
        self._policy_serial=0
        self._seen_policy=-1

    def close(self):
        with self._lock:
            self._closed=True
            self._policy=("pending","",None,None)
            self._redaction_seq+=1
            if self._history is not None:
                self._history.clear(close=True)

    @staticmethod
    def luminance(im):
        return cv2.resize(cv2.cvtColor(im[39:549,12:947],cv2.COLOR_BGR2GRAY),
                          (24,13),interpolation=cv2.INTER_AREA).astype(np.int16)

    @staticmethod
    def private_transition(old, latest):
        # Do not show a newly darkened/covered screen until the normal reader
        # sees it. Ignore dynamic central artwork when both chrome bands stay.
        d=old-latest
        if np.mean((d>24)&(latest<.81*old)) > .68:
            return True
        m=np.abs(d)
        return (
            np.mean(m[:3]>37)>.69 and np.mean(m[-2:]>37)>.64
            and np.mean(m>36)>.58
        )

    def classify(self,scene):
        # Worker-only metadata. Keep known sensitive screens black and never
        # allow the raw preview to start before the first local screen check.
        if scene.page==BLOCKED or getattr(scene,"risk_code",None):
            p=("blocked","",None,None)
        else:
            try:
                p=("okay",scene.page,self._clock(),self.luminance(scene.im))
            except (ValueError,cv2.error):
                p=("pending","",None,None)
        with self._lock:
            if self._closed:
                return
            if self._policy[0]!=p[0]:
                self._redaction_seq+=1
            self._policy=p
            self._policy_serial+=1
            if p[0]!="okay" and self._history is not None:
                self._history.clear()

    def snapshot(self):
        """On demand: only a current, classified, game-cropped and masked WGC frame."""
        with self._lock:
            if self._closed: return "closed","",None
            mode,page,_,reference=self._policy
            rev=self._policy_serial
        if mode!="okay": return mode,"",None
        try:
            stamp,img=self._pull(None)
            if stamp is None or img is None or not (0<=self._clock()-stamp<=.64):
                return "stale","",None
            if self.private_transition(reference,self.luminance(img)):
                return "checking","",None
            pic=Scene(img,START).picture(marked=False)
        except Exception:
            return "missing","",None
        with self._lock:
            if self._closed or rev!=self._policy_serial or self._policy[0]!="okay":
                return "checking","",None
            return "live",page,pic

    def poll(self):
        """Return status and optionally one new sanitized Pillow frame."""
        now=self._clock()
        keep=False
        if self._history is not None:
            try:
                keep=self._history_allowed()
            except (RuntimeError,OSError):
                pass
            if not keep:
                self._history.clear()
        with self._lock:
            if self._closed:
                return "closed","",None
            mode,page, checked, reference=self._policy
            privacy=self._redaction_seq
            serial=self._policy_serial
        if mode!="okay":
            self._last_view=None
            return mode,"",None
        if now<self._next:
            return self._last_view or "checking",page,None
        self._next=now+.077
        self._seen_policy,old_policy=serial,self._seen_policy
        need_cover_recheck=self._last_view in (None,"checking","missing","stale") and old_policy!=serial
        try:
            stamp,image=self._pull(None if need_cover_recheck else self._last)
        except Exception:
            # A native capture can throw during window close or resize.
            # This optional consumer must not terminate the Tk timer.
            self._last_view="missing"
            return "missing",page,None
        if stamp is None:
            self._last_view="missing"
            return "missing",page,None
        if image is None:
            if self._seen_at is None or now-self._seen_at>.64:
                self._last_view="stale"
                return "stale",page,None
            return self._last_view or "checking",page,None
        self._last=stamp
        self._seen_at=now
        if self.private_transition(reference,self.luminance(image)):
            self._last_view="checking"
            return "checking",page,None
        # Reuse the same game crop and its privacy band, with the wider mask
        # for all frames while the live location is between classifications.
        view=Scene(image,START).picture(marked=False)
        with self._lock:
            if self._closed:
                return "closed","",None
            if self._redaction_seq!=privacy:
                self._last_view=None
                return self._policy[0] if self._policy[0]!="okay" else "checking",self._policy[1],None
            if keep and serial==self._policy_serial:
                self._history.record(stamp,view)
        self._last_view="live"
        return "live",page,view

