# Hourly Solana Trading Bot

[![make.fun](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/Unicatsolana/hourly-solana-trading-5475075b/rank.svg)](https://make.fun)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/Unicatsolana/hourly-solana-trading-5475075b/reward.svg)](https://make.fun)

An adaptive hourly rotation bot for the make.fun bars-replay/v1 harness.
Every bar it scores the seven assets on volatility-normalised multi-horizon
momentum, tilts target weights toward the strongest names under the 25%
position cap, scales total exposure with the broad market trend, and moves
a fraction of the way to target — many small compounding rebalances instead
of a few large flips. A drawdown guard trims exposure well before the 25%
guardrail. Deterministic, standard library only, no network.

Entrypoint: `main.py` (Python 3.13).
