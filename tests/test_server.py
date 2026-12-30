"""The agent plug, spoken to as a real program over pipes, in both the current and the older protocol."""
import io, json, os, pathlib, subprocess, sys, time
import pytest
from justright.answers import Ask
from justright.server import OLD, SCHEMA, Server, check, tool_list

ROOT = pathlib.Path(__file__).parents[1]
M = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "1"}, "io.modelcontextprotocol/clientCapabilities": {}}


class Fake:
    class m:
        @staticmethod
        def need(*g): pass
        g = staticmethod(lambda n: {"fair": {"ETH": 1}})
        price = staticmethod(lambda c: 2000.0)

    def name_gaps(self, name, args, out):
        return out

    def where(self, asset, side="long", usd=1000, days=7, leverage=1, funds_on=None, only=None, live=False):
        if asset == "SLOW": time.sleep(.5)
        if asset == "BOOM": raise RuntimeError("secret path C:/x")
        if asset == "NAN": return dict(answer="x", v=float("nan"))
        return dict(answer=f"{asset} {side} {usd}")


def talk(*msgs):
    out = io.StringIO()
    Server(Fake(), out).serve([m if isinstance(m, str) else json.dumps(m) for m in msgs], wait=True)
    return [json.loads(x) for x in out.getvalue().splitlines()]


R = lambda i, k, **p: dict(jsonrpc="2.0", id=i, method=k, params=p)


def test_current_protocol():
    d, l, c = talk(R("d", "server/discover", _meta=M), R(1, "tools/list", _meta=M), R(2, "tools/call", _meta=M, name="where", arguments=dict(asset="ETH", side="long", usd=5000)))
    assert d["result"]["resultType"] == "complete" and "2026-07-28" in d["result"]["supportedVersions"] and d["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "justright"
    assert l["result"]["ttlMs"] > 0 and len(l["result"]["tools"]) == len(SCHEMA) - 1 and "ask" not in [x["name"] for x in l["result"]["tools"]]
    assert c["result"]["structuredContent"]["answer"] == "ETH long 5000" and json.loads(c["result"]["content"][0]["text"]) == c["result"]["structuredContent"] and c["result"]["isError"] is False


def test_older_protocol():
    a, b, c = talk(R(0, "initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={}), dict(jsonrpc="2.0", method="notifications/initialized"), R(1, "ping"), R(2, "tools/list"))
    assert a["result"]["protocolVersion"] == "2025-06-18" and b["result"] == {} and "resultType" not in c["result"]
    assert talk(R(0, "initialize", protocolVersion="1999-01-01"))[0]["result"]["protocolVersion"] == OLD[0]


def test_unknown_version_and_method():
    x, y = talk(R(1, "tools/list", _meta={**M, "io.modelcontextprotocol/protocolVersion": "1900-01-01"}), R(2, "resources/list"))
    assert x["error"]["code"] == -32022 and "2026-07-28" in x["error"]["data"]["supported"] and y["error"]["code"] == -32601


@pytest.mark.parametrize("junk,code", [("{nope", -32700), ("[1,2]", -32600), ('"hi"', -32600), ('{"jsonrpc":"2.0","id":1}', -32600), ('{"jsonrpc":"2.0","id":{},"method":"ping"}', -32600), ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[]}', None), ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"rm"}}', -32602)])
def test_bad_messages_get_an_error_not_a_crash(junk, code):
    r = talk(junk, R(9, "ping"))
    assert r[-1]["result"] == {} and "error" in r[0] and (code is None or r[0]["error"]["code"] == code)


def test_broken_answers_do_not_leak_or_kill():
    r = {x["id"]: x for x in talk(R(1, "tools/call", name="where", arguments=dict(asset="BOOM", side="buy", usd=50)), R(2, "tools/call", name="where", arguments=dict(asset="NAN", side="buy", usd=50)), R(3, "tools/call", name="where", arguments=dict(asset="ETH", side="buy", usd=50)))}
    assert r[1]["result"]["isError"] and "secret" not in json.dumps(r[1]) and r[2]["result"]["isError"] and not r[3]["result"]["isError"]


def test_cancelled_question_gets_no_answer():
    r = talk(R(1, "tools/call", name="where", arguments=dict(asset="SLOW", side="buy", usd=50)), dict(jsonrpc="2.0", method="notifications/cancelled", params=dict(requestId=1)), R(2, "ping"))
    assert [x["id"] for x in r] == [2]


@pytest.mark.parametrize("name,args", [("where", {}), ("where", dict(asset="ETH", side="up", usd=1)), ("where", dict(asset="ETH", side="buy", usd="5")), ("where", dict(asset="ETH", side="buy", usd=True)), ("where", dict(asset="ETH", side="buy", usd=50, extra=1)), ("where", dict(asset="ETH", side="buy", usd=1)), ("where", dict(asset=["ETH"], side="buy", usd=50)), ("mix", dict(coins="BTC")), ("mix", dict(coins=[1])), ("ask", {}), ("risk", [])])
def test_arguments_are_checked(name, args):
    with pytest.raises(Ask):
        check(name, args)


def test_tools_can_only_read_and_match_the_code():
    import inspect
    from justright.answers import Answers
    for t in tool_list():
        assert t["annotations"]["readOnlyHint"] == (t["name"] not in ("watch", "unwatch")) and not t["annotations"]["destructiveHint"] and t["inputSchema"]["additionalProperties"] is False
        if t["name"] != "ask":
            assert set(t["inputSchema"]["properties"]) <= set(inspect.signature(getattr(Answers, t["name"])).parameters)
    src = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "justright").glob("*.py") if p.name != "talk.py").lower()
    run = (ROOT / "justright" / "run.py").read_text(encoding="utf-8").lower()
    assert run.count("subprocess.") == 2 and run.count("popen(") == 1 and "popen([exe, *args, \"run\", *extra]" in run      # the one program it starts is itself
    src = src.replace(run, run.replace("subprocess", "").replace("os.environ", ""))
    for w in ("private_key", "mnemonic", "sendrawtransaction", "eth_sendtransaction", "api_key", "apikey", "os.environ", "subprocess", "eval(", "exec("):
        assert w not in src, w


