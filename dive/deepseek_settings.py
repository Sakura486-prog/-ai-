"""DeepSeek source selection. Persist only choices; secrets stay in Windows Vault."""
import json
import os
import re
import tempfile
from pathlib import Path

TARGET = "PhantomPilot/DeepSeek-Flash/API-Key"
ENV_NAME = "DEEPSEEK_API_KEY"
SOURCES = {
    "none": "未配置",
    "windows": "已保存在这台电脑",
    "environment": "显式选用的环境变量",
    "session": "仅本次会话",
}


class SettingsError(RuntimeError):
    pass


def valid_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,200}", value):
        raise SettingsError("API Key 为空或格式不符；请粘贴 DeepSeek 开放平台签发的完整 API Key。")
    return value


class WindowsVault:
    def __init__(self, api=None, *, target=TARGET):
        self._api = api
        self._target = target

    def _backend(self):
        if self._api is None:
            try:
                import win32cred
                self._api = win32cred
            except ImportError:
                raise SettingsError("本机无法使用 Windows 凭据管理器；可选「仅本次会话」。") from None
        return self._api

    @staticmethod
    def _missing(err):
        args = getattr(err, "args", ())
        return getattr(err, "winerror", None) == 1168 or bool(args and args[0] == 1168)

    def save(self, key):
        api = self._backend()
        try:
            api.CredWrite(
                {
                    "Type": api.CRED_TYPE_GENERIC,
                    "TargetName": self._target,
                    # pywin32 expects str here and converts it to UTF-16LE.
                    "CredentialBlob": key,
                    "Persist": api.CRED_PERSIST_LOCAL_MACHINE,
                    "UserName": "PhantomPilot",
                },
                0,
            )
        except Exception as err:
            code = getattr(err, "winerror", None)
            hint = {
                5: "Windows 拒绝写入凭据",
                1312: "当前 Windows 登录会话不能保存凭据",
                87: "Windows 拒绝这条凭据记录",
            }.get(code, "无法将 API Key 保存到这台电脑")
            suffix = f"（Windows {code}）" if isinstance(code, int) else ""
            raise SettingsError(hint + suffix + "；可点「仅本次使用」，无需重新粘贴。") from None

    def read(self):
        api = self._backend()
        try:
            blob = api.CredRead(self._target, api.CRED_TYPE_GENERIC, 0)["CredentialBlob"]
            if isinstance(blob, bytes):
                return blob.decode("utf-16-le" if b"\x00" in blob else "ascii")
            return blob
        except Exception as err:
            if self._missing(err):
                return None
            raise SettingsError("无法读取本程序的 Windows 凭据，请在设置中重新保存或换用会话密钥。") from None

    def clear(self):
        api = self._backend()
        try:
            api.CredDelete(self._target, api.CRED_TYPE_GENERIC, 0)
        except Exception as err:
            if not self._missing(err):
                raise SettingsError("密钥来源已停用，但未能移除 Windows 凭据。可在 Windows 凭据管理器删除 PhantomPilot 条目。") from None


class DeepSeekSettings:
    def __init__(self, path=None, vault=None, env=None):
        self.path = Path(path) if path is not None else Path(
            os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        ) / "PhantomPilot" / "deepseek-settings.json"
        self.vault = vault if vault is not None else WindowsVault()
        self.env = os.environ if env is None else env
        self._temporary = None
        self.source = "none"
        self.consent = False
        # Loading never enumerates the OS vault or looks up an environment key.
        try:
            data = json.loads(self.path.read_text("utf-8"))
            mode = data.get("source")
            if data.get("version") == 1 and mode in ("none", "windows", "environment"):
                self.source = mode
                self.consent = data.get("consent") is True
        except (OSError, TypeError, ValueError, AttributeError):
            pass

    def label(self):
        return SOURCES[self.source]

    def _write(self, source, consent):
        temp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".deepseek-", suffix=".tmp", dir=self.path.parent)
            temp = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8") as w:
                json.dump(
                    {"version": 1, "source": "none" if source == "session" else source, "consent": bool(consent)},
                    w,
                )
                w.flush()
                os.fsync(w.fileno())
            os.replace(temp, self.path)
        except OSError:
            raise SettingsError("无法保存 DeepSeek 设置；旧来源没有被替换。") from None
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
        self.source, self.consent = source, bool(consent)
        if source != "session":
            self._temporary = None

    def set_consent(self, value):
        self._write(self.source, value)

    def set_windows(self, key):
        self.vault.save(valid_key(key.strip()))
        try:
            self._write("windows", self.consent)
        except SettingsError:
            raise SettingsError("API Key 已保存，但未能切换来源；可点「使用此电脑已保存的 Key」。") from None

    def replace_session(self, key):
        key = valid_key(key.strip())
        self._write("session", self.consent)
        self._temporary = key

    def use_windows(self):
        self._write("windows", self.consent)

    def has_env(self):
        return ENV_NAME in self.env

    def use_environment(self):
        if not self.has_env():
            raise SettingsError("当前进程看不到 DEEPSEEK_API_KEY；可以保存本机密钥或使用会话密钥。")
        self._write("environment", self.consent)

    def clear(self):
        # Disable every source first. In particular, never fall through to env.
        self._write("none", False)
        self.vault.clear()

    def key_for_test(self, entered=""):
        if entered.strip():
            return valid_key(entered.strip())
        return self._selected_key()

    def key_for_start(self):
        if self.source == "none":
            raise SettingsError("尚未配置 API Key。点击视觉模型旁的「DeepSeek 设置」。")
        if not self.consent:
            raise SettingsError("请在「DeepSeek 设置」确认同意发送裁剪画面及 API 计费。")
        return self._selected_key()

    def _selected_key(self):
        if self.source == "none":
            raise SettingsError("请粘贴 DeepSeek API Key，或明确选择一个已保存的来源。")
        if self.source == "windows":
            key = self.vault.read()
            if not key:
                raise SettingsError("没有找到此电脑上的 DeepSeek API Key；请重新粘贴并保存。")
        elif self.source == "environment":
            key = self.env.get(ENV_NAME)
        elif self.source == "session":
            key = self._temporary
        else:
            raise SettingsError("密钥来源不可用；请重新选择。")
        return valid_key(key.strip() if isinstance(key, str) else key)
