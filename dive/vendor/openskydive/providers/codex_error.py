
"""Categorize official App Server protocol errors without retaining server text."""
from .base import ProviderError

_PHASES = {
    "initialize":"连接", "account/read":"检查登录", "model/list":"查询模型",
    "thread/start":"创建只读会话", "turn/start":"提交模型请求", "turn":"模型回复",
}
_MESSAGES = {
    "launch":"无法启动 Codex CLI", "transport":"Codex 连接断开",
    "timeout":"等待 Codex 响应超时", "login":"Codex 尚未通过登录校验",
    "quota":"Codex 返回额度限制；请在 Codex 查看用量", "rate":"Codex 返回请求频率限制",
    "model":"当前账号或服务暂未提供所选视觉模型",
    "permission":"Codex 返回工作区或服务权限限制", "context":"Codex 返回上下文超限",
    "schema":"Codex 拒绝了助手提交的输出格式", "image":"Codex 拒绝了图片输入",
    "bad-request":"Codex 拒绝了请求参数", "backend":"Codex 服务返回异常",
    "safety":"Codex 已拒绝本次请求；这一步未点击游戏",
    "setup-policy":"Codex 未确认所选模型及只读设置；没有发送图像",
    "protocol":"Codex 回复缺少预期字段", "missing-output":"Codex 没有给出可用的最终回复",
    "interrupted":"Codex 报告本次推理被中断", "rejected":"Codex 拒绝请求，未返回可识别的错误类别",
}
_CODES = {
    "contextWindowExceeded":"context", "sessionBudgetExceeded":"quota",
    "usageLimitExceeded":"quota", "apiKeySpendLimitExceeded":"quota",
    "projectSpendLimitExceeded":"quota", "organizationSpendLimitExceeded":"quota",
    "gatewaySpendLimitExceeded":"quota", "rateLimitExceeded":"rate",
    "serverOverloaded":"backend", "internalServerError":"backend",
    "modelNotFound":"model", "policyCapacityUnavailable":"backend",
    "unauthorized":"login", "badRequest":"bad-request", "sandboxError":"permission",
    "inferenceHookDenied":"permission", "cyberPolicy":"safety", "bioPolicy":"safety",
    "misalignmentPolicyViolation":"safety", "tooManyDenials":"safety",
}
_STREAM = frozenset(("httpConnectionFailed","responseStreamConnectionFailed",
                     "responseStreamDisconnected","responseTooManyFailedAttempts"))
_HTTP = {400:"bad-request",401:"login",403:"permission",408:"timeout",413:"image",429:"rate"}
_HARD = frozenset(("login","quota","model","context","permission","bad-request","schema","image","safety"))


class CodexFailure(ProviderError):
    def __init__(self, phase, reason, status=None):
        self.phase = phase if phase in _PHASES else "rpc"
        self.reason = reason if reason in _MESSAGES else "rejected"
        phase_label = _PHASES.get(self.phase,"调用")
        suffix = f"（HTTP {status}）" if type(status) is int and 400<=status<=599 else ""
        super().__init__(f"{phase_label} · {_MESSAGES[self.reason]}"+suffix,
                         status=status if suffix else None)

    def diagnostic(self):
        result = {"phase":self.phase,"reason":self.reason}
        if self.status is not None:
            result["http"] = self.status
        return result

    def at(self, phase):
        return CodexFailure(phase,self.reason,self.status)

    def may_continue_same_turn(self):
        return self.reason not in _HARD


def codex_failure(raw, phase="turn"):
    """Interpret documented finite enums/statuses; message bytes never escape."""
    if not isinstance(raw,dict):
        return CodexFailure(phase,"rejected")
    data=raw.get("data")
    data=data if isinstance(data,dict) else {}
    info=raw.get("codexErrorInfo",data.get("codexErrorInfo"))
    reason=_CODES.get(info) if isinstance(info,str) else None
    status=None
    if isinstance(info,dict):
        for name in _STREAM:
            payload=info.get(name)
            if isinstance(payload,dict):
                status=payload.get("httpStatusCode")
                reason="transport"
                break
    if status is None:
        status=data.get("httpStatusCode")
    if type(status) is not int or not 400<=status<=599:
        status=None
    if reason in (None,"transport","bad-request") and status is not None:
        reason=_HTTP.get(status,"backend" if status>=500 else reason)
    if reason in (None,"bad-request","transport"):
        # Older App Server/backend rejection sometimes arrives as RPC message only.
        # Recognize narrow protocol phrases, never log the interpolated message.
        msg=raw.get("message")
        msg=msg[:600].lower() if isinstance(msg,str) else ""
        if reason is None or reason=="bad-request":
            if "not supported when using codex with a chatgpt account" in msg or (
                "not supported when using codex with chatgpt account" in msg
            ):
                reason="model"
            elif "invalid schema" in msg and ("response_format" in msg or "text.format" in msg or "codex_output_schema" in msg):
                reason="schema"
            elif "invalid image" in msg or "unsupported image" in msg:
                reason="image"
            elif raw.get("code")==-32602 and reason is None:
                reason="bad-request"
    return CodexFailure(phase,reason or "rejected",status)
