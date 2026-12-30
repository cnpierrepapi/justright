"""The always-on copy: one process on this machine that every agent, the command line and the dashboard share.

It listens on this machine only (127.0.0.1) and answers only callers that hold the private key in ~/.justright/key.
While somebody keeps asking, it renews the markets before they run out, so answers are instant. When nobody is, it nearly sleeps:
once an hour it writes the record, once a minute it checks the watches, and after ten quiet minutes it hands its memory back.
"""
import contextlib, hmac, http.client, http.server, json, os, secrets, socketserver, subprocess, sys, threading, time, urllib.parse
from . import __version__
from .market import HOME, TTL

PORT, BODY = 8791, 1_000_000
HEAVY = {"books", "pools", "stock_books"}
KEEP_HEAVY, KEEP_LIGHT = 180, 600               # seconds a group stays warm after it was last needed


# ---------------------------------------------------------------- the background loop
class Engine:
    def __init__(self, answers, watches=None, past=None, always=False, clock=time.time):
        self.a, self.w, self.p, self.always, self.clock = answers, watches, past, always, clock
        answers.w, answers.p = watches, past
        self.stop, self.last_check, self.last_day, self.trouble, self.snapped, self.tried = threading.Event(), {False: 0.0, True: 0.0}, None, None, None, 0.0
        self.busy, self.gate = 0, threading.Lock()                 # questions being answered right now

    def due(self):
        """What to renew now: things asked for lately whose time is more than 60% used up. The heavy ones only when they are asked for
        again and again, as a bot does: renewing every order book for one question would keep the whole machine busy for nothing."""
        m, now, out = self.a.m, self.clock(), []
        for g, asked in list(m.wanted.items()):
            keep = KEEP_HEAVY if g in HEAVY else KEEP_LIGHT
            busy = g not in HEAVY or asked - m.wanted_before.get(g, 0) < 90
            if TTL[g] <= 120 and (self.always or (busy and now - asked < keep)) and g in m.when and now - m.when[g] >= 0.6 * TTL[g]:
                out.append(g)
        return out

    def turn(self):
        """One pass. Each part on its own, so one that fails can't stop the others."""
        now = self.clock()

        def part(name, fn):
            try:
                return fn()
            except Exception as e:
                self.trouble = f"{name}: {type(e).__name__}: {e}"[:200]
                print(self.trouble, file=sys.stderr, flush=True)
        g = self.due()
        if g:
            part("renewing", lambda: self.a.m.need(*g, early=0.4))
        for heavy, every in ((False, 60), (True, 300)):
            if self.w and now - self.last_check[heavy] >= every:
                self.last_check[heavy] = now
                self.quietly(lambda: part("watches", lambda: self.w.check(self.a, heavy)))
        if self.p and not self.p.has(int(now // 3600)) and now - self.tried >= 600:
            self.tried = now
            s = self.quietly(lambda: part("record", lambda: self.p.snap(self.a)))
            if s:
                self.snapped = now
            if self.last_day != int(now // 86400):
                self.last_day = int(now // 86400)
                self.quietly(lambda: part("diary", lambda: (self.a.m.f.tidy(), self.a.paper_calls(), self.a.keep_diary(), self.w and self.w.tidy(), self.p.thin())))

    def rest(self, now):
        """Nobody has asked for ten minutes: let go of the markets. Not while a question is being answered, and not between watch checks."""
        m = self.a.m
        with self.gate:                         # no question can start between looking and letting go
            if self.always or not m.got or self.busy or (self.w and self.w.live()) or now - max(m.wanted.values(), default=0) < KEEP_LIGHT:
                return False
            m.forget()
        import gc
        gc.collect()
        try:
            if os.name == "nt":                 # Python keeps freed memory to itself; this hands it back to Windows
                import ctypes
                k = ctypes.windll.kernel32
                k.GetCurrentProcess.restype = ctypes.c_void_p
                k.SetProcessWorkingSetSize(ctypes.c_void_p(k.GetCurrentProcess()), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
            else:
                import ctypes
                ctypes.CDLL(None).malloc_trim(0)
        except (OSError, AttributeError):
            pass
        return True

    def quietly(self, fn):
        """Run our own housekeeping without it counting as somebody asking, or it would keep everything warm all day."""
        self.a.m.quiet.on = True
        try:
            return fn()
        finally:
            self.a.m.quiet.on = False

    def loop(self):
        while not self.stop.wait(2):
            self.turn()
            self.rest(self.clock())


# ---------------------------------------------------------------- the local door
class Door(http.server.ThreadingHTTPServer):
    request_queue_size = 128                    # a room full of agents may all knock at once
    daemon_threads, allow_reuse_address = True, os.name != "nt"      # on Windows 'reuse' would let another program take the same port

    def __init__(self, port, key, answers, engine=None):
        from .server import Server
        super().__init__(("127.0.0.1", port), Caller)
        self.key, self.a, self.engine, self.plug = key, answers, engine, Server(answers, open(os.devnull, "w"))
        self.port, self.since, self.asked, self.tickets = self.server_address[1], time.time(), 0, {}
        self.talking = threading.Lock()
        self.names = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def server_bind(self):
        """Python's own version also looks up this machine's network name, which can hang for half a minute on a Mac. We never use it."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def handle_error(self, request, client_address):
        pass                                    # a caller that hangs up early is not news

    @contextlib.contextmanager
    def working(self):
        e = self.engine
        if not e:
            yield
            return
        with e.gate:
            e.busy += 1
        try:
            yield
        finally:
            with e.gate:
                e.busy -= 1

    def ticket(self):
        """A one-minute, one-use code, so the key itself never shows up in a browser's address bar or history."""
        now = time.time()
        self.tickets = {k: t for k, t in self.tickets.items() if t > now}
        k = secrets.token_urlsafe(24)
        self.tickets[k] = now + 60
        return k

    def status(self):
        m, e = self.a.m, self.engine
        lo, hi, n = e.p.span() if e and e.p else (None, None, 0)
        return dict(version=__version__, pid=os.getpid(), port=self.port, up_seconds=round(time.time() - self.since), questions=self.asked, warm={g: m.age(g) for g in m.when if isinstance(g, str)}, watches=len(e.w.live()) if e and e.w else 0, record_hours=n, record_starts=lo, trouble=e.trouble if e else None)


HEAD = {"cache-control": "no-store", "x-content-type-options": "nosniff", "x-frame-options": "DENY", "referrer-policy": "no-referrer", "cross-origin-resource-policy": "same-origin", "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}


class Caller(http.server.BaseHTTPRequestHandler):
    protocol_version, timeout, server_version, sys_version = "HTTP/1.1", 60, "justright", ""

    def log_message(self, *a):
        pass

    def out(self, code, body=b"", kind="application/json", **head):
        if not isinstance(body, bytes):
            body = json.dumps(body, separators=(",", ":"), allow_nan=False, default=str).encode()
        self.send_response(code)
        for k, v in {**HEAD, "content-type": kind + ("; charset=utf-8" if kind.startswith("text") else ""), "content-length": str(len(body)), **{k.replace("_", "-"): v for k, v in head.items()}}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def known(self):
        """Is this somebody with the key, on this machine? Answers the refusal itself when not."""
        h, d = self.headers, self.server
        if h.get("host", "").lower() not in d.names:        # a web page that points its own name at this machine
            self.out(403, dict(error="wrong host"))
            return False
        o = h.get("origin")
        if o is not None and o.lower() not in {"http://" + n for n in d.names}:
            self.out(403, dict(error="wrong origin"))
            return False
        a, c = h.get("authorization", ""), dict(x.strip().split("=", 1) for x in h.get("cookie", "").split(";") if "=" in x)
        k = a[7:] if a[:7].lower() == "bearer " else c.get(f"jr{d.port}", "")
        if not hmac.compare_digest(k.encode(), d.key.encode()):
            self.out(401, dict(error="The key is missing or wrong. 'justright connect' shows how to connect an agent, 'justright open' opens the dashboard."), www_authenticate="Bearer")
            return False
        return True

    def do_GET(self):
        d, u = self.server, urllib.parse.urlsplit(self.path)
        if u.path == "/enter":                  # the way in for a browser
            k = urllib.parse.parse_qs(u.query).get("t", [""])[0]
            if self.headers.get("host", "").lower() in d.names and d.tickets.pop(k, 0) > time.time():
                return self.out(303, location="/", set_cookie=f"jr{d.port}={d.key}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000")
            return self.out(403, b"This link has been used or is too old. Run 'justright open' again.", "text/plain")
        if not self.known():
            return
        if u.path == "/status":
            return self.out(200, d.status())
        page = {"/": ("page.html", "text/html"), "/page.js": ("page.js", "text/javascript"), "/page.css": ("page.css", "text/css")}.get(u.path)
        if page:
            import pkgutil
            return self.out(200, pkgutil.get_data(__package__, "data/" + page[0]), page[1])
        self.out(405 if u.path == "/mcp" else 404, dict(error="nothing here"), **({"allow": "POST"} if u.path == "/mcp" else {}))

    do_HEAD = do_GET

    def do_POST(self):
        d, path = self.server, urllib.parse.urlsplit(self.path).path
        try:
            n = int(self.headers.get("content-length", ""))
        except ValueError:
            n = -1
        if not 0 <= n <= BODY:                  # can't tell where this request ends: answer and hang up
            self.close_connection = True
            return self.out(413 if n > BODY else 411, dict(error="send a body of up to 1 MB with its length"))
        raw = self.rfile.read(n)
        if not self.known():
            return
        if self.headers.get_content_type() != "application/json":
            return self.out(415, dict(error="send application/json"))
        if path == "/mcp":
            return self.mcp(raw)
        if path == "/rpc":                      # for our own stdio copies, which pass lines straight through
            d.asked += 1
            with d.working():
                r = d.plug.once(raw)
            return self.out(202) if r is None else self.out(200, r)
        if path == "/ask":
            return self.ask(raw)
        if path == "/talk":
            return self.talk(raw)
        if path == "/ticket":
            return self.out(200, dict(ticket=d.ticket()))
        if path == "/stop":
            self.out(200, dict(stopping=True))
            return threading.Thread(target=d.shutdown, daemon=True).start()
        self.out(404, dict(error="nothing here"))

    def ask(self, raw):
        from .server import SCHEMA, run
        d = self.server
        d.asked += 1
        try:
            q = json.loads(raw)
            if not isinstance(q, dict) or q.get("tool") not in SCHEMA:
                return self.out(400, dict(error="unknown tool"))
            with d.working():
                r = run(d.a, q["tool"], q.get("args") or {})
            return self.out(200, r)
        except d.a.Ask as e:
            return self.out(200, dict(error=str(e)))
        except ValueError:
            return self.out(400, dict(error="not valid JSON"))
        except Exception as e:
            print(f"ask: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            return self.out(500, dict(error=f"Something broke while working that out ({type(e).__name__})."))

    def talk(self, raw):
        """The dashboard's 'ask in your own words': read by Claude through this person's own Claude Code sign-in, one question at a time."""
        from .talk import NoReader, ask
        d = self.server
        try:
            q = json.loads(raw)["question"]
            if not isinstance(q, str) or not q.strip():
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self.out(400, dict(error="Type a question first."))
        if not d.talking.acquire(blocking=False):
            return self.out(200, dict(error="It is still working on the last question. Try again in a moment."))
        try:
            text, used = ask(q)
            return self.out(200, dict(text=text, used=[n for n, _ in used]))
        except NoReader as e:
            return self.out(200, dict(error=f"I can't read ordinary language on this machine right now ({e}). The boxes above still work."))
        finally:
            d.talking.release()

    def mcp(self, raw):
        """Streamable HTTP, one JSON answer per request. Current version (2026-07-28) and the older ones that open with 'initialize'."""
        from .server import NEW, V
        d, h = self.server, self.headers
        try:
            m = json.loads(raw)
        except ValueError:
            return self.out(400, dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="not valid JSON")))
        p = m.get("params") if isinstance(m, dict) and isinstance(m.get("params"), dict) else {}
        i = m.get("id") if isinstance(m, dict) else None
        inside = (p.get("_meta") if isinstance(p.get("_meta"), dict) else {}).get(V + "protocolVersion")
        if inside is not None or h.get("mcp-protocol-version") in NEW:        # the current version wants headers and body to agree
            name = h.get("mcp-name")
            if name and name.startswith("=?base64?") and name.endswith("?="):
                import base64
                try:
                    name = base64.b64decode(name[9:-2], validate=True).decode()
                except ValueError:
                    name = None
            wrong = "MCP-Protocol-Version" if h.get("mcp-protocol-version") != inside else "Mcp-Method" if h.get("mcp-method") != m.get("method") else "Mcp-Name" if m.get("method") == "tools/call" and name != p.get("name") else None
            if wrong and "id" in m:
                return self.out(400, dict(jsonrpc="2.0", id=i, error=dict(code=-32020, message=f"Header mismatch: {wrong} does not match the request")))
        d.asked += isinstance(m, dict) and m.get("method") == "tools/call"
        with d.working():
            r = d.plug.once(raw)
        if r is None:
            return self.out(202)
        c = r.get("error", {}).get("code")
        self.out({-32601: 404, -32022: 400, -32600: 400, -32602: 400}.get(c, 200) if inside is not None else 200, r)


# ---------------------------------------------------------------- finding and talking to a running copy
def key():
    """The private key for this machine, made once. Only this user's folder holds it."""
    f = HOME / "key"
    try:
        k = f.read_text().strip()
        if len(k) >= 32:
            return k
    except OSError:
        pass
    HOME.mkdir(parents=True, exist_ok=True)
    k = secrets.token_urlsafe(32)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as z:
        z.write(k)
    return k


class Running:
    """A running copy on this machine."""

    def __init__(self, port, k):
        self.port, self.k = port, k

    def call(self, path, body=None, timeout=180):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            c.request("GET" if body is None else "POST", path, body, {"authorization": "Bearer " + self.k, "content-type": "application/json"})
            r = c.getresponse()
            data = r.read()
            return r.status, json.loads(data) if data else None
        finally:
            c.close()


def find():
    """-> Running or None. A copy of another version is ignored, so an upgrade never talks to old code."""
    try:
        port = json.loads((HOME / "run.json").read_text())["port"]
        r = Running(port, (HOME / "key").read_text().strip())
        code, s = r.call("/status", timeout=3)
        return r if code == 200 and s.get("version") == __version__ else None
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return None


def gentle():
    """Everything else on this machine comes first."""
    try:
        if os.name == "nt":
            import ctypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.SetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess()), 0x4000)
        else:
            os.nice(10)
    except (OSError, AttributeError):
        pass


def run(port=PORT, always=False, out=print):
    """Stay on until stopped. This is what 'justright run' does."""
    from .answers import Answers
    from .market import Market
    from .past import Past
    from .record import Diary
    from .watch import Watches
    if find():
        out("It is already running. 'justright status' shows it.")
        return 1
    gentle()
    a = Answers(Market(), Diary(HOME / "diary.db"))
    for p in ([port] if port != PORT else range(PORT, PORT + 10)):
        try:
            d = Door(p, key(), a)
            break
        except OSError:
            continue
    else:
        out(f"Port {port} is taken by another program. Pick another with --port.")
        return 1
    e = d.engine = Engine(a, Watches(HOME / "watches.db"), Past(HOME / "history.db"), always)
    threading.Thread(target=e.loop, daemon=True).start()
    f = HOME / "run.json"
    f.write_text(json.dumps(dict(port=d.port, pid=os.getpid(), version=__version__)))
    out(f"Just Right is on, on this machine only (port {d.port}). 'justright open' shows the dashboard, 'justright stop' ends it.")
    try:
        d.serve_forever()
    except KeyboardInterrupt:
        pass
    e.stop.set()
    try:
        if json.loads(f.read_text())["pid"] == os.getpid():
            f.unlink()
    except (OSError, ValueError, KeyError):
        pass
    for db in (a.d, e.w, e.p):                  # let a half-finished write end, then go at once
        db.lock.acquire(timeout=10)
        db.db.close()
    sys.stdout.flush()
    os._exit(0)


def start(extra=(), out=print):
    """The same, in the background."""
    from .setup_help import command
    if find():
        out("It is already running.")
        return 0
    exe, args, env = command()
    HOME.mkdir(parents=True, exist_ok=True)
    log = open(HOME / "run.log", "w", encoding="utf-8")
    how = dict(creationflags=0x00000008 | 0x08000000 | 0x00000200) if os.name == "nt" else dict(start_new_session=True)
    p = subprocess.Popen([exe, *args, "run", *extra], stdin=subprocess.DEVNULL, stdout=log, stderr=log, env={**os.environ, **env}, cwd=HOME, close_fds=True, **how)
    end = time.time() + 60
    while time.time() < end and p.poll() is None:
        time.sleep(0.25)
        r = find()
        if r:
            out(f"Just Right is on (port {r.port}). It stays on until 'justright stop' or a restart of this machine.")
            return 0
    said = (HOME / "run.log").read_text(encoding="utf-8", errors="replace").strip()
    out("It " + ("stopped again at once" if p.poll() is not None else "is taking very long to start") + (": " + said[-600:] if said else f". There may be more in {HOME / 'run.log'}."))
    return 1


def stop(out=print):
    r = find()
    if not r:
        out("It is not running.")
        return 0
    r.call("/stop", b"{}")
    for _ in range(40):
        time.sleep(0.25)
        if not find():
            out("Stopped.")
            return 0
    out("It has not stopped yet.")
    return 1


def status(out=print):
    r = find()
    if not r:
        out("It is not running. 'justright start' turns it on.")
        return 1
    s = r.call("/status")[1]
    n = lambda v, w, many="s": f"{v:,} {w}{'' if v == 1 else many}"
    out(f"On for {s['up_seconds'] / 3600:.1f} hours (port {s['port']}, version {s['version']}). {n(s['questions'], 'question')} answered, {n(s['watches'], 'live watch', 'es')}, {n(s['record_hours'], 'hourly reading')} in the record.")
    if s["trouble"]:
        out(f"Last trouble: {s['trouble']}")
    return 0


def open_page(out=print):
    import webbrowser
    r = find()
    if not r:
        out("It is not running. 'justright start' turns it on.")
        return 1
    t = r.call("/ticket", b"{}")[1]["ticket"]
    webbrowser.open(f"http://127.0.0.1:{r.port}/enter?t={t}")
    out("The dashboard should be opening in your browser.")
    return 0


# ---------------------------------------------------------------- an agent app that starts its own copy is passed on to the running one
def pass_on(r, lines, write, alone):
    """Hand each message to the running copy, several at once, and write the answers back.
    alone(line) answers a message here instead: used from the moment the running copy can't be reached, so nothing is dropped or left hanging."""
    import concurrent.futures as cf
    gone = threading.Event()

    def one(line):
        for k in range(4):
            if gone.is_set():
                break
            try:
                code, d = r.call("/rpc", line.encode())
                if code == 202:
                    return
                if code == 200 and d is not None:
                    return write(json.dumps(d, separators=(",", ":")) + "\n")
                break
            except ConnectionRefusedError:      # not heard at all: safe to say again
                time.sleep(0.2 * 2 ** k)
            except (OSError, http.client.HTTPException, ValueError):
                break
        gone.set()
        alone(line)
    with cf.ThreadPoolExecutor(8) as ex:
        for line in lines:
            line = line.strip()
            if line:
                ex.submit(one, line)
