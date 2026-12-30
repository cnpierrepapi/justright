"""python -m justright ask "..."    -> any question, in your own words (read by Claude through your own Claude Code sign-in)
python -m justright              -> MCP server for an AI agent
python -m justright start        -> keep one copy on, so every agent gets instant answers and watches work (stop, status, open: its dashboard)
python -m justright check        -> on a new machine: what works and what is missing
python -m justright connect      -> how to plug it into Claude Code or another AI app
python -m justright where ETH long 5000 days=3   -> exact form, no language model
add --json to see everything behind the answer, or --rules to read the question with fixed rules only (nothing goes to Claude)"""
import json, sys


COLS = {"places": ("place", "kind", "room_usd", "cost_pct", "gas_usd", "just_right_usd", "too_much_usd", "limited_by", "note"), "options": ("place", "kind", "cost_usd", "cost_bps", "hold_bps", "gas_usd", "note", "quiet_market"),
        "price_gaps": ("coin", "buy", "sell", "after_bridge_usd", "blocked"), "holding_cost_gaps": ("coin", "long_on", "short_on", "forecast_usd", "realistic_usd"), "pools": ("pool", "price_here", "fair_price", "off_by_pct", "usually_off_by_in_an_hour_pct", "next_reset_in_about_hours", "pool_usd", "just_right_buy_usd", "just_right_sell_usd", "your_buy_costs_pct", "note"),
        "buy_side": ("price", "usd", "average_price"), "sell_side": ("price", "usd", "average_price"), "quotes": ("size_usd", "buy_at", "sell_at", "room_buying_bps", "room_selling_bps"), "split": ("route", "share_pct"), "other_routes": ("route", "cost_bps"),
        "chains": ("chain", "swap_gas_usd", "buy_cost_bps", "bridge_in_usd", "best_usdc_rate_pct", "stage"), "earn": ("chain", "where", "pct_year", "usual", "size_usd", "note"), "borrow": ("chain", "where", "pct_year", "size_usd", "note"),
        "rows": ("place", "first", "last", "change_pct", "days_seen", "market", "venue", "chain", "coin", "kind", "all_together_usd", "middle_market_usd", "deepest_on", "day_volume_usd", "share_of_volume_pct", "open_positions_usd", "funding_pct_year", "average_day_usd", "share_pct", "second_half_against_first", "taker_fee_pct")}


def show(out):
    """The answer, what was assumed, and a small table. Nothing else unless asked."""
    lines = [out.get("answer") or out.get("error") or ""]
    for k, head in (("assumed", "Assumed"), ("warnings", "Note")):
        lines += [f"  {head}: {x}" for x in out.get(k) or []]
    if "best" in out:
        out = {**out, "options": [out["best"], *out.get("others", [])]}
    cell = lambda v: "" if v is None else f"{v:,.0f}" if isinstance(v, (int, float)) and abs(v) >= 1000 else f"{v:g}" if isinstance(v, float) else str(v)
    for k, cols in COLS.items():
        rows = out.get(k)
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            use = [c for c in cols if any(x.get(c) not in (None, "") for x in rows)]
            t = [[c.replace("_", " ") for c in use], *[[cell(x.get(c)) for c in use] for x in rows[:8]]]
            w = [max(len(z[i]) for z in t) for i in range(len(use))]
            lines += ["", *(["  " + k.replace("_", " ")] if k in ("buy_side", "sell_side", "quotes", "split", "other_routes") else [])] + ["  " + "  ".join(z[i].ljust(w[i]) for i in range(len(use))).rstrip() for z in t]
    for k in ("weights_pct", "chance_of_wipeout_by_leverage", "yearly_swings"):
        if isinstance(out.get(k), dict):
            lines += ["", "  " + k.replace("_", " ") + ": " + ", ".join(f"{a} {cell(b)}" for a, b in out[k].items())]
    return "\n".join(lines)


def cli(argv):
    full, rules = "--json" in argv, "--rules" in argv
    argv = [x for x in argv if x not in ("--json", "--rules")]
    from .answers import Answers, Ask
    from .market import HOME, Market
    from .record import Diary
    from .server import SCHEMA, run
    if not argv:
        print(__doc__)
        return 2
    name, rest = argv[0], argv[1:]
    if name not in SCHEMA:
        print(__doc__ + "\n\nquestions: " + ", ".join(SCHEMA))
        return 2
    props, args = SCHEMA[name][0], {}
    if name == "ask":
        args["question"] = " ".join(rest)
    else:
        order = list(props)
        for i, x in enumerate(rest):
            k, v = x.split("=", 1) if "=" in x else (order[i] if i < len(order) else x, x)
            t = props.get(k, {}).get("type")
            try:
                args[k] = float(v) if t == "number" else int(v) if t == "integer" else v.lower() in ("1", "true", "yes") if t == "boolean" else v.split(",") if t == "array" else v
            except ValueError:
                args[k] = v
    if name == "ask" and not rules:
        from .talk import NoReader, ask
        say = lambda s: print(s, file=sys.stderr, flush=True)
        say("Thinking, and reading the markets. Up to a minute...")
        try:
            text, used = ask(args["question"], say=say)
            sys.stdout.reconfigure(encoding="utf-8")
            print("\n" + text)
            if full:
                print("\n" + json.dumps([dict(tool=n, asked=a) for n, a in used], indent=1))
            return 0
        except NoReader as e:
            say(f"The language reader is not available ({e}). Falling back to fixed rules, which only know simple wordings.")
    from .run import find
    r = find()
    try:
        if r:
            out = r.call("/ask", json.dumps(dict(tool=name, args=args)).encode())[1]
            code = int("error" in out)
        else:
            print("Reading the markets, up to 40 seconds...", file=sys.stderr, flush=True)
            out, code = run(Answers(Market(), Diary(HOME / "diary.db")), name, args), 0
    except Ask as e:
        out, code = dict(error=str(e)), 1
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(out, indent=1, default=str) if full else show(out) + "\n\n  (add --json to see everything behind this)")
    return code


def start():
    """The one way in, however it was installed."""
    for f in (sys.stdout, sys.stderr):
        if hasattr(f, "reconfigure"):
            f.reconfigure(encoding="utf-8", errors="replace")       # old Windows consoles choke on anything unusual
    argv = sys.argv[1:]
    if argv and argv[0] in ("check", "connect"):
        from . import setup_help
        sys.exit(0 if getattr(setup_help, argv[0])() in (None, True) else 1)
    if argv and argv[0] in ("run", "start", "stop", "status", "open"):
        from . import run as running
        rest = argv[1:]
        try:
            port = int(rest[rest.index("--port") + 1]) if "--port" in rest else running.PORT
        except (ValueError, IndexError):
            print("--port needs a number")
            sys.exit(2)
        sys.exit(running.run(port, "--always" in rest) if argv[0] == "run" else running.start(rest) if argv[0] == "start" else running.open_page() if argv[0] == "open" else getattr(running, argv[0])())
    if argv and argv[0] in ("help", "-h", "--help"):
        print(__doc__)
        sys.exit(0)
    if argv and argv[0] != "serve":
        sys.exit(cli(argv))
    if not argv and sys.stdin is not None and sys.stdin.isatty():
        print(__doc__)                          # a person typed it by itself: show the help instead of waiting in silence
        sys.exit(0)
    from .server import main
    main(warm="--lazy" not in argv)             # --lazy: load only what the questions need


if __name__ == "__main__":
    start()
