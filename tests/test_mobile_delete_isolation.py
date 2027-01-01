# -*- coding: utf-8 -*-
"""回归：手机端用户名删除必须验证设备归属，且不得跨用户删除共享聊天记录。"""
import os
import sqlite3
import tempfile
import unittest

from tests.test_import_events import main


class MobileDeleteIsolationTests(unittest.TestCase):
    def _plugin(self):
        plugin = main.PrivateMemoryBridge.__new__(main.PrivateMemoryBridge)
        plugin._local_db_ready = set()
        plugin._cache = {}
        plugin._last_recall = {}
        plugin._kw_cache = {}
        return plugin

    def test_bound_username_requires_client_id(self):
        plugin = self._plugin()
        registry = {"user-key": {"name": "Alice", "owner": "device-A", "umos": []}}
        plugin._load_mobile_chat_registry = lambda: registry.copy()
        plugin._save_mobile_chat_registry = lambda data: None
        plugin._purge_shared_mobile_memory_rows = lambda umos: {"rows": 0, "messages": 0}
        result = plugin._purge_mobile_chat_user("Alice", client_id="")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "username_owner_required")

    def test_bound_username_rejects_other_device(self):
        plugin = self._plugin()
        registry = {"user-key": {"name": "Alice", "owner": "device-A", "umos": []}}
        plugin._load_mobile_chat_registry = lambda: registry.copy()
        plugin._save_mobile_chat_registry = lambda data: None
        plugin._purge_shared_mobile_memory_rows = lambda umos: {"rows": 0, "messages": 0}
        result = plugin._purge_mobile_chat_user("Alice", client_id="device-B")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "username_owner_mismatch")

    def test_bound_username_accepts_matching_device(self):
        plugin = self._plugin()
        registry = {"user-key": {"name": "Alice", "owner": "device-A", "umos": []}}
        saved = {}
        plugin._load_mobile_chat_registry = lambda: registry.copy()
        plugin._save_mobile_chat_registry = lambda data: saved.update(data)
        plugin._purge_shared_mobile_memory_rows = lambda umos: {"rows": 0, "messages": 0}
        result = plugin._purge_mobile_chat_user("Alice", client_id="device-A")
        self.assertTrue(result["ok"])
        self.assertEqual(saved, {})

    def test_shared_messages_without_owner_are_never_deleted_by_session_id(self):
        plugin = self._plugin()
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "history.db")
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, conversation_id TEXT, role TEXT, text TEXT, ts REAL)")
            conn.execute("INSERT INTO messages VALUES(1, 'same-session', 'user', 'belongs to another user', 1)")
            conn.commit(); conn.close()
            plugin._local_base_dir = lambda: tmp
            result = plugin._purge_shared_mobile_memory_rows(["adapter:FriendMessage:same-session"])
            conn = sqlite3.connect(db)
            count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            conn.close()
            self.assertEqual(count, 1)
            self.assertEqual(result["messages"], 0)

    def test_shared_messages_with_owner_delete_only_matching_umo(self):
        plugin = self._plugin()
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "history.db")
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, owner_umo TEXT, conversation_id TEXT, role TEXT, text TEXT, ts REAL)")
            conn.execute("INSERT INTO messages VALUES(1, 'adapter:FriendMessage:same-session', 'same-session', 'user', 'target', 1)")
            conn.execute("INSERT INTO messages VALUES(2, 'other:FriendMessage:same-session', 'same-session', 'user', 'other', 1)")
            conn.commit(); conn.close()
            plugin._local_base_dir = lambda: tmp
            result = plugin._purge_shared_mobile_memory_rows(["adapter:FriendMessage:same-session"])
            conn = sqlite3.connect(db)
            rows = conn.execute("SELECT owner_umo, text FROM messages ORDER BY id").fetchall()
            conn.close()
            self.assertEqual(rows, [("other:FriendMessage:same-session", "other")])
            self.assertEqual(result["messages"], 1)


    def test_webui_admin_delete_bound_username_does_not_require_client_id(self):
        """WebUI 管理端删除已绑定用户名（如 App 里设置过用户名）必须仍然可用。"""
        plugin = self._plugin()
        registry = {"user-key": {"name": "Alice", "owner": "device-A", "umos": []}}
        saved = {}
        plugin._load_mobile_chat_registry = lambda: registry.copy()
        plugin._save_mobile_chat_registry = lambda data: saved.update(data)
        plugin._purge_shared_mobile_memory_rows = lambda umos: {"rows": 0, "messages": 0}
        result = plugin._delete_mobile_memory_user("Alice", "")
        self.assertTrue(result["ok"], result)
        self.assertEqual(saved, {})

    def test_gateway_delete_bound_username_still_requires_client_id(self):
        plugin = self._plugin()
        registry = {"user-key": {"name": "Alice", "owner": "device-A", "umos": []}}
        plugin._load_mobile_chat_registry = lambda: registry.copy()
        plugin._save_mobile_chat_registry = lambda data: None
        plugin._purge_shared_mobile_memory_rows = lambda umos: {"rows": 0, "messages": 0}
        result = plugin._purge_mobile_chat_user("Alice", client_id="")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "username_owner_required")
        # 管理端标记不能绕过“设备不匹配”校验
        mismatch = plugin._purge_mobile_chat_user("Alice", client_id="device-B", trusted_admin=True)
        self.assertFalse(mismatch["ok"])
        self.assertEqual(mismatch["code"], "username_owner_mismatch")


if __name__ == "__main__":
    unittest.main()
