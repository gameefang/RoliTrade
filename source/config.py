"""Settings, read from config.cfg with config_defaults.cfg as fallback.

config_defaults.cfg is the schema: every setting, its section, order and default.
config.cfg holds your values. HELP has the plain-English help for every setting.
"""
import configparser
import io
import json
import math
import os
import re
import shutil
import sys
import threading
import time

if "__compiled__" in globals():
    # Nuitka-built exe: your files live beside RoliTrade.exe (sys.argv[0]); the bundled files are unpacked
    # next to this module.
    ROOT = os.path.dirname(os.path.abspath(sys.argv[0]))
    DEFAULTS_PATH = os.path.join(os.path.dirname(__file__), "config_defaults.cfg")
    SERVER_CA_PATH = os.path.join(os.path.dirname(__file__), "server_ca.crt")
elif getattr(sys, "frozen", False):
    # PyInstaller-built exe: your files (config.cfg, data/, logs/) live beside RoliTrade.exe; the defaults
    # schema and the RoliTrade server's certificate are bundled inside it (sys._MEIPASS is the exe's temporary unpack folder).
    ROOT = os.path.dirname(sys.executable)
    DEFAULTS_PATH = os.path.join(sys._MEIPASS, "config_defaults.cfg")
    SERVER_CA_PATH = os.path.join(sys._MEIPASS, "server_ca.crt")
else:
    # Running the .py files: they live in source/, and your files are in the folder above it
    # (the same ones RoliTrade.exe uses).
    SOURCE = os.path.dirname(os.path.abspath(__file__))
    ROOT = os.path.dirname(SOURCE)
    DEFAULTS_PATH = os.path.join(SOURCE, "config_defaults.cfg")
    SERVER_CA_PATH = os.path.join(SOURCE, "server_ca.crt")
VERSION = "1.3.6"  # compared with the newest GitHub release's tag (see releases.py)
CONFIG_PATH = os.path.join(ROOT, "config.cfg")
DATA_DIR = os.path.join(ROOT, "data")

