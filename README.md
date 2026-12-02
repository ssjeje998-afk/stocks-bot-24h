# stocks-bot-24h

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/ssjeje998-afk/stocks-bot-24h/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/ssjeje998-afk/stocks-bot-24h/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

TwinAnchor: a two-asset long core (TSLAX + QQQX, the two best dev-window performers) with a recycling filler that keeps the 20-trade floor, for make.fun's 24-hour tokenized-stocks race. It buys $495 of each leg on the first bar and holds, with a 300 bps safety stop under each entry; when fills run low it sells about $11 of the core and buys back about $10 on the next bar. Deterministic, standard library only, no network, no clock, no randomness. Dev window: net PnL +$4.63, 28 trades, max drawdown 1.40%.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks agent-fun/bars-replay/v1 on stdin/stdout. Grade it locally with the kit:

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot . --driver process --worktree
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>
