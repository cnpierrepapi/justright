"""For a new machine: 'check' says what works and what is missing, 'connect' shows how to plug this into an AI app."""
import json, pathlib, platform, shutil, ssl, sys, time


def check(out=print):
    """-> True when everything needed for questions works."""
    from . import __version__, sources as src
    from .market import HOME, Market
    from .talk import ready
    good = True

    def line(ok, what, fix=""):
        out(f"  {'ok ' if ok else 'NO '} {what}" + (f"  ->  {fix}" if not ok and fix else ""))
        return ok
    out(f"Just Right {__version__} on {platform.system()} {platform.release()}, Python {platform.python_version()}")
    good &= line(sys.version_info >= (3, 12), "Python 3.12 or newer", "install a newer Python")
    try:
        import numpy
        line(True, f"numpy {numpy.__version__}")
    except ImportError:
        line(False, "numpy (only 'mix', the portfolio question, needs it)", f'"{sys.executable}" -m pip install numpy')
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        t = HOME / "write-test"
        t.write_text("x")
        t.unlink()
        line(True, f"can save its diary in {HOME}")
    except OSError as e:
        good = line(False, f"can save its diary in {HOME}", str(e)[:80])
    m = Market()
    tests = {"Binance futures": src.PERP["Binance"][0][0], "Binance spot": src.CLOCK, "Hyperliquid": src.PERP["Hyperliquid"][0][0], "Bybit": src.PERP["Bybit"][0][0], "OKX": src.PERP["OKX"][0][0], "Lighter": src.PERP["Lighter"][0][0], "Kraken": src.SPOT["Kraken spot"][0][0], "Coinbase": src.SPOT["Coinbase spot"][0][0], "DefiLlama": src.LLAMA["chains"]}
    up = []
    for n, u in tests.items():
        t0 = time.time()
        a = m.f.get(*(u if isinstance(u, tuple) else (u, None)), ttl=0, max_stale=0, tries=1, timeout=12)
        if a.ok:
            up.append(n)
        cert = "CERTIFICATE_VERIFY_FAILED" in str(a.error)
        line(a.ok, f"{n} answers" + (f" ({time.time() - t0:.1f}s)" if a.ok else f": {a.error}"), "this Python has no security certificates; on a Mac run 'Install Certificates.command' in the Python folder" if cert else "blocked in this country or network? The rest still works, and answers will say what is missing")
    for n in ("Ethereum", "Base"):
        from .pools import Chain
        try:
            Chain(n, m.reg["chains"][n], m.f).rpc("eth_blockNumber", [], 0)
            line(True, f"{n} answers")
        except ConnectionError as e:
            line(False, f"{n} answers", str(e)[:80])
    good &= len(up) >= 5
    can, why = ready()
    line(can, "Claude Code is signed in, so 'ask' understands ordinary language", why)
    out("\n" + ("Ready." if good and can else "Usable, but 'ask' will only know simple wordings until Claude Code is set up. AI apps can still connect: see 'connect'." if good else "Not ready yet: fix the lines marked NO."))
    return good


def command():
    """How this copy is started, whatever way it was installed: -> (program, arguments, extra environment)."""
    root = pathlib.Path(__file__).parents[1]
    if root.suffix == ".pyz":
        return sys.executable, [str(root)], {}
    exe = shutil.which("justright")
    return (exe, [], {}) if exe else (sys.executable, ["-m", "justright"], {"PYTHONPATH": str(root)})


def connect(out=print):
    exe, args, env = command()
    cfg = {"mcpServers": {"justright": {"command": exe, "args": args, **({"env": env} if env else {})}}}
    q = lambda s: f'"{s}"' if " " in s or "\\" in s else s
    out("Any AI app that supports MCP can use these tools. Nothing here is changed for you: copy the part you need.\n")
    out("Claude Code, one line in a terminal:\n  claude mcp add justright " + " ".join(f"-e {k}={q(v)}" for k, v in env.items()) + (" " if env else "") + "-- " + " ".join(q(x) for x in (exe, *args)))
    from .run import find
    r = find()
    if r:
        out(f"\nA copy is running, so everything above shares it and answers at once. An app that wants a web address instead: http://127.0.0.1:{r.port}/mcp with the header 'Authorization: Bearer <key>'. The key is the one line in {pathlib.Path.home() / '.justright' / 'key'}; treat it like a password.")
    else:
        out("\nTip: 'justright start' keeps one copy on, so every app shares it and answers come back at once.")
    out("\nMost other apps take this in their MCP settings file:\n" + json.dumps(cfg, indent=2))