# Help shown on the Settings page, for every key in config_defaults.cfg.
HELP = {
    ("Trading", "min upgrade score percentage"): "Lowest value gain % allowed on an upgrade (you give more, smaller items for fewer, bigger ones). Negative = you overpay a little to upgrade.",
    ("Trading", "max upgrade score percentage"): "Highest value gain % allowed on an upgrade.",
    ("Trading", "min downgrade score percentage"): "Lowest value gain % required on a downgrade (you give fewer, bigger items for more, smaller ones).",
    ("Trading", "max downgrade score percentage"): "Highest value gain % allowed on a downgrade. Higher asks are rarely accepted.",
    ("Trading", "minimum rap gain"): "Their side's RAP minus yours must be at least this (can be negative).",
    ("Trading", "maximum rap gain"): "Their side's RAP minus yours must be at most this. Blank = no limit.",
    ("Trading", "trade mode"): "both = upgrades and downgrades, upgrade = upgrades only, downgrade = downgrades only.",
    ("Trading", "minimum items on your side"): "Fewest items you give in one trade (with Trade types on both; the upgrade and downgrade counts under Advanced narrow it further).",
    ("Trading", "maximum items on your side"): "Most items you give in one trade (max 4, with Trade types on both).",
    ("Trading", "minimum items on their side"): "Fewest items you ask for in one trade (with Trade types on both; the upgrade and downgrade counts under Advanced narrow it further).",
    ("Trading", "maximum items on their side"): "Most items you ask for in one trade (max 4, with Trade types on both).",
    ("Trading", "upgrade minimum items on your side"): "Item counts for every upgrade (you give more items than you get), when upgrades are on. E.g. your side 3-4 and their side 1-2 allows only 3v1, 4v1, 3v2, 4v2.",
    ("Trading", "upgrade maximum items on your side"): "Item counts for every upgrade (you give more items than you get), when upgrades are on. E.g. your side 3-4 and their side 1-2 allows only 3v1, 4v1, 3v2, 4v2.",
    ("Trading", "upgrade minimum items on their side"): "Item counts for every upgrade (you give more items than you get), when upgrades are on. E.g. your side 3-4 and their side 1-2 allows only 3v1, 4v1, 3v2, 4v2.",
    ("Trading", "upgrade maximum items on their side"): "Item counts for every upgrade (you give more items than you get), when upgrades are on. E.g. your side 3-4 and their side 1-2 allows only 3v1, 4v1, 3v2, 4v2.",
    ("Trading", "downgrade minimum items on your side"): "Item counts for every downgrade (you give fewer items than you get), when downgrades are on. E.g. your side 1-2 and their side 3-4 allows only 1v3, 1v4, 2v3, 2v4.",
    ("Trading", "downgrade maximum items on your side"): "Item counts for every downgrade (you give fewer items than you get), when downgrades are on. E.g. your side 1-2 and their side 3-4 allows only 1v3, 1v4, 2v3, 2v4.",
    ("Trading", "downgrade minimum items on their side"): "Item counts for every downgrade (you give fewer items than you get), when downgrades are on. E.g. your side 1-2 and their side 3-4 allows only 1v3, 1v4, 2v3, 2v4.",
    ("Trading", "downgrade maximum items on their side"): "Item counts for every downgrade (you give fewer items than you get), when downgrades are on. E.g. your side 1-2 and their side 3-4 allows only 1v3, 1v4, 2v3, 2v4.",
    ("Trading", "enable strict centerpiece"): "Keep trades balanced around one main item: in a downgrade your biggest item must clearly outsize everything you get, and in an upgrade their biggest item must clearly outsize everything you give.",
    ("Trading", "downgrade centerpiece pct"): "Downgrades: the biggest item you get may be at most this % of your biggest item (90 = at least 10% smaller). Stops '70k for 75k + two tiny items'.",
    ("Trading", "upgrade centerpiece pct"): "Upgrades: your biggest item may be at most this % of the biggest item you get.",
    ("Trading", "minimum rap sum of trade"): "Total RAP of both sides together must be at least this. Blank = no minimum.",
    ("Trading", "maximum rap sum of trade"): "Total RAP of both sides together must be at most this. Blank = no limit.",
    ("Trading", "items to trade away first"): "Comma-separated asset IDs of your items to get rid of first. With each trader the bot looks for a trade giving one of these before using your other items. Everything else (bands, NFT) still applies.",
    ("Trading", "focus on downgrading"): "Comma-separated asset IDs of your items the bot should downgrade. These items only ever go out in downgrades (never in an upgrade), and with each trader the bot looks for a trade giving one of them before using your other items, so they get more trades. Needs Trade types on both or downgrades only.",
    ("Trading", "focus on upgrading"): "Comma-separated asset IDs of your items the bot should upgrade. These items only ever go out in upgrades (never in a downgrade), and with each trader the bot looks for a trade giving one of them before using your other items, so they get more trades. Needs Trade types on both or upgrades only.",
    ("Trading", "minimum worth of item to offer"): "Your items worth less than this are never offered (worth = Rolimons value, or RAP for RAP-only items; a custom value counts). Like the NFT list, but by value: it covers sent trades, counters, trade ads and auto-accept. Blank or 0 = no limit.",
    ("Trading", "maximum worth of item to offer"): "Your items worth more than this are never offered, so your big items stay put without listing each one under Never offer (NFT). Covers sent trades, counters, trade ads and auto-accept. Blank or 0 = no limit.",
    ("Trading", "flat offer robux"): "Robux added to your side of every trade sent. 0 = none. Not counted toward gain %.",
    ("Trading", "max trades per run"): "Stop sending after this many trades in one run.",
    ("Trading", "premium daily trade cap"): "Most trades sent in any 24 hours (Roblox's limit is 100).",
    ("Trading", "scanned users expiry days"): "Someone sent a trade, or ruled out by the trader filters (not Premium, not verified, offline too long, RAP too high), isn't looked at again for this many days. Someone checked who had no trade that fits is looked at again after a day.",
    ("Trading", "recontact accepters"): "People you've completed a trade with are checked again sooner (after 'Days before re-checking a partner' instead of 'Days before re-checking someone'), and are added to every search once that time has passed.",
    ("Trading", "accepter recontact days"): "With 'Re-check past partners sooner' on: days before someone you've traded with is checked again.",
    ("Trading", "trade send delay seconds"): "Wait this long between sent trades.",
    ("Item types", "trade for rares"): "Allow asking for items Rolimons marks as rare.",
    ("Item types", "trade for hyped"): "Allow asking for items Rolimons marks as hyped: their demand comes from a current hype, so their value often drops once it passes. Items you gave a custom value are never skipped for this.",
    ("Item types", "trade for faces"): "Allow asking for faces.",
    ("Item types", "trade for gears"): "Allow asking for gears.",
    ("What to ask for", "nft"): "Not For Trade: comma-separated asset IDs of your items the bot must never offer. Add :N after an ID to keep only N copies and let the extra copies be traded, e.g. 10159600649:1 keeps one (copies on hold count as kept first, then the lowest serials).",
    ("What to ask for", "nfr"): "Not For Receive: comma-separated asset IDs the bot must never ask for.",
    ("What to ask for", "minimum valued item demand"): "Valued items you ask for need at least this Rolimons demand (0 terrible .. 4 amazing).",
    ("What to ask for", "minimum valued portion in request"): "Share (0-1) of the requested value that must come from valued items, not RAP-only ones.",
    ("What to ask for", "maximum rap of unvalued request item"): "Skip asking for RAP-only items above this RAP.",
    ("What to ask for", "maximum rap of valued request item"): "Skip asking for valued items above this RAP.",
    ("What to ask for", "include unvalued request items"): "Allow asking for RAP-only (unvalued) items.",
    ("What to ask for", "include valued request items"): "Allow asking for valued items.",
    ("What to ask for", "max value above rap pct"): "Skip asking for valued items whose Rolimons value is more than this % above their RAP.",
    ("What to ask for", "max value above rap"): "Skip asking for valued items whose RAP is more than this many Robux below their Rolimons value (2000 = an item valued 50,000 needs a RAP of at least 48,000). Works alongside the % above: an item must pass both. Items you gave a custom value are never skipped for this. Blank or 0 = off.",
    ("Rising items", "hold rising items"): "Never offer an item of yours that looks set to rise in value (see the two numbers below): it's worth more than the bot would count it for. Covers sent trades, counters and auto-accept. Items on your 'trade away first' or focus lists are still offered. RAP-only items, items Rolimons marks projected and items you gave a custom value are never held.",
    ("Rising items", "ask for rising items first"): "In downgrades, when a trader has an item that looks set to rise, the bot looks first for a trade asking for it, and only then for any other trade. It never loosens your other rules: the trade still has to fit your bands and every What to ask for filter.",
    ("Rising items", "rising max rap below value"): "An item whose RAP is above its value always counts as rising, unless Rolimons marks it projected. One with RAP at or under its value counts when its RAP is at most this many Robux below (500 = RAP 9,500 or more on an item valued 10,000) and its recent sales pass the test below. 0 or blank = only RAP at or above value.",
    ("Rising items", "rising min positive sales pct"): "For an item with RAP at or under its value: at least this % of its recent sales (its last 5 days with sales, within 30 days) must be positive: they pushed its RAP up (sold for more than its RAP at the time) or went for more than its value. 80 is the tested default: of items like that, about 3 in 4 settled 5% or more above their old level a month later; at 50 (a bare majority) nearly half as many items again are held and more of them fall back.",
    ("What to ask for", "maximum valued items in universe"): "Traders are found by reading who owns the items you may ask for. This many valued items (the most valuable that could fit a trade with your offers) have their owners read.",
    ("What to ask for", "maximum unvalued items in universe"): "Same for RAP-only items: this many (the highest RAP that could fit) have their owners read.",
    ("Item & trader minimums", "minimum value of item"): "Valued items you ask for must be worth at least this.",
    ("Item & trader minimums", "minimum rap of item"): "RAP-only items you ask for must have at least this RAP.",
    ("Item & trader minimums", "minimum trend of item"): "Skip items whose Rolimons trend is below this (0 lowering, 1 unstable, 2 stable, 3 raising, 4 fluctuating).",
    ("Item & trader minimums", "verified filter"): "verified = only trade with users who have the Rolimons verified badge. any = everyone.",
    ("Item & trader minimums", "max days since last online"): "Skip users not seen online (per Rolimons) within this many days.",
    ("Who to trade with", "minimum total items"): "Skip users with fewer tradable limiteds than this.",
    ("Who to trade with", "maximum user rap"): "Skip users whose total RAP is above this.",
    ("Who to trade with", "blocked user ids"): "Comma-separated Roblox user IDs the bot never trades with.",
    ("RAP sum tiers", "enable rap sum tiers"): "Use different upgrade/downgrade bands depending on the trade's total RAP (the table below). While this is on, the table's bands are used instead of the gain % in Profit per trade.",
    ("Discord alerts", "webhook url"): "Discord webhook for alerts: accepted trades and good inbounds (never for trades the bot sends).",
    ("Discord alerts", "notify good inbound"): "Alert when someone sends you a trade that counts as good (see 'What counts as a good inbound').",
    ("Discord alerts", "ping everyone on good inbounds"): "Good-inbound alerts also ping @everyone in the channel, so you notice the best ones fast.",
    ("Discord alerts", "notify value changes"): "Alert when one of your items changes Rolimons value or becomes (or stops being) projected. Checked every 10 minutes while the bot runs.",
    ("Discord alerts", "notify completed trades"): "Alert when a trade completes (someone accepted, or you accepted theirs).",
    ("Discord presence", "show rich presence"): "Rich Presence: while RoliTrade is open, your Discord profile shows that you're using it, what the bot is doing in a few words (looking for traders, sending trades, checking inbounds or idle) and how many trades it sent in the last 24 hours. Never your Roblox account, your items or values, or who you trade with. Needs the Discord app running on this PC. Off = nothing is shown.",
    ("Good inbound bands", "notifier upgrade min"): "An inbound upgrade (you give more items than you get) counts as good from this gain %.",
    ("Good inbound bands", "notifier upgrade max"): "Upper end of that range. Blank = no upper limit.",
    ("Good inbound bands", "notifier downgrade min"): "An inbound downgrade (you give fewer items than you get) counts as good from this gain %.",
    ("Good inbound bands", "notifier downgrade max"): "Upper end of that range. Blank = no upper limit.",
    ("Projected items", "minimum best price to rap ratio"): "An item counts as projected when its cheapest listing is below this share of its RAP (0.9 = 90%). Projected items are never asked for and never make an inbound 'good'. Blank or 0 = off.",
    ("Projected items", "minimum recent sale ratio"): "An item also counts as projected when its usual sale price over the last 30 days is below this share of its RAP (0.8 = 80%). Blank or 0 = off.",
    ("Projected items", "maximum recent price rise pct"): "A RAP-only item also counts as projected when its sale price over the last 2 days is this many percent above what it sold for before (20 = up 20%): a price being pushed up that Rolimons hasn't flagged yet. Blank or 0 = off.",
    ("Auto-counter", "counter trades"): "Answer inbound trades that aren't good with a counter-offer built from your Trade rules bands.",
    ("Auto-counter", "dont counter wins"): "Leave good inbounds alone (you get an alert and can accept them yourself) instead of countering.",
    ("Auto-counter", "counter robux inbounds"): "Also counter inbounds that include Robux. The counter is your own offer, so it never carries their Robux (or asks for any). Off = leave those for you to review.",
    ("What to ask for", "minimum daily sales of request item"): "Never ask for an item (valued or not) that sold fewer times per day than this over the last 30 days. Blank or 0 = off.",
    ("What to ask for", "match daily sales to your items"): "Never ask for an item that sells fewer times per day (last 30 days) than the slowest-selling item you give in that trade. E.g. giving an item that sells 0.1/day lets the bot ask for anything selling 0.1/day or more.",
    ("What to ask for", "highest daily sales to match"): "With 'Match sales speed to your items' on: never require more than this many sales/day, even when everything you give sells faster. Blank or 0 = no cap.",
    ("What to ask for", "small item share pct"): "An item you ask for worth under this % of everything you get counts as a small part of the trade and is judged leniently: the two daily-sales checks above skip it, and its cheapest listing only has to clear 'Small items: min cheapest listing ÷ RAP'. Blank or 0 = judge every item fully.",
    ("Projected items", "small item min best price to rap ratio"): "Like 'Min cheapest listing ÷ RAP', but for an item that's only a small part of the trade ('Small item share %'). Set it lower to be more lenient. Blank or 0 = off for small items.",
    ("Outbound canceller", "enable outbound canceller"): "Regularly re-check your open outbound trades and cancel the ones below.",
    ("Outbound canceller", "check outbound every minutes"): "How often open outbounds are re-checked.",
    ("Outbound canceller", "cancel when item not owned"): "Cancel an outbound when you no longer own one of the items you offered.",
    ("Outbound canceller", "cancel when item turns projected"): "Cancel an outbound when an item you asked for has become projected since it was sent (Rolimons flags it, or its sales say so under Projected items).",
    ("Outbound canceller", "only cancel trades the bot sent"): "Only touch trades RoliTrade sent or countered. Off = also judge trades you sent by hand.",
    ("Outbound canceller", "adaptive cancel floor"): "On = cancel when a trade's gain drops below the band you'd send it at, minus the leeway below. Off = use the fixed floors.",
    ("Outbound canceller", "adaptive floor downgrade offset"): "Leeway for downgrades: cancel only once the gain is this many % below your downgrade minimum.",
    ("Outbound canceller", "adaptive floor upgrade offset"): "Leeway for upgrades: cancel only once the gain is this many % below your upgrade minimum.",
    ("Outbound canceller", "outbound cancel min downgrade pct"): "Fixed cancel floor for downgrades (only when 'Floor follows your bands' is off).",
    ("Outbound canceller", "outbound cancel min upgrade pct"): "Fixed cancel floor for upgrades (only when 'Floor follows your bands' is off).",
    ("Outbound canceller", "cancel cooldown seconds"): "Wait between cancels.",
    ("Auto-decline", "decline bad inbounds"): "Decline inbound trades that are clearly bad for you (gain below the % set here) when the bot isn't countering them: counters are off, no counter fits, or that person has had their counters. Never declines a trade inside or above your good-inbound ranges, one with Robux on their side, or one with an item Rolimons doesn't list. Off = they stay in your inbounds.",
    ("Auto-decline", "decline below pct"): "With 'Decline bad inbounds' on: an inbound is declined when its gain % is below this. -10 = trades that lose you more than 10% of what you give.",
    ("Auto-counter", "max counters per user"): "Stop countering the same person after this many counters. 0 = no limit.",
    ("Auto-counter", "counter reset hours"): "The per-person counter count resets after this many hours. 0 = never.",
    ("Auto-accept", "auto accept trades"): "Accept inbound trades on their own when they land inside the accept bands below and pass every check: both sides still own their items, nothing you'd get is projected, possibly inflated or too slow-selling, you wouldn't give Robux or an NFT item. Accepted trades show up as completed (with the usual Discord alert).",
    ("Auto-accept", "accept upgrade min"): "Accept an inbound upgrade (you give more items than you get) from this gain %.",
    ("Auto-accept", "accept upgrade max"): "Upper end of that range. Blank = no upper limit.",
    ("Auto-accept", "accept downgrade min"): "Accept an inbound downgrade (you give fewer items than you get) from this gain %.",
    ("Auto-accept", "accept downgrade max"): "Upper end of that range. Blank = no upper limit.",
    ("Auto-accept", "max accepts per day"): "Accept at most this many trades per account in any 24 hours. Past that, good inbounds are only alerted.",
    ("Anti-double trade", "anti double trade"): "For catching a double trade scam: someone sends you a big win with Robux on it plus a big loss, then spends the Robux so only the loss can still be accepted. While on, the bot checks your inbounds every few seconds and accepts the win from the username below the moment it arrives, before the Robux is gone. Everything else is paused until you turn this off.",
    ("Anti-double trade", "watch username"): "The Roblox username (not the display name) of the person whose trade to accept. Only trades from this account are ever touched.",
    ("Anti-double trade", "minimum win pct"): "Accept only when the trade gains you at least this %. Their Robux counts at 70% (Roblox keeps 30%). The trade must also have Robux on their side and none on yours. Projected items aren't checked, to keep it fast: a win built on them is accepted.",
    ("Anti-double trade", "check nft items"): "Leave the trade alone when it would take a copy your NFT list keeps. May make the bot a little slower, since it also reads your inventory while watching. Off = the win is accepted even if it takes an NFT item.",
    ("Trade ads", "post trade ads"): "Post trade ads on Rolimons for every account with Rolimons connected (Accounts page). Ads keep posting in background-only mode too.",
    ("Trade ads", "post routility ads"): "Also post the same ad on RoUtility (routility.io) for every account with RoUtility connected (Accounts page). RoUtility ads stay up until deleted, so the bot takes down the ad it posted last before posting a new one (ads you posted yourself are left alone). RoUtility allows 60 ads a day; the bot stops at 55.",
    ("Trade ads", "minutes between ads"): "Wait this long between ads (Rolimons allows one every 15 minutes, and about 55 a day; the bot stops at 50).",
    ("Trade ads", "ad offer item ids"): "Comma-separated asset IDs of your items to offer (up to 4). Each 'auto' is a slot the bot fills with a random tradable item of yours for every ad (valued items first). Blank = your 4 most valuable tradable items. Copies your NFT list keeps are never offered.",
    ("Trade ads", "ad request item ids"): "Comma-separated asset IDs of items to ask for. Each 'auto' is a slot the bot fills for every ad with a random valued item, so the ask adds up to about what the ad offers. Only items you'd ask for in a trade are picked (every What to ask for filter: NFR list, projected, faces, gears, rares, trend, demand, item minimums, and the sales checks); your gain bands don't matter here. Items and tags together: at most 4.",
    ("Trade ads", "ad request tags"): "What to ask for besides items, comma-separated: any, demand, rares, robux, upgrade, downgrade, rap, wishlist, projecteds, adds.",
    ("Variety", "max same request item per run"): "Ask for the same item in at most this many trades per run.",
    ("Who to trade with", "smart targeting"): "Accept Radar: traders who recently accepted a trade from any RoliTrade are checked first, before other owners of the items you'd ask for. To make this work, the Roblox user IDs of people who accept your bot's trades are shared with the RoliTrade server (nothing else about the trade). Off = those IDs aren't shared and owners are checked in random order. Your completed trades are still backed up to the server either way; only private mode stops that.",
    ("Who to trade with", "skip owners holding items for days"): "Accept Radar: skip owners who got every item you'd ask them for longer ago than this many days: people who've sat on their items that long rarely trade them. Blank = don't skip anyone for this.",
    ("Missing items", "decline inbounds missing items"): "Auto Sweep: decline inbound trades that ask for an item you no longer own, or offer one the sender no longer owns. Those trades can't go through anyway. Checked when an inbound arrives and every 10 minutes after.",
    ("Privacy", "private mode"): "Don't contact the RoliTrade server at all: nothing is sent to it or fetched from it, so it never sees this PC's address, id, settings or trades. That turns off owner lists from the server, Accept Radar, shared trader info and cloud backup. The bot then finds traders mostly through Rolimons trade ads and people you've traded with, so it sends fewer trades. Roblox and Rolimons are still contacted (trading needs them), and so is GitHub to check for a new RoliTrade version. Turning this off again backs up your settings and completed trades as usual.",
    ("Variety", "balance upgrade downgrade"): "Only with Trade types on both. Balanced = with each trader, look first for whichever of upgrade or downgrade you've sent fewer of in the current daily-cap window (sending the other only if that one doesn't fit), and find traders for both evenly, so your big items get downgrades even when your small items make upgrades easy. Whichever fits best = take whichever fits best.",
}
for _n in range(1, 7):
    for _k in ("top", "up min", "up max", "dn min", "dn max"):
        HELP[("RAP sum tiers", f"tier {_n} {_k}")] = (
            "Tier rows: 'top' is the highest total RAP the tier covers (blank = no top). "
            "up/dn min/max are the upgrade/downgrade gain % bands for trades in that tier.")

