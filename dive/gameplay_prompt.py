"""Editable local gameplay hints, separate from provider credentials and run history."""
import json
import os
from pathlib import Path
import re
import tempfile

MAX_HINT_BYTES=620
DEFAULT_HINT=(
    "《咒术回战 幻影夜行》是回合制RPG。主页→关卡→主线关卡→「原作再现」；推进原作解锁福冈分校，带锁先跳过。"
    "选已开放未通关的关卡，AP仅按授权。按回合选技能，同回合两名角色的必杀可连携；自动或倍速可见且符合目标再用。"
    "剧情、加载和结算等新状态，看到结果再推进。任务、礼物是领奖入口；派遣和扫荡看解锁与回执。"
    "依当前画面只决定下一步；卡住说明最近看到的页面、障碍和下一步。F9最新指令优先。"
)
_PRIVATE=re.compile(
    r"\bsk-[a-z0-9_-]{12,}\b|[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}|"
    r"(?:帐号|账号|账户|UID|API[ _-]*KEY|密码|口令|验证码|密钥|手机号)\s*[:=：]\s*\S+",
    re.I,
)


def hint_safe(text):
    if not isinstance(text,str):
        raise ValueError("前置提示必须是文字")
    clean=" ".join(text.split())
    if len(clean.encode("utf-8"))>MAX_HINT_BYTES:
        raise ValueError("提示太长，请缩到约 200 个汉字以内（最多 620 个 UTF-8 字节）。")
    if _PRIVATE.search(clean):
        raise ValueError("前置提示只写玩法，不保存账号、邮件、密码、验证码或 API Key。")
    return clean


class PromptSettings:
    def __init__(self,path=None):
        root=Path(os.environ.get("LOCALAPPDATA") or Path.home()/"AppData"/"Local")
        self.path=Path(path) if path is not None else root/"PhantomPilot"/"gameplay-prompt.json"

    def load(self):
        try:
            if self.path.stat().st_size>4096:
                raise ValueError("settings too large")
            v=json.loads(self.path.read_text("utf-8"))
            if v.get("version")!=1 or v.get("mode") not in ("default","custom","disabled"):
                raise ValueError("settings version")
            mode=v["mode"]
            return mode,hint_safe(v.get("text","")) if mode=="custom" else "",v.get("share_remote") is True
        except (OSError,ValueError,TypeError,AttributeError):
            return "default","",False

    @staticmethod
    def display(mode,text):
        return DEFAULT_HINT if mode=="default" else text if mode=="custom" else ""

    def snapshot(self,*,external):
        mode,text,remote=self.load()
        if external and not remote:
            return ""
        return self.display(mode,text)

    def save(self,mode,text="",share_remote=False):
        if mode not in ("default","custom","disabled"):
            raise ValueError("未知提示词设置")
        text=hint_safe(text) if mode=="custom" else ""
        if mode=="custom" and not text:
            raise ValueError("内容是空的；如需关闭，请点「清空并关闭」。")
        v={"version":1,"mode":mode,"text":text,"share_remote":share_remote is True and mode!="disabled"}
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=None
        try:
            with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=self.path.parent,
                                             prefix="prompt-",suffix=".tmp",delete=False) as f:
                temp=Path(f.name)
                json.dump(v,f,ensure_ascii=False)
            os.replace(temp,self.path)
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass


