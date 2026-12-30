"""Talk to the real program the way an AI agent does: start it, discover, list tools, ask questions."""
import json, pathlib, subprocess, sys, time
R = pathlib.Path(__file__).parents[1]
p = subprocess.Popen([sys.executable, "-m", "justright"], cwd=R, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
M = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientInfo": {"name": "agent", "version": "1"}, "io.modelcontextprotocol/clientCapabilities": {}}
t0 = time.time(); n = 0
def call(method, **k):
    global n; n += 1; p.stdin.write(json.dumps(dict(jsonrpc="2.0", id=n, method=method, params=dict(k, _meta=M))) + "\n"); p.stdin.flush(); return json.loads(p.stdout.readline())
print("tools:", [t["name"] for t in call("tools/list")["result"]["tools"]])
for q in ["where should I long $5k of ETH for 3 days", "what chain should I buy $20k of BTC on", "is $1m of SOL too much for a short", "any arbitrage on SOL", "have you been right?"]:
    t = time.time(); r = call("tools/call", name="ask", arguments=dict(question=q))["result"]
    print(f"[{time.time() - t0:5.1f}s, took {time.time() - t:4.1f}s, {len(r['content'][0]['text']) / 1000:.1f}KB] {q}\n    {r['structuredContent'].get('answer') or r['structuredContent']}")
p.stdin.close(); p.wait(15); print("exit", p.returncode, "| stderr:", p.stderr.read()[:300] or "clean")