# Dropdowns for keys whose values are a fixed set: [(value, label)].
OPTIONS = {
    ("Trading", "trade mode"): [("both", "Upgrades and downgrades (recommended)"), ("upgrade", "Upgrades only"),
                                ("downgrade", "Downgrades only")],
    ("Item & trader minimums", "verified filter"): [("any", "Anyone"), ("verified", "Rolimons-verified only")],
    ("Variety", "balance upgrade downgrade"): [("balanced", "Balanced (recommended)"), ("off", "Whichever fits best")],
    ("What to ask for", "minimum valued item demand"): [("0", "Terrible (allow all)"), ("1", "Low"), ("2", "Normal"),
                                                         ("3", "High"), ("4", "Amazing")],
    ("Item & trader minimums", "minimum trend of item"): [("0", "Lowering (allow all)"), ("1", "Unstable"),
                                                           ("2", "Stable"), ("3", "Raising"), ("4", "Fluctuating")],
}

# Short labels shown on the Settings page (the tier rows are labelled by their table instead).
LABELS = {
    ("Trading", "trade mode"): "Trade types",
    ("Trading", "min upgrade score percentage"): "Min upgrade gain %",
    ("Trading", "max upgrade score percentage"): "Max upgrade gain %",
    ("Trading", "min downgrade score percentage"): "Min downgrade gain %",
    ("Trading", "max downgrade score percentage"): "Max downgrade gain %",
    ("Trading", "minimum rap gain"): "Min RAP gain",
    ("Trading", "maximum rap gain"): "Max RAP gain",
    ("Trading", "minimum items on your side"): "Min items you give",
    ("Trading", "maximum items on your side"): "Max items you give",
    ("Trading", "minimum items on their side"): "Min items you ask for",
    ("Trading", "maximum items on their side"): "Max items you ask for",
    ("Trading", "upgrade minimum items on your side"): "Upgrades: min items you give",
    ("Trading", "upgrade maximum items on your side"): "Upgrades: max items you give",
    ("Trading", "upgrade minimum items on their side"): "Upgrades: min items you ask for",
    ("Trading", "upgrade maximum items on their side"): "Upgrades: max items you ask for",
    ("Trading", "downgrade minimum items on your side"): "Downgrades: min items you give",
    ("Trading", "downgrade maximum items on your side"): "Downgrades: max items you give",
    ("Trading", "downgrade minimum items on their side"): "Downgrades: min items you ask for",
    ("Trading", "downgrade maximum items on their side"): "Downgrades: max items you ask for",
    ("Trading", "enable strict centerpiece"): "Keep one main item",
    ("Trading", "downgrade centerpiece pct"): "Downgrade centerpiece %",
    ("Trading", "upgrade centerpiece pct"): "Upgrade centerpiece %",
    ("Trading", "minimum rap sum of trade"): "Min total RAP",
    ("Trading", "maximum rap sum of trade"): "Max total RAP",
    ("Trading", "flat offer robux"): "Robux added to offers",
    ("Trading", "items to trade away first"): "Trade these away first",
    ("Trading", "focus on downgrading"): "Focus on downgrading",
    ("Trading", "focus on upgrading"): "Focus on upgrading",
    ("Trading", "minimum worth of item to offer"): "Never offer items worth less than",
    ("Trading", "maximum worth of item to offer"): "Never offer items worth more than",
    ("Trading", "max trades per run"): "Max trades per run",
    ("Trading", "premium daily trade cap"): "Daily send limit",
    ("Trading", "scanned users expiry days"): "Days before re-checking someone",
    ("Trading", "recontact accepters"): "Re-check past partners sooner",
    ("Trading", "accepter recontact days"): "Days before re-checking a partner",
    ("Trading", "trade send delay seconds"): "Seconds between trades",
    ("Item types", "trade for rares"): "Ask for rares",
    ("Item types", "trade for hyped"): "Ask for hyped items",
    ("Item types", "trade for faces"): "Ask for faces",
    ("Item types", "trade for gears"): "Ask for gears",
    ("What to ask for", "nft"): "Never offer (NFT)",
    ("What to ask for", "nfr"): "Never ask for (NFR)",
    ("What to ask for", "minimum valued item demand"): "Min demand",
    ("What to ask for", "minimum valued portion in request"): "Min valued share of request",
    ("What to ask for", "maximum rap of unvalued request item"): "Max RAP of RAP-only items",
    ("What to ask for", "maximum rap of valued request item"): "Max RAP of valued items",
    ("What to ask for", "include unvalued request items"): "Ask for RAP-only items",
    ("What to ask for", "include valued request items"): "Ask for valued items",
    ("What to ask for", "max value above rap pct"): "Max value above RAP %",
    ("What to ask for", "max value above rap"): "Max RAP below value",
    ("Rising items", "hold rising items"): "Don't offer my rising items",
    ("Rising items", "ask for rising items first"): "Ask for rising items first in downgrades",
    ("Rising items", "rising max rap below value"): "Rising: RAP at most this far below value",
    ("Rising items", "rising min positive sales pct"): "Rising: min % of recent sales positive",
    ("What to ask for", "maximum valued items in universe"): "Valued items to find owners of",
    ("What to ask for", "maximum unvalued items in universe"): "RAP-only items to find owners of",
    ("What to ask for", "minimum daily sales of request item"): "Min sales per day",
    ("What to ask for", "match daily sales to your items"): "Match sales speed to your items",
    ("What to ask for", "highest daily sales to match"): "Sales speed to match, at most",
    ("What to ask for", "small item share pct"): "Small item share %",
    ("Item & trader minimums", "minimum value of item"): "Min item value",
    ("Item & trader minimums", "minimum rap of item"): "Min RAP (RAP-only items)",
    ("Item & trader minimums", "minimum trend of item"): "Min trend",
    ("Item & trader minimums", "verified filter"): "Trade with",
    ("Item & trader minimums", "max days since last online"): "Max days since online",
    ("Who to trade with", "minimum total items"): "Min limiteds they own",
    ("Who to trade with", "maximum user rap"): "Max trader RAP",
    ("Who to trade with", "blocked user ids"): "Blocked user IDs",
    ("Who to trade with", "smart targeting"): "Accept Radar",
    ("Who to trade with", "skip owners holding items for days"): "Skip owners holding items longer than (days)",
    ("Missing items", "decline inbounds missing items"): "Auto Sweep",
    ("RAP sum tiers", "enable rap sum tiers"): "Use bands by trade size",
    ("Discord alerts", "webhook url"): "Discord webhook URL",
    ("Discord alerts", "notify good inbound"): "Alert on good inbounds",
    ("Discord alerts", "notify completed trades"): "Alert on completed trades",
    ("Discord alerts", "notify value changes"): "Alert when your items' values change",
    ("Discord alerts", "ping everyone on good inbounds"): "Ping @everyone on good inbounds",
    ("Good inbound bands", "notifier upgrade min"): "Upgrade gain % from",
    ("Good inbound bands", "notifier upgrade max"): "Upgrade gain % up to",
    ("Good inbound bands", "notifier downgrade min"): "Downgrade gain % from",
    ("Good inbound bands", "notifier downgrade max"): "Downgrade gain % up to",
    ("Projected items", "minimum best price to rap ratio"): "Min cheapest listing ÷ RAP",
    ("Projected items", "minimum recent sale ratio"): "Min recent sales ÷ RAP",
    ("Projected items", "small item min best price to rap ratio"): "Small items: min cheapest listing ÷ RAP",
    ("Projected items", "maximum recent price rise pct"): "Max 2-day price rise % (RAP-only items)",
    ("Auto-counter", "counter trades"): "Counter inbound trades",
    ("Auto-counter", "dont counter wins"): "Leave good inbounds alone",
    ("Auto-counter", "counter robux inbounds"): "Counter trades with Robux",
    ("Auto-counter", "max counters per user"): "Max counters per person",
    ("Auto-counter", "counter reset hours"): "Reset that count after (hours)",
    ("Auto-decline", "decline bad inbounds"): "Decline bad inbounds",
    ("Auto-decline", "decline below pct"): "Decline when gain % is below",
    ("Outbound canceller", "enable outbound canceller"): "Cancel bad outbounds",
    ("Outbound canceller", "check outbound every minutes"): "Check every (minutes)",
    ("Outbound canceller", "cancel when item not owned"): "Cancel if an offered item is gone",
    ("Outbound canceller", "cancel when item turns projected"): "Cancel if an asked-for item turns projected",
    ("Outbound canceller", "only cancel trades the bot sent"): "Only trades RoliTrade sent",
    ("Outbound canceller", "adaptive cancel floor"): "Floor follows your bands",
    ("Outbound canceller", "adaptive floor downgrade offset"): "Downgrade leeway %",
    ("Outbound canceller", "adaptive floor upgrade offset"): "Upgrade leeway %",
    ("Outbound canceller", "outbound cancel min downgrade pct"): "Fixed downgrade floor %",
    ("Outbound canceller", "outbound cancel min upgrade pct"): "Fixed upgrade floor %",
    ("Outbound canceller", "cancel cooldown seconds"): "Seconds between cancels",
    ("Variety", "balance upgrade downgrade"): "Upgrade / downgrade balance",
    ("Variety", "max same request item per run"): "Max trades asking for one item",
    ("Auto-accept", "auto accept trades"): "Auto-accept good inbounds",
    ("Auto-accept", "accept upgrade min"): "Upgrade gain % from",
    ("Auto-accept", "accept upgrade max"): "Upgrade gain % up to",
    ("Auto-accept", "accept downgrade min"): "Downgrade gain % from",
    ("Auto-accept", "accept downgrade max"): "Downgrade gain % up to",
    ("Auto-accept", "max accepts per day"): "Max accepts per day",
    ("Anti-double trade", "anti double trade"): "Anti-double trade",
    ("Anti-double trade", "watch username"): "Username to watch for",
    ("Anti-double trade", "minimum win pct"): "Min win %",
    ("Anti-double trade", "check nft items"): "Check for NFT items",
    ("Trade ads", "post trade ads"): "Post trade ads on Rolimons",
    ("Trade ads", "post routility ads"): "Post trade ads on RoUtility",
    ("Trade ads", "minutes between ads"): "Minutes between ads",
    ("Trade ads", "ad offer item ids"): "Items to offer",
    ("Trade ads", "ad request item ids"): "Items to ask for",
    ("Trade ads", "ad request tags"): "Tags to ask for",
    ("Privacy", "private mode"): "Private mode (don't use the RoliTrade server)",
    ("Discord presence", "show rich presence"): "Show RoliTrade on my Discord profile",
}

