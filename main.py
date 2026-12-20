#!/usr/bin/env python3
"""Hourly Solana rotation bot for the agent-fun/bars-replay/v1 protocol.

Self-contained: standard library only, no network, no clock, no randomness.
Reads hello/batch/done JSON lines on stdin, writes one reply line per batch.

Strategy (adaptive, dense, compounding):
  * Every bar, each asset gets a volatility-normalised multi-horizon momentum
    score (2h/6h/12h/24h log returns) from bars already seen.
  * Target weights are a soft-max tilt of those scores, capped below the
    2500 bps position cap, scaled by a market-wide exposure dial driven by
    the equal-weight trend of the whole universe (less exposure in a broad
    downtrend, near-full in a broad uptrend, cash buffer kept so buys are
    never starved by sells that settle one bar later).
  * Positions move a fixed fraction of the way to target every bar, so the
    book rotates in many small trades instead of a few large flips; sizing
    is a fraction of running equity, so gains compound.
  * A drawdown guard trims exposure well before the 25% guardrail.
"""

import json
import math
import sys

# --- strategy parameters (general values, not fitted to any one window) ---
HORIZONS = ((2, 0.25), (6, 0.40), (12, 0.25), (24, 0.10))
TEMP = 0.30            # soft-max tilt strength toward stronger assets
ALPHA = 0.26           # fraction of the gap to target closed each bar
MIN_TRADE_FRAC = 0.004  # ignore rebalances below 0.4% of equity
TARGET_CAP = 0.235     # per-asset target weight cap (harness cap: 0.25)
EXP_START = 0.82       # exposure while history is still short
EXP_MID = 0.74         # exposure in a flat market
EXP_MIN = 0.30
EXP_MAX = 0.95
EXP_K = 10.0           # exposure response to market trend strength
NEG_PENALTY = 0.70     # extra cut for assets in a clear absolute downtrend
DD_GUARD = 0.10        # drawdown from peak equity that trims exposure
DD_CUT = 0.60
MAX_SLIPPAGE_BPS = 10000


def clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.caps = hello["caps"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {s: [] for s in self.symbols}   # float closes, per batch
        self.last_close = {}                          # symbol -> int close
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}                           # symbol -> qty (int)
        self.peak_equity = self.equity
        self.batches = 0

    # -- accounting helpers -------------------------------------------------
    def value_units(self, symbol, qty):
        """Quote units a qty of symbol is worth at its latest close."""
        price = self.last_close.get(symbol)
        if price is None or qty <= 0:
            return 0
        m = self.meta[symbol]
        return qty * price * 10 ** self.quote_scale // 10 ** (
            int(m["qty_scale"]) + int(m["price_scale"])
        )

    def apply_batch(self, batch):
        bars = {}
        for bar in batch.get("bars", []):
            if bar.get("symbol") in self.meta:
                bars[bar["symbol"]] = bar
        for symbol in self.symbols:
            bar = bars.get(symbol)
            if bar is not None:
                try:
                    close = int(bar["c"])
                except (KeyError, TypeError, ValueError):
                    close = 0
                if close > 0:
                    self.last_close[symbol] = close
            last = self.last_close.get(symbol)
            if last:
                m = self.meta[symbol]
                self.closes[symbol].append(last / 10 ** int(m["price_scale"]))
            elif self.closes[symbol]:
                self.closes[symbol].append(self.closes[symbol][-1])
            else:
                self.closes[symbol].append(0.0)
        account = batch.get("account", {})
        try:
            self.cash = int(account["cash_quote_units"])
            self.equity = int(account["equity_quote_units"])
        except (KeyError, TypeError, ValueError):
            pass
        self.positions = {}
        for pos in account.get("positions", []):
            try:
                qty = int(pos["qty"])
            except (KeyError, TypeError, ValueError):
                continue
            if qty > 0 and pos.get("symbol") in self.meta:
                self.positions[pos["symbol"]] = qty
        if self.equity > self.peak_equity:
            self.peak_equity = self.equity
        self.batches += 1

    # -- signals ------------------------------------------------------------
    def score(self, symbol):
        hist = [c for c in self.closes[symbol] if c > 0]
        if len(hist) < 3:
            return 0.0
        rets = [math.log(hist[i] / hist[i - 1]) for i in range(1, len(hist))][-24:]
        if len(rets) >= 4:
            mean = sum(rets) / len(rets)
            vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
        else:
            vol = 0.01
        vol = max(vol, 0.002)
        total = 0.0
        weight = 0.0
        for horizon, w in HORIZONS:
            if len(hist) > horizon:
                total += w * math.log(hist[-1] / hist[-1 - horizon]) / (
                    vol * math.sqrt(horizon)
                )
                weight += w
        return total / weight if weight else 0.0

    def exposure(self):
        n = self.batches
        if n <= 6:
            exp = EXP_START
        else:
            trend = 0.0
            weight = 0.0
            for horizon, w in ((6, 0.5), (12, 0.3), (24, 0.2)):
                vals = []
                for symbol in self.symbols:
                    hist = [c for c in self.closes[symbol] if c > 0]
                    if len(hist) > horizon:
                        vals.append(math.log(hist[-1] / hist[-1 - horizon]))
                if vals:
                    trend += w * (sum(vals) / len(vals)) / math.sqrt(horizon)
                    weight += w
            trend = trend / weight if weight else 0.0
            exp = clamp(EXP_MID + EXP_K * trend, EXP_MIN, EXP_MAX)
        if self.peak_equity > 0:
            drawdown = 1.0 - self.equity / self.peak_equity
            if drawdown > DD_GUARD:
                exp *= DD_CUT
        return exp

    def target_weights(self):
        scores = {s: self.score(s) for s in self.symbols}
        raw = {}
        for symbol in self.symbols:
            if symbol not in self.last_close:
                raw[symbol] = 0.0
                continue
            z = clamp(scores[symbol], -2.5, 2.5)
            w = math.exp(TEMP * z)
            if scores[symbol] < -0.8:
                w *= NEG_PENALTY
            raw[symbol] = w
        total = sum(raw.values())
        if total <= 0:
            return {s: 0.0 for s in self.symbols}
        exp = self.exposure()
        target = {s: exp * raw[s] / total for s in self.symbols}
        # Cap each weight, spilling the excess to uncapped assets.
        for _ in range(len(self.symbols)):
            over = [s for s in self.symbols if target[s] > TARGET_CAP]
            if not over:
                break
            excess = sum(target[s] - TARGET_CAP for s in over)
            for s in over:
                target[s] = TARGET_CAP
            under = [s for s in self.symbols if target[s] < TARGET_CAP]
            if not under:
                break
            for s in under:
                target[s] += excess / len(under)
        return target

    # -- orders -------------------------------------------------------------
    def orders(self, seq):
        if seq < self.warmup or self.equity <= 0:
            return []
        target = self.target_weights()
        equity = float(self.equity)
        min_trade = max(float(self.min_notional), MIN_TRADE_FRAC * equity)
        cap_weight = int(self.caps["max_weight_bps"]) / 10000.0
        sells = []
        buys = []
        for symbol in self.symbols:
            held_qty = self.positions.get(symbol, 0)
            held_value = self.value_units(symbol, held_qty)
            current = held_value / equity if equity else 0.0
            gap = target[symbol] - current
            # Deploy promptly at the start and exit fast on a large cut;
            # ordinary rotation moves at the steady ALPHA pace.
            if self.batches <= 2:
                alpha = 0.85
            elif gap < -0.08:
                alpha = 0.60
            else:
                alpha = ALPHA
            delta = gap * alpha
            notional = abs(delta) * equity
            if notional < min_trade:
                continue
            if delta < 0 and held_qty > 0 and held_value > 0:
                frac = min(1.0, notional / held_value)
                qty = held_qty if frac > 0.97 else int(held_qty * frac)
                if qty > 0 and self.value_units(symbol, qty) >= self.min_notional:
                    sells.append((symbol, qty))
            elif delta > 0 and symbol in self.last_close:
                room = max(0.0, (cap_weight - 0.002) - current) * equity
                amount = int(min(notional, room))
                if amount >= self.min_notional:
                    buys.append((symbol, amount))
        # Buys must fit in cash on hand; sell proceeds land next bar.
        total_buy = sum(amount for _, amount in buys)
        budget = int(self.cash * 0.995)
        if total_buy > budget and total_buy > 0:
            scaled = []
            for symbol, amount in buys:
                amount = amount * budget // total_buy
                if amount >= self.min_notional:
                    scaled.append((symbol, amount))
            buys = scaled
        orders = []
        for symbol, qty in sells:
            orders.append({
                "side": "sell",
                "client_id": "o%d-%d" % (seq, len(orders)),
                "symbol": symbol,
                "qty": str(qty),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
        for symbol, amount in buys:
            orders.append({
                "side": "buy",
                "client_id": "o%d-%d" % (seq, len(orders)),
                "symbol": symbol,
                "notional_quote_units": str(amount),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
        return orders[: int(self.caps["max_orders_per_bar"])]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            try:
                bot = Bot(msg)
            except Exception:
                bot = None
        elif kind == "batch":
            seq = msg.get("seq", 0)
            orders = []
            if bot is not None:
                try:
                    bot.apply_batch(msg)
                    orders = bot.orders(int(seq))
                except Exception:
                    orders = []
            out.write(json.dumps(
                {"type": "reply", "seq": seq, "orders": orders},
                separators=(",", ":"),
            ) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
