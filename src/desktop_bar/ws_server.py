# -*- coding: utf-8 -*-
"""零依赖 RFC 6455 WebSocket 服务端（仅本机 / 白名单来源）。"""

import base64
import hashlib
import hmac
import ipaddress
import json
import queue
import select
import socket
import struct
import threading
import time
from urllib.parse import urlparse

WS_HOST = '127.0.0.1'
WS_PORT = 18899
MAGIC_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
WS_MAX_PAYLOAD = 1024 * 1024
WS_HANDSHAKE_LIMIT = 8192
PID_FILENAME = 'thief_bar.pid'


# ------------------------------------------------------------------------------------
# 零依赖轻量 RFC 6455 WebSocket 服务端实现
# ------------------------------------------------------------------------------------
class SimpleWebSocketServer:
    def __init__(self, host, port, on_message_callback, token='', allowed_origins=None, on_auth_callback=None):
        self.host = host
        self.port = port
        self.on_message = on_message_callback
        self.on_auth = on_auth_callback
        self.token = token
        self.allowed_origins = self._normalize_origins(allowed_origins or [])
        self.clients = {}  # sock -> {'authed': bool, 'queue': queue.Queue}；发送统一走队列，避免慢客户端拖住广播
        self.server_sock = None
        self.running = False
        self.lock = threading.Lock()

    @staticmethod
    def _normalize_origins(entries):
        out = set()
        for e in entries or []:
            if isinstance(e, str):
                e = e.strip().lower().rstrip('/')
                if e:
                    out.add(e)
        return out

    def set_allowed_origins(self, entries):
        """运行时替换白名单，保存后立即生效，不用重启服务端。"""
        self.allowed_origins = self._normalize_origins(entries)
        return self.allowed_origins

    def _origin_allowed(self, origin):
        # 浏览器 WS 不受 CORS 约束，必须自行挡掉公网页面：
        # 本地/私网/null(沙箱 iframe) 直接放行；其余必须命中白名单，最后由 hello token 把关。
        if not origin or origin == 'null':
            return True
        origin_norm = origin.strip().lower().rstrip('/')
        if '*' in self.allowed_origins:
            return True
        try:
            host = urlparse(origin_norm).hostname
        except Exception:
            return False
        if not host:
            return False
        if host == 'localhost':
            return True
        try:
            if ipaddress.ip_address(host).is_private:
                return True
        except ValueError:
            pass
        if origin_norm in self.allowed_origins:
            return True
        for entry in self.allowed_origins:
            if entry.startswith('*.'):
                suffix = entry[2:]
                if host == suffix or host.endswith('.' + suffix):
                    return True
        return False

    @staticmethod
    def _encode_text_frame(text):
        payload = text.encode('utf-8')
        length = len(payload)
        if length <= 125:
            header = bytes([0x81, length])
        elif length <= 65535:
            header = struct.pack(">BBH", 0x81, 126, length)
        else:
            header = struct.pack(">BBQ", 0x81, 127, length)
        return header + payload

    def _send_json(self, sock, data_dict):
        sock.sendall(self._encode_text_frame(json.dumps(data_dict, ensure_ascii=False)))

    def start(self):
        self.running = True
        t = threading.Thread(target=self._run_server, daemon=True)
        t.start()

    def _run_server(self):
        self.server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.server_sock.bind((self.host, self.port))
            self.server_sock.listen(5)
            print(f"[WebSocket Server] 正在监听 ws://{self.host}:{self.port}", flush=True)
        except Exception as e:
            print(f"[WebSocket Server] 端口绑定失败: {e}", flush=True)
            return

        while self.running:
            try:
                rlist, _, _ = select.select([self.server_sock], [], [], 1.0)
                if not rlist:
                    continue
                client_sock, addr = self.server_sock.accept()
                threading.Thread(target=self._handle_client, args=(client_sock,), daemon=True).start()
            except Exception:
                break

    def _handle_client(self, sock):
        authenticated = False
        try:
            sock.settimeout(5)
            req = b""
            while b"\r\n\r\n" not in req:
                chunk = sock.recv(1024)
                if not chunk:
                    return
                req += chunk
                if len(req) > WS_HANDSHAKE_LIMIT:
                    return

            headers = {}
            lines = req.decode('utf-8', errors='ignore').split("\r\n")
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if not self._origin_allowed(headers.get('origin')):
                print(f"[WebSocket Server] 拒绝非本地来源: {headers.get('origin')}", flush=True)
                return

            sec_key = headers.get('sec-websocket-key')
            if not sec_key:
                sock.close()
                return

            accept_val = base64.b64encode(
                hashlib.sha1((sec_key + MAGIC_GUID).encode('utf-8')).digest()
            ).decode('utf-8')

            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept_val}\r\n\r\n"
            )
            sock.sendall(resp.encode('utf-8'))

            with self.lock:
                self.clients[sock] = {'authed': False, 'queue': queue.Queue(maxsize=256)}
            print("[WebSocket Server] 客户端已连接，等待 hello 认证...", flush=True)

            sock.settimeout(10)
            while self.running:
                head = sock.recv(2)
                if not head or len(head) < 2:
                    break
                b1, b2 = head[0], head[1]
                opcode = b1 & 0x0F
                masked = (b2 & 0x80) != 0
                payload_len = b2 & 0x7F

                if opcode == 0x8:
                    break
                elif opcode == 0x9:
                    # 认证后发送统一由 sender 线程负责，pong 也走队列，避免两线程交错写帧
                    info = self.clients.get(sock)
                    if authenticated and info is not None:
                        try:
                            info['queue'].put_nowait(b"\x8a\x00")
                        except queue.Full:
                            break
                    else:
                        sock.sendall(b"\x8a\x00")
                    continue

                if payload_len == 126:
                    payload_len = struct.unpack(">H", sock.recv(2))[0]
                elif payload_len == 127:
                    payload_len = struct.unpack(">Q", sock.recv(8))[0]

                if payload_len > WS_MAX_PAYLOAD:
                    print("[WebSocket Server] 帧超过 1MB 上限，断开连接", flush=True)
                    break

                masks = sock.recv(4) if masked else None
                payload = b""
                while len(payload) < payload_len:
                    chunk = sock.recv(payload_len - len(payload))
                    if not chunk:
                        break
                    payload += chunk

                if masked and masks:
                    decoded = bytearray(payload)
                    for i in range(len(decoded)):
                        decoded[i] ^= masks[i % 4]
                    payload = bytes(decoded)

                if opcode == 0x1:
                    try:
                        text = payload.decode('utf-8')
                        if not authenticated:
                            data = json.loads(text)
                            token = data.get('token')
                            if (data.get('action') == 'hello' and isinstance(token, str)
                                    and hmac.compare_digest(token.encode('utf-8'), self.token.encode('utf-8'))):
                                authenticated = True
                                with self.lock:
                                    info = self.clients.get(sock)
                                    if info is not None:
                                        info['authed'] = True
                                sock.settimeout(None)
                                # hello_ok 必须先于 sender 线程启动发出，保证帧顺序
                                self._send_json(sock, {'action': 'hello_ok'})
                                threading.Thread(target=self._client_sender, args=(sock,), daemon=True).start()
                                print("[WebSocket Server] 酒馆助手前端认证成功！", flush=True)
                                if self.on_auth:
                                    try:
                                        self.on_auth()
                                    except Exception:
                                        pass
                            else:
                                self._send_json(sock, {'action': 'hello_fail'})
                                print("[WebSocket Server] hello 认证失败，断开连接", flush=True)
                                break
                            continue
                        self.on_message(text)
                    except Exception as err:
                        print(f"[WebSocket Server] 解析消息异常: {err}")

        except Exception:
            pass
        finally:
            self._drop_client(sock)
            print("[WebSocket Server] 客户端连接断开")

    def _drop_client(self, sock):
        with self.lock:
            info = self.clients.pop(sock, None)
        if info is not None:
            try:
                info['queue'].put_nowait(None)  # 唤醒 sender 线程退出
            except queue.Full:
                pass
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass

    @staticmethod
    def _send_frame_with_timeout(sock, frame, timeout=5.0):
        # 接收线程在同一个 sock 上阻塞 recv，不能用 settimeout（会互相影响），改用 select 控制发送时限
        deadline = time.monotonic() + timeout
        view = memoryview(frame)
        while len(view) > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                _, wlist, _ = select.select([], [sock], [], remaining)
                if not wlist:
                    return False
                sent = sock.send(view)
                if sent <= 0:
                    return False
                view = view[sent:]
            except Exception:
                return False
        return True

    def _client_sender(self, sock):
        while self.running:
            info = self.clients.get(sock)
            if info is None:
                break
            try:
                frame = info['queue'].get(timeout=0.5)
            except queue.Empty:
                continue
            if frame is None:
                break
            if not self._send_frame_with_timeout(sock, frame):
                self._drop_client(sock)
                break

    def broadcast(self, data_dict):
        frame = self._encode_text_frame(json.dumps(data_dict, ensure_ascii=False))
        queued = False
        stalled = []
        with self.lock:
            for sock, info in self.clients.items():
                if not info['authed']:
                    continue
                try:
                    info['queue'].put_nowait(frame)
                    queued = True
                except queue.Full:
                    stalled.append(sock)
        # 慢客户端积压超过 256 帧直接断开，避免拖累其他客户端。
        for sock in stalled:
            self._drop_client(sock)
        return queued