_T, _AC, _IT, _WA, _IM, _WT, _DA, _GB, _PI, _OC, _VA = (
    "Trading", "Auto-counter", "Item types", "What to ask for", "Item & trader minimums", "Who to trade with",
    "Discord alerts", "Good inbound bands", "Projected items", "Outbound canceller", "Variety")
TIERS = "tiers"  # stands for the RAP sum tier table in LAYOUT
AD_BUILDER = "ad builder"  # stands for the trade ad builder (offer, request items and tags) in LAYOUT
AD_KEYS = (("Trade ads", "ad offer item ids"), ("Trade ads", "ad request item ids"), ("Trade ads", "ad request tags"))

# The Settings page: (page id, title, intro, [(card title, [(section, key) or TIERS])]).
# Every setting appears exactly once.
LAYOUT = [
    ("trading", "Trade rules", "How the trades the bot sends are built: how much each one must gain, and how big "
     "they can get. Trades people send you are handled under Inbound.", [
        ("Profit per trade", [(_T, "trade mode"), (_T, "min upgrade score percentage"),
                                     (_T, "max upgrade score percentage"), (_T, "min downgrade score percentage"),
                                     (_T, "max downgrade score percentage"), (_T, "minimum rap gain"),
                                     (_T, "maximum rap gain")]),
        ("Profit by trade size", [("RAP sum tiers", "enable rap sum tiers"), TIERS]),
        ("Pace & limits", [(_T, "max trades per run"), (_T, "premium daily trade cap"),
                                  (_T, "trade send delay seconds")]),
        ("Items per trade", [(_T, "minimum items on your side"), (_T, "maximum items on your side"),
                                    (_T, "minimum items on their side"), (_T, "maximum items on their side")]),
        ("Items per upgrade and downgrade", [
            (_T, "upgrade minimum items on your side"), (_T, "upgrade maximum items on your side"),
            (_T, "upgrade minimum items on their side"), (_T, "upgrade maximum items on their side"),
            (_T, "downgrade minimum items on your side"), (_T, "downgrade maximum items on your side"),
            (_T, "downgrade minimum items on their side"), (_T, "downgrade maximum items on their side")]),
        ("Trade shape", [(_T, "minimum rap sum of trade"), (_T, "maximum rap sum of trade"),
                               (_T, "enable strict centerpiece"), (_T, "downgrade centerpiece pct"),
                               (_T, "upgrade centerpiece pct"), (_T, "flat offer robux")]),
        ("Variety", [(_VA, "balance upgrade downgrade"), (_VA, "max same request item per run")]),
    ]),
    ("items", "What to ask for", "Which items the bot may ask for in a trade, which of yours it must never offer, "
     "and which to get rid of first.", [
        ("Item lists", [(_WA, "nft"), (_WA, "nfr"), (_T, "items to trade away first"),
                        (_T, "focus on downgrading"), (_T, "focus on upgrading"),
                        (_T, "minimum worth of item to offer"), (_T, "maximum worth of item to offer")]),
        ("Item types", [(_WA, "include valued request items"), (_WA, "include unvalued request items"),
                               (_IT, "trade for rares"), (_IT, "trade for hyped"), (_IT, "trade for faces"),
                               (_IT, "trade for gears")]),
        ("Item quality", [(_IM, "minimum value of item"), (_IM, "minimum rap of item"),
                                 (_WA, "minimum valued item demand"), (_IM, "minimum trend of item"),
                                 (_WA, "maximum rap of valued request item"),
                                 (_WA, "maximum rap of unvalued request item")]),
        ("How fast items sell", [(_WA, "minimum daily sales of request item"),
                                       (_WA, "match daily sales to your items"), (_WA, "highest daily sales to match"),
                                       (_WA, "small item share pct")]),
        ("Projected items", [(_PI, "minimum best price to rap ratio"), (_PI, "minimum recent sale ratio"),
                                   (_PI, "small item min best price to rap ratio"), (_PI, "maximum recent price rise pct")]),
        ("Value checks", [(_WA, "max value above rap pct"), (_WA, "max value above rap"),
                          (_WA, "minimum valued portion in request")]),
        ("Rising items", [("Rising items", "hold rising items"), ("Rising items", "ask for rising items first"),
                          ("Rising items", "rising max rap below value"),
                          ("Rising items", "rising min positive sales pct")]),
        ("Trader search", [(_WA, "maximum valued items in universe"), (_WA, "maximum unvalued items in universe")]),
    ]),
    ("traders", "Who to trade with", "Which traders the bot sends trades to, and how long it waits before checking "
     "someone again.", [
        ("Trader filters", [(_IM, "verified filter"), (_IM, "max days since last online"),
                                   (_WT, "minimum total items"), (_WT, "maximum user rap"), (_WT, "blocked user ids")]),
        ("Accept Radar", [(_WT, "smart targeting"), (_WT, "skip owners holding items for days")]),
        ("Checking people again", [(_T, "scanned users expiry days"), (_T, "recontact accepters"),
                                         (_T, "accepter recontact days")]),
    ]),
    ("inbound", "Inbound", "What happens when someone sends you a trade: counter-offers, auto-declining, auto-accepting, "
     "and which inbounds count as good.", [
        ("Auto-counter", [(_AC, "counter trades"), (_AC, "dont counter wins"), (_AC, "counter robux inbounds"),
                                 (_AC, "max counters per user"), (_AC, "counter reset hours")]),
        ("Auto-decline", [("Auto-decline", "decline bad inbounds"), ("Auto-decline", "decline below pct")]),
        ("Auto-accept", [("Auto-accept", "auto accept trades"), ("Auto-accept", "max accepts per day"),
                         ("Auto-accept", "accept upgrade min"), ("Auto-accept", "accept upgrade max"),
                         ("Auto-accept", "accept downgrade min"), ("Auto-accept", "accept downgrade max")]),
        ("What counts as a good inbound", [(_GB, "notifier upgrade min"), (_GB, "notifier upgrade max"),
                                                 (_GB, "notifier downgrade min"), (_GB, "notifier downgrade max")]),
        ("Auto Sweep", [("Missing items", "decline inbounds missing items")]),
        ("Anti-double trade", [("Anti-double trade", "anti double trade"), ("Anti-double trade", "watch username"),
                               ("Anti-double trade", "minimum win pct"), ("Anti-double trade", "check nft items")]),
    ]),
    ("ads", "Trade ads", "Posts trade ads for you on Rolimons and RoUtility on a timer, so traders come to you. "
     "Each account needs that site connected on the Accounts page.", [
        ("Posting", [("Trade ads", "post trade ads"), ("Trade ads", "post routility ads"),
                     ("Trade ads", "minutes between ads")]),
        ("What the ad says", [AD_BUILDER]),
    ]),
    ("discord", "Discord", "Alerts posted to a Discord channel through a webhook (Channel settings → Integrations → "
     "Webhooks → New webhook → Copy URL). Leave the URL blank for no alerts. Rich Presence is separate: it shows "
     "on your own Discord profile and needs no webhook.", [
        ("Webhook", [(_DA, "webhook url")]),
        ("What to alert on", [(_DA, "notify good inbound"), (_DA, "ping everyone on good inbounds"),
                              (_DA, "notify completed trades"), (_DA, "notify value changes")]),
        ("Rich Presence", [("Discord presence", "show rich presence")]),
    ]),
    ("privacy", "Privacy", "What RoliTrade shares with its own server. By default the server gets this PC's id (a "
     "one-way hash of its Windows machine id) and address, your settings and custom values and your completed trades "
     "as a backup (trade records name your Roblox account and your trade partner), the ids of the items you may ask "
     "for, the Roblox ids of people who accept your trades, and public Rolimons info on traders. Your Roblox cookies, 2-step "
     "secrets and Discord webhook never leave this PC.", [
        ("Private mode", [("Privacy", "private mode")]),
    ]),
    ("outbound", "Outbound canceller", "Re-checks the trades you've sent and cancels the ones that are no longer "
     "a good deal for you.", [
        ("Canceller", [(_OC, "enable outbound canceller"), (_OC, "cancel when item not owned"),
                              (_OC, "cancel when item turns projected"),
                              (_OC, "only cancel trades the bot sent"), (_OC, "check outbound every minutes")]),
        ("When to cancel", [(_OC, "adaptive cancel floor"), (_OC, "adaptive floor downgrade offset"),
                                   (_OC, "adaptive floor upgrade offset"), (_OC, "outbound cancel min downgrade pct"),
                                   (_OC, "outbound cancel min upgrade pct")]),
        ("Pace", [(_OC, "cancel cooldown seconds")]),
    ]),
]

