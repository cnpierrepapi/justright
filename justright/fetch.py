"""The only door to the internet. Every request in this tool goes through here.

Rules it enforces: https only, hosts on a fixed list only, a hard time limit, a size limit, polite pacing,
retries with waiting, a pause for hosts that keep failing, and a disk copy to fall back on (its age is always reported).
"""
import base64, gzip, hashlib, http.client, io, json, os, pathlib, random, socket, ssl, struct, threading, time, urllib.parse
from collections import deque

MAX_BYTES = 40_000_000


class Blocked(Exception):
    pass


class HttpError(Exception):
    def __init__(self, code, retry_after=None):
        super().__init__(f"HTTP {code}")
        self.code, self.retry_after = code, retry_after


class Wire:
    """https with connections kept open and reused. Certificates are always checked. Redirects to another host are refused."""

    def __init__(self):
        self.idle, self.lock, self.ctx = {}, threading.Lock(), ssl.create_default_context()

    def _take(self, host, timeout):
        with self.lock:
            q = self.idle.setdefault(host, [])
            while q:
                c, at = q.pop()
                if time.time() - at < 20:
                    c.timeout = timeout
                    if c.sock:
                        c.sock.settimeout(timeout)
                    return c, True
                c.close()
        return http.client.HTTPSConnection(host, timeout=timeout, context=self.ctx), False

    def send(self, url, data, head, timeout, hops=2):
        p = urllib.parse.urlsplit(url)
        path = (p.path or "/") + ("?" + p.query if p.query else "")
        end = time.time() + timeout
        while True:
            c, reused = self._take(p.hostname, min(timeout, 10))
            try:
                c.request("POST" if data is not None else "GET", path, data, head)
                r = c.getresponse()
                break
            except (http.client.HTTPException, OSError):
                c.close()
                if not reused or time.time() > end:      # an old connection may have been closed on us: try a new one
                    raise
        try:
            parts, n = [], 0
            while True:
                b = r.read(65536)
                if not b:
                    break
                n += len(b)
                parts.append(b)
                if n > MAX_BYTES:
                    raise ValueError("answer too large")
                if time.time() > end:
                    raise TimeoutError("took too long")
        except BaseException:
            c.close()
            raise
        if r.will_close:
            c.close()
        else:
            with self.lock:
                self.idle[p.hostname].append((c, time.time()))
        if r.status in (301, 302, 303, 307, 308):
            to = urllib.parse.urljoin(url, r.getheader("location") or "")
            q = urllib.parse.urlsplit(to)
            if hops and data is None and q.scheme == "https" and q.hostname == p.hostname:
                return self.send(to, data, head, timeout, hops - 1)
            raise HttpError(r.status)
        if r.status >= 400:
            raise HttpError(r.status, r.getheader("retry-after"))
        return b"".join(parts)


    def chat(self, url, messages, wanted, count, timeout):
        """A short talk over a websocket: say these messages, collect the answers we are waiting for, hang up."""
        p, end = urllib.parse.urlsplit(url), time.time() + timeout
        s = self.ctx.wrap_socket(socket.create_connection((p.hostname, 443), min(timeout, 8)), server_hostname=p.hostname)
        try:
            buf, got, size = b"", [], 0

            def more():
                nonlocal buf, size
                s.settimeout(max(0.1, min(end - time.time(), 1.5 if got else 8)))       # once answers flow, silence means the rest are not coming
                b = s.recv(65536)
                size += len(b)
                if not b or size > MAX_BYTES or time.time() > end:
                    raise ConnectionError("the stream ended early")
                buf += b

            def say(kind, body):
                k, n = os.urandom(4), len(body)
                s.sendall(bytes([0x80 | kind]) + (bytes([0x80 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n)) + k + bytes(c ^ k[i % 4] for i, c in enumerate(body)))
            key = base64.b64encode(os.urandom(16)).decode()
            s.sendall(f"GET {p.path} HTTP/1.1\r\nHost: {p.hostname}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
            while b"\r\n\r\n" not in buf:
                more()
            head, buf = buf.split(b"\r\n\r\n", 1)
            if b" 101 " not in head.split(b"\r\n")[0] + b" ":
                raise HttpError(int((head.split(b" ") + [b"0", b"0"])[1]) if head.split(b" ")[1:2] and head.split(b" ")[1].isdigit() else 0)
            for m in messages:
                say(1, json.dumps(m, separators=(",", ":")).encode())
            whole = b""
            while len(got) < count:
                while len(buf) < 2:
                    more()
                n, o = buf[1] & 127, 2
                if n > 125:
                    o = 4 if n == 126 else 10
                    while len(buf) < o:
                        more()
                    n = int.from_bytes(buf[2:o], "big")
                if n > MAX_BYTES:
                    raise ValueError("answer too large")
                while len(buf) < o + n:
                    more()
                last, kind, body, buf = buf[0] & 128, buf[0] & 15, buf[o:o + n], buf[o + n:]
                if kind == 9:                   # are you there? yes
                    say(10, body[:125])
                elif kind == 8:
                    break
                elif kind in (0, 1, 2):
                    whole += body
                    if last:
                        d, whole = json.loads(whole), b""
                        if isinstance(d, dict) and wanted(d):
                            got.append(d)
            return got
        except (TimeoutError, ConnectionError):
            return got                          # what came in time is still good
        finally:
            s.close()


class Answer:
    __slots__ = ("data", "at", "error", "stale")

    def __init__(self, data, at, error=None, stale=False):
        self.data, self.at, self.error, self.stale = data, at, error, stale

    @property
    def ok(self):
        return self.data is not None

    @property
    def age(self):
        return time.time() - self.at if self.at else None


class Fetcher:
    def __init__(self, hosts, cache_dir=None, offline=False, pace=None, wire=None, sleep=time.sleep, budget=None):
        self.hosts = set(hosts)
        self.dir = pathlib.Path(cache_dir) if cache_dir else None
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)
        self.offline, self.pace, self.sleep = offline, pace or {}, sleep
        self.mem, self.lock, self.swept = {}, threading.Lock(), 0.0
        self.gates, self.next, self.fails, self.pause = {}, {}, {}, {}
        self.budget, self.spent = budget or {}, {}     # host: (points per minute, points one request costs)
        self.log = deque(maxlen=20000)      # what left this machine: (time, host, path, body)
        self.health = {}
        self.wire = wire or Wire()
        self.inflight = {}

    # ---- one request, no cache
    def _once(self, url, body, timeout):
        host = urllib.parse.urlsplit(url).hostname
        head = {"user-agent": "Mozilla/5.0", "accept": "application/json, text/csv", "accept-encoding": "gzip"}
        data = None
        if body is not None:
            data = json.dumps(body, separators=(",", ":")).encode()
            head["content-type"] = "application/json"
        gate = self.gates.setdefault(host, threading.Semaphore(8))
        with gate:
            self._spend(host, body)
            gap = self.pace.get(host, 0.03)
            with self.lock:
                at = max(time.time(), self.next.get(host, 0))
                self.next[host] = at + gap
            if at > time.time():
                self.sleep(at - time.time())
            p = urllib.parse.urlsplit(url)
            self.log.append((time.time(), host, p.path + ("?" + p.query if p.query else ""), data.decode() if data else ""))
            return self.wire.send(url, data, head, timeout)

    def _spend(self, host, body):
        """Some servers give each visitor a budget per minute. Wait for room instead of being refused halfway."""
        if host not in self.budget:
            return
        limit, price = self.budget[host]
        cost = price(body)
        while True:
            with self.lock:
                now, q = time.time(), self.spent.setdefault(host, deque())
                while q and now - q[0][0] > 61:
                    q.popleft()
                if sum(c for _, c in q) + cost <= limit:
                    q.append((now, cost))
                    return
                wait = q[0][0] + 61 - now
            self.sleep(min(max(wait, 0.05), 2))

    @staticmethod
    def _open(raw, text):
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read(MAX_BYTES * 4)
        return raw.decode("utf-8", "replace") if text else json.loads(raw)

    def get(self, url, body=None, ttl=60, timeout=12, tries=2, max_stale=86400, text=False, check=None, keep=True):
        """Newest copy we can get. ttl: seconds a copy counts as fresh. max_stale: oldest copy allowed if the source is down. keep=False: don't hold on to it."""
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or u.hostname not in self.hosts:
            raise Blocked(f"{u.scheme}://{u.hostname} is not on the allowed list")
        key = hashlib.sha256((url + "\n" + json.dumps(body, sort_keys=True)).encode()).hexdigest()[:32]
        with self.lock:
            ev = self.inflight.get(key)
            mine = ev is None
            if mine:
                ev = self.inflight[key] = threading.Event()
        if not mine:                        # someone is already fetching the same thing
            ev.wait(timeout * tries + 5)
            return self._cached(key, max_stale, text) or Answer(None, None, "no answer")
        try:
            c = self._cached(key, ttl, text)
            if c:
                return c
            err = "offline"
            host = u.hostname
            if not self.offline:
                if self.pause.get(host, 0) > time.time():
                    err = "paused after repeated failures"
                else:
                    for k in range(tries + 2 * (host in self.budget)):
                        t0 = time.time()
                        try:
                            raw = self._once(url, body, timeout)
                            data = self._open(raw, text)
                            if check and not check(data):
                                raise ValueError("answer has the wrong shape")
                            a = Answer(data, time.time())
                            if keep:
                                self._store(key, a.at, raw, ttl >= 600)
                            self._note(host, True, time.time() - t0, len(raw))
                            return a
                        except HttpError as e:
                            err = f"HTTP {e.code}"
                            wait = 0.0
                            if e.code == 429 and host in self.budget:     # another program here may be using the same budget
                                with self.lock:
                                    self.spent.setdefault(host, deque()).append((time.time() - 45, self.budget[host][0]))
                            if e.code == 429 or e.code >= 500:
                                try:
                                    wait = min(float(e.retry_after or 0), 5)
                                except (TypeError, ValueError):
                                    wait = 0
                            elif e.code not in (408, 425):
                                break       # asking again will not help
                        except Exception as e:
                            err, wait = (type(e).__name__ + ": " + str(e))[:100], 0.0
                        if k + 1 < tries + 2 * (host in self.budget):
                            self.sleep(max(wait, 0.4 * 2 ** k + random.random() * 0.3))
                    self._note(host, False, 0, 0, err)
            c = self._cached(key, max_stale, text)
            if c:
                c.stale, c.error = True, err
                return c
            return Answer(None, None, err)
        finally:
            with self.lock:
                self.inflight.pop(key, None)
            ev.set()

    def stream(self, url, messages, wanted, count, timeout=10):
        """Ask several things over one websocket. -> (time, answers). Same rules as any other request."""
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or u.hostname not in self.hosts:
            raise Blocked(f"{u.scheme}://{u.hostname} is not on the allowed list")
        if self.offline or self.pause.get(u.hostname, 0) > time.time():
            raise ConnectionError("offline" if self.offline else "paused after repeated failures")
        for m in messages:
            self.log.append((time.time(), u.hostname, u.path, json.dumps(m, separators=(",", ":"))))
        t0 = time.time()
        try:
            got = self.wire.chat(url, messages, wanted, count, timeout)
        except Exception as e:
            self._note(u.hostname, False, 0, 0, f"{type(e).__name__}: {e}"[:100])
            raise ConnectionError(str(e)[:100]) from None
        self._note(u.hostname, bool(got), time.time() - t0, 0, None if got else "no answer")
        return time.time(), got

    # ---- copies
    def _cached(self, key, limit, text=False):
        """Copies are kept packed, as they came, and unpacked again when used: unpacked they would fill the memory of a small machine."""
        a = self.mem.get(key)
        try:
            if a is None and self.dir:
                b = (self.dir / (key + ".bin")).read_bytes()
                a = struct.unpack("<d", b[:8])[0], b[8:]
            if a and time.time() - a[0] <= limit:
                return Answer(self._open(a[1], text), a[0])
        except (OSError, ValueError, EOFError, struct.error):
            pass
        return None

    def _store(self, key, at, raw, disk):
        if not (disk and self.dir):             # what goes to disk can be read back from there
            self.mem[key] = (at, raw if raw[:2] == b"\x1f\x8b" or len(raw) < 2000 else gzip.compress(raw, 1))
        if at > self.swept + 60 or len(self.mem) > 6000:
            self.swept = at
            for k, (t, _) in sorted(list(self.mem.items()), key=lambda x: x[1][0]):
                if at - t > 900 or len(self.mem) > 5000:        # nothing kept here is allowed to be used after 15 minutes
                    self.mem.pop(k, None)
        if disk and self.dir:
            tmp = self.dir / f"{key}.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                tmp.write_bytes(struct.pack("<d", at) + raw)
                os.replace(tmp, self.dir / (key + ".bin"))
            except OSError:
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def _note(self, host, ok, secs, size, err=None):
        with self.lock:
            h = self.health.setdefault(host, dict(ok=0, bad=0, last_error=None, secs=0.0, kb=0))
            if ok:
                h["ok"] += 1
                h["secs"], h["kb"] = round(secs, 2), h["kb"] + size // 1024
                self.fails[host] = 0
            else:
                h["bad"] += 1
                h["last_error"] = err
                self.fails[host] = self.fails.get(host, 0) + 1
                if self.fails[host] >= 10:
                    self.pause[host] = time.time() + 60
                    self.fails[host] = 0

    def tidy(self, days=3):
        if self.dir:
            for f in self.dir.glob("*"):
                try:
                    if f.suffix in (".bin", ".tmp") and time.time() - f.stat().st_mtime > days * 86400:
                        f.unlink()
                except OSError:
                    pass
