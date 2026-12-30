"""The internet door: only listed hosts, honest about old data, never hangs, never trusts a bad answer."""
import gzip, json, time
import pytest
from justright.fetch import Blocked, Fetcher, HttpError


class Wire:
    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def send(self, url, data, head, timeout):
        self.calls.append((url, data, head))
        x = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(x, Exception):
            raise x
        return x if isinstance(x, bytes) else json.dumps(x).encode()


def make(tmp, *script):
    w = Wire(*script)
    return Fetcher({"a.com"}, tmp, wire=w, sleep=lambda s: None), w


def test_only_listed_https_hosts(tmp_path):
    f, w = make(tmp_path, {})
    for u in ("http://a.com/x", "https://evil.com/x", "https://a.com.evil.com/", "file:///etc/passwd", "https://evil.com@a.com.evil.com/"):
        with pytest.raises(Blocked):
            f.get(u)
    assert not w.calls


def test_fresh_copy_is_reused_and_survives_a_restart(tmp_path):
    f, w = make(tmp_path, {"n": 1})
    assert f.get("https://a.com/x", ttl=900).data == {"n": 1} == f.get("https://a.com/x").data
    assert len(w.calls) == 1
    g, w2 = make(tmp_path, {"n": 2})
    assert g.get("https://a.com/x").data == {"n": 1} and not w2.calls


def test_old_copy_is_used_when_the_source_is_down_and_says_so(tmp_path):
    f, w = make(tmp_path, {"n": 1}, OSError("down"))
    f.get("https://a.com/x")
    a = f.get("https://a.com/x", ttl=-1)
    assert a.data == {"n": 1} and a.stale and "down" in a.error
    b = f.get("https://a.com/x", ttl=-1, max_stale=-1)
    assert not b.ok and b.error


def test_retry_then_success_and_no_retry_on_a_plain_no(tmp_path):
    f, w = make(tmp_path, HttpError(500), {"ok": 1})
    assert f.get("https://a.com/x").ok and len(w.calls) == 2
    f, w = make(tmp_path / "b", HttpError(404))
    assert not f.get("https://a.com/x").ok and len(w.calls) == 1


def test_a_host_that_keeps_failing_is_left_alone(tmp_path):
    f, w = make(tmp_path, OSError("x"))
    for i in range(12):
        f.get(f"https://a.com/{i}")
    n = len(w.calls)
    f.get("https://a.com/again")
    assert len(w.calls) == n and f.pause["a.com"] > time.time()


def test_wrong_shape_and_broken_json_are_failures(tmp_path):
    f, _ = make(tmp_path, b"<html>")
    assert not f.get("https://a.com/x").ok
    f, _ = make(tmp_path / "b", {"error": 1})
    assert not f.get("https://a.com/x", check=lambda d: "result" in d).ok


def test_gzip_and_damaged_disk_copy(tmp_path):
    f, _ = make(tmp_path, gzip.compress(b'{"z":1}'))
    assert f.get("https://a.com/x", ttl=900).data == {"z": 1}
    p = next(tmp_path.glob("*.bin"))
    p.write_bytes(b"broken")
    g, w = make(tmp_path, {"z": 2})
    assert g.get("https://a.com/x").data == {"z": 2}


def test_offline_never_calls_out(tmp_path):
    w = Wire({"n": 1})
    f = Fetcher({"a.com"}, tmp_path, offline=True, wire=w)
    assert f.get("https://a.com/x").error == "offline" and not w.calls


def test_nothing_personal_in_the_headers(tmp_path):
    f, w = make(tmp_path, {})
    f.get("https://a.com/x", {"q": 1})
    assert set(w.calls[0][2]) == {"user-agent", "accept", "accept-encoding", "content-type"} and w.calls[0][2]["user-agent"] == "Mozilla/5.0"


def test_a_budget_waits_instead_of_being_refused(tmp_path):
    slept = []
    w = Wire({"n": 1})
    f = Fetcher({"a.com"}, tmp_path, wire=w, sleep=slept.append, budget={"a.com": (10, lambda b: 4)})
    f.get("https://a.com/1"), f.get("https://a.com/2")
    assert not [s for s in slept if s > 1]
    f.spent["a.com"][0] = (f.spent["a.com"][0][0] - 60.5, 4)          # the first one is about to leave the minute
    f.sleep = lambda s: (slept.append(s), time.sleep(min(s, .6)))
    f.get("https://a.com/3")
    assert slept and sum(c for _, c in f.spent["a.com"]) <= 10 and len(w.calls) == 3


def test_refused_by_a_budget_server_then_let_in(tmp_path):
    f = Fetcher({"a.com"}, tmp_path, wire=Wire(HttpError(429), HttpError(429), {"ok": 1}), sleep=lambda s: f.spent.get("a.com", []) and f.spent["a.com"].clear(), budget={"a.com": (10, lambda b: 1)})
    assert f.get("https://a.com/x").ok


def test_a_stream_is_read_whole_and_never_hangs(monkeypatch):
    import socket, struct
    from justright import fetch as F
    J = lambda **k: json.dumps(k).encode()

    def frame(b, kind=1, last=True):
        n = len(b)
        return bytes([(0x80 if last else 0) | kind]) + (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n)) + b
    big = J(id="b", event="request", pad="x" * 300)
    data = b"HTTP/1.1 101 Switching Protocols\r\na: b\r\n\r\n" + frame(b"hi", 9) + frame(J(event="hello")) + frame(big[:200], 1, False) + frame(big[200:], 0) + frame(J(id="a", event="request"))

    class Sock:
        def __init__(self): self.d, self.sent = data, b""
        def settimeout(self, t): pass
        def sendall(self, b): self.sent += b
        def recv(self, n):
            b, self.d = self.d[:7], self.d[7:]          # arrives in crumbs, then the other side goes quiet
            if not b: raise TimeoutError
            return b
        def close(self): self.closed = True
    s = Sock()
    monkeypatch.setattr(F.socket, "create_connection", lambda *a: None)
    w = F.Wire()
    w.ctx = type("C", (), dict(wrap_socket=staticmethod(lambda *a, **k: s)))
    f = F.Fetcher({"x.com"}, wire=w)
    at, got = f.stream("https://x.com/s", [dict(id="a"), dict(id="b")], lambda d: d.get("event") == "request", 5)
    assert [d["id"] for d in got] == ["b", "a"] and s.closed and s.sent.startswith(b"GET /s HTTP/1.1") and len(f.log) == 2
    with pytest.raises(F.Blocked):
        f.stream("https://evil.com/s", [], bool, 1)
    s.d = b"HTTP/1.1 403 Forbidden\r\n\r\n"
    with pytest.raises(ConnectionError):
        f.stream("https://x.com/s", [], bool, 1)
