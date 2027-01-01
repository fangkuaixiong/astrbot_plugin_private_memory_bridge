# -*- coding: utf-8 -*-
"""Built-in MemoryChat-compatible gateway for 心意连 (LAN direct mode).

The AstrBot plugin normally relies on an external `memory-chat-gateway` service
to expose `/health`, `/v1/servers`, `/v1/chat` and `/v1/upload` to the phone.
This module embeds the minimal compatible HTTP server directly inside the
plugin so a phone on the same LAN can connect without deploying anything else.
"""
from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import socket
import threading
import time
import uuid
from email import policy as _email_policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from astrbot.api import logger

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024
ALLOWED_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")




_LAN_IPV4_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


def _is_lan_ipv4(value: str) -> bool:
    """只接受 RFC1918 私有网段的 IPv4 地址，避免把服务暴露到公网/通配地址。"""
    try:
        addr = ipaddress.ip_address(str(value or "").strip())
    except Exception:
        return False
    return bool(
        addr.version == 4
        and not addr.is_loopback
        and not addr.is_unspecified
        and not addr.is_link_local
        and any(addr in net for net in _LAN_IPV4_NETS)
    )


def detect_lan_ip() -> str:
    """探测本机默认出口网卡上的内网 IPv4；识别不到则回退 127.0.0.1。"""
    candidates = []
    # UDP connect 不会真正发包，只用于让内核选择默认出口地址。
    for target in (("10.255.255.255", 1), ("8.8.8.8", 80)):
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(target)
            ip = sock.getsockname()[0]
            if ip:
                candidates.append(str(ip))
        except Exception:
            pass
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0] if len(info) > 4 else ""
            if ip:
                candidates.append(str(ip))
    except Exception:
        pass
    for ip in candidates:
        if _is_lan_ipv4(ip):
            return ip
    return "127.0.0.1"


class _GatewayHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, handler, gateway):
        self.gateway = gateway
        super().__init__(server_address, handler)


