"""HTTP Proxy สำหรับคำขอที่โปรแกรมส่งไป Roblox (ตั๋วเข้าเกม ตรวจบัญชี อ่านลิงก์ VIP) และหน้าต่างล็อกอิน

ตัวเกม Roblox เองไม่ผ่าน Proxy: ทุกจอเป็น exe ตัวเดียวกันและเล่นเกมผ่าน UDP ซึ่ง HTTP Proxy ส่งต่อไม่ได้
"""
import base64
import json
import select
import socket
import threading
import time
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


class ProxyError(RuntimeError):
    pass


def parse(text):
    """อ่าน Proxy ได้หลายรูปแบบ คืน URL มาตรฐาน http://user:pass@host:port
    รองรับ host:port, host:port:user:pass, user:pass@host:port และแบบมี http:// นำหน้า"""
    s = (text or "").strip()
    if not s:
        raise ValueError("ใส่ Proxy ก่อน")
    scheme = ""
    if "://" in s:
        scheme, s = s.split("://", 1)
        scheme = scheme.lower()
    if scheme.startswith("socks"):
        raise ValueError("ยังไม่รองรับ SOCKS — ใช้ Proxy แบบ HTTP (ผู้ให้บริการส่วนใหญ่มีทั้งสองแบบ)")
    if scheme not in ("", "http", "https"):
        raise ValueError(f"ไม่รู้จัก Proxy แบบ {scheme}://")
    s = s.rstrip("/")
    user = pw = None
    hp = s
    if "@" in s:
        cred, hp = s.rsplit("@", 1)
        user, _, pw = cred.partition(":")
    parts = hp.split(":")
    if len(parts) == 2:
        host, port = parts
    elif len(s.split(":", 3)) == 4 and not scheme:
        # host:port:user:pass (รหัสผ่านมี @ หรือ : ได้)
        host, port, user, pw = s.split(":", 3)
    else:
        raise ValueError("รูปแบบ Proxy ไม่ถูกต้อง — ใช้ host:port, host:port:user:pass หรือ http://user:pass@host:port")
    host = host.strip()
    if not host or not port.strip().isdigit() or not 0 < int(port) < 65536:
        raise ValueError("host หรือ port ของ Proxy ไม่ถูกต้อง")
    cred = ""
    if user:
        cred = urllib.parse.quote(urllib.parse.unquote(user), safe="")
        cred += ":" + urllib.parse.quote(urllib.parse.unquote(pw or ""), safe="") + "@"
    return f"http://{cred}{host}:{int(port)}"


def label(url):
    """host:port สำหรับแสดงในหน้าเว็บ (ไม่โชว์รหัสผ่าน)"""
    p = urllib.parse.urlsplit(url)
    who = f" · {urllib.parse.unquote(p.username)}" if p.username else ""
    return f"{p.hostname}:{p.port}{who}"


_openers = {}


def opener(url):
    if url not in _openers:
        _openers[url] = urllib.request.build_opener(urllib.request.ProxyHandler({"http": url, "https": url}))
    return _openers[url]


def check(url):
    """ทดสอบ Proxy: ขอ IP ที่เว็บภายนอกเห็น คืน (ip, มิลลิวินาที)"""
    t = time.time()
    r = urllib.request.Request("https://api.ipify.org?format=json", headers={"User-Agent": UA})
    try:
        with opener(url).open(r, timeout=15) as resp:
            ip = json.loads(resp.read())["ip"]
    except Exception as ex:
        raise ProxyError(describe_error(ex)) from None
    return ip, int((time.time() - t) * 1000)


def describe_error(ex):
    msg = str(getattr(ex, "reason", None) or ex)
    if "407" in msg:
        return "Proxy ไม่ยอมรับ user/pass (407)"
    if "timed out" in msg.lower():
        return "Proxy ไม่ตอบ (หมดเวลา)"
    if "refused" in msg.lower() or "10061" in msg:
        return "ต่อ Proxy ไม่ได้ (ถูกปฏิเสธ)"
    if "getaddrinfo" in msg or "11001" in msg:
        return "ไม่พบ host ของ Proxy"
    return f"Proxy ใช้ไม่ได้ ({msg})"


class Relay:
    """Proxy ในเครื่อง (127.0.0.1) ให้ Chrome ต่อแบบไม่ต้องใส่รหัส แล้วส่งต่อไป Proxy จริงพร้อม user:pass
    — Chrome ไม่รับ user:pass ใน --proxy-server จะเด้งถามรหัสทุกครั้ง"""

    def __init__(self, url):
        p = urllib.parse.urlsplit(url)
        self.upstream = (p.hostname, p.port)
        cred = f"{urllib.parse.unquote(p.username or '')}:{urllib.parse.unquote(p.password or '')}"
        self.auth = b"Proxy-Authorization: Basic " + base64.b64encode(cred.encode())
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def _accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, c):
        u = None
        try:
            c.settimeout(30)
            head = b""
            while b"\r\n\r\n" not in head:
                d = c.recv(65536)
                if not d or len(head) > 65536:
                    return
                head += d
            h, rest = head.split(b"\r\n\r\n", 1)
            lines = h.split(b"\r\n")
            connect = lines[0].upper().startswith(b"CONNECT ")
            drop = (b"proxy-authorization:", b"proxy-connection:", b"connection:")
            out = [lines[0], *[l for l in lines[1:] if not l.lower().startswith(drop)], self.auth]
            if not connect:
                # ใส่รหัสได้เฉพาะคำขอแรกของการเชื่อมต่อ: ให้ต่อใหม่ทุกคำขอ
                out.append(b"Connection: close")
            u = socket.create_connection(self.upstream, timeout=15)
            u.sendall(b"\r\n".join(out) + b"\r\n\r\n" + rest)
            c.settimeout(None)
            u.settimeout(None)
            socks = [c, u]
            while True:
                r, _, _ = select.select(socks, [], [], 300)
                if not r:
                    return
                for s in r:
                    d = s.recv(65536)
                    if not d:
                        return
                    (u if s is c else c).sendall(d)
        except OSError:
            pass
        finally:
            for s in (c, u):
                if s:
                    try:
                        s.close()
                    except OSError:
                        pass


def chrome_args(url):
    """อาร์กิวเมนต์ Chrome ให้ใช้ Proxy นี้ คืน (args, relay ที่ต้องปิดทีหลัง หรือ None)"""
    p = urllib.parse.urlsplit(url)
    if p.username:
        relay = Relay(url)
        return [f"--proxy-server=http://127.0.0.1:{relay.port}"], relay
    return [f"--proxy-server=http://{p.hostname}:{p.port}"], None