def test_real_program_over_pipes(tmp_path):
    p = subprocess.Popen([sys.executable, "-c", "from justright.server import main; main(warm=False)"], cwd=ROOT, env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    out, err = p.communicate("\n".join(json.dumps(x) for x in (R(1, "server/discover", _meta=M), R(2, "tools/list", _meta=M))) + "\n", timeout=20)
    assert [json.loads(x)["id"] for x in out.splitlines()] == [1, 2] and p.returncode == 0 and not err


def test_the_language_reader_can_only_read_markets(monkeypatch, tmp_path):
    """It starts one program, claude, with no built-in tools, no settings, and the question kept off the command line."""
    from justright import talk
    seen = {}

    class P:
        def __init__(self, cmd, **k):
            seen["cmd"], seen["k"] = cmd, k
            self.stdin, self.stderr = type("W", (io.StringIO,), {"close": lambda s: seen.update(text=s.getvalue())})(), io.StringIO()
            self.stdout = iter([json.dumps(x) + "\n" for x in (dict(type="assistant", message=dict(content=[dict(type="tool_use", name="mcp__justright__depth", input=dict(kinds=["stock"]))])), dict(type="result", is_error=False, result="Hyperliquid."))])

        def wait(self, *a): return 0
    monkeypatch.setattr(talk.subprocess, "Popen", P)
    monkeypatch.setattr(talk.shutil, "which", lambda n: "claude")
    monkeypatch.setattr(talk.pathlib.Path, "home", staticmethod(lambda: tmp_path))
    evil = 'x" & del /q * & echo "'
    text, used = talk.ask(evil)
    c = seen["cmd"]
    assert text == "Hyperliquid." and used == [("depth", {"kinds": ["stock"]})] and seen["text"] == evil and not any(evil in a for a in c)
    assert c[c.index("--tools") + 1] == "" and c[c.index("--setting-sources") + 1] == "" and "--strict-mcp-config" in c and c[c.index("--allowedTools") + 1] == "mcp__justright" and "shell" not in seen["k"]
    cfg = json.loads((tmp_path / ".justright/talk/tools.json").read_text())
    assert list(cfg["mcpServers"]) == ["justright"]


def test_falls_back_when_claude_is_missing(monkeypatch):
    from justright import talk
    monkeypatch.setattr(talk.shutil, "which", lambda n: None)
    with pytest.raises(talk.NoReader):
        talk.ask("hello")