class EmbeddedMemoryChatGateway:
    """Small HTTP server exposing the same endpoints as memory-chat-gateway."""

    def __init__(self, plugin, *, host: str = "", port: int = 8790, loop=None):
        self.plugin = plugin
        # 默认只绑定内网地址；只有显式传入时才会使用指定地址。
        self.host = str(host or detect_lan_ip())
        self.port = int(port)
        self._loop = loop
        self._server = None
        self._thread = None
        self._uploads = {}
        self._upload_lock = threading.Lock()
        self._uploads_dir = self._resolve_uploads_dir()

    def _resolve_uploads_dir(self) -> str:
        """上传文件只写入插件自己的数据目录（data/plugin_data/<plugin_name>/）。"""
        base = self.plugin._local_base_dir()
        if not base:
            raise RuntimeError("插件数据目录不可用，无法保存上传文件")
        d = os.path.join(os.path.dirname(base), "mobilechat_uploads")
        os.makedirs(d, exist_ok=True)
        return d

    @property
    def running(self) -> bool:
        return bool(self._server is not None and self._thread is not None and self._thread.is_alive())

    def start(self):
        if self.running:
            return
        os.makedirs(self._uploads_dir, exist_ok=True)
        self._prune_old_uploads()
        server = _GatewayHTTPServer((self.host, self.port), _GatewayRequestHandler, self)
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.4},
            daemon=True,
            name="memorychat-embedded-gateway",
        )
        self._thread.start()
        logger.info(
            "[private-memory-bridge] 内置手机直连网关已启动: http://%s:%s",
            self.host, self.port,
        )

    def stop(self):
        server = self._server
        self._server = None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            try:
                thread.join(timeout=2.0)
            except Exception:
                pass
        logger.info("[private-memory-bridge] 内置手机直连网关已停止")

    # ---------------- uploads ----------------
    def _prune_old_uploads(self):
        cutoff = time.time() - 24 * 3600
        try:
            for name in os.listdir(self._uploads_dir):
                path = os.path.join(self._uploads_dir, name)
                try:
                    if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                        os.remove(path)
                except Exception:
                    pass
        except Exception:
            pass
        with self._upload_lock:
            self._uploads = {k: v for k, v in self._uploads.items() if os.path.isfile(v[0])}

    def save_upload(self, content_type: str, body: bytes):
        """Parse a multipart/form-data upload and return an attachment_id or None."""
        if not content_type or not body:
            return None
        try:
            header = (
                f"Content-Type: {content_type}\r\n"
                "MIME-Version: 1.0\r\n\r\n"
            ).encode("utf-8", "surrogateescape")
            message = BytesParser(policy=_email_policy.default).parsebytes(header + body)
            if not message.is_multipart():
                return None
            for part in message.iter_parts():
                if part.get_content_disposition() != "form-data":
                    continue
                if part.get_param("name", header="content-disposition") != "file":
                    continue
                data = part.get_payload(decode=True)
                if not data:
                    continue
                if len(data) > MAX_UPLOAD_BYTES:
                    return None
                filename = str(part.get_filename() or "upload.img")
                ext = os.path.splitext(filename)[1].lower()
                if ext not in ALLOWED_IMAGE_EXTS:
                    ctype = str(part.get_content_type() or "").lower()
                    ext = {
                        "image/png": ".png",
                        "image/jpeg": ".jpg",
                        "image/webp": ".webp",
                        "image/gif": ".gif",
                        "image/bmp": ".bmp",
                    }.get(ctype, ".img")
                attachment_id = uuid.uuid4().hex
                path = os.path.join(self._uploads_dir, attachment_id + ext)
                with open(path, "wb") as f:
                    f.write(data)
                now = time.time()
                with self._upload_lock:
                    self._uploads[attachment_id] = (path, now)
                    # Keep memory bounded; old files are also pruned by mtime.
                    if len(self._uploads) > 200:
                        for key in list(self._uploads.keys())[:50]:
                            old_path = self._uploads.pop(key, (None, 0))[0]
                            if old_path:
                                try:
                                    os.remove(old_path)
                                except Exception:
                                    pass
                return attachment_id
        except Exception as exc:
            logger.debug("[private-memory-bridge] 解析上传图片失败: %s", exc)
        return None

    def resolve_upload(self, attachment_id: str):
        aid = str(attachment_id or "").strip()
        if not aid:
            return None
        with self._upload_lock:
            item = self._uploads.get(aid)
        if item and os.path.isfile(item[0]):
            return item[0]
        # Fall back to scanning the upload directory (e.g. after plugin reload).
        try:
            for name in os.listdir(self._uploads_dir):
                if os.path.splitext(name)[0] == aid:
                    path = os.path.join(self._uploads_dir, name)
                    if os.path.isfile(path):
                        with self._upload_lock:
                            self._uploads[aid] = (path, time.time())
                        return path
        except Exception:
            pass
        return None


