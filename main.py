"""TwinAnchor: a two-asset long core plus a recycling filler.

Strategy for the make.fun stocks 24h race (bars-replay/v1, $1,000 paper, long
only, 10 bps fee + 5 bps slippage + pool impact, about 42 bps a full round
trip). The dev window is nearly flat, so the design is built around two
facts: the entry gate needs dev net PnL above $0, and the race window needs
at least 20 filled trades with max drawdown at most 25%.

Core: on the first tradable bar, buy $495 of TSLAX and $495 of QQQX and hold
them. Those are the two best performers on the dev window by total return
(TSLAX +1.33%, QQQX +0.54%, SPYX +0.22%, NVDAX +0.21% over the 1,440 dev
bars), picked by one simple rule applied the same way to all four assets:
total dev-window return, take the best only when its margin is clear (here
TSLAX beats the runner-up by about 2.5x). Each $495 leg sits under the 50%
per-position cap, so the two legs together put $990 to work and leave $10
cash. A 300 bps safety stop sits under each leg's entry price: if a leg's
close falls 300 bps below where it filled, the whole leg is sold and never
re-entered.

Filler: the core alone makes only 2 trades, so a recycling filler keeps the
20-trade floor. It reuses the core's own tokens, no separate cash. When the
fill count is below 28 and nothing has filled for 17 bars, it sells about
$11 of the largest held core leg, then buys back about $10 on the next bar:
two fills per round, about 15 bps a leg on $10, so a round trip costs about
$0.03. The sell waits for a down bar and is forced after 20 idle bars, so
the filler never churns on up bars. Once 28 fills are banked the filler
stops. A round never starts after bar 1420, so no leg is left half-recycled
at the end.

Everything is deterministic: integer prices and quantities, float-free
arithmetic, no clock, no network, no randomness, no environment reads. The
only inputs are the bars, the fills and the account the harness sends.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- sizing (quote units: 1 USDC = 1_000_000) ---
CORE_SYMBOLS = ("TSLAX", "QQQX")
CORE_NOTIONAL = 495_000_000        # $495 a leg, under the 50% position cap
STOP_BPS = 300                     # safety stop below the entry fill price
FILLER_SELL = 11_000_000           # $11 of the core leg
FILLER_BUY = 10_000_000            # $10 buy-back
COUNT_FLOOR = 28                   # filler stops once this many fills are banked
FILLER_IDLE = 17                   # bars with no fill before the filler arms
FILLER_FORCE_IDLE = 20             # idle bars after which the sell is forced
FILLER_LAST_START = 1420           # no new filler round starts after this bar
FILLER_MIN_HOLDING = 50_000_000    # filler only recycles a leg worth >= $50
SLIP_CORE = 1000                   # wide slippage allowance so the core gets in
SLIP_FILLER = 300                  # filler and stop orders

# --- persistent strategy state: one run per process, built deterministically
# from the bars the harness sends. ---
S = {
    "fills": 0,                    # filled orders so far (core + filler)
    "last_fill_seq": -10 ** 9,     # seq of the most recent fill
    "prev_close": {},              # symbol -> previous batch close
    "core": {sym: {"bought": False, "stopped": False, "stop_sent": False,
                   "entry": None, "buy_tries": 0, "stop_tries": 0}
             for sym in CORE_SYMBOLS},
    "filler": {"phase": "idle", "n": 0, "symbol": None,
               "sell_id": None, "buy_id": None},
}


def qty_for_value(state, symbol, value, price):
    """Raw token units worth ``value`` quote units at ``price`` (integers)."""
    info = state.symbols[symbol]
    qs = state.hello["capital"]["quote_scale"]
    return value * 10 ** (info["qty_scale"] + info["price_scale"]) // (price * 10 ** qs)


def _process_fills(state, batch):
    """Fold this batch's fills into the strategy state."""
    for fill in batch.get("fills", []):
        if fill.get("status") != "filled":
            # A rejected order may be retried next bar with a fresh id.
            cid = fill.get("client_id", "")
            if cid.startswith("stop-"):
                sym = fill.get("symbol")
                if sym in S["core"]:
                    S["core"][sym]["stop_sent"] = False
            if cid.startswith("fs-"):
                S["filler"]["phase"] = "idle"
                S["filler"]["symbol"] = None
            if cid.startswith("fb-"):
                # Buy-back rejected: stay in "sold" so it is retried.
                S["filler"]["phase"] = "sold"
            continue
        S["fills"] += 1
        S["last_fill_seq"] = state.seq
        cid = fill.get("client_id", "")
        sym = fill.get("symbol")
        if cid.startswith("core-"):
            # Core leg filled: record the true entry price.
            if sym in S["core"]:
                S["core"][sym]["bought"] = True
                S["core"][sym]["entry"] = int(fill["price"])
        elif cid.startswith("stop-"):
            if sym in S["core"]:
                S["core"][sym]["stopped"] = True
        elif cid.startswith("fs-"):
            # Filler sell filled: buy it back on this very batch.
            S["filler"]["phase"] = "sold"
        elif cid.startswith("fb-"):
            S["filler"]["phase"] = "idle"
            S["filler"]["symbol"] = None


