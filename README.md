# Just Right

You ask it where to buy something, how much you can buy before you start moving the price against yourself, or if that arbitrage you spotted is real. It goes and reads the markets, then tells you, in a terminal or through whatever AI agent you already use.

It reads 19 futures feeds, 9 spot exchanges and 632 pools on 17 EVM chains, all public data. It has no keys and no wallet, so it can't trade. It just answers.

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

## Give it to an agent

`justright connect` prints the lines to paste into your AI app. Underneath it's an MCP server with 18 tools, all read-only: where to take a position, what size, swaps, bridges, lending rates, risk, arbitrage, order book depth, volume over the past 90 days and so on.

Two of them are there for the QMS network. `qwap` reads the pools on QWAP, the exchange on the QMS testnet, and says how small a trade has to be to get a fair price there. `mix` can write a portfolio problem as a QUBO, which is the kind of yes/no puzzle QMS miners solve.

## What the servers see

An exchange sees somebody download its price list, and that's about it. Every request is for a whole list or for the same fixed basket of coins, so nobody on the other end learns which coin you asked about, how big you're going or which way. They do see your IP address, like any website does.

There are two exceptions. `live=true` asks a quote service about your exact trade, which obviously tells them what it is. And `ask` sends your question to Claude unless you add `--rules`.

You can test this yourself: `tools/check_privacy.py` asks two opposite questions from two clean folders and compares everything that went out.

## Is it any good?

Some of it is, and the parts that failed are in here too. `justright evidence` prints the lot.

- Pool prices match Uniswap's own quoter to within 0.1 bps on the median trade (a bp is a hundredth of a percent).
- Against 25 live router quotes, its on-chain cost came out 0.9 bps too high at $1,000 and 9.1 too high at $25,000. Routers split big trades over many pools, and this doesn't.
- The risk forecast beat the usual method (EWMA) on 28 coins out of 28, on a year of data it hadn't seen.
- Picking the futures venue by its fees and expected funding cost about -0.6 bps a week, so you got paid a little. The best single venue cost 8.0.
- I tried 16 signals for timing Bitcoin, fear and greed and stablecoin supply included. None of them passed, so it won't tell you when to buy.
- The calmest mix of coins swung 59% a year against 80% for an equal split. Just holding Bitcoin was 55%, which is a bit humbling.
- When it thought a funding gap between two venues would pay, it did 55% of the time (73 cases), and made about half of what was forecast. It calls those a bet now.

It also keeps a diary of its own calls on your machine and marks them after a week. `justright record` shows the score.

## What it can't do

It has no order book depth for Orderly, nothing for GMX, and it skips small Uniswap v4 pools with custom hooks. Solana is prices only. Volume goes back 90 days but order book depth is only ever right now, because I couldn't find anyone who gives old order books away for free.

Some exchanges block some countries. If yours is on the list the rest still works, and the answer says what it couldn't read. When fewer than three quarters of the places answered it says INCOMPLETE, and you should believe it.

The first question takes 20 to 50 seconds since it's reading everything at once. If you leave it running as a server, the ones after that are close to instant.

## Poking around in the code

Start with `answers.py`, where each question is answered. `sources.py` is the list of exchanges and how to read each one, `pools.py` does the on-chain pools, `ladder.py` turns any of them into one price ladder so they can be compared, and `fetch.py` is the only file that talks to the internet. numpy is the one dependency and only `mix` needs it.

```
pip install numpy pytest
python -m pytest
```

There are 195 tests and none of them need a connection. They run on Linux, macOS and Windows on every push. A second workflow called `live` builds the single file and asks it real questions on all three.

To rerun the studies, download the history first (about 70 MB) with `python studies/download.py`, which lists its options.
