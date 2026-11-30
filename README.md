# RoliTrade

A Windows app that sends Roblox limited-item trades for you. It finds people who own the items you'd ask for,
builds trades inside the gain bands you set, sends them, and handles the trades people send you. Free and open
source: every feature is included, with no licence key and no paid tier.

> **Use it at your own risk.** RoliTrade automates your Roblox account. Automation may break Roblox's Terms of Use
> and could get an account limited or banned. RoliTrade isn't affiliated with Roblox or Rolimons. Trades are final:
> check your settings before you press Start.

## What it does

- Sends upgrades and downgrades inside the value-gain bands you choose, using Rolimons values, demand and trend.
- Watches inbound trades: alerts you to good ones, can counter, and can auto-accept inside limits you set.
- Avoids bad items: projected and inflated items are spotted from recent sales.
- Runs any number of Roblox accounts, each on its own.
- Accept Radar: checks people who recently accepted a RoliTrade trade first.
- Live Ad Match: builds offers from the items a trader just put up in a Rolimons trade ad.
- Auto Sweep: declines inbound trades that can no longer go through.
- Cancels outbound trades that went stale, posts Rolimons trade ads, and sends Discord alerts.
- A Dashboard with a live log, a Stats page, and a short guided tour the first time you open it.

## Download

Get `RoliTrade.exe` from the [Releases](../../releases) page and put it in a folder of its own. It keeps your
settings (`config.cfg`), accounts and history (`data/`) and logs (`logs/`) next to itself. Windows 10 or 11.

Windows SmartScreen may warn about the exe because it isn't code-signed. You can build it yourself instead (below).

## Run from source

Windows, Python 3.11:

```
python -m pip install -r source/requirements.txt
python source/launcher.py
```

## Build the exe

```
python -m pip install -r source/requirements.txt pyinstaller
python tools/build_exe.py
```

The exe is written to `dist/RoliTrade.exe`.

## Your data

- **Roblox logins** are encrypted with Windows DPAPI in `data/accounts.json` (only your Windows user can decrypt
  them) and are only ever sent to Roblox. Never share that file or commit it.
- **The RoliTrade server** (address in `source/cloud.py`) is a shared helper every copy talks to. It
  needs no account. The app sends it: an anonymous id for your PC (a hash of the Windows machine id); the ids of
  the items it wants owner lists for; public Rolimons info about traders it looked up; your settings (without your
  Discord webhook) and your completed trades, so a reinstall can restore them; and, while Accept Radar is on, the
  Roblox user ids of people who accepted your bot's trades. The server also sees your IP address, which it uses
  for rate limits.
- **Code updates**: the app downloads updates from the same server and only runs ones signed with the key in
  `source/launcher.py`.

## Layout

| Folder | What's in it |
| --- | --- |
| `source/` | The app. `launcher.py` is the entry point, `app.py` the local web UI, `bot.py` the trading loops, `engine.py` the trade rules, `config.py` the settings. |
| `tools/` | `build_exe.py` builds the exe. |

## Licence

RoliTrade is free software under the [GNU General Public License v3.0](LICENSE). You may use, change and share it;
if you share a changed version, you must publish its source under the same licence. It comes with no warranty.
