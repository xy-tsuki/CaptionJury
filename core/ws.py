"""最小的 WebSocket 客户端（RFC 6455），只用标准库，给云端实时转写用。

只做文本帧和 ping / pong / close，够连 ElevenLabs、阿里云百炼的实时接口；不想为此再加一个依赖（打包、许可证都要跟着改）。
同一时刻一个线程发、一个线程收是安全的（发送加了锁）。
"""
import base64
import os
import socket
import ssl
import struct
import threading
from urllib.parse import urlsplit


class Closed(Exception):
    """连接已经关了（对方发了 close 帧或者断线）。code 是对方给的关闭码，reason 是原因。"""

    def __init__(self, code=None, reason=""):
        super().__init__(f"连接已关闭（{code}）{reason}".strip())
        self.code, self.reason = code, reason


class HandshakeError(Exception):
    """握手失败：status 是 HTTP 状态码（401、403 多半是密钥不对），body 是返回内容的开头。"""

    def __init__(self, status, body=""):
        super().__init__(f"握手失败 {status}：{body[:200]}")
        self.status, self.body = status, body


def connect(url, headers=None, timeout=15):
    u = urlsplit(url)
    port = u.port or (443 if u.scheme == "wss" else 80)
    raw = socket.create_connection((u.hostname, port), timeout=timeout)
    sock = ssl.create_default_context().wrap_socket(raw, server_hostname=u.hostname) if u.scheme == "wss" else raw
    key = base64.b64encode(os.urandom(16)).decode()
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    lines = [f"GET {path} HTTP/1.1", f"Host: {u.hostname}", "Upgrade: websocket", "Connection: Upgrade",
             f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
    lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
    sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
    head = b""
    while b"\r\n\r\n" not in head:
        part = sock.recv(4096)
        if not part:
            raise HandshakeError(0, "对方关闭了连接")
        head += part
        if len(head) > 65536:
            raise HandshakeError(0, "握手响应太长")
    head, rest = head.split(b"\r\n\r\n", 1)
    status_line = head.split(b"\r\n", 1)[0].decode("latin-1")
    try:
        status = int(status_line.split()[1])
    except (IndexError, ValueError):
        status = 0
    if status != 101:
        try:  # 带上一点返回内容，方便看出是密钥不对还是参数不对
            sock.settimeout(2)
            rest += sock.recv(2048)
        except OSError:
            pass
        sock.close()
        raise HandshakeError(status, rest.decode("utf-8", "replace"))
    sock.settimeout(None)
    return Conn(sock, rest)


class Conn:
    def __init__(self, sock, buf=b""):
        self.sock, self.buf = sock, bytearray(buf)
        self.lock = threading.Lock()
        self.closed = False

    # ---------- 发 ----------
    def _send(self, op, data):
        mask = os.urandom(4)
        n = len(data)
        head = bytes([0x80 | op])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack("!Q", n)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data)) if n < 64 else _mask(data, mask)
        with self.lock:
            if self.closed:
                raise Closed(None, "已关闭")
            self.sock.sendall(head + mask + body)

    def send(self, text):
        self._send(0x1, text.encode("utf-8"))

    def send_bytes(self, data):
        """二进制帧（Grok 的实时接口直接收原始 PCM，不用 base64）。"""
        self._send(0x2, bytes(data))

    # ---------- 收 ----------
    def _read(self, n):
        while len(self.buf) < n:
            part = self.sock.recv(65536)
            if not part:
                self.closed = True
                raise Closed(None, "断线")
            self.buf += part
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def recv(self):
        """收一条完整的消息（文本返回 str，二进制返回 bytes）。ping 自动回 pong；对方关闭时抛 Closed。"""
        parts, op0 = [], None
        while True:
            b1, b2 = self._read(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else None
            data = self._read(n)
            if mask:
                data = _mask(data, mask)
            if op == 0x9:  # ping
                try:
                    self._send(0xA, data)
                except (OSError, Closed):
                    pass
                continue
            if op == 0xA:  # pong
                continue
            if op == 0x8:  # close
                code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else None
                self.close(code or 1000)
                raise Closed(code, data[2:].decode("utf-8", "replace"))
            if op in (0x1, 0x2):
                op0 = op
            parts.append(data)
            if fin:
                msg = b"".join(parts)
                return msg.decode("utf-8", "replace") if op0 == 0x1 else msg

    def close(self, code=1000):
        if self.closed:
            return
        try:
            self._send(0x8, struct.pack("!H", code))
        except (OSError, Closed):
            pass
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def _mask(data, mask):
    """按 4 字节掩码异或；用大整数一次算完，比逐字节快得多（音频一秒 32 KB，base64 后更大）。"""
    n = len(data)
    m = int.from_bytes((mask * (n // 4 + 1))[:n], "big")
    return (int.from_bytes(data, "big") ^ m).to_bytes(n, "big")
