# -*- coding: utf-8 -*-
"""1.7.5 安全回归：不改写宿主配置、默认关闭且网关不绑定 0.0.0.0。"""
import ipaddress
import json
import os
import stat
import tempfile
import types
import unittest
from pathlib import Path

from tests.test_import_events import main
from mobilechat import embedded_gateway as eg


class MobileChatSafetyTests(unittest.TestCase):
    def test_mobile_chat_switches_default_off(self):
        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root / "_conf_schema.json").read_text(encoding="utf-8"))
        self.assertFalse(schema["mobile_chat_enabled"]["default"])
        self.assertFalse(schema["mobile_chat_direct_enabled"]["default"])

    def test_platform_sync_never_touches_host_config(self):
        old = (
            '{\n'
            '  "dashboard": {"jwt_secret": "host-secret"},\n'
            '  "platform": [{"id": "other", "type": "aiocqhttp"}]\n'
            '}\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            hist = os.path.join(tmp, "histories")
            os.makedirs(hist)
            cfg_path = os.path.join(tmp, "cmd_config.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write(old)
            os.chmod(cfg_path, 0o640)
            before_mode = stat.S_IMODE(os.stat(cfg_path).st_mode)

            plugin = main.PrivateMemoryBridge.__new__(main.PrivateMemoryBridge)
            plugin.config = {
                "mobile_chat_enabled": True,
                "mobile_chat_direct_enabled": False,
                "mobile_chat_token": "should-not-be-written-to-host",
            }
            insts = []
            plugin.context = types.SimpleNamespace(
                platform_manager=types.SimpleNamespace(platform_insts=insts)
            )
            plugin._local_base_dir = lambda: hist
            plugin._mobile_chat_adapter = lambda: None

            plugin._sync_mobile_chat_platform()

            with open(cfg_path, encoding="utf-8") as f:
                self.assertEqual(f.read(), old)
            self.assertEqual(stat.S_IMODE(os.stat(cfg_path).st_mode), before_mode)
            self.assertFalse(os.path.exists(cfg_path + ".tmp_pmb"))
            self.assertEqual(insts, [])

    def test_gateway_binds_private_or_loopback_only(self):
        self.assertFalse(eg._is_lan_ipv4("0.0.0.0"))
        self.assertFalse(eg._is_lan_ipv4("8.8.8.8"))
        self.assertTrue(eg._is_lan_ipv4("10.0.0.2"))
        with tempfile.TemporaryDirectory() as tmp:
            hist = os.path.join(tmp, "histories")
            os.makedirs(hist)
            plugin = types.SimpleNamespace(
                _local_base_dir=lambda: hist,
                _cfg=lambda key, default=None: False,
            )
            gw = eg.EmbeddedMemoryChatGateway(plugin, port=8790)
            self.assertNotEqual(gw.host, "0.0.0.0")
            addr = ipaddress.ip_address(gw.host)
            self.assertTrue(addr.is_private or addr.is_loopback)
            self.assertFalse(addr.is_global)
            self.assertEqual(
                os.path.commonpath([os.path.realpath(gw._uploads_dir), os.path.realpath(tmp)]),
                os.path.realpath(tmp),
            )


if __name__ == "__main__":
    unittest.main()