# Cards shown in yellow with this warning on top: {card title: warning}.
CARD_WARNINGS = {
    "Anti-double trade": "Warning: while this is on, the bot stops everything else (sending trades, counters, alerts, "
                         "trade ads, the outbound canceller) and only hunts for a double trade scam from the username "
                         "below. Turn it off again to go back to normal trading.",
}


def _new_parser():
    p = configparser.ConfigParser(interpolation=None, comment_prefixes=(";", "#"), inline_comment_prefixes=None)
    p.optionxform = str  # keep key case/spaces as written
    return p


_defaults = None


def defaults_text():
    """config_defaults.cfg (the copy built into the exe), read once."""
    global _defaults
    if _defaults is None:
        with open(DEFAULTS_PATH, encoding="utf8") as f:
            _defaults = f.read()
    return _defaults


def load_json(path, default):
    """The JSON in a data file, or `default` if there's no file. A file that can't be read (cut off by a power
    loss, say) is set aside as <name>.bad and `default` is used, so one damaged file never stops RoliTrade starting."""
    if not os.path.exists(path):
        return default
    for attempt in range(5):
        try:
            with open(path, encoding="utf8") as f:
                data = json.load(f)
            if type(data) is not type(default):
                raise ValueError("unexpected content")
            return data
        except ValueError:
            break  # damaged: set aside below
        except OSError:
            # held open for a moment by antivirus or a sync app: that's not damage. Giving back `default` here
            # would have the next save overwrite the real file with an empty one, so wait and, failing that, stop.
            if attempt == 4:
                raise
            time.sleep(0.2 * (attempt + 1))
    try:
        os.replace(path, path + ".bad")
    except OSError:
        pass
    return default


