"""0.5.8 regression checks; no external request and no production credentials."""
import asyncio
import json
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import time
import tkinter as tk
import unittest
from uuid import uuid4

from deepseek_settings import DeepSeekSettings, SettingsError, WindowsVault
from deepseek_settings_dialog import open_settings
from deepseek_vision import MODELS_URL, probe_models
from panel import Panel
from run_trace import BUILD

KEY = "test-only-key-PhantomPilot"


class Reply:
    def __init__(self, status, data):
        self.status = status
        self.content = self
        self.data = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def iter_chunked(self, _):
        yield self.data[:8]
        yield self.data[8:]


class Session(Reply):
    def __init__(self, status, data, error):
        super().__init__(status, data)
        self.requests = []
        self.error = error

    def get(self, url, **options):
        self.requests.append((url, options))
        if self.error:
            raise self.error
        return Reply(self.status, self.data)


class Memory:
    value = None
    read_count = 0
    fail_write = False

    def save(self, key):
        if self.fail_write:
            raise SettingsError("模拟无法保存")
        self.value = key

    def read(self):
        self.read_count += 1
        return self.value


class QA(unittest.TestCase):
    def test_endpoint_and_statuses(self):
        models = json.dumps({"data": [{"id": "deepseek-flash", "input_modalities": ["image", "text"]}]}).encode()
        cases = [
            (200, models, True, "连接成功"),
            (200, b'{"data":[{"id":"deepseek-v4-pro"}]}', False, "没有 DeepSeek Flash"),
            (200, b'<html>not json</html>', False, "不是有效"),
            (301, b'', False, "没有跟随"),
            (401, json.dumps({"error": {"type": "authentication_error", "message": KEY}}).encode(),
             False, "DeepSeek 返回 API Key 认证失败"),
            (401, KEY.encode(), False, "未能核对"),
            (403, b'', False, "访问被拒绝"),
            (407, b'', False, "代理需要认证"),
            (429, b'', False, "额度限制"),
            (503, b'', False, "暂时不可用"),
        ]
        for status, body, ok, word in cases:
            with self.subTest(status=status, expected=word):
                session = Session(status, body, None)
                def factory(**kwargs):
                    self.assertLessEqual(kwargs["timeout"].total, 10)
                    self.assertFalse(kwargs["trust_env"])
                    return session
                result, msg = asyncio.run(probe_models(KEY, session_factory=factory))
                self.assertEqual(ok, result)
                self.assertIn(word, msg)
                self.assertNotIn(KEY, msg)
                self.assertEqual(session.requests, [(
                    MODELS_URL, {"headers": {"Authorization": "Bearer " + KEY, "Accept-Encoding": "gzip"}, "allow_redirects": False}
                )])

    def test_network_errors(self):
        for error, text in (
            (TimeoutError(KEY), "请求超时"),
            (socket.gaierror(11001, KEY), "DNS 解析失败"),
            (ssl.SSLError(KEY), "TLS 证书校验失败"),
            (ConnectionResetError(KEY), "网络连接中断"),
        ):
            with self.subTest(error=type(error).__name__):
                session = Session(0, b"", error)
                result = asyncio.run(probe_models(KEY, session_factory=lambda **_: session))
                self.assertFalse(result[0])
                self.assertIn(text, result[1])
                self.assertNotIn(KEY, result[1])

    def test_native_vault_write_replace_and_read(self):
        if sys.platform != "win32":
            self.skipTest("requires Windows")
        vault = WindowsVault(target="PhantomPilot/QA/" + uuid4().hex)
        self.assertIsNone(vault.read())
        try:
            for i in (1, 2):
                value = KEY + str(i)
                vault.save(value)
                self.assertEqual(vault.read(), value)
        finally:
            vault.clear()
        self.assertIsNone(vault.read())

    def test_original_panel_async_test_before_game(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        panel = Panel(root)
        self.assertIn(BUILD, root.title())
        settings_buttons = [w for w in root.winfo_children() if isinstance(w, tk.Button) and w.cget("text") == "DeepSeek 设置"]
        if not settings_buttons:
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)
            settings_buttons = [w for w in descendants(root) if isinstance(w, tk.Button) and w.cget("text") == "DeepSeek 设置"]
        self.assertEqual(len(settings_buttons), 1)
        with tempfile.TemporaryDirectory() as directory:
            prefs = Path(directory) / "settings.json"
            vault = Memory()
            panel.deepseek_settings = DeepSeekSettings(prefs, vault, {"DEEPSEEK_API_KEY": KEY + "-env"})
            # Verify original panel button opens a normal settings dialog without launching the game.
            settings_buttons[0].invoke()
            actual = root._deepseek_dialog
            self.assertTrue(actual.winfo_exists())
            actual.destroy()
            observed = []

            async def stub(key):
                observed.append(key)
                await asyncio.sleep(.12)
                return True, "连接成功 · mock"

            dlg = open_settings(root, panel.deepseek_settings, probe=stub)
            body = dlg.winfo_children()[0]
            buttons = {w.cget("text"): w for w in body.winfo_children() if isinstance(w, tk.Button)}
            entry = next(w for w in body.winfo_children() if isinstance(w, tk.Entry))
            self.assertEqual((entry.get(), entry.cget("show")), ("", "*"))
            self.assertEqual(observed, [])
            buttons["测试连接"].invoke()
            self.assertFalse(observed)
            self.assertEqual(vault.read_count, 0)
            self.assertFalse(prefs.exists())
            entry.insert(0, KEY)
            vault.fail_write = True
            buttons["保存 DeepSeek API Key 到此电脑"].invoke()
            self.assertEqual(entry.get(), KEY)
            started = time.monotonic()
            buttons["测试连接"].invoke()
            self.assertLess(time.monotonic()-started, .10)
            self.assertEqual(buttons["测试连接"].cget("state"), "disabled")
            deadline = time.monotonic() + 3
            while buttons["测试连接"].cget("state") == "disabled" and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            self.assertEqual(observed, [KEY])
            labels = [w.cget("text") for w in body.winfo_children() if isinstance(w, tk.Label)]
            self.assertTrue(any("连接成功" in s for s in labels))
            self.assertTrue(all(KEY not in s for s in labels))
            self.assertFalse(prefs.exists())
            buttons["仅本次使用（关闭后失效）"].invoke()
            self.assertEqual(panel.deepseek_settings.key_for_test(), KEY)
            with self.assertRaises(SettingsError):
                panel.deepseek_settings.key_for_start()
            self.assertNotIn(KEY, prefs.read_text("utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

