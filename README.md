<p align="center"><img src="docs/images/logo.png" width="96" alt="RoliTrade logo"></p>

# RoliTrade

A Roblox limited trading bot for Windows. It finds people who own the items you want, builds trades that fit your
settings, sends them, and handles the trades people send you, all while you're away.

For any questions, queries or concerns join our discord:
https://discord.gg/q5dFGenn2s

I made this project because many other tradebots are upcharging an absurd amount for something very easy to make,
so I decided to bundle up all the good features in every tradebot I could find, put them all into one and then 
make it free for everyone! I have personally seen ~20k value growth just with this tool, and my friends who helped
me test have seen similar results.

Starring this repo would mean alot to me! I will continue to update this bot if it is required.


## Features

### NEW!
- **Sandbox mode.** The new Sandbox tab runs the bot with your real settings and accounts but sends nothing, and
  lists every trade it would have sent. See what a setting does before it costs you a trade: nothing is sent,
  countered, accepted or cancelled, and it uses none of your daily cap.
- **Rising items.** Keeps your items that look set to rise in value (RAP above value and not projected, or RAP just under it while
  most of its sales in the last 24 hours pushed its RAP up) out of trades, and in downgrades asks for the other trader's rising items
  first.
- **RAP-below-value limit.** Never asks for an item whose RAP sits more than a set number of Robux under its value
  (2,000 by default), on top of the % limit.
- **Value and RAP on every trade card**, each behind its own mark, the way trading extensions show them.
- **Discord Rich Presence**, off until you turn it on. Shows that you're using RoliTrade, what the bot is doing in
  a few words and how many trades it sent today. Never your account, your items or who you trade with.
- **Anti-double trade**, tired of the double trade scam, where someone sends a big win with Robux on it
  plus a big loss, then spends the Robux so only the loss can still be accepted? While on, the bot pauses
  everything else, and snipes the big win the moment it arrives before the scammer can send away their robux! 

### Finding the right traders

- **Shared owner index.** RoliTrade looks up who owns every item you'd ask for, then picks the people who hold
  enough of those items to make a trade with what you offer. It doesn't waste sends on random owners of one item.
- **Accept Radar.** Every RoliTrade reports who accepted its trades to a shared database, and yours checks those
  people first. Someone who accepted a bot trade in the last two weeks is far more likely to accept another, so your
  sends go to people who actually trade. It can also skip owners who have sat on their items for a long time.
- **Live Ad Match.** Reads the newest Rolimons trade ads and builds an offer from the exact items a trader just put
  up, matched to what their ad asks for (upgrade, downgrade, demand and so on). They're online and trading right now.
- **Active-first targeting.** Owners who were online most recently are checked before the rest.
- **Skips dead ends.** People who can't trade, are terminated, were offline for a long time, are over your RAP
  limit, or are on your block list are left out. Nobody gets the same trade twice in a row.

### Building and sending trades

- **Upgrades and downgrades** built from Rolimons values, RAP, demand and trend, each one inside the gain you set
  in your settings.
- **Settings by trade size.** Use different gain requirements for small and large trades.
- **Item counts.** Choose how many items go on each side, separately for upgrades and downgrades.
- **Variety.** Limits how often the same item is asked for, and balances upgrades against downgrades so your big
  items get offers too.
- **Never-trade and never-ask lists**, items to trade away first, and your own custom values for items you price
  differently from Rolimons.
- **Daily send limit handled.** RoliTrade tracks Roblox's daily trade limit per account and waits when it's reached.

### Keeping bad items out

- **Projected detection.** Checks an item's real recent sales, so an item whose RAP was pushed up is never asked for.
- **Inflated and slow items.** Spots items whose recent sales don't back their value, and items that barely sell.

### Inbound trades

- **Good inbound alerts** on the Dashboard and in Discord.
- **Auto-counter.** Answers a bad inbound with a trade that fits your settings.
- **Auto-accept**, off by default, inside the limits you set and with a daily cap.
- **Auto Sweep.** Declines inbound trades that can no longer go through because an item has since been traded away.


### Outbound trades

- **Outbound canceller.** Cancels trades you've sent when an item is no longer owned, turns projected, or the trade
  no longer meets your settings after values change.

### Accounts

- **Unlimited accounts.** Add as many Roblox accounts as you like. Each one trades on its own.
- **Browser sign-in.** Log in to Roblox in a normal browser window and RoliTrade saves the account for you.
- **2-step verification handled.** Save an account's authenticator secret and RoliTrade answers Roblox's 2-step
  checks itself. Without one, it asks you for the code on the Dashboard.

### Everything else

