# -*- coding: utf-8 -*-
"""零依赖 RFC 6455 WebSocket 服务端（仅本机 / 白名单来源）。

协议要点（v4.10.16 修复）：
- 帧读取严格按 RFC 6455：头部/扩展长度/掩码/载荷逐段 read_exact，允许任意 TCP 分段；
- 客户端帧必须带掩码；分片消息重组；控制帧（Ping/Pong/Close）可穿插在分片之间且必须 FIN+<=125；
- Ping 原样回显 payload 作为 Pong；Close 回显 Close 后断开；超长帧立即断开；
- 多标签隔离：hello 可带 role(browser|tool) 与 clientId；桌面只绑定 active browser，
  普通广播只发给 active browser 与本地工具（托盘热键），定向消息只发给 target clientId。
"""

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
# 新旧混用门槛：4.10.18 起桌面端与网页脚本必须同为协议 3。
# 旧协议（<=2）仅允许只读同步，桌面端和网页端都会拒绝发送/生成等写操作。
BRIDGE_PROTOCOL_VERSION = 3


# ------------------------------------------------------------------------------------
# 零依赖轻量 RFC 6455 WebSocket 服务端实现
# ------------------------------------------------------------------------------------
class SimpleWebSocketServer:
    # 桥接协议版本（v4.10.18 起为 3）。旧脚本/旧桌面不带该字段按 0 处理；
    # 只有双方版本完全一致才启用发送/生成等写操作。
    PROTOCOL_VERSION = BRIDGE_PROTOCOL_VERSION

    def __init__(self, host, port, on_message_callback, token='', allowed_origins=None,
                 on_auth_callback=None, on_client_event=None):
        self.host = host
        self.port = port
        self.on_message = on_message_callback
        self.on_auth = on_auth_callback
        self.on_client_event = on_client_event
        self.token = token
        self.allowed_origins = self._normalize_origins(allowed_origins or [])
        # sock -> {'authed','queue','role','client_id','chat_id'}
        self.clients = {}
        self.active_sock = None
        self.active_client_id = None
        self.last_active_client_id = None
        self._id_seq = 0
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

    def _notify_event(self, event):
        cb = self.on_client_event
        if not cb:
            return
        try:
            cb(dict(event))
        except Exception:
            pass

    def _notify_auth(self):
        cb = self.on_auth
        if not cb:
            return
        try:
            cb()
        except Exception:
            pass

    def _dispatch_message(self, text, info):
        cb = self.on_message
        if not cb:
            return
        try:
            cb(text, info)
        except TypeError:
            # 兼容只接收一个参数（text）的旧回调/测试桩
            cb(text)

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

    @staticmethod
    def _recv_exact(sock, n):
        """精确读满 n 字节；对端提前关闭返回 None；超时抛出 socket.timeout。"""
        if n <= 0:
            return b''
        chunks = []
        remaining = n
        while remaining > 0:
            chunk = sock.recv(remaining)
            if not chunk:
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return b''.join(chunks)

    def _enqueue_or_send(self, sock, frame, info=None):
        """已认证连接统一走 sender 线程队列（避免双线程交错写帧），否则直接发送。"""
        if info is not None and info.get('authed'):
            q = info.get('queue')
            if q is not None:
                try:
                    q.put_nowait(frame)
                    return True
                except queue.Full:
                    return False
        try:
            sock.sendall(frame)
            return True
        except Exception:
            return False

    def _handle_client(self, sock):
        authenticated = False
        try:
            sock.settimeout(5)
            req = b""
            while b"\r\n\r\n" not in req:
                try:
                    chunk = sock.recv(1024)
                except socket.timeout:
                    return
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
                self.clients[sock] = {
                    'authed': False,
                    'queue': queue.Queue(maxsize=256),
                    'role': None,
                    'client_id': None,
                    'chat_id': None,
                }
            print("[WebSocket Server] 客户端已连接，等待 hello 认证...", flush=True)

            sock.settimeout(30)
            frag_opcode = None
            frag_buf = bytearray()
            close_after = False

            while self.running and not close_after:
                # ---- 读帧头（允许空闲超时，等待下一条消息）----
                try:
                    head = self._recv_exact(sock, 2)
                except socket.timeout:
                    continue
                if head is None:
                    break
                b1, b2 = head[0], head[1]
                fin = (b1 & 0x80) != 0
                rsv = b1 & 0x70
                opcode = b1 & 0x0F
                masked = (b2 & 0x80) != 0
                payload_len = b2 & 0x7F

                # ---- 校验 ----
                if rsv:
                    break
                if not masked:
                    # RFC 6455：客户端发来的帧必须带掩码
                    break
                if opcode not in (0x0, 0x1, 0x2, 0x8, 0x9, 0xA):
                    break
                is_control = opcode >= 0x8
                if is_control and (not fin or payload_len > 125):
                    break
                if opcode == 0x0 and frag_opcode is None:
                    break
                if opcode in (0x1, 0x2) and frag_opcode is not None:
                    break

                try:
                    if payload_len == 126:
                        ext = self._recv_exact(sock, 2)
                        if ext is None:
                            break
                        payload_len = struct.unpack(">H", ext)[0]
                    elif payload_len == 127:
                        ext = self._recv_exact(sock, 8)
                        if ext is None:
                            break
                        payload_len = struct.unpack(">Q", ext)[0]
                    if payload_len > WS_MAX_PAYLOAD:
                        print("[WebSocket Server] 帧超过 1MB 上限，断开连接", flush=True)
                        break
                    masks = self._recv_exact(sock, 4)
                    if masks is None:
                        break
                    if payload_len:
                        payload = self._recv_exact(sock, payload_len)
                        if payload is None:
                            break
                    else:
                        payload = b''
                except socket.timeout:
                    # 帧读到一半超时：无法再保持帧边界，直接断开
                    break

                if payload:
                    payload = bytes(b ^ masks[i % 4] for i, b in enumerate(payload))

                # ---- 控制帧（可出现在分片消息中间）----
                if opcode == 0x8:  # Close
                    close_frame = bytes([0x88, min(len(payload), 125)]) + payload[:125]
                    with self.lock:
                        info = self.clients.get(sock)
                    self._enqueue_or_send(sock, close_frame, info)
                    time.sleep(0.05)
                    break
                if opcode == 0x9:  # Ping：原样回显 payload 作为 Pong
                    pong = bytes([0x8A, len(payload)]) + payload
                    with self.lock:
                        info = self.clients.get(sock)
                    self._enqueue_or_send(sock, pong, info)
                    continue
                if opcode == 0xA:  # Pong
                    continue

                # ---- 数据帧 / 分片重组 ----
                if opcode in (0x1, 0x2):
                    if not fin:
                        frag_opcode = opcode
                        frag_buf = bytearray(payload)
                        continue
                    data_opcode, data = opcode, payload
                else:  # continuation
                    frag_buf.extend(payload)
                    if len(frag_buf) > WS_MAX_PAYLOAD:
                        print("[WebSocket Server] 分片消息超过 1MB 上限，断开连接", flush=True)
                        break
                    if not fin:
                        continue
                    data_opcode, data = frag_opcode, bytes(frag_buf)
                    frag_opcode = None
                    frag_buf = bytearray()

                if data_opcode != 0x1:
                    continue
                try:
                    text = data.decode('utf-8')
                except UnicodeDecodeError:
                    break

                if not authenticated:
                    try:
                        hello = json.loads(text)
                        token = hello.get('token')
                        ok = (isinstance(hello, dict) and hello.get('action') == 'hello'
                              and isinstance(token, str)
                              and hmac.compare_digest(token.encode('utf-8'), self.token.encode('utf-8')))
                    except Exception:
                        ok = False
                    if not ok:
                        with self.lock:
                            info = self.clients.get(sock)
                        self._enqueue_or_send(sock, self._encode_text_frame(
                            json.dumps({'action': 'hello_fail'}, ensure_ascii=False)), None)
                        print("[WebSocket Server] hello 认证失败，断开连接", flush=True)
                        break

                    role = hello.get('role') if hello.get('role') in ('browser', 'tool') else 'browser'
                    # 协议版本：只接受正整数，其余（缺省/字符串/bool/非法）一律视为旧版 0
                    raw_protocol = hello.get('protocol', hello.get('protocolVersion', 0))
                    client_protocol = raw_protocol if isinstance(raw_protocol, int) and not isinstance(raw_protocol, bool) and raw_protocol > 0 else 0
                    raw_cid = hello.get('clientId') or hello.get('client_id')
                    client_id = raw_cid.strip()[:128] if isinstance(raw_cid, str) and raw_cid.strip() else None
                    old_to_drop = None
                    with self.lock:
                        info = self.clients.get(sock)
                        if info is None:
                            return
                        if client_id is None:
                            self._id_seq += 1
                            client_id = f"{role}-{self._id_seq}"
                        active = None
                        if role == 'browser':
                            if self.active_sock is None or self.active_sock not in self.clients:
                                # 没有活动标签页：首个认证的浏览器成为活动连接
                                active = True
                                self.active_sock = sock
                                self.active_client_id = client_id
                                self.last_active_client_id = client_id
                            elif self.active_client_id == client_id:
                                # 同一个标签页重连：旧连接被新连接取代
                                old_sock = self.active_sock
                                if old_sock is not sock:
                                    old_to_drop = old_sock
                                active = True
                                self.active_sock = sock
                                self.active_client_id = client_id
                                self.last_active_client_id = client_id
                            else:
                                # 其它标签页/其它聊天：只读观察者，不得抢走桌面绑定
                                active = False
                        info.update(authed=True, role=role, client_id=client_id, active=active,
                                    protocol=client_protocol)
                        authenticated = True
                        # 先登记再发 hello_ok，sender 线程随后启动，保证 hello_ok 是首帧
                        hello_frame = self._encode_text_frame(json.dumps({
                            'action': 'hello_ok',
                            'clientId': client_id,
                            'role': role,
                            'active': active,
                            'protocol': SimpleWebSocketServer.PROTOCOL_VERSION,
                            'clientProtocol': client_protocol,
                        }, ensure_ascii=False))
                    sock.settimeout(None)
                    sock.sendall(hello_frame)
                    threading.Thread(target=self._client_sender, args=(sock,), daemon=True).start()
                    print(f"[WebSocket Server] 认证成功 role={role} clientId={client_id} active={active}", flush=True)
                    if old_to_drop is not None:
                        self._drop_client(old_to_drop)
                    self._notify_auth()
                    self._notify_event({
                        'event': 'client_auth', 'clientId': client_id, 'role': role,
                        'active': active, 'replaced': old_to_drop is not None,
                        'protocol': client_protocol,
                    })
                    continue

                # ---- 已认证消息：只转发活动浏览器与本地工具 ----
                with self.lock:
                    info = self.clients.get(sock)
                    if info is None:
                        break
                    if info.get('role') == 'tool':
                        forward = True
                    else:
                        forward = (self.active_sock is sock)
                    public_info = {
                        'clientId': info.get('client_id'),
                        'role': info.get('role'),
                        'chatId': info.get('chat_id'),
                        'active': forward,
                        'protocol': info.get('protocol', 0),
                    }
                if forward:
                    self._dispatch_message(text, public_info)

        except Exception:
            pass
        finally:
            self._drop_client(sock)
            print("[WebSocket Server] 客户端连接断开")

    def _drop_client(self, sock):
        with self.lock:
            info = self.clients.pop(sock, None)
            was_active = False
            if info is not None and self.active_sock is sock:
                was_active = True
                self.active_sock = None
                self.active_client_id = None
                self.last_active_client_id = info.get('client_id')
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
        if info is not None and info.get('authed'):
            self._notify_event({
                'event': 'client_disconnect',
                'clientId': info.get('client_id'),
                'role': info.get('role'),
                'was_active': was_active,
                'protocol': info.get('protocol', 0),
            })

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

    # ------------------------------------------------------------------------------------
    # 连接绑定管理（供桌面端 core 调用）
    # ------------------------------------------------------------------------------------
    def select_client(self, client_id):
        """显式把桌面绑定切换到指定 clientId 的已认证浏览器标签页。"""
        if not client_id:
            return False
        target = None
        old = None
        old_client_id = None
        with self.lock:
            for s, info in self.clients.items():
                if info.get('authed') and info.get('role') == 'browser' and info.get('client_id') == client_id:
                    target = s
                    break
            if target is None:
                return False
            old = self.active_sock
            if old is not None and old != target:
                old_info = self.clients.get(old)
                old_client_id = old_info.get('client_id') if old_info else None
                if old_info is not None:
                    old_info['active'] = False
            target_info = self.clients.get(target)
            if target_info is not None:
                target_info['active'] = True
            self.active_sock = target
            self.active_client_id = client_id
            self.last_active_client_id = client_id
        if old_client_id:
            self.broadcast({'action': 'client_role', 'active': False, 'target': old_client_id})
        self.broadcast({'action': 'client_role', 'active': True, 'target': client_id})
        self._notify_event({'event': 'active_changed', 'clientId': client_id, 'role': 'browser',
                            'active': True,
                            'protocol': (self.clients.get(target) or {}).get('protocol', 0)})
        return True

    def _client_id_of(self, sock):
        with self.lock:
            info = self.clients.get(sock)
            return info.get('client_id') if info else None

    def list_clients(self):
        with self.lock:
            return [
                {'clientId': info.get('client_id'), 'role': info.get('role'),
                 'active': info.get('active'), 'protocol': info.get('protocol', 0)}
                for info in self.clients.values() if info.get('authed')
            ]

    def get_active_client_id(self):
        with self.lock:
            return self.active_client_id

    def broadcast(self, data_dict):
        """广播/定向发送。

        - data_dict 含 target（clientId）时只发给当个连接（任意角色，含观察者）；
        - 否则只发给 active browser 与 role=tool 的本地工具连接（托盘热键需要回执）。
        """
        target = data_dict.get('target') if isinstance(data_dict, dict) else None
        frame = self._encode_text_frame(json.dumps(data_dict, ensure_ascii=False))
        queued = False
        stalled = []
        with self.lock:
            socks = []
            if target:
                socks = [
                    s for s, info in self.clients.items()
                    if info.get('authed') and info.get('client_id') == target
                ]
            else:
                if (self.active_sock is not None and self.active_sock in self.clients
                        and self.clients[self.active_sock].get('authed')):
                    socks.append(self.active_sock)
                for s, info in self.clients.items():
                    if info.get('authed') and info.get('role') == 'tool' and s not in socks:
                        socks.append(s)
            for sock in socks:
                info = self.clients.get(sock)
                if info is None:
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
