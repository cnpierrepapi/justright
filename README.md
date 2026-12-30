# Just Right

You ask it where to buy something, how much you can buy before you start moving the price against yourself, or if that arbitrage you spotted is real. It goes and reads the markets, then tells you, in a terminal, on a dashboard or through whatever AI agent you already use.

It reads 20 futures feeds, 9 spot exchanges, 634 pools on 17 EVM chains, and QWAP on the QMS testnet, all public data. It has no wallet, so it can't trade. It just answers.

```
$ justright size SOL long 0.1
On Binance up to about $645,721 of SOL is just right (cost reaches 0.1%); past $6,616,145 is too much.

  place        kind     just right usd  too much usd  limited by
  Binance      futures  645,721         6,616,145     cost reaches 0.1%
  Aster        futures  632,521         3,553,718     1% of a day's volume
  Hyperliquid  futures  418,677         7,249,046     cost reaches 0.1%
  Bybit        futures  341,745         3,343,053     cost reaches 0.1%
```

That's a real answer from 30 December 2026, cut to the first four rows. "Just right" is the most you can trade before the average cost reaches the limit you set (0.1% here), or before you're too big a slice of the day's volume or of the open positions. "Too much" is where the cost passes three times that limit, or where the visible order book runs out.

## Run it

You need Python 3.12 or newer. The easy way is one file: download `justright.pyz` from the [latest release](https://github.com/cnpierrepapi/justright/releases/latest) and run it from wherever it landed.

```
python justright.pyz check
python justright.pyz ask "where should I long $5k of ETH for 3 days"
```

On a Mac or Linux that's `python3`, and put the question in single quotes or your shell will eat the `$5`. If you'd like a proper `justright` command:

```
pip install git+https://github.com/cnpierrepapi/justright
```

Run `check` first on any new machine. It tells you what works there, what's missing and how to fix it.

Ordinary questions are read by Claude, through the Claude Code you've installed and signed in to on that machine, so there's no key to paste anywhere. If you don't have it, `ask` falls back to a small set of fixed rules that only know simple wordings. You can also skip the language part completely and type the exact form, like `justright where ETH long 5000 days=3`.

## Leave it running

A cold start takes up to a minute because it reads everything at once, and no bot is going to sit through that. So:

```
justright start     # keeps one copy on in the background
justright open      # the dashboard, in your browser
justright status
justright stop
```

Every agent and terminal on the machine then shares that one copy. Six agents asking five questions each got all their answers in under a second when I tried it warm.

![The dashboard, saying $5,000 of ETH is just right and showing how far QWAP's prices are from fair](docs/dashboard.png)

It only listens on your own machine and only answers callers who hold the key it made for itself (one line, in `~/.justright/key`). Busy, it uses about 250 MB of memory. After ten minutes with no questions it lets go of the markets and hands nearly all of that back, so the next question takes a few seconds longer.

Leaving it on gets you two more things. You can say "tell me when", for example when QMS on QWAP is over 0.45% cheap or ETH drops under $1,500, and an agent can hold a call open until it happens. And once an hour it writes down how deep every order book is, because nobody gives old order books away and the only way to know later is to have looked.

## Give it to an agent

`justright connect` prints the lines to paste into your AI app. Underneath it's an MCP server with 24 tools: where to take a position, what size, swaps, bridges, lending rates, risk, arbitrage, order book depth, volume over the past 90 days and so on. The only thing any of them can change is your own list of watches.

## QMS and QWAP

QWAP is the exchange on the QMS testnet, and its prices turn out to follow a rule. One wallet keeps the main pools in line: it treats QMS as worth $0.50, takes ETH and BTC from the outside market, waits until a pool is about 0.5% off and then puts it right with a single trade. I found that by going through a month of the chain, and the QWAP answers are built on it.

- `qwap` shows every pool, how far off it is, where it usually is an hour later, and who bought and sold in the last hour.
- `qwap_book` writes a pool out as an order book and gives a bot a price to buy at and a price to sell at. If there's no room for a cushion on one side, it tells you to leave that side empty.
- `qwap_route` finds the best way from one coin to another, split over several routes if that pays, and says if waiting an hour usually helps.

There's a lot of traffic on QWAP (about 9,000 trades an hour on 30 December) but it's nearly all tiny test trades, a few cents each. And these are testnet coins, so none of it is worth real money yet.

`mix` can also write a portfolio problem as a QUBO, which is the kind of yes/no puzzle QMS miners solve.

## What the servers see

An exchange sees somebody download its price list, and that's about it. Every request is for a whole list or for the same fixed basket of coins, so nobody on the other end learns which coin you asked about, how big you're going or which way. They do see your IP address, like any website does.

There are two exceptions. `live=true` asks a quote service about your exact trade, which obviously tells them what it is. And `ask` (or the question box on the dashboard) sends your question to Claude unless you add `--rules`.

You can test this yourself: `tools/check_privacy.py` asks opposite questions from clean folders and compares everything that went out.

## Is it any good?

Some of it is, and the parts that failed are in here too. `justright evidence` prints the lot.

- Pool prices match Uniswap's own quoter to within 0.1 bps on the median trade (a bp is a hundredth of a percent).
- On QWAP, 600 quotes out of 600 matched the exchange's own router to the last unit.
- Against 25 live router quotes, its on-chain cost came out 0.9 bps too high at $1,000 and 9.1 too high at $25,000. Routers split big trades over many pools, and this doesn't.
- The risk forecast beat the usual method (EWMA) on 28 coins out of 28, on a year of data it hadn't seen.
- Picking the futures venue by its fees and expected funding cost about -0.6 bps a week, so you got paid a little. The best single venue cost 8.0.
- Its guess for a QWAP price an hour ahead was 13.8 bps off on average, against 18.5 if you assume nothing moves. Ten minutes ahead it's no better than assuming nothing moves, so it doesn't try.
- When it said to wait an hour on QWAP, that was right 86% of the time in the dollar pools and 67% in the ETH and BTC ones, on the half of the month it hadn't seen.
- I tried 16 signals for timing Bitcoin, fear and greed and stablecoin supply included. None of them passed, so it won't tell you when to buy.
- The calmest mix of coins swung 59% a year against 80% for an equal split. Just holding Bitcoin was 55%, which is a bit humbling.
- When it thought a funding gap between two venues would pay, it did 55% of the time (73 cases), and made about half of what was forecast. It calls those a bet now.

It also keeps a diary of its own calls on your machine and marks them after a week. `justright record` shows the score.

## What it can't do

Solana is prices only. Volume goes back 90 days, but order book depth only goes back to the day you first left it running. GMX publishes no past volume, so it's missing from that one answer. Orderly's fee depends on which app you trade through, so I couldn't confirm it.

The QWAP rule is one wallet's habit. If that wallet stops, the pattern stops too. The tool looks at this every time and drops its forecast if the pools no longer agree on $0.50.

I haven't tried ordinary-language questions on a Mac or on Linux, because that needs a machine there with Claude Code signed in.

Some exchanges block some countries. If yours is on the list the rest still works, and the answer says what it couldn't read. When fewer than three quarters of the places answered it says INCOMPLETE, and you should believe it.

## Poking around in the code

[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) follows one question from your keyboard to the answer, file by file. numpy is the one dependency and only `mix` needs it.

```
pip install numpy pytest
python -m pytest
```

There are 297 tests and none of them need a connection. They run on Linux, macOS and Windows on every push. A second workflow called `live` builds the single file and asks it real questions on all three.

To rerun the studies, download the history first (about 70 MB) with `python studies/download.py`, which lists its options. The QWAP one has its own: `qwap_history.py`, then `qwap_keeper.py`, then `qwap.py`.
