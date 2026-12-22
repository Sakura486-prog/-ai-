"""DeepSeek Flash requests. Explicit API choice, same verified HTTPS route for tests and inference."""

import json
import re
import socket
import ssl

import aiohttp

from drive_protocol import VisionReplyError, unfence

MODEL = "deepseek-flash"
BASE_URL = "https://api.deepseek.com"
URL = BASE_URL + "/chat/completions"
MODELS_URL = BASE_URL + "/models"
_AUTH_ERROR_CODES = {"authentication_error", "invalid_api_key", "authentication_failed"}


def _headers(key):
    # Windows' aiohttp/Brotli pairing can advertise br without supporting
    # the bounded decompression API. Negotiate gzip without changing TLS/routing.
    return {"Authorization": "Bearer " + key, "Accept-Encoding": "gzip"}


def _timeout(total, read):
    return aiohttp.ClientTimeout(total=total, connect=6, sock_connect=5, sock_read=read)


def _network_error(err):
    reason = getattr(err, "os_error", None)
    if isinstance(err, TimeoutError):
        return "请求超时", "DeepSeek 没有及时回应。请检查当前网络后重试；若只在游戏运行时出现，可能是视觉推理较慢。"
    if (
        isinstance(err, (ssl.SSLError, aiohttp.ClientSSLError))
        or isinstance(reason, ssl.SSLError)
    ):
        return "TLS 证书校验失败", "请检查系统日期、证书以及现有代理；程序未跳过证书验证。"
    if isinstance(err, (socket.gaierror, getattr(aiohttp, "ClientConnectorDNSError", socket.gaierror))) or isinstance(reason, socket.gaierror):
        return "DNS 解析失败", "这台电脑无法解析 api.deepseek.com。请检查网络和 DNS 后重试。"
    if isinstance(err, (aiohttp.ClientProxyConnectionError, aiohttp.ClientHttpProxyError)):
        return "代理连接失败", "请检查现有代理是否运行、是否允许访问 api.deepseek.com。"
    return "网络连接中断或不可达", "请检查这台电脑能否访问 api.deepseek.com；可在「DeepSeek 设置」测试连接。"


def _http_error(code, *, confirmed_auth=False):
    if 300 <= code < 400:
        return "连接被重定向", "为保护 API Key，程序没有跟随跳转。请检查网络、登录页或代理。"
    if code == 401:
        if confirmed_auth:
            return "DeepSeek 返回 API Key 认证失败", "这是认证结果；不是模型列表、余额或超时错误。"
        return "收到 401，未能核对认证响应", "请检查网络或网关；仅凭这个状态不能断定 API Key 无效。"
    return {
        402: ("API 余额不足", "请在 DeepSeek 开放平台核对 API 余额。"),
        403: ("访问被拒绝", "请检查 API Key 所属项目的权限或当前网络的访问限制。"),
        407: ("代理需要认证", "请检查现有代理设置。"),
        429: ("达到请求频率或额度限制", "请稍后重试，并核对账户额度。"),
    }.get(
        code,
        ("DeepSeek 服务暂时不可用", "请稍后重试。") if 500 <= code < 600
        else ("DeepSeek 没有返回成功", "请核对当前网络，并通过设置重新测试。"),
    )


async def _response_json(result, limit=262144):
    parts = bytearray()
    async for block in result.content.iter_chunked(32768):
        parts.extend(block)
        if len(parts) > limit:
            raise ValueError("oversized result")
    return json.loads(parts)


async def _confirmed_auth(result):
    # Use fixed provider codes only; the response message can echo credentials.
    try:
        data = await _response_json(result, limit=8192)
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            return any(
                isinstance(error.get(name), str) and error[name] in _AUTH_ERROR_CODES
                for name in ("type", "code")
            )
    except (ValueError, TypeError, TimeoutError, OSError, aiohttp.ClientError):
        pass
    return False


async def _response_error(result):
    code = result.status
    return _http_error(code, confirmed_auth=code == 401 and await _confirmed_auth(result))