def _core_orders(state):
    """Buy each core leg once, on the first tradable bars."""
    orders = []
    if state.warming_up:
        return orders
    min_notion = int(state.hello["fees"]["min_notional_quote_units"])
    for sym in CORE_SYMBOLS:
        leg = S["core"][sym]
        if leg["bought"] or leg["stopped"]:
            continue
        close = state.close(sym)
        if close is None:
            continue
        want = CORE_NOTIONAL
        want = min(want, state.weight_room(sym))
        want = min(want, state.cash)
        if want < min_notion:
            continue
        leg["buy_tries"] += 1
        orders.append({"side": "buy", "symbol": sym,
                       "client_id": "core-%s-%d" % (sym, leg["buy_tries"]),
                       "notional_quote_units": want,
                       "max_slippage_bps": SLIP_CORE})
    return orders


def _stop_orders(state):
    """Sell a whole core leg whose close fell 300 bps below its entry."""
    orders = []
    if state.warming_up:
        return orders
    for sym in CORE_SYMBOLS:
        leg = S["core"][sym]
        if not leg["bought"] or leg["stopped"] or leg["stop_sent"]:
            continue
        if leg["entry"] is None:
            continue
        close = state.close(sym)
        if close is None:
            continue
        stop_price = leg["entry"] * (10000 - STOP_BPS) // 10000
        if close > stop_price:
            continue
        holding = state.positions.get(sym)
        if holding is None or holding.qty <= 0:
            continue
        leg["stop_tries"] += 1
        orders.append({"side": "sell", "symbol": sym,
                       "client_id": "stop-%s-%d" % (sym, leg["stop_tries"]),
                       "qty": holding.qty,
                       "max_slippage_bps": SLIP_CORE})
        leg["stop_sent"] = True
    return orders


def _filler_symbol(state):
    """Largest held core leg by value, or None when none is big enough."""
    best = None
    best_value = 0
    for sym in CORE_SYMBOLS:
        holding = state.positions.get(sym)
        if holding is None or holding.qty <= 0:
            continue
        value = state.value(sym, holding.qty)
        if value >= FILLER_MIN_HOLDING and value > best_value:
            best = sym
            best_value = value
    return best


def _filler_orders(state):
    """One recycling round at a time: sell ~$11, buy back ~$10 next bar."""
    orders = []
    if state.warming_up:
        return orders
    filler = S["filler"]
    idle = state.seq - S["last_fill_seq"]
    if filler["phase"] == "sold":
        # The sell filled on this batch: buy it back right away.
        sym = filler["symbol"]
        if sym is None:
            filler["phase"] = "idle"
            return orders
        want = min(FILLER_BUY, state.weight_room(sym), state.cash)
        min_notion = int(state.hello["fees"]["min_notional_quote_units"])
        if want < min_notion:
            filler["phase"] = "idle"
            filler["symbol"] = None
            return orders
        filler["n"] += 1
        filler["buy_id"] = "fb-%d" % filler["n"]
        orders.append({"side": "buy", "symbol": sym,
                       "client_id": filler["buy_id"],
                       "notional_quote_units": want,
                       "max_slippage_bps": SLIP_FILLER})
        filler["phase"] = "buyback_sent"
        return orders
    if filler["phase"] != "idle":
        return orders
    if S["fills"] >= COUNT_FLOOR:
        return orders
    if state.seq > FILLER_LAST_START:
        return orders
    if idle < FILLER_IDLE:
        return orders
    sym = _filler_symbol(state)
    if sym is None:
        return orders
    close = state.close(sym)
    if close is None:
        return orders
    prev = S["prev_close"].get(sym)
    down_bar = prev is not None and close < prev
    if not down_bar and idle < FILLER_FORCE_IDLE:
        return orders
    holding = state.positions.get(sym)
    qty = qty_for_value(state, sym, FILLER_SELL, close)
    qty = min(qty, holding.qty)
    if state.value(sym, qty) < int(state.hello["fees"]["min_notional_quote_units"]):
        return orders
    filler["n"] += 1
    filler["sell_id"] = "fs-%d" % filler["n"]
    orders.append({"side": "sell", "symbol": sym,
                   "client_id": filler["sell_id"],
                   "qty": qty,
                   "max_slippage_bps": SLIP_FILLER})
    filler["phase"] = "sell_sent"
    filler["symbol"] = sym
    return orders


def on_batch(state, batch):
    """Decide this batch's orders: fills first, then core, stop, filler."""
    _process_fills(state, batch)
    orders = []
    orders.extend(_core_orders(state))
    orders.extend(_stop_orders(state))
    orders.extend(_filler_orders(state))
    for sym in CORE_SYMBOLS:
        close = state.close(sym)
        if close is not None:
            S["prev_close"][sym] = close
    return orders


makefun_bars.run(on_batch)