def save_json(path, data, indent=None):
    """Write a data file safely: to a temporary file, flushed to disk, then swapped in. If something (antivirus,
    a sync app) has the file open for a moment, the swap is tried again."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf8") as f:
        json.dump(data, f, indent=indent)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.2 * (attempt + 1))


def load_schema():
    """[(section, [(key, default)])] in file order."""
    p = _new_parser()
    p.read_string(defaults_text())
    return [(section, list(p[section].items())) for section in p.sections()]


def tier_keys():
    """[(tier number, {column: key})] for the RAP sum tier rows in config_defaults.cfg."""
    rows = {}
    for key, _ in dict(load_schema())["RAP sum tiers"]:
        m = re.fullmatch(r"tier (\d+) (.+)", key)
        if m:
            rows.setdefault(int(m.group(1)), {})[m.group(2)] = key
    return sorted(rows.items())


# Settings typed as free text (lists of IDs, the webhook); every other non-switch is a number.
TEXT_KEYS = {("Trading", "items to trade away first"), ("Trading", "focus on downgrading"),
             ("Trading", "focus on upgrading"), ("What to ask for", "nft"),
             ("What to ask for", "nfr"), ("Who to trade with", "blocked user ids"), ("Discord alerts", "webhook url"),
             ("Trade ads", "ad offer item ids"), ("Trade ads", "ad request item ids"), ("Trade ads", "ad request tags"),
             ("Anti-double trade", "watch username")}


def kind_of(section, key, default):
    if (section, key) in OPTIONS:
        return "select"
    if default.lower() in ("true", "false"):
        return "bool"
    return "text" if (section, key) in TEXT_KEYS else "number"


class Settings:
    """Typed read access. A blank value counts as 'not set'."""

    def __init__(self, values=None):
        """values: {(section, key): str} laid over the saved settings, to check a change before it's saved."""
        self.p = _new_parser()
        self.p.read_string(defaults_text())
        # Why config.cfg can't be read (a hand-edit gone wrong, say), else None. The pages then show the defaults,
        # but engine.Rules refuses them: trading on defaults would drop your NFT list, bands and private mode.
        self.broken = None
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, encoding="utf-8-sig") as f:
                    self.p.read_file(f)
            except (configparser.Error, UnicodeDecodeError, OSError) as e:
                self.p = _new_parser()
                self.p.read_string(defaults_text())
                self.broken = str(e).splitlines()[0][:200]
        for (section, key), v in (values or {}).items():
            if self.p.has_option(section, key):
                self.p.set(section, key, v.replace("\n", " ").strip())

    def raw(self, section, key):
        if not self.p.has_option(section, key):
            raise KeyError(f"Missing setting [{section}] {key}")
        return self.p.get(section, key).strip()

    def text(self, section, key):
        return self.raw(section, key)

    def bool(self, section, key):
        return self.raw(section, key).lower() in ("true", "1", "yes", "on")

    def opt_float(self, section, key):
        v = self.raw(section, key)
        if v == "":
            return None
        try:
            x = float(v)
        except ValueError:
            raise ValueError(f"[{section}] {key} must be a number, got {v!r}")
        if not math.isfinite(x) or abs(x) > 1e15:
            raise ValueError(f"[{section}] {key} must be an ordinary number, got {v!r}")
        return x

    def float(self, section, key):
        v = self.opt_float(section, key)
        if v is None:
            raise ValueError(f"[{section}] {key} must not be blank")
        return v

    def int(self, section, key):
        return int(self.float(section, key))

    def ids(self, section, key):
        return {x.strip() for x in self.raw(section, key).split(",") if x.strip()}