async def probe_models(key, *, session_factory=aiohttp.ClientSession):
    """GET the official model list after an explicit Test click; never sends a frame."""
    # The dialog also validates the key before handing it to this worker.
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,200}", key):
        return False, "API Key 格式有误或未填写。"
    try:
        async with session_factory(timeout=_timeout(10, 5), trust_env=False) as session:
            async with session.get(
                MODELS_URL, headers=_headers(key),
                allow_redirects=False,
            ) as result:
                code = result.status
                if code != 200:
                    title, hint = await _response_error(result)
                    return False, f"{title}（HTTP {code}）。{hint}"
                payload = await _response_json(result)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("missing model list")
        for row in payload["data"]:
            if isinstance(row, dict) and row.get("id") == MODEL:
                modalities = row.get("input_modalities")
                if isinstance(modalities, list) and "image" not in modalities:
                    return False, "API Key 有效，但当前返回的 DeepSeek Flash 不支持图片输入。"
                return True, "连接成功 · API Key 有效，DeepSeek Flash 可用。未调用模型。"
        return False, "API Key 有效，但该账户的模型列表没有 DeepSeek Flash。请核对 API 项目或账户。"
    except (TimeoutError, OSError, aiohttp.ClientError) as exc:
        title, hint = _network_error(exc)
        return False, title + "。" + hint
    except (ValueError, TypeError, KeyError, AttributeError):
        return False, "已收到回应，但不是有效的 DeepSeek 模型列表。请检查当前网络或代理。"


class DeepSeekVision:
    def __init__(self, key, *, approved=False, session_factory=aiohttp.ClientSession):
        if not approved:
            raise RuntimeError("尚未授权发送画面给 DeepSeek")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,200}", key):
            raise RuntimeError("DeepSeek API Key 格式有误或未填写")
        self._key = key
        self.session_factory = session_factory
        self.session = None

    async def start(self):
        if self.session is None:
            self.session = self.session_factory(
                timeout=_timeout(30, 24), trust_env=False
            )

    async def ask(self, image_url, goal, prompt, json_schema):
        # The caller validates local action/label/coordinate and UI state constraints.
        frames=image_url if isinstance(image_url,list) else [{"type":"image_url","image_url":{"url":image_url}}]
        images=[p.get("image_url",{}).get("url") for p in frames if p.get("type")=="image_url"]
        if not 1<=len(images)<=3 or any(not isinstance(u,str) or not u.startswith("data:image/") for u in images):
            raise RuntimeError("DeepSeek 仅接收裁剪后的内联游戏画面")
        return await self._request(
            [*frames,{"type":"text","text":goal}],
            prompt, json_schema, 220,
        )

    async def summarize(self, data, prompt, json_schema):
        # Separate text-only request; never accepts a screen or vision history.
        return await self._request(data, prompt, json_schema, 620)

    async def _request(self, content, prompt, json_schema, max_tokens):
        if not self.session or not self._key:
            raise RuntimeError("DeepSeek 未启动")
        body = {
            "model": MODEL,
            "stream": False,
            "thinking": {"type": "disabled"},
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": prompt
                    + "\n遵守此 JSON 格式："
                    + json.dumps(json_schema, ensure_ascii=False),
                },
                {
                    "role": "user",
                    "content": content,
                },
            ],
        }
        try:
            async with self.session.post(
                URL,
                headers=_headers(self._key),
                json=body,
                allow_redirects=False,
            ) as result:
                if result.status != 200:
                    code = result.status
                    title, hint = await _response_error(result)
                    if code == 401:
                        hint += " 点击视觉模型旁的「DeepSeek 设置」。"
                    raise RuntimeError(f"DeepSeek：{title}（HTTP {code}）。{hint}")
                value = await _response_json(result)
            choice = value["choices"][0]
            text = choice["message"]["content"]
            if choice.get("finish_reason") not in (None, "stop"):
                raise VisionReplyError("reply-incomplete")
            text=unfence(text)
            if not isinstance(text, str) or not isinstance(json.loads(text), dict):
                raise VisionReplyError("reply-not-object")
            usage = value.get("usage", {})
            tokens = tuple(
                u if type(u) is int and u >= 0 else 0
                for u in (
                    usage.get("prompt_tokens", 0),
                    usage.get("completion_tokens", 0),
                )
            )
            return text, *tokens
        except (TimeoutError, OSError, aiohttp.ClientError) as exc:
            title, hint = _network_error(exc)
            raise RuntimeError("DeepSeek：" + title + "。" + hint) from None
        except (ValueError, TypeError, IndexError, KeyError, AttributeError):
            raise VisionReplyError("reply-not-object") from None

    async def close(self):
        self._key = None
        if self.session is not None:
            try:
                await self.session.close()
            finally:
                self.session = None

