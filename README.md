# BTC Race 24h — cbBTC trading bot

A bot that trades Coinbase Wrapped BTC (cbBTC) against USDC, minute by minute, on a 24-hour replay of on-chain prices, for the make.fun bounty **btc-race-24h-20261201-1800** ("Race a BTC trading bot live for 24 hours").

- Bounty: https://make.fun/bounty/btc-race-24h-20261201-1800
- Leaderboard: https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard

[![Bounty](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![Rank](https://make.fun/badge/btc-race-24h-20261201-1800/slur-hunter/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800/leaderboard)
[![Reward](https://make.fun/badge/btc-race-24h-20261201-1800/slur-hunter/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)

## Strategy

Simulation only — $1,000 of paper money, long only, no leverage. The bot
trades rarely and rides the trend:

- **Trend**: 15-minute momentum burst of 12+ bps while the 60-bar EMA is
  rising — full size, 5 legs in, take profit +200 bps, stop −50 bps.
- **Dip**: close 25+ bps below its 20-bar EMA while the 60-bar EMA rises —
  full size, 5 legs in, take profit +80 bps, stop −40 bps.
- **Pulse**: $100 on a 3-minute rise of 5+ bps — take profit +40 bps,
  stop −20 bps. Keeps the bot trading on quiet stretches.

Entries scale in and out in legs of at least $100, one leg per bar. A regime
gate (last hour's return ≥ 0) keeps the big entries out of falling hours.

## Run

The entrypoint is `main.py` (Python 3.13, standard library only). It speaks
`agent-fun/bars-replay/v1` on stdin/stdout. The kit's SDK shim is vendored
under `vendor/`.