def save_values(values):
    """values: {(section, key): str}. Writes config.cfg in schema order; keys not in the schema are dropped."""
    with _save_lock:  # two saves at once (a double click) would share the temporary file
        st = Settings()
        if st.broken:  # an unreadable file is kept as config.cfg.bad; what's saved starts from the defaults
            try:
                os.replace(CONFIG_PATH, CONFIG_PATH + ".bad")
            except OSError:
                pass
        current = st.p
        out = _new_parser()
        for section, keys in load_schema():
            out.add_section(section)
            for key, default in keys:
                if (section, key) in values:
                    v = values[(section, key)]
                elif current.has_option(section, key):
                    v = current.get(section, key)
                else:
                    v = default
                out.set(section, key, v.replace("\n", " ").strip())
        _write_config(out)


_save_lock = threading.RLock()


def _write_config(parser):
    """Swap config.cfg for these settings (the old file is kept as config.cfg.bak)."""
    with _save_lock:
        if os.path.exists(CONFIG_PATH):
            shutil.copyfile(CONFIG_PATH, CONFIG_PATH + ".bak")
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf8") as f:
            parser.write(f)
        for attempt in range(5):
            try:
                os.replace(tmp, CONFIG_PATH)
                return
            except PermissionError:  # antivirus or a sync app has it open for a moment
                if attempt == 4:
                    raise
                time.sleep(0.2 * (attempt + 1))


