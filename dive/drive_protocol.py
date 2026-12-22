"""Normalize one model step. No device action or game-state inference here."""
import re
import unicodedata

from steering import safe_reply

RESOURCE_KEYS=frozenset("AERQ")
NAV_KEYS=frozenset("HBX")
REPLY={
    "reply-not-object":"模型回复不是可读的单个操作",
    "reply-incomplete":"模型回复不完整",
    "reply-action":"模型没有给出支持的操作类型",
    "reply-conflict":"模型回复包含不同的操作或坐标",
    "reply-coordinates":"点击少了可读的坐标",
    "reply-coordinate-range":"点击坐标不在截图坐标范围内",
    "reply-safety-intent":"点击的用途不明确",
    "reply-key":"模型没有指定有效的操作编号",
}


class VisionReplyError(RuntimeError):
    def __init__(self,code):
        self.code=code if code in REPLY else "reply-not-object"
        super().__init__(REPLY[self.code])


def unfence(text):
    if not isinstance(text,str):
        return text
    text=text.strip().lstrip("\ufeff")
    m=re.fullmatch(r"```(?:json)?\s*(.*?)\s*```",text,flags=re.I|re.S)
    return m[1] if m else text


def _text(value):
    return unicodedata.normalize("NFKC",value).strip() if isinstance(value,str) else ""


ACTIONS={
    "click":"CLICK","tap":"CLICK","left-click":"CLICK","点击":"CLICK","点按":"CLICK",
    "verified":"VERIFIED","daily":"DAILY","navigate":"NAVIGATE",
    "wait":"WAIT","hold":"WAIT","等待":"WAIT","done":"DONE","finished":"DONE","完成":"DONE",
    "stop":"STOP","pause":"STOP","停止":"STOP",
    "wait_input":"WAIT_INPUT","wait-input":"WAIT_INPUT","ask":"WAIT_INPUT","reply":"WAIT_INPUT",
}
INTENTS={
    "navigate":"navigate","navigation":"navigate","normal":"navigate","普通导航":"navigate","导航":"navigate",
    "select":"select","selecting":"select","选择":"select",
    "play":"play","gameplay":"play","battle":"play","战斗内":"play",
    "back":"back","close":"back","cancel":"back","返回":"back","关闭":"back",
    "read":"read","read-only":"read","view":"read","查看":"read",
}
_NUM=re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,4})?")


def _num(v):
    if type(v) in (int,float):
        return v
    t=_text(v)
    if _NUM.fullmatch(t):
        return float(t)
    return None


def parse_reply(raw):
    """Return (validated canonical decision, fixed rejection code, normalized)."""
    if not isinstance(raw,dict):
        return None,"reply-not-object",False
    outer=raw
    if isinstance(raw.get("action"),dict):
        if any(name in raw for name in ("type","kind","x","y","coordinates","point","actions","steps")):
            return None,"reply-conflict",False
        raw=raw["action"]
    if "actions" in raw or "steps" in raw:
        return None,"reply-conflict",False
    action_fields=[ACTIONS.get(_text(raw[name]).lower()) for name in ("action","type","kind") if name in raw]
    if not action_fields or None in action_fields:
        return None,"reply-action",False
    if len(set(action_fields))!=1:
        return None,"reply-conflict",False
    action=action_fields[0]
    result={"action":action}
    effect=_text(raw.get("effect",outer.get("effect",""))).lower()
    if effect:
        if effect not in ("ordinary","ordinary-resource","payment","premium","account","unknown-charge"):
            return None,"reply-safety-intent",False
        result["effect"]=effect
    receipt=_text(raw.get("receipt",outer.get("receipt",""))).lower()
    if receipt in ("confirmed","not-executed","pending"):
        result["receipt"]=receipt
    reply=safe_reply(raw.get("reply",outer.get("reply","")))
    if reply:
        result["reply"]=reply
    if action in ("WAIT","DONE","STOP","DAILY","WAIT_INPUT"):
        return result,None,outer.get("action")!=action
    if action in ("VERIFIED","NAVIGATE"):
        key=_text(raw.get("key",raw.get("id",""))).upper()
        if key not in (RESOURCE_KEYS if action=="VERIFIED" else NAV_KEYS):
            return None,"reply-key",False
        result["key"]=key
        return result,None,outer.get("action")!=action or raw.get("key")!=key

    planes=[]
    if "x" in raw or "y" in raw:
        planes.append((raw.get("x"),raw.get("y")))
    for field in ("position","point","coordinates"):
        if field not in raw:
            continue
        pair=raw[field]
        if isinstance(pair,dict):
            planes.append((pair.get("x"),pair.get("y")))
        elif isinstance(pair,list) and len(pair)==2:
            planes.append(tuple(pair))
        else:
            return None,"reply-coordinates",False
    if not planes:
        return None,"reply-coordinates",False
    values=[tuple(_num(v) for v in plane) for plane in planes]
    if any(x is None or y is None for x,y in values):
        return None,"reply-coordinates",False
    if len(set(values))!=1:
        return None,"reply-conflict",False
    x,y=values[0]
    if not (0<=x<=1000 and 0<=y<=1000):
        return None,"reply-coordinate-range",False
    labels=[_text(raw[k]) for k in ("label","target_label") if k in raw]
    nonempty_labels={v for v in labels if v}
    if len(nonempty_labels)>1:
        return None,"reply-conflict",False
    label=next(iter(nonempty_labels),"")
    if len(label)>80:
        return None,"reply-safety-intent",False
    roles=[_text(raw[k]).lower().replace("_","-") for k in ("intent","purpose") if k in raw]
    roles=[r for r in roles if r not in ("","none")]
    if roles and any(r not in INTENTS for r in roles):
        return None,"reply-safety-intent",False
    if len({INTENTS[r] for r in roles})>1:
        return None,"reply-conflict",False
    role=roles[0] if roles else ""
    if role in ("","none") and label:
        # The description still goes through independent sensitive-label checks.
        role="back" if re.match(r"^(返回|关闭|取消|back|close|cancel)",label,re.I) else "navigate"
    role=INTENTS.get(role)
    if role is None:
        return None,"reply-safety-intent",False
    result.update(x=x,y=y,label=label,intent=role)
    changed=outer is not raw or any(raw.get(k)!=v for k,v in result.items())
    return result,None,changed


def decode(raw):
    return parse_reply(raw)[0]

