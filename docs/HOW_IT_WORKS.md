# How it works

One question, followed all the way through. Say you type `justright where ETH long 5000`.

1. `justright/__main__.py`, `start()` then `cli()`, turns the words into a tool name and its arguments. If a copy is already on, `run.find()` spots it and the question goes to that one (`Running.call("/ask")`). Otherwise this process does the work itself.
2. `server.py`, `run()`, checks the arguments against the list in `TOOLS`. That list is the only definition of what can be asked: agents get their descriptions from it, the command line and the dashboard use it too. A bad argument comes back as an `Ask`, which is an error with a sentence that says how to fix it.
3. `answers.py`, `Answers.where()`, says which groups of data it needs: `self.m.need("books", "pools", "gas", ...)`.
4. `market.py`, `Market.need()`, renews whichever groups are out of date, in waves (prices first, then books, then pools). Reading everything at once overloaded my PC and made healthy servers look dead, so it takes turns.
5. Each group has one reader in `market.py`: `_prices`, `_books`, `_pools`, `_qwap` and so on. The addresses and the way to read each exchange's reply are in `sources.py`. Pools go through `pools.py` and `evm.py`, which speak to the chains directly.
6. All of it leaves through `fetch.py`. It only talks to hosts on a fixed list, only over https, keeps to each server's pace, and logs every request, which is how the privacy check can compare two questions.
7. `ladder.py` turns any order book or pool into the same shape: a price after fees, and the dollars available there. From then on Binance and a Uniswap pool are the same kind of thing and can be sorted together.
8. `where()` adds up getting in, holding and getting out for every place, sorts them, and says what it couldn't read.

## The parts

**`qwap.py`** has the arithmetic for one pool (`out`, `levels`, `room`), routes and splits (`paths`, `best_route`), round trips (`loops`) and the three QWAP answers. What usually happens next comes from `data/qwap_study.json`, made by `studies/qwap.py`. I first compared each pool with its own price, which can never look wrong. Finding the wallet that resets the pools gave me something outside the pool to compare with. The cost of that choice: it depends on one wallet, so `anchor()` checks that the pools still agree on $0.50 before anything else is said.

**`run.py`** is the always-on copy. `Door` is a small web server on 127.0.0.1 that wants the key from `~/.justright/key`, the right host name and no foreign origin, because any web page you visit can try to talk to your own machine. `Engine` is the loop behind it. It renews data before it runs out while a bot keeps asking (`due`), checks watches, writes the hourly record, and lets go of the memory when it's quiet (`rest`). I gave up being instantly ready all day: that would have kept a processor core busy and read several hundred MB an hour for nobody.

**An agent's own copy.** Most AI apps start `justright` themselves and talk to it over standard input. When a copy is already on, `server.main()` passes each message along (`run.pass_on`), and if that copy goes away halfway it answers by itself, so nothing gets lost.

**`watch.py`** keeps "tell me when" in a small SQLite file. A watch reads one number out of an ordinary answer. It goes off when the number crosses the line and is ready again once it has gone back. The heavy ones, which need every order book, are read every five minutes and the rest every minute.

**`past.py`** writes one reading an hour of depth, prices, funding, QWAP and gas, and answers questions about it. After 60 days it keeps every fourth hour of the big tables, otherwise the file would grow by about 900 MB a year.

**`talk.py`** starts Claude Code with every built-in tool switched off and only this package's tools on, and hands it the question. Fixed rules (`ask.py`) came first and couldn't understand people; they're still there for machines without Claude Code.

**`data/page.*`** is the dashboard. It has no privileges: it asks the same questions through the same door as an agent. All text goes in as text, never as HTML, and the page may not load anything from anywhere else.

**GMX and Orderly** needed their own way in (`market._gmx_books`, `_orderly_books`). GMX has no order book, so we ask its own contract what a fixed list of sizes would cost and write the replies down as a book. Orderly only hands its books out on a live stream, so `fetch.Wire.chat` is a tiny websocket client.

## Where things are kept

Everything is in `~/.justright`: `cache/` (copies of slow-moving downloads, three days), `diary.db` (its own calls and how they turned out), `watches.db`, `history.db` (the hourly record), `key`, and `run.json` while a copy is on. Delete the folder and it starts fresh.