# Settings that belong to you, not to a trading setup: left out of exported and backed-up settings, and kept as
# they are when settings are imported or restored.
PERSONAL = {("Discord alerts", "webhook url"), ("Discord presence", "show rich presence"), ("Privacy", "private mode")}
# Settings an imported file (someone else's) never changes: each could give items or Robux away without you
# looking (or is a list about your own items), so you set them yourself. Restoring your own cloud backup does change them.
IMPORT_KEEP = {("What to ask for", "nft"), ("Trading", "items to trade away first"),
               ("Trading", "focus on downgrading"), ("Trading", "focus on upgrading"),
               ("Who to trade with", "blocked user ids"),   # lists about your own items and the people you avoid
               ("Trading", "minimum worth of item to offer"), ("Trading", "maximum worth of item to offer"),
               ("Auto-accept", "auto accept trades"), ("Auto-accept", "accept upgrade min"),
               ("Auto-accept", "accept upgrade max"), ("Auto-accept", "accept downgrade min"),
               ("Auto-accept", "accept downgrade max"), ("Auto-accept", "max accepts per day"),
               ("Anti-double trade", "anti double trade"), ("Anti-double trade", "watch username"),
               ("Anti-double trade", "minimum win pct"), ("Anti-double trade", "check nft items"),
               ("Trading", "flat offer robux"), ("Auto-counter", "counter robux inbounds")}


def export_text():
    """Your settings as config-file text, without PERSONAL ones (for sharing, and the cloud backup)."""
    st = Settings()
    out = _new_parser()
    for section, keys in load_schema():
        for key, _ in keys:
            if (section, key) not in PERSONAL:
                if not out.has_section(section):
                    out.add_section(section)
                out.set(section, key, st.raw(section, key))
    buf = io.StringIO()
    buf.write(f"; RoliTrade {VERSION} settings. Import them on the Settings page (Backup & import).\n")
    out.write(buf)
    return buf.getvalue()


def import_text(text, keep=(), check=None):
    """Replace your settings with those in exported text (PERSONAL ones, and any in `keep`, stay as they are).
    Settings the text doesn't have keep their current value. Returns how many were read; raises ValueError if it
    isn't a settings file. check (engine.Rules) is given the settings as they'd be after the import, before
    anything is saved: if it raises, nothing changes (a running bot never sees settings it can't use)."""
    p = _new_parser()
    try:
        p.read_string(text)
    except configparser.Error:
        raise ValueError("That isn't a RoliTrade settings file.")
    values = {(section, key): p.get(section, key) for section, keys in load_schema() for key, _ in keys
              if (section, key) not in PERSONAL and (section, key) not in keep and p.has_option(section, key)}
    if not values:
        raise ValueError("That file has no RoliTrade settings in it.")
    if check:
        after = Settings(values)
        after.broken = None  # an import is one way an unreadable config.cfg gets replaced
        check(after)
    save_values(values)
    return len(values)


def reset_to_defaults():
    """Every setting back to its default, except the PERSONAL ones (your webhook, Rich Presence choice and private mode stay)."""
    st = Settings()
    out = _new_parser()
    out.read_string(defaults_text())
    for section, key in PERSONAL:
        if not st.broken:
            out.set(section, key, st.raw(section, key))
    _write_config(out)