- **Trade ads on Rolimons and RoUtility.** Posts ads for your accounts on a timer, with a builder for what to offer
  and ask for. On RoUtility the bot takes down the ad it posted last before posting the next one, so they don't
  pile up (ads you post yourself are left alone).
- **Bot auto-picked items.** In the ad builder, the green *Bot auto-picked item* button adds a slot the bot fills
  for every ad, on either side. Offering: a random tradable item of yours (valued ones first, never a copy your
  NFT list keeps). Asking: random valued items that add up to about what the ad offers (only ones that pass
  your "what to ask for" filters; gain bands don't apply). Each ad gets a fresh pick.
- **Discord alerts with pictures** of the trade when one is accepted or a good inbound arrives.
- **Dashboard and Stats.** A live log of everything the bot does, your sends, accepts and value gained over time.
- **Background-only mode.** Handles inbounds, counters and ads without sending new trades.
- **Backup, import and export.** Your settings and trade history are backed up and restored after a reinstall.
  Settings can be exported to a file and shared.
- **Update notice.** A popup tells you when a newer version is out on GitHub (nothing installs by itself).
- **A guided tour** the first time you open it. The `?` button replays it.

  ![The first-run tour](docs/images/tour.jpg)

## Download

Get `RoliTrade.exe` from the [Releases](../../releases) page and put it in a folder of its own. It keeps your
settings (`config.cfg`), accounts and history (`data/`) and logs (`logs/`) next to itself. Windows 10 or 11 only.

Windows SmartScreen may warn about the exe because it isn't code-signed. You can build it yourself instead (below).

## Setup

1. **Open RoliTrade.** The tour walks you through the pages.
2. **Add your Roblox account** on the Accounts tab. RoliTrade needs your Roblox login cookie (`.ROBLOSECURITY`) to
   work: it's how the bot sends and reads trades as you. Click **Sign in with browser** and log in as usual, or
   paste the cookie yourself.
3. **Check your settings** on the Settings tab, then press **Start trading**.

Any setting can be changed at any time on the Settings tab, even while the bot is running. Saved changes are used
from the bot's next cycle. Hover the `?` next to a setting to see what it does, or use the search box to find one.

![The Settings tab](docs/images/settings.jpg)

## Privacy
- **Your Roblox cookie never leaves your PC, except to go to Roblox.** It's encrypted with Windows DPAPI in
  `data/accounts.json`, so only your Windows user can read it. It is never sent to the RoliTrade server, and nobody
  else can see it, including the developer. The same goes for your authenticator secret. Never share
  `data/accounts.json`.
- **Trade ad sign-ins stay with their site.** Your Rolimons verification and your RoUtility sign-in (if you connect
  them) are stored the same encrypted way and are sent only to Rolimons and routility.io, to post your ads.
- **Your IP address isn't saved.** The RoliTrade server uses it only in memory, to limit how many requests one
  address can make. It isn't written to the database or tied to your Roblox account.
- **What the app does send to the RoliTrade server** (a shared helper every copy talks to, address in
  `source/cloud.py`; it needs no account):
  - an anonymous id for your PC (a hash of the Windows machine id)
  - the ids of the items it wants owner lists for
  - public Rolimons info about traders it looked up
  - your settings (without your Discord webhook), your custom item values and your completed trades, so a
    reinstall can restore them. Trade records name your Roblox account and your trade partner.
  - while Accept Radar is on, the Roblox user ids of people who accepted your bot's trades
- **Discord Rich Presence is off unless you turn it on** (RoliTrade asks once). While on, it hands the Discord app
  on your PC only this: that you're using RoliTrade, one of five fixed phrases for what the bot is doing (idle,
  looking for traders, sending trades, checking inbounds, testing in sandbox mode), how many trades it sent in the
  last 24 hours, and how long it has been open. Nothing about your Roblox account, your items or your trade
  partners, and nothing goes to the RoliTrade server. You can read it in `source/presence.py`.

All of this is open: you can read exactly what is sent in `source/cloud.py`.

## Run from source

Windows, Python 3.11:

```
python -m pip install -r source/requirements.txt
python source/app.py
```

## Build the exe

```
python -m pip install -r source/requirements.txt pyinstaller
python tools/build_exe.py
```

The exe is written to `dist/RoliTrade.exe`.

## Layout

| Folder | What's in it |
| --- | --- |
| `source/` | The app. `app.py` is the entry point and the local web UI, `bot.py` the trading loops, `engine.py` the trade rules, `config.py` the settings. |
| `tools/` | `build_exe.py` builds the exe. |

## Licence

RoliTrade is free software under the [GNU General Public License v3.0](LICENSE). You may use, change and share it;
if you share a changed version, you must publish its source under the same licence. It comes with no warranty.