class _GatewayRequestHandler(BaseHTTPRequestHandler):
    server_version = "MemoryChatEmbedded/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def gw(self) -> EmbeddedMemoryChatGateway:
        return self.server.gateway

    def log_message(self, fmt, *args):  # keep AstrBot logs readable
        logger.debug("[private-memory-bridge] embedded gateway: " + fmt, *args)

    # ---------------- response helpers ----------------
    def _write_bytes(self, status: int, content_type: str, data: bytes):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            pass

    def _json(self, status: int, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._write_bytes(status, "application/json; charset=utf-8", data)

    def _ndjson(self, events):
        lines = [json.dumps(e, ensure_ascii=False) for e in events]
        data = ("\n".join(lines) + "\n").encode("utf-8")
        self._write_bytes(200, "application/x-ndjson; charset=utf-8", data)

    # ---------------- auth ----------------
    def _token(self) -> str:
        auth = str(self.headers.get("Authorization", "") or "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        for name in ("X-API-Key", "X-MemoryChat-Token", "X-Access-Token"):
            value = str(self.headers.get(name, "") or "").strip()
            if value:
                return value
        return ""

    def _auth_ok(self):
        expected = str(self.gw.plugin._cfg("mobile_chat_token", "") or "").strip()
        token = self._token()
        if not expected:
            return False, "尚未设置心意连访问令牌，请先在插件设置中配置"
        if not token or not hmac.compare_digest(token, expected):
            return False, "心意连访问令牌无效"
        return True, ""

    def _check_link_enabled(self):
        if not bool(self.gw.plugin._cfg("mobile_chat_enabled", False)):
            return False
        return True

    # ---------------- HTTP methods ----------------
    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if path == "/health":
                self._json(200, {
                    "ok": True,
                    "service": "memory-chat-gateway",
                    "version": "embedded",
                    "mode": "embedded",
                    "plugin": "private_memory_bridge",
                })
                return
            if path == "/v1/servers":
                if not self._check_link_enabled():
                    self._json(403, {"detail": "心意连未开启"})
                    return
                ok, err = self._auth_ok()
                if not ok:
                    self._json(401, {"detail": err})
                    return
                # Single-instance plugin: return 404 so MemoryChat uses its configured
                # server_id (default 211) and single-instance mode.
                self._json(404, {"detail": "Not Found"})
                return
            self._json(404, {"detail": "Not Found"})
        except Exception as exc:
            logger.warning("[private-memory-bridge] embedded gateway GET error: %s", exc)
            try:
                self._json(500, {"detail": "内置网关内部错误"})
            except Exception:
                pass

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        try:
            if path == "/v1/chat":
                self._handle_chat()
                return
            if path == "/v1/upload":
                self._handle_upload(parsed)
                return
            if path == "/v1/user/delete":
                self._handle_delete_user()
                return
            if path == "/v1/user/check":
                self._handle_user_claim(claim=False)
                return
            if path == "/v1/user/verify":
                self._handle_user_claim(claim=False, verify=True)
                return
            if path == "/v1/user/claim":
                self._handle_user_claim(claim=True)
                return
            self._json(404, {"detail": "Not Found"})
        except Exception as exc:
            logger.warning("[private-memory-bridge] embedded gateway POST error: %s", exc)
            try:
                self._ndjson([{"type": "error", "detail": "内置网关内部错误：%s" % exc}])
            except Exception:
                pass

    # ---------------- chat ----------------
    def _handle_chat(self):
        if not self._check_link_enabled():
            self._json(403, {"detail": "心意连未开启"})
            return
        ok, err = self._auth_ok()
        if not ok:
            self._json(401, {"detail": err})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except Exception:
            length = 0
        if length <= 0 or length > MAX_JSON_BYTES:
            self._json(400, {"detail": "请求体为空或过大"})
            return
        try:
            raw = self.rfile.read(length)
            body = json.loads(raw.decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
        except Exception:
            self._json(400, {"detail": "请求 JSON 格式错误"})
            return

        text_parts = []
        attachment_ids = []
        raw_message = body.get("message")
        if isinstance(raw_message, str):
            text_parts.append(raw_message)
        elif isinstance(raw_message, list):
            for seg in raw_message:
                if isinstance(seg, str):
                    text_parts.append(seg)
                    continue
                if not isinstance(seg, dict):
                    continue
                seg_type = str(seg.get("type") or "").lower()
                if seg_type in ("plain", "text"):
                    text_parts.append(str(seg.get("text") or ""))
                elif seg_type == "image":
                    aid = str(seg.get("attachment_id") or seg.get("id") or "").strip()
                    if aid:
                        attachment_ids.append(aid)
        text = "\n".join(p for p in text_parts if p).strip()
        if not text and not attachment_ids:
            self._ndjson([{"type": "error", "detail": "消息不能为空"}])
            return
        session_id = str(body.get("session_id") or "memorychat_owner").strip() or "memorychat_owner"
        if len(session_id) > 128 or any(ord(ch) < 32 for ch in session_id):
            self._ndjson([{"type": "error", "detail": "session_id 格式无效"}])
            return
        sender_name = ""
        for key in ("sender_name", "sender_nickname", "nickname", "username", "user_name"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                sender_name = value.strip()
                break
        client_id = str(body.get("client_id") or body.get("device_id") or "").strip()

        loop = self.gw._loop
        if loop is None or loop.is_closed():
            self._ndjson([{"type": "error", "detail": "AstrBot 事件循环不可用，请重启插件"}])
            return
        try:
            timeout = float(self.gw.plugin._wake_num("mobile_chat_timeout", 60, 5, 300))
        except Exception:
            timeout = 60.0
        try:
            coro = self.gw.plugin._embedded_mobile_chat(
                text, session_id, attachment_ids, sender_name=sender_name, client_id=client_id
            )
            future = asyncio.run_coroutine_threadsafe(coro, loop)
            result = future.result(timeout=timeout + 30.0)
        except TimeoutError:
            self._ndjson([{"type": "error", "detail": "等待模型回复超时"}])
            return
        except Exception as exc:
            self._ndjson([{"type": "error", "detail": str(exc) or "提交消息失败"}])
            return
        if not isinstance(result, dict):
            self._ndjson([{"type": "error", "detail": "插件返回异常"}])
            return
        if not result.get("ok"):
            self._ndjson([{"type": "error", "detail": str(result.get("error") or "发送失败")}])
            return
        reply = str(result.get("reply") or "")
        self._ndjson([{
            "type": "astrbot_event",
            "data": {"type": "plain", "data": {"text": reply}},
        }])

    # ---------------- user memory purge ----------------
    def _handle_delete_user(self):
        """Delete plugin-side local history/memories associated with a username."""
        if not self._check_link_enabled():
            self._json(403, {"detail": "心意连未开启"})
            return
        ok, err = self._auth_ok()
        if not ok:
            self._json(401, {"detail": err})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except Exception:
            length = 0
        if length <= 0 or length > 65536:
            self._json(400, {"detail": "请求体为空或过大"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
        except Exception:
            self._json(400, {"detail": "请求 JSON 格式错误"})
            return
        sender_name = ""
        for key in ("sender_name", "sender_nickname", "nickname", "username", "user_name", "name"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                sender_name = value.strip()
                break
        if not sender_name:
            self._json(400, {"detail": "sender_name 不能为空"})
            return
        client_id = str(body.get("client_id") or body.get("device_id") or "").strip()
        try:
            result = self.gw.plugin._purge_mobile_chat_user(sender_name, client_id=client_id)
        except Exception as exc:
            self._json(500, {"ok": False, "detail": str(exc)})
            return
        if result.get("ok"):
            self._json(200, result)
        else:
            self._json(409 if result.get("code") in ("username_owner_mismatch", "username_owner_required") else 400, result)

    # ---------------- username check / claim ----------------
    def _handle_user_claim(self, claim=True, verify=False):
        if not self._check_link_enabled():
            self._json(403, {"detail": "心意连未开启"})
            return
        ok, err = self._auth_ok()
        if not ok:
            self._json(401, {"detail": err})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except Exception:
            length = 0
        if length <= 0 or length > 65536:
            self._json(400, {"detail": "请求体为空或过大", "ok": False})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
        except Exception:
            self._json(400, {"detail": "请求 JSON 格式错误", "ok": False})
            return
        sender_name = ""
        for key in ("sender_name", "sender_nickname", "nickname", "username", "user_name", "name"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                sender_name = value.strip()
                break
        client_id = str(body.get("client_id") or body.get("device_id") or "").strip()
        old_name = str(body.get("old_name") or "").strip()
        if not sender_name:
            self._json(400, {"ok": False, "available": False, "error": "用户名不能为空", "code": "invalid_name"})
            return
        try:
            if verify:
                result = self.gw.plugin._verify_mobile_chat_user(sender_name, client_id=client_id)
            elif claim:
                result = self.gw.plugin._claim_mobile_chat_user(
                    sender_name, client_id=client_id, old_name=old_name
                )
            else:
                result = self.gw.plugin._check_mobile_chat_user(sender_name, client_id=client_id)
        except Exception as exc:
            self._json(500, {"ok": False, "detail": str(exc), "error": str(exc)})
            return
        if verify:
            # verify always returns 200 when the request was valid; matched tells the caller the result.
            if result.get("ok"):
                self._json(200, result)
            elif result.get("code") in ("missing_client_id", "invalid_name"):
                self._json(400, result)
            else:
                self._json(500, result)
            return
        if result.get("ok") and result.get("available", True):
            self._json(200, result)
        elif result.get("code") == "username_taken" or result.get("available") is False:
            self._json(409, result)
        else:
            self._json(400, result)

    # ---------------- upload ----------------
    def _handle_upload(self, parsed):
        if not self._check_link_enabled():
            self._json(403, {"detail": "心意连未开启"})
            return
        ok, err = self._auth_ok()
        if not ok:
            self._json(401, {"detail": err})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except Exception:
            length = 0
        if length <= 0:
            self._json(400, {"detail": "上传内容为空"})
            return
        if length > MAX_UPLOAD_BYTES + 1024 * 1024:
            self._json(413, {"detail": "图片不能超过 10MB"})
            return
        raw = self.rfile.read(length)
        content_type = self.headers.get("Content-Type", "")
        attachment_id = self.gw.save_upload(content_type, raw)
        if not attachment_id:
            self._json(400, {"detail": "未找到有效的图片文件（最大 10MB）"})
            return
        _ = parse_qs(parsed.query)  # server_id is accepted but single-instance ignores it
        self._json(200, {"ok": True, "attachment_id": attachment_id})