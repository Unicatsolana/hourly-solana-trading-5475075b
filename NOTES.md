# Notes

## Scoring type
Runtime / live replay: bars-replay/v1 over the 3 whole UTC days after entries
close (72 hourly bars, data does not exist at build time). Ranked by net PnL
(micro-USDC) on $10,000 paper capital across FARTCOIN, JITOSOL, POPCAT, RAY,
SOL, WETH, WIF. Prize only above the buy-and-hold baseline on the final
window. Guardrails: at least 8 trades, max drawdown at most 25%.

## Three biggest score determinants (in order)
1. Exposure through the final window's broad move: long-only, no shorts, so
   how much capital is invested (vs cash) during the 3-day trend dominates.
   The bot scales exposure 0.30–0.95 with the equal-weight universe trend.
2. Cross-sectional tilt: weight shifted toward the strongest assets under
   the 2500 bps cap (target cap 23.5%) versus equal-weight buy-and-hold,
   which is the baseline that must be beaten.
3. Turnover cost: 10 bps fee + 5 bps slippage per fill (pool impact is
   negligible at this size against multi-million-USDC depth), so rotation
   is done in many small partial rebalances (26% of the gap to target per
   bar, trades below 0.4% of equity skipped) rather than full flips.

## Strategy
Each bar: volatility-normalised momentum score per asset (2h/6h/12h/24h log
returns), soft-max target weights, exposure dial from market trend, drawdown
guard trimming exposure at 10% drawdown from peak. Sizing is a fraction of
running equity (compounding). Deterministic, no random, no network, no clock;
malformed/empty input produces no orders rather than a crash. Parameters are
general values chosen for robustness across sub-windows, not a schedule fitted
to the dev dataset.

## Grade-local (dev window, 136 bars)
Docker is unavailable on this machine and no Python 3.13 is installed, so
grade-local ran with `--driver process` and the local Python 3.12 exposed as
`python3.13` on PATH (the code is plain standard-library Python; the server
runs the pinned Python 3.13 image). Dev numbers are a quality gate only, not
a rank claim — the final window is different data.

Buy-and-hold baseline (kit): net PnL -869.338396 USDC, 7 trades,
max drawdown 0.109183089.

Variants tried (net PnL USDC / trades / max drawdown / fees USDC):
- v1 TEMP=0.40 ALPHA=0.32 EXP_MID=0.78 EXP_K=12: -794.357541 / 444 / 0.095422061 / 46.909671
- TEMP=0.20: -769.548347 / 334 / 0.092914424 / 36.102501
- ALPHA=0.20: -753.919249 / 291 / 0.091436902 / 32.654764
- Defensive EXP_MID=0.68 EXP_K=8: -687.924049 / 378 / 0.083201436 / 39.153328
- Aggressive EXP_MID=0.88 TEMP=0.60: -888.944117 / 568 / 0.104616968 / 65.477849
- Final TEMP=0.30 ALPHA=0.26 EXP_MID=0.74 EXP_K=10: -719.235348 / 293 /
  0.087168688 / 32.170230, return -0.071923534, exposure 0.715835515,
  0 rejected, guardrails met, regrade reproduced byte for byte,
  action_log_sha256 65bfa4b48b9071f14e1894d217c7bfe82dfc8b6a7dc95872f7984831b118eeb3

The dev window fell across all seven assets, so it rewards lower exposure
and lower turnover; the final parameters sit between the defensive and
aggressive variants instead of at the dev optimum, to avoid fitting the dev
window's direction. Final config beats the dev buy-and-hold baseline by
about 150 USDC with drawdown far inside the guardrail.
