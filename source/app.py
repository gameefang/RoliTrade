"""RoliTrade: run `python app.py`, then use the page it opens (dashboard, Settings, Accounts).

The web UI listens on 127.0.0.1 only. Every POST must carry this process's random token, and
requests must name localhost as their Host, so other websites open in your browser can't drive it.
"""
import collections
import html
import itertools
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

import requests

import accounts
import cloud
import cloudsync
import config
import engine
import presence
import releases
import tour
import twostep
from bot import DAY, Bot, JsonStore, log, setup_logging, ui_log
from browser_login import BrowserLogin
from routility import RoUtility
from roblox_api import RobloxClient, RobloxError, thumbnails

PORT = 8765
TOKEN = secrets.token_urlsafe(24)
ui_state = None  # data/ui_state.json: {tour_done, release_seen, presence_asked}, set up in main
in_browser = False  # the UI is in a browser tab (no window of its own), so the page needs its own Quit button
THUMB_RETRY_SECONDS = 600
bot = None

# ---------------------------------------------------------------- look

CSS = """
:root{--bg:#eef2f1;--panel:#fff;--panel2:#f3f6f5;--line:#dfe6e3;--line2:#cbd5d1;--fg:#0f1a1e;--fg2:#3b4a50;--muted:#677a80;
--accent:#0d9f6e;--accent2:#0aa5b8;--accent-fg:#fff;--accent-soft:rgba(13,159,110,.1);--pos:#0d9f6e;--pos-soft:rgba(13,159,110,.11);
--neg:#d6453a;--neg-soft:rgba(214,69,58,.1);--warn:#a66b00;--logbg:#0d1519;--logfg:#d3e0df;
--t-sent:#0aa5b8;--t-counter:#8a63e0;--t-good:#d98a00;--t-done:#0d9f6e;--shadow:0 1px 2px rgba(15,26,30,.05),0 4px 18px rgba(15,26,30,.05);
--ui:"Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;--head:"Segoe UI Variable Display","Segoe UI",system-ui,sans-serif;
--mono:"Cascadia Mono","Cascadia Code",Consolas,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#0a0f17;--panel:#111824;--panel2:#18212f;--line:#212c3b;--line2:#2e3b4e;
--fg:#ecf2f6;--fg2:#b9c5d0;--muted:#8193a3;--accent:#3ee6a8;--accent2:#38c8f0;--accent-fg:#04140e;--accent-soft:rgba(62,230,168,.11);
--pos:#3ee6a8;--pos-soft:rgba(62,230,168,.12);--neg:#ff6b78;--neg-soft:rgba(255,107,120,.12);--warn:#ffc14d;
--logbg:#070b11;--logfg:#c9d6e0;--t-sent:#38c8f0;--t-counter:#b08cff;--t-good:#ffc14d;--t-done:#3ee6a8;--shadow:0 6px 24px rgba(0,0,0,.25)}}
*{box-sizing:border-box}html,body{margin:0}
body{background:var(--bg);color:var(--fg);font:15px/1.55 var(--ui);-webkit-font-smoothing:antialiased}
body::before{content:"";position:fixed;inset:-20vh -10vw auto auto;width:60vw;height:60vh;pointer-events:none;z-index:-1;
background:radial-gradient(closest-side,color-mix(in srgb,var(--accent) 9%,transparent),transparent)}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
::selection{background:var(--accent);color:var(--accent-fg)}
/* top bar */
.topbar{position:sticky;top:0;z-index:10;display:flex;align-items:center;gap:18px;padding:12px 28px;
background:color-mix(in srgb,var(--panel) 82%,transparent);backdrop-filter:blur(14px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:11px;font:700 19px/1 var(--head);white-space:nowrap}
.brand .ver{font:500 12px/1 var(--ui);color:var(--muted);padding:3px 7px;border:1px solid var(--line);border-radius:999px}
.logo{width:36px;height:36px;border-radius:11px;background:linear-gradient(135deg,var(--accent),var(--accent2));color:var(--accent-fg);display:grid;place-items:center;flex:none;box-shadow:0 4px 14px color-mix(in srgb,var(--accent) 30%,transparent)}
.tabs-main{display:flex;gap:4px;padding:5px;margin:0 auto;background:var(--panel2);border:1px solid var(--line);border-radius:999px}
.tabs-main a{display:flex;align-items:center;gap:9px;padding:9px 18px;border-radius:999px;color:var(--fg2);font-weight:600;font-size:15px;white-space:nowrap}
.tabs-main a:hover{color:var(--fg);text-decoration:none;background:color-mix(in srgb,var(--panel) 60%,transparent)}
.tabs-main a.on{background:var(--panel);color:var(--fg);box-shadow:0 1px 3px rgba(0,0,0,.12),inset 0 -2px 0 var(--accent)}
.tabs-main svg{width:18px;height:18px}.tabs-main a.on svg{color:var(--accent)}
.run{display:flex;align-items:center;gap:10px;white-space:nowrap}
main{max-width:1240px;margin:0 auto;padding:30px 28px 70px}
.grid2>*,.tiles>*{min-width:0}
h1{font:700 32px/1.15 var(--head);margin:0;letter-spacing:-.015em}
.head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.sub{color:var(--muted);margin:6px 0 24px;font-size:15.5px}
/* surfaces */
.panel{background:var(--panel);border:1px solid var(--line);border-radius:18px;box-shadow:var(--shadow);padding:22px 24px;margin-bottom:20px}
.panel h2{font:700 18px/1.3 var(--head);margin:0 0 16px;display:flex;align-items:center;justify-content:space-between;gap:8px}
.panel h2 small{color:var(--muted);font:500 13.5px/1 var(--ui)}
.grid2{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:20px}.grid2>.panel{margin:0}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin-bottom:20px}
.tile{position:relative;overflow:hidden;background:var(--panel);border:1px solid var(--line);border-radius:18px;box-shadow:var(--shadow);padding:18px 20px 20px}
.tile::after{content:"";position:absolute;right:-30px;top:-30px;width:110px;height:110px;border-radius:50%;background:var(--c,var(--accent));opacity:.09;pointer-events:none}
.tile .lbl{display:flex;align-items:center;gap:8px;color:var(--fg2);font-size:14.5px;font-weight:600}
.tile .lbl::before{content:"";width:10px;height:10px;border-radius:3px;background:var(--c,var(--accent))}
.tile .tsel{position:relative;z-index:1;margin-left:auto;width:auto;padding:4px 26px 4px 10px;font-size:12.5px;font-weight:600;border-radius:999px;background:var(--panel2);color:var(--fg2);cursor:pointer}
.tile .pv[hidden]{display:none}
.tile .val{font:700 34px/1.15 var(--head);font-variant-numeric:tabular-nums;margin-top:8px;letter-spacing:-.01em}
.tile .ctx{color:var(--muted);font-size:13.5px;margin-top:2px}
.dot{width:9px;height:9px;border-radius:50%;display:inline-block;flex:none}
/* controls */
button,.btn{appearance:none;border:1px solid transparent;border-radius:12px;padding:11px 18px;font:600 14.5px/1 var(--ui);cursor:pointer;
background:linear-gradient(135deg,var(--accent),var(--accent2));color:var(--accent-fg);display:inline-flex;align-items:center;gap:8px;justify-content:center;transition:filter .12s,transform .12s}
button:hover{filter:brightness(1.07)}button:active{transform:translateY(1px)}
button.ghost{background:var(--panel);color:var(--fg);border-color:var(--line2)}button.ghost:hover{background:var(--panel2);filter:none}
button.danger{background:var(--neg);color:#fff}button.wide{width:100%}button.sm{padding:8px 13px;font-size:13.5px;border-radius:10px}
form.inline{display:inline}
.btn:hover{filter:brightness(1.07);text-decoration:none}
.relpop{position:fixed;inset:0;z-index:50;display:grid;place-items:center;padding:20px;background:rgba(5,10,16,.55)}
.relpop .panel{width:min(520px,100%);margin:0}
.pill{display:inline-flex;align-items:center;gap:7px;font-size:13.5px;font-weight:600;padding:6px 12px;border-radius:999px;background:var(--panel2);color:var(--fg2);border:1px solid var(--line)}
.pill.live{color:var(--pos);background:var(--pos-soft);border-color:transparent}.pill.live .dot{background:var(--pos);box-shadow:0 0 0 4px var(--pos-soft);animation:pulse 1.6s infinite}
.pill.off .dot{background:var(--muted)}
.pill.bad{color:var(--neg);background:var(--neg-soft);border-color:transparent}.pill.bad .dot{background:var(--neg)}@keyframes pulse{50%{opacity:.45}}
.flash{background:var(--panel);border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:14px;padding:13px 18px;margin-bottom:20px;box-shadow:var(--shadow)}
.muted{color:var(--muted)}.pos{color:var(--pos)}.neg{color:var(--neg)}
input[type=text],input[type=password],input:not([type]),select,textarea{font:15px/1.4 var(--ui);color:var(--fg);background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:11px 14px;width:100%;outline:none;transition:border-color .12s,box-shadow .12s,background .12s}
input[inputmode=decimal]{font-variant-numeric:tabular-nums}
input:hover,select:hover,textarea:hover{border-color:var(--line2)}
input:focus,select:focus,textarea:focus{border-color:var(--accent);background:var(--panel);box-shadow:0 0 0 4px var(--accent-soft)}
.switch{position:relative;width:48px;height:28px;flex:none}.switch input{opacity:0;width:0;height:0;position:absolute}
.switch span{position:absolute;inset:0;border-radius:99px;background:var(--line2);transition:.18s;cursor:pointer}
.switch span:before{content:"";position:absolute;width:22px;height:22px;left:3px;top:3px;border-radius:50%;background:#fff;transition:.18s;box-shadow:0 2px 4px rgba(0,0,0,.25)}
.switch input:checked+span{background:linear-gradient(135deg,var(--accent),var(--accent2))}.switch input:checked+span:before{transform:translateX(20px)}
.switch input:focus-visible+span{box-shadow:0 0 0 4px var(--accent-soft)}
details.other summary{cursor:pointer;color:var(--fg2);font-weight:600;list-style:none}details.other summary::before{content:"+ ";color:var(--accent)}details.other[open] summary::before{content:"− "}
.hidden{display:none!important}
.empty{color:var(--muted);text-align:center;padding:30px 10px}
.spinner{width:17px;height:17px;border-radius:50%;border:2px solid var(--line);border-top-color:var(--accent);animation:spin .8s linear infinite;flex:none}
@keyframes spin{to{transform:rotate(360deg)}}
/* accounts */
.acct{display:flex;gap:14px;padding:14px 0;border-top:1px solid var(--line)}.acct:first-of-type{border-top:0;padding-top:0}
.acct .st{overflow-wrap:anywhere;font-size:14px;color:var(--fg2);margin-top:3px}.acct .st b{color:var(--muted);font-weight:600}
.avatar{width:46px;height:46px;border-radius:14px;background:var(--panel2);border:1px solid var(--line);flex:none;object-fit:cover}
.acct .nm{font:700 16.5px/1.3 var(--head);display:flex;gap:9px;align-items:center}
.bar{height:7px;border-radius:99px;background:var(--panel2);overflow:hidden;margin-top:10px}.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--accent),var(--accent2));border-radius:99px}
.twostep{flex-basis:100%;display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding-left:60px;font-size:14px}
.twostep form.secret{display:flex;gap:8px;flex:1;min-width:260px}.twostep form.secret input{flex:1;padding:8px 12px}
.prompt{border:1px solid var(--accent);background:var(--accent-soft);border-radius:16px;padding:16px 20px;margin-bottom:20px}
.prompt form{display:flex;gap:10px;margin-top:10px;max-width:380px}.prompt input{font:600 20px/1 var(--mono);letter-spacing:.3em;text-align:center}
/* log + activity */
#log{height:310px;overflow:auto;background:var(--logbg);color:var(--logfg);border-radius:14px;padding:12px 14px;font:13px/1.6 var(--mono);white-space:pre-wrap;word-break:break-word}
#log .t{color:#6f8495}#log .ok{color:#3ee6a8}#log .w{color:#ffc14d}#log .e{color:#ff8a94}
.feed{display:flex;flex-direction:column;gap:12px}
.trade{border:1px solid var(--line);border-radius:16px;background:var(--panel2);overflow:hidden}
.trade-head{display:flex;align-items:center;gap:11px;padding:12px 16px;flex-wrap:wrap}
.trade-head .who{font-weight:700;color:var(--fg)}.trade-head .who:hover{color:var(--accent);text-decoration:none}.trade-head .when{color:var(--muted);font-size:13.5px}
.gain{margin-left:auto;font-weight:700;font-size:13.5px;padding:5px 12px;border-radius:999px;font-variant-numeric:tabular-nums}
.gain.up{color:var(--pos);background:var(--pos-soft)}.gain.down{color:var(--neg);background:var(--neg-soft)}.gain.na{color:var(--muted);background:var(--panel)}
.tag{font-size:12.5px;font-weight:700;padding:5px 11px;border-radius:999px;color:var(--c);background:color-mix(in srgb,var(--c) 15%,transparent)}
.tag.sent,.tag.sandbox{--c:var(--t-sent)}.tag.counter{--c:var(--t-counter)}.tag.good_inbound{--c:var(--t-good)}.tag.completed,.tag.auto_accept{--c:var(--t-done)}.tag.cancelled,.tag.declined{--c:var(--muted)}
.trade-body{display:grid;grid-template-columns:minmax(0,1fr) 34px minmax(0,1fr);gap:10px;padding:4px 16px 15px;align-items:start}
.note{margin:0 16px 14px;padding:9px 13px;border-radius:12px;font-size:13.5px;color:var(--warn);background:color-mix(in srgb,var(--warn) 11%,transparent)}
.arrow{align-self:center;justify-self:center;display:grid;place-items:center;width:30px;height:30px;border-radius:50%;background:var(--panel);border:1px solid var(--line);color:var(--accent);font-size:16px}
.side-lbl{font-size:13.5px;color:var(--muted);margin-bottom:8px}.side-lbl b{color:var(--fg);font-variant-numeric:tabular-nums}
.items{display:flex;flex-wrap:wrap;gap:8px}
.item{display:flex;align-items:center;gap:9px;background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:5px 12px 5px 5px;max-width:100%}
.item img,.item .ph{width:38px;height:38px;border-radius:10px;flex:none;background:var(--panel2)}
.item .in{min-width:0}.item .n{font-size:13.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:190px}
.item .v{font-size:12.5px;color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
.cur{width:14px;height:14px;vertical-align:-2.5px;margin-right:3px}.head button{white-space:nowrap}
.item .v span+span,.side-lbl span{margin-left:9px}
/* stats */
.ranges{display:inline-flex;gap:4px;padding:5px;background:var(--panel2);border:1px solid var(--line);border-radius:999px;margin-bottom:20px}
.ranges a{padding:8px 18px;border-radius:999px;font-weight:600;font-size:14px;color:var(--fg2)}.ranges a:hover{text-decoration:none;color:var(--fg)}
.ranges a.on{background:var(--panel);color:var(--fg);box-shadow:0 1px 3px rgba(0,0,0,.12),inset 0 -2px 0 var(--accent)}
.chart{position:relative}.chart svg{display:block;width:100%;height:auto;overflow:visible}
.chart .grid line{stroke:var(--line);stroke-width:1}.chart .axis text{fill:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}
.chart .zero{stroke:var(--line2);stroke-width:1;stroke-dasharray:4 4}
.chart .line{fill:none;stroke:var(--accent);stroke-width:2.5;stroke-linejoin:round;stroke-linecap:round}
.chart .area{fill:var(--accent);opacity:.12}.chart .col{fill:var(--accent2)}.chart .col:hover{fill:var(--accent)}
.chart .cross{stroke:var(--muted);stroke-width:1;display:none}.chart .mark{fill:var(--accent);stroke:var(--panel);stroke-width:2;display:none}
.chart .ctip{position:absolute;pointer-events:none;background:var(--fg);color:var(--bg);font-size:13px;line-height:1.45;padding:8px 12px;border-radius:12px;white-space:nowrap;display:none;transform:translate(-50%,-115%);box-shadow:0 8px 22px rgba(0,0,0,.25)}
table.list{width:100%;border-collapse:collapse;font-size:14px}
table.list th{text-align:left;color:var(--muted);font-weight:600;font-size:13px;padding:0 12px 10px}
table.list td{padding:12px;border-top:1px solid var(--line);vertical-align:top}table.list tr:hover td{background:var(--panel2)}
table.list td.num{text-align:right;font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}table.list th.num{text-align:right}
.cv{font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
.cvadd{display:flex;gap:10px;flex-wrap:wrap;margin-top:16px}.cvadd input{flex:1;min-width:190px}
/* trade ad builder */
.adb{display:flex;flex-direction:column;gap:16px}
.ad-sides{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.ad-side{border:1px solid var(--line);border-radius:16px;padding:14px;background:var(--panel2);cursor:pointer;transition:border-color .15s,box-shadow .15s}
.ad-side.on{border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft)}
.ad-side h4{display:flex;align-items:center;gap:8px;margin:0 0 10px;font:700 16px/1.2 var(--head)}
.ad-side h4 .pill{margin-left:auto}
.ad-slots{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.ad-slot{position:relative;aspect-ratio:1/1.1;border-radius:12px;background:var(--panel);border:1px solid var(--line);display:flex;flex-direction:column;
align-items:center;justify-content:center;gap:3px;padding:6px;text-align:center;min-width:0}
.ad-slot.empty{border-style:dashed;color:var(--muted);font-size:22px;box-shadow:none;cursor:pointer;background:transparent}
.ad-slot img{width:56%;aspect-ratio:1;object-fit:contain}
.ad-slot b{font-size:12px;line-height:1.2;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ad-slot span{font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.ad-slot .x{position:absolute;top:4px;right:4px;width:22px;height:22px;padding:0;border-radius:50%;font-size:12px;background:var(--neg);color:#fff;opacity:0;transition:opacity .12s}
.ad-slot:hover .x,.ad-slot .x:focus{opacity:1}
.ad-slot.tag{background:color-mix(in srgb,var(--c) 14%,var(--panel));border-color:color-mix(in srgb,var(--c) 45%,transparent)}
.ad-slot.tag .ti{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;background:var(--c);color:#04140e;font:800 15px/1 var(--head)}
.ad-tot{display:flex;justify-content:space-between;margin-top:10px;font-size:13px;color:var(--muted)}.ad-tot b{color:var(--fg)}
.ad-hint{font-size:12.5px;color:var(--muted);margin-top:6px}
.ad-pick{border:1px solid var(--line);border-radius:16px;overflow:hidden}
.ad-bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:12px;border-bottom:1px solid var(--line);background:var(--panel2)}
.ad-tabs{display:inline-flex;gap:4px;padding:4px;background:var(--panel);border:1px solid var(--line);border-radius:999px}
.ad-tabs button{background:none;color:var(--fg2);border:0;padding:7px 14px;border-radius:999px;font-size:13.5px}
.ad-tabs button.on{background:var(--panel2);color:var(--fg);box-shadow:inset 0 -2px 0 var(--accent)}
.ad-bar input.ad-q{flex:1;min-width:200px}.ad-bar select{width:auto}
.ad-bar label{display:flex;align-items:center;gap:7px;font-size:13.5px;color:var(--fg2);white-space:nowrap}
.ad-tags{display:flex;flex-wrap:wrap;gap:6px;align-items:center;padding:10px 12px;border-bottom:1px solid var(--line)}
.ad-tags>span{font-size:13px;color:var(--muted);margin-right:4px}
.ad-tags button{padding:6px 11px 6px 6px;font-size:13px;border-radius:999px;background:var(--panel2);color:var(--fg);border:1px solid var(--line);gap:7px}
.ad-tags button i{width:20px;height:20px;border-radius:7px;display:grid;place-items:center;background:var(--c);color:#04140e;font:800 11px/1 var(--head);font-style:normal}
.ad-tags button.auto{--c:#3ee6a8;border:2px solid var(--c);box-shadow:0 0 0 3px color-mix(in srgb,var(--c) 22%,transparent);font-weight:700}
.ad-slot.auto{--c:#3ee6a8;border:2px solid var(--c)}
.ad-tags button.on{border-color:var(--c);background:color-mix(in srgb,var(--c) 16%,var(--panel2))}
.ad-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(122px,1fr));gap:10px;padding:12px;max-height:470px;overflow:auto}
.ad-item{position:relative;flex-direction:column;gap:4px;padding:10px 8px;border-radius:14px;background:var(--panel2);color:var(--fg);border:1px solid var(--line);
font-weight:500;text-align:center;align-items:center;min-width:0}
.ad-item:hover{border-color:var(--accent);filter:none}
.ad-item.on{border-color:var(--accent);background:var(--accent-soft)}
.ad-item.on::after{content:"✓";position:absolute;top:6px;right:8px;color:var(--accent);font-weight:800}
.ad-item img,.ad-item .ph{width:64px;height:64px;object-fit:contain;border-radius:10px}
.ad-item .ph{background:var(--panel)}
.ad-item b{font-size:12.5px;line-height:1.25;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ad-item span{font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums;line-height:1.3}
.ad-item em{position:absolute;top:6px;left:6px;font-style:normal;font-size:10px;font-weight:800;letter-spacing:.04em;padding:2px 6px;border-radius:6px;background:var(--warn);color:#1a1200}
.ad-item em.pj{background:var(--neg);color:#fff}
.ad-msg{padding:22px;text-align:center;color:var(--muted);grid-column:1/-1}
@media (max-width:900px){.ad-sides{grid-template-columns:1fr}}
/* settings: chip tabs across the top, then the page */
.settings{display:block}
.snav{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:16px}
.snav button[data-p]{gap:9px;background:var(--panel);color:var(--fg2);border:1px solid var(--line);border-radius:999px;padding:9px 16px;font:600 14.5px/1.2 var(--ui)}
.snav button[data-p]:hover{color:var(--fg);border-color:var(--line2);filter:none}
.snav button[data-p].on{color:var(--fg);border-color:transparent;background:var(--panel);box-shadow:0 0 0 2px var(--accent)}
.navfoot{margin-left:auto}
.search{width:100%;margin-bottom:18px}
.spage{display:none}.spage.on{display:block}
.settings.searching #sform .spage{display:block}.settings.searching .spage[data-p=custom],.settings.searching .spage[data-p=backup],.settings.searching .intro{display:none}
.intro{display:flex;gap:12px;align-items:flex-start;background:var(--accent-soft);border-radius:16px;padding:14px 18px;margin-bottom:18px;color:var(--fg2)}
.intro::before{content:"i";flex:none;display:grid;place-items:center;width:22px;height:22px;border-radius:50%;background:var(--accent);color:var(--accent-fg);font:700 13px/1 var(--head);margin-top:1px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:18px;box-shadow:var(--shadow);margin-bottom:18px}
.card h3{display:flex;align-items:center;gap:10px;font:700 18px/1.3 var(--head);margin:0;padding:20px 24px 4px}
.card h3::before{content:"";width:4px;height:18px;border-radius:2px;background:linear-gradient(var(--accent),var(--accent2))}
.card.warn{border-color:var(--warn);background:color-mix(in srgb,var(--warn) 8%,var(--panel))}.card.warn h3::before{background:var(--warn)}
.card.warn .note{margin:12px 24px 0;font-weight:600}
.fgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px 26px;padding:14px 24px 24px}
.field{display:flex;flex-direction:column;gap:7px;min-width:0}.field.wide{grid-column:1/-1}
.field .lbl{display:flex;align-items:center;gap:7px;font-weight:600;font-size:14.5px}
.field.sw{flex-direction:row;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border:1px solid var(--line);border-radius:14px;background:var(--panel2);align-self:end}
.tip{position:relative;display:inline-grid;place-items:center;width:18px;height:18px;border-radius:50%;background:var(--panel2);border:1px solid var(--line2);color:var(--muted);font-size:11.5px;font-weight:700;cursor:help;flex:none;outline:none}
.tip:hover,.tip:focus{color:var(--accent-fg);background:var(--accent);border-color:var(--accent)}
.tip:hover::after,.tip:focus::after{content:attr(data-tip);position:absolute;left:-10px;bottom:calc(100% + 9px);width:max-content;max-width:340px;background:var(--fg);color:var(--bg);font-weight:500;font-size:13.5px;line-height:1.5;padding:10px 14px;border-radius:12px;box-shadow:0 10px 26px rgba(0,0,0,.28);z-index:20;white-space:normal}
.tiertable{width:100%;border-collapse:separate;border-spacing:0 8px;transition:opacity .15s}.tiertable.off{opacity:.4}
.tiertable th{font-size:13px;font-weight:600;color:var(--muted);text-align:left;padding:0 6px 2px}
.tiertable td{padding:0 6px}.tiertable td.tn{color:var(--fg2);font-weight:700;font-size:14px;white-space:nowrap;width:1%}
.savebar{position:sticky;bottom:18px;z-index:5;display:flex;gap:14px;align-items:center;background:color-mix(in srgb,var(--panel) 88%,transparent);backdrop-filter:blur(12px);border:1px solid var(--line2);border-radius:18px;padding:11px 14px;box-shadow:0 12px 34px rgba(0,0,0,.22)}
.savebar .state{color:var(--muted);font-size:14px}.savebar .state::before{content:"No unsaved changes"}
.savebar.dirty{border-color:var(--accent)}.savebar.dirty .state{color:var(--accent);font-weight:600}.savebar.dirty .state::before{content:"You have unsaved changes"}
.settings[data-p=custom] .savebar,.settings[data-p=backup] .savebar{display:none}
@media (max-width:1100px){.topbar{flex-wrap:wrap}.tabs-main{order:3;width:100%;margin:0;overflow-x:auto}.run{margin-left:auto}}
@media (max-width:980px){.tiles{grid-template-columns:repeat(2,minmax(0,1fr))}.grid2{grid-template-columns:1fr}}
@media (max-width:720px){.topbar{padding:10px 16px}.brand .ver,.run .pill{display:none}.twostep{padding-left:0}.trade-head .gain{margin-left:0}
main{padding:18px 16px 50px}.trade-body{grid-template-columns:1fr}.arrow{transform:rotate(90deg)}.fgrid{grid-template-columns:1fr}}
"""

ICONS = {
    "/": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></svg>',
    "/settings": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg>',
    "/stats": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></svg>',
    "/sandbox": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3h6M10 3v6L4.5 18.5A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.5-2.5L14 9V3M7.5 14h9"/></svg>',
    "/accounts": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-6 8-6s8 2 8 6"/></svg>',
}
LOGO = ('<svg width="24" height="24" viewBox="12 11 40 42" aria-hidden="true"><g fill="none" stroke="currentColor" '
        'stroke-width="7" stroke-linecap="round" stroke-linejoin="round"><path d="M21 48V16h12a9 9 0 0 1 0 18H21"/>'
        '<path d="M30 34l10 10"/></g><path d="M47 51l-10.7-1.4 9.3-9.3z" fill="currentColor"/></svg>')
# browser-tab icon when the UI is opened in a browser instead of the app window
FAVICON = ("data:image/svg+xml," + quote('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient '
           'id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#3ee6a8"/><stop offset="1" stop-color="#38c8f0"/>'
           '</linearGradient></defs><rect width="64" height="64" rx="14" fill="url(#g)"/><g fill="none" stroke="#04140e" '
           'stroke-width="7" stroke-linecap="round" stroke-linejoin="round"><path d="M21 48V16h12a9 9 0 0 1 0 18H21"/>'
           '<path d="M30 34l10 10"/></g><path d="M47 51l-10.7-1.4 9.3-9.3z" fill="#04140e"/></svg>'))

TYPE_LABEL = {"sent": "Sent", "sandbox": "Would send", "counter": "Countered", "good_inbound": "Good inbound", "completed": "Accepted",
              "cancelled": "Cancelled", "auto_accept": "Auto-accepted", "declined": "Declined"}
def e(x):
    return html.escape(str(x), quote=True)


def page(title, active, body, msg=""):
    nav = "".join(f'<a href="{href}" class="{"on" if href == active else ""}">{ICONS[href]}{name}</a>'
                  for href, name in (("/", "Dashboard"), ("/stats", "Stats"), ("/settings", "Settings"),
                                     ("/sandbox", "Sandbox"), ("/accounts", "Accounts")))
    running = bot.running
    pill = (f'<span class="pill live"><span class="dot"></span>{"Sandbox run" if bot.sandbox else "Running"}</span>' if running
            else '<span class="pill off"><span class="dot"></span>Stopped</span>')
    back = {"back": active or "/"}
    control = (post_form("/bot/stop", "Stop bot", "danger", back) if running
               else post_form("/bot/start", "Start trading", "", {**back, "mode": "trade"})
               + post_form("/bot/start", "Background only", "ghost", {**back, "mode": "inbound"},
                           title="Only alerts, counters and the outbound canceller. No new trades are sent."))
    flash = f'<div class="flash">{e(msg)}</div>' if msg else ""
    quit_button = post_form("/quit", "Quit", "ghost sm", confirm="Quit RoliTrade? Any running accounts stop.",
                            title="Stops RoliTrade (closing this tab doesn't)") if in_browser else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>RoliTrade · {e(title)}</title><link rel="icon" href="{FAVICON}"><style>{CSS}{tour.CSS}</style>{tour.HEAD}</head><body>'
            f'<header class="topbar"><div class="brand"><div class="logo">{LOGO}</div>RoliTrade'
            f'<span class="ver">v{config.VERSION}</span></div><nav class="tabs-main">{nav}</nav>'
            f'<div class="run">{pill}{control}{quit_button}<button class="ghost helpbtn" id="tour-help" title="Show me around">?</button></div></header>'
            f'<main>{flash}{body}</main>{tour.html(TOKEN, ui_state.data)}{presence_popup(active or "/") or release_popup()}</body></html>')


def presence_popup(back):
    """Asks once whether to show RoliTrade on your Discord profile (it's off until you say yes). Comes up after the
    first-run tour, and for people updating from a RoliTrade that didn't have it; there's no way past it but an answer."""
    if (not presence.CLIENT_ID or ui_state.data.get("presence_asked") or not ui_state.data.get("tour_done")
            or config.Settings().broken):  # answering saves the settings, which would replace an unreadable file
        return ""
    return f"""<div class="relpop" role="dialog" aria-modal="true" aria-labelledby="prespop-h"><div class="panel">
<h3 id="prespop-h" style="margin-top:0">Enable Discord Rich Presence?</h3>
<p style="margin:0">While RoliTrade is open, your Discord profile shows that you're using it, what the bot is doing in a
few words (looking for traders, sending trades, checking inbounds or idle) and how many trades it sent in the last 24
hours.</p>
<p class="muted" style="margin:10px 0 0">Never your Roblox account, your items or values, or who you trade with. It needs
the Discord app running on this PC, and you can change your mind any time under Settings → Discord.</p>
<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
{post_form("/presence/choice", "Disable", "ghost", {"back": back, "on": "0"})}
{post_form("/presence/choice", "Enable", "", {"back": back, "on": "1"})}</div></div></div>"""


def release_popup():
    """A popup saying a newer RoliTrade is out on GitHub, shown once per version (not over the first-run tour).
    Closing it, or opening the download page, remembers that version; the Dashboard notice stays until you update."""
    rel = releases.latest
    if not rel or ui_state.data.get("release_seen") == rel["version"] or not ui_state.data.get("tour_done"):
        return ""
    notes = (f'<div class="muted" style="margin:10px 0 0;white-space:pre-line;max-height:220px;overflow:auto">'
             f'{e(rel["notes"])}</div>') if rel["notes"] else ""
    # JSON inside <script>: HTML escapes would not be decoded there, so only "<" is escaped (no "</script>" break-out)
    seen = json.dumps({"t": TOKEN, "release_seen": rel["version"]}).replace("<", "\\u003c")
    return f"""<div class="relpop" id="relpop" role="dialog" aria-modal="true" aria-labelledby="relpop-h"><div class="panel">
<h3 id="relpop-h" style="margin-top:0">RoliTrade {e(rel["version"])} is out</h3>
<p style="margin:0">You have {e(config.VERSION)}. Download the new RoliTrade.exe from GitHub, close RoliTrade, and replace
the old exe with it. Your settings, accounts and history stay.</p>{notes}
<div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
<button type="button" class="ghost" data-close>Not now</button>
<a class="btn" href="{e(rel["url"])}" target="_blank" rel="noopener" data-close>Open the download page</a></div></div></div>
<script>(()=>{{const p=document.getElementById('relpop'),seen={seen};
const close=()=>{{p.remove();fetch('/ui/state',{{method:'POST',body:new URLSearchParams(seen)}});}};
p.querySelectorAll('[data-close]').forEach(b=>b.addEventListener('click',close));
document.addEventListener('keydown',ev=>{{if(ev.key==='Escape'&&p.isConnected)close();}});
p.querySelector('[data-close]').focus();}})();</script>"""


def post_form(action, label, cls="", fields=None, confirm=None, title=None):
    hidden = "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in (fields or {}).items())
    onsubmit = f' onsubmit="return confirm({e(json.dumps(confirm))})"' if confirm else ""
    tip = f' title="{e(title)}"' if title else ""
    return (f'<form class="inline" method="post" action="{action}"{onsubmit}><input type="hidden" name="t" value="{TOKEN}">'
            f'{hidden}<button class="{cls}"{tip}>{e(label)}</button></form>')


# ---------------------------------------------------------------- thumbnails

_thumbs, _thumbs_lock = {}, threading.Lock()


def thumbs(asset_ids=(), user_ids=()):
    """{('asset'|'user', id): url or None}, fetching ones not cached (misses are retried after a while)."""
    now = time.time()
    with _thumbs_lock:
        want = [(k, str(i)) for k, ids in (("asset", asset_ids), ("user", user_ids)) for i in ids]
        missing = [w for w in want if w not in _thumbs or (_thumbs[w][0] is None and now - _thumbs[w][1] > THUMB_RETRY_SECONDS)]
    if missing:
        found = thumbnails([i for k, i in missing if k == "asset"], [i for k, i in missing if k == "user"])
        with _thumbs_lock:
            for w in missing:
                _thumbs[w] = (found.get(w), now)
    with _thumbs_lock:
        return {w: _thumbs[w][0] for w in want}


# ---------------------------------------------------------------- dashboard pieces

def ago(ts):
    s = int(time.time() - ts)
    for n, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if s >= n:
            return f"{s // n}{unit} ago"
    return "just now"


_daily_cap = (None, 100)  # (config.cfg's modified time, the cap read from it)


def daily_cap():
    """The daily send limit from the settings. Worked out again only when config.cfg changes: the dashboard asks
    every few seconds, and building the whole rule set each time was most of that poll's work."""
    global _daily_cap
    try:
        stamp = os.stat(config.CONFIG_PATH).st_mtime_ns
    except OSError:
        stamp = 0
    if _daily_cap[0] != stamp:
        try:
            cap = engine.Rules(config.Settings()).daily_cap
        except (ValueError, KeyError):
            cap = 100
        _daily_cap = (stamp, cap)
    return _daily_cap[1]


def prompts_html():
    """A code box for every account the bot is waiting on for a Roblox 2-step code."""
    where = {"authenticator": "your authenticator app", "email": "the email Roblox just sent you",
             "sms": "the text Roblox just sent you"}
    return "".join(
        f'<div class="prompt"><b>🔐 {e(name)}: Roblox wants a 2-step code</b>'
        f'<div class="muted">Enter the code from {where.get(media, media)}. The bot is paused on this until you do. '
        f'To skip this in future, save the account\'s authenticator secret on the <a href="/accounts">Accounts</a> page.</div>'
        f'<form method="post" action="/2sv/submit"><input type="hidden" name="t" value="{TOKEN}">'
        f'<input type="hidden" name="account" value="{e(name)}"><input name="code" inputmode="numeric" '
        f'autocomplete="one-time-code" maxlength="8" placeholder="123456" aria-label="2-step code" required>'
        f'<button>Submit</button></form></div>'
        for name, media in bot.prompts.pending().items())


def update_html():
    """The Dashboard's reminder while a newer RoliTrade is out on GitHub (see release_popup)."""
    rel = releases.latest
    if not rel:
        return ""
    return (f'<div class="prompt"><b>RoliTrade {e(rel["version"])} is out</b> (you have {config.VERSION}). '
            f'<a href="{e(rel["url"])}" target="_blank" rel="noopener">Download it from GitHub</a>, close RoliTrade, '
            f'and replace RoliTrade.exe with the new one. Your settings, accounts and history stay.</div>')


def tile(label, value, context, color):
    return (f'<div class="tile" style="--c:{color}"><div class="lbl">{e(label)}</div>'
            f'<div class="val">{value}</div><div class="ctx">{e(context)}</div></div>')


PERIODS = (("1", "24 hours", DAY), ("3", "3 days", 3 * DAY), ("7", "7 days", 7 * DAY), ("30", "30 days", 30 * DAY),
           ("all", "All time", None))


def ranged_tile(key, label, color, default, values):
    """A Dashboard tile with a period dropdown. values: {period: (value html, context text)}; every period is
    rendered and the page's script shows the one picked (so the 3-second refresh keeps the choice)."""
    opts = "".join(f'<option value="{p}"{" selected" if p == default else ""}>{e(name)}</option>' for p, name, _ in PERIODS)
    vals = "".join(f'<span class="pv" data-p="{p}"{"" if p == default else " hidden"}>{v}</span>' for p, (v, _) in values.items())
    ctxs = "".join(f'<span class="pv" data-p="{p}"{"" if p == default else " hidden"}>{e(c)}</span>' for p, (_, c) in values.items())
    return (f'<div class="tile" style="--c:{color}" data-tile="{key}"><div class="lbl">{e(label)}'
            f'<select class="tsel" aria-label="{e(label)} period">{opts}</select></div>'
            f'<div class="val">{vals}</div><div class="ctx">{ctxs}</div></div>')


def tiles_html():
    """The Dashboard's headline numbers. Trades sent is always the last 24 hours (the daily cap); the others
    have a period dropdown."""
    now = time.time()
    n_acc = sum(1 for a in accounts.load() if a["enabled"]) or 1
    cap = daily_cap() * n_acc
    with bot.activity.lock:
        recs = [(r["ts"], r["type"], r.get("get_worth", 0) - r.get("give_worth", 0)) for r in bot.activity.data]
    counters, accepted, value = {}, {}, {}
    for p, name, span in PERIODS:
        since = now - span if span else 0
        got = [(t, v) for ts, t, v in recs if ts >= since]
        when = "all time" if span is None else f"last {name}"
        n = lambda typ: sum(1 for t, _ in got if t == typ)
        gained = sum(v for t, v in got if t == "completed")
        counters[p] = (f"{n('counter'):,}", when)
        accepted[p] = (f"{n('completed'):,}", f"{n('good_inbound')} good inbounds · {when}")
        value[p] = (f'<span class="{"pos" if gained >= 0 else "neg"}">{gained:+,}</span>', when)
    sent = sum(1 for ts, t, _ in recs if t == "sent" and ts >= now - DAY)
    return (tile("Trades sent", f"{sent:,}", f"{sent} of {cap} daily sends used" if cap else "last 24 hours", "var(--t-sent)")
            + ranged_tile("counters", "Counters", "var(--t-counter)", "1", counters)
            + ranged_tile("accepted", "Accepted", "var(--t-done)", "1", accepted)
            + ranged_tile("value", "Value gained", "var(--pos)", "7", value))


def accounts_html():
    accs = accounts.load()
    if not accs:
        return '<div class="empty">No accounts yet. <a href="/accounts">Add one</a> to start trading.</div>'
    th = thumbs(user_ids=[a["user_id"] for a in accs])
    cap = daily_cap()
    out = []
    for a in accs:
        st = bot.status.get(a["name"], {})
        sent = len(bot.sent_this_window(a["user_id"]))
        img = th.get(("user", str(a["user_id"])))
        avatar = f'<img class="avatar" src="{e(img)}" alt="">' if img else '<div class="avatar"></div>'
        state = "" if a["enabled"] else '<span class="pill">disabled</span>'
        bar = (f'<div class="bar" title="{sent} of {cap} sends today"><i style="width:{min(100, sent * 100 // cap)}%"></i></div>'
               if cap else "")
        out.append(f'<div class="acct">{avatar}<div style="flex:1;min-width:0"><div class="nm">{e(a["name"])}{state}'
                   f'<span class="muted" style="margin-left:auto;font-weight:500;font-size:12.5px">{sent}{f" / {cap}" if cap else ""} today</span></div>'
                   f'<div class="st"><b>Trading</b> · {e(st.get("trading", "idle"))}</div>'
                   f'<div class="st"><b>Inbounds</b> · {e(st.get("inbound", "idle"))}</div>{bar}</div></div>')
    return "".join(out)


# The marks trade cards put before a number, as trading extensions do: Rolimons' logo for value (traced from
# the logo picture, so it stays sharp at this size on any background) and a Robux hexagon, drawn here, for RAP.
ROLI = ('<svg class="cur" viewBox="0 0 386 518" aria-hidden="true">'
        '<path d="M0 0L386 183 110 315 285 516 0 380V250l138-66-89-43-49 24z" fill="#0084dd"/></svg>')
ROBUX = ('<svg class="cur" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.3l8.4 4.85v9.7L12 21.7l-8.4-4.85v-9.7z" '
         'fill="none" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round"/>'
         '<rect x="9.3" y="9.3" width="5.4" height="5.4" rx=".8" fill="currentColor"/></svg>')


def _amounts(value, rap):
    """Value and RAP side by side, each behind its mark. Whichever isn't known is left out (a RAP-only item
    shows its RAP alone); '' when neither is."""
    return ((f'<span title="Rolimons value">{ROLI}{value:,}</span>' if value is not None else "")
            + (f'<span title="RAP">{ROBUX}{rap:,}</span>' if rap is not None else ""))


def _item(x, th):
    img = th.get(("asset", x["asset_id"]))
    pic = f'<img src="{e(img)}" alt="" loading="lazy">' if img else '<div class="ph"></div>'
    val = _amounts(x.get("value"), x.get("rap")) or "no value"
    return (f'<div class="item" title="{e(x["name"])}">{pic}<div class="in"><div class="n">{e(x["name"])}</div>'
            f'<div class="v">{val}</div></div></div>')


FEED_LATEST = 50    # the Activity feed shows this many records ...
FEED_MORE_DAYS = 3  # ... or, after "Show more", everything from this many days


def activity_html(more=False):
    recs = bot.recent_activity(FEED_LATEST)
    if not recs:
        return '<div class="empty">Nothing yet. Sent trades, counters, good inbounds and accepted trades show up here.</div>'
    window = bot.recent_activity(since=time.time() - FEED_MORE_DAYS * 86400)
    toggle = ""
    if len(window) > len(recs):  # the last few days hold more than the latest FEED_LATEST
        if more:
            recs = window
            toggle = f'<button type="button" class="ghost sm" data-more="0">Show only the latest {FEED_LATEST}</button>'
        else:
            toggle = (f'<button type="button" class="ghost sm" data-more="1">Show more '
                      f'(all {len(window):,} from the last {FEED_MORE_DAYS} days)</button>')
    return _activity_items(recs) + (f'<div style="text-align:center">{toggle}</div>' if toggle else "")


def _activity_items(recs):
    th = thumbs(asset_ids={x["asset_id"] for r in recs for x in r["give"] + r["get"]})
    out = []
    for r in recs:
        g = r.get("gain_pct")
        gain = (f'<span class="gain {"up" if g >= 0 else "down"}">{e(r["kind"])} {g:+.1f}%</span>' if g is not None
                else '<span class="gain na">unvalued</span>')

        def side(label, items, worth, robux):
            rb = f" + R$ {robux:,}" if robux else ""
            chips = "".join(_item(x, th) for x in items) or '<span class="muted">nothing</span>'
            # the total the bot trades on (value, or RAP for an item with none), then the side's plain RAP
            totals = (f'<b title="Total value (RAP for items with no value)">{ROLI}{worth:,}</b>'
                      f'<span title="Total RAP">{ROBUX}{sum(x.get("rap") or 0 for x in items):,}</span>')
            return f'<div><div class="side-lbl">{label} {totals}{rb}</div><div class="items">{chips}</div></div>'

        out.append(
            f'<div class="trade"><div class="trade-head"><span class="tag {e(r["type"])}">{TYPE_LABEL.get(r["type"], r["type"])}</span>'
            f'<a class="who" href="https://www.roblox.com/users/{e(r["partner_id"])}/profile" target="_blank" rel="noopener">{e(r["partner_name"])}</a>'
            f'<span class="when">{e(r["account"])} · {ago(r["ts"])}</span>{gain}</div>'
            f'<div class="trade-body">{side("You give", r["give"], r["give_worth"], r.get("give_robux"))}<div class="arrow">→</div>'
            f'{side("You get", r["get"], r["get_worth"], r.get("get_robux"))}</div>'
            + "".join(f'<div class="note">⚠ {e(n)}</div>' for n in r.get("notes") or [])
            + (f'<div class="note">Not auto-accepted: {e(r["review"])}</div>' if r.get("review") else "") + '</div>')
    return "".join(out)


DASH_JS = """
let last=-1;const box=document.getElementById('log'),parts=['prompts','tiles','accounts','activity'],wasRunning=document.body.dataset.running;
// live log colours, as on the website: trades made in mint, skips and cancels in amber, errors in red
const LOG_OK=/\] (Sent |Countered |Posted a trade ad|Trade completed|Auto-accepted|Good inbound)/,
 LOG_WARN=/(Not asking for|Declined |Cancelled |Ignoring |Daily cap|Pausing|refused|Stopped)/;
function logLine(l){const div=document.createElement('div'),m=l.match(/^(\S+) (\S+) ([\s\S]*)$/);
 if(m){const t=document.createElement('span');t.className='t';t.textContent=m[1]+' ';div.appendChild(t);
  div.appendChild(document.createTextNode(m[2]==='INFO'?m[3]:m[2]+' '+m[3]));}else div.textContent=l;
 div.className=/ ERROR /.test(l)?'e':/ WARNING /.test(l)||LOG_WARN.test(l)?'w':LOG_OK.test(l)?'ok':'';return div;}
let more=0;
async function poll(){try{const r=await fetch('/api/state?since='+last+'&more='+more);const d=await r.json();
 if(String(d.running)!==wasRunning){location.reload();return;}
 for(const p of parts){const el=document.getElementById(p);if(el.dataset.h!==d[p]){el.innerHTML=d[p];el.dataset.h=d[p];if(p==='tiles')applyTiles();}}
 const stick=box.scrollTop+box.clientHeight>=box.scrollHeight-20;
 for(const [i,l] of d.lines){last=i;box.appendChild(logLine(l));}
 if(stick)box.scrollTop=box.scrollHeight;}catch(_){}setTimeout(poll,3000);}
const picked={};try{Object.assign(picked,JSON.parse(localStorage.getItem('tilePeriods')||'{}'))}catch(_){}
function applyTiles(){document.querySelectorAll('#tiles [data-tile]').forEach(t=>{const p=picked[t.dataset.tile];if(!p)return;
 const s=t.querySelector('.tsel');if(s)s.value=p;t.querySelectorAll('.pv').forEach(v=>v.hidden=v.dataset.p!==p);});}
document.getElementById('tiles').addEventListener('change',ev=>{const s=ev.target.closest('.tsel');if(!s)return;
 picked[s.closest('[data-tile]').dataset.tile]=s.value;try{localStorage.setItem('tilePeriods',JSON.stringify(picked))}catch(_){}applyTiles();});
document.getElementById('activity').addEventListener('click',async ev=>{const m=ev.target.closest('[data-more]');if(!m)return;
 more=+m.dataset.more;m.disabled=true;const el=document.getElementById('activity');
 try{const h=await (await fetch('/api/activity?more='+more)).text();el.innerHTML=h;el.dataset.h=h;}catch(_){m.disabled=false;}});
applyTiles();poll();
"""


def dashboard(msg=""):
    body = f"""
<div class="head"><div><h1>Dashboard</h1><p class="sub">Live view of every account. Updates every few seconds.</p></div>
{post_form("/open/data", "Open data folder", "ghost sm", title="Your settings, saved accounts, logs and trade history")}</div>
{update_html()}<div id="prompts">{prompts_html()}</div>
<div class="tiles" id="tiles">{tiles_html()}</div>
<div class="grid2" style="margin-bottom:18px">
 <div class="panel"><h2>Accounts <small style="display:flex;gap:12px;align-items:center">{post_form("/inbounds/recheck", "Recheck inbounds", "ghost sm", confirm="Check every open inbound again? Good ones will alert on Discord again.")}<a href="/accounts">Manage</a></small></h2><div id="accounts">{accounts_html()}</div></div>
 <div class="panel"><h2>Live log <small>logs/rolitrade.log</small></h2><div id="log"></div></div>
</div>
<div class="panel"><h2>Activity</h2><div class="feed" id="activity">{activity_html()}</div></div>
<script>document.body.dataset.running={json.dumps(str(bot.running).lower())};{DASH_JS}</script>"""
    return page("Dashboard", "/", body, msg)


# ---------------------------------------------------------------- sandbox

SANDBOX_JS = """
const live=document.getElementById('sandbox-live'),wasRunning=document.body.dataset.running;
async function poll(){try{const d=await (await fetch('/api/sandbox')).json();
 if(String(d.running)!==wasRunning){location.reload();return;}
 if(live.dataset.h!==d.html){live.innerHTML=d.html;live.dataset.h=d.html;}}catch(_){}setTimeout(poll,3000);}
poll();
"""


def sandbox_html():
    """The Sandbox page's live part: what the run is doing, its totals, and every trade it would have sent."""
    recs = list(reversed(bot.sandbox_trades))
    on = bot.running and bot.sandbox
    doing = ""
    if on:
        doing = '<div class="panel" style="margin-bottom:18px"><h2>Searching now</h2>' + "".join(
            f'<div class="acct"><div style="flex:1;min-width:0"><div class="nm">{e(name)}</div>'
            f'<div class="st">{e(st.get("trading", "starting"))}</div></div></div>'
            for name, st in bot.status.items() if name in {a["name"] for a in accounts.load() if a["enabled"]}) + '</div>'
    if not recs:
        return doing + ('<div class="panel"><div class="empty">' + (
            "Nothing found yet. Trades show up here as the run finds them." if on else
            "No sandbox run yet. Start one to see the trades your settings would send.") + '</div></div>')
    n = len(recs)
    kinds = collections.Counter(r["kind"] for r in recs)
    tiles = (tile("Would send", f"{n:,}", "trades found this run", "var(--t-sent)")
             + tile("Upgrades / downgrades", f'{kinds["upgrade"]:,} / {kinds["downgrade"]:,}', "by trade type", "var(--t-counter)")
             + tile("Average gain", f'{sum(r["gain_pct"] for r in recs) / n:+.1f}%', "across those trades", "var(--t-done)"))

    def most(side):
        top = collections.Counter(x["name"] for r in recs for x in r[side]).most_common(5)
        return ", ".join(f"{e(name)} ×{k}" for name, k in top)

    return (f'{doing}<div class="tiles" style="grid-template-columns:repeat(3,minmax(0,1fr))">{tiles}</div>'
            f'<div class="panel" style="margin-bottom:18px"><h2>Items it leaned on</h2>'
            f'<p class="muted" style="margin:0 0 6px"><b>Asked for most:</b> {most("get")}</p>'
            f'<p class="muted" style="margin:0"><b>Offered most:</b> {most("give")}</p></div>'
            f'<div class="panel"><h2>Trades it would have sent <small>newest first</small></h2>'
            f'<div class="feed">{_activity_items(recs)}</div></div>')


def sandbox_page(msg=""):
    if bot.running and bot.sandbox:
        control = post_form("/bot/stop", "Stop sandbox run", "danger", {"back": "/sandbox"})
    elif bot.running:
        control = '<span class="muted">The bot is trading for real right now. Stop it to start a sandbox run.</span>'
    else:
        control = post_form("/bot/start", "Start sandbox run", "", {"back": "/sandbox", "mode": "sandbox"})
    body = f"""
<div class="head"><div><h1>Sandbox</h1><p class="sub">A test run with your real settings and accounts. The bot searches for
trades exactly as it would for real, but sends nothing, so you can see what a setting does before it costs you a trade.</p></div>
{control}</div>
<div class="panel" style="margin-bottom:18px"><p class="muted" style="margin:0">During a sandbox run nothing is sent, countered,
accepted, declined or cancelled and no trade ads go up; your inbounds aren't watched until you start the bot normally. The
run uses none of your daily cap, adds nothing to your history or stats, and the traders it finds aren't marked as checked,
so a real run can still trade with them. It skips the wait between sends and stops by itself at 'max trades per run'.
Results are kept until the next sandbox run or until RoliTrade closes.</p></div>
<div id="sandbox-live">{sandbox_html()}</div>
<script>document.body.dataset.running={json.dumps(str(bot.running).lower())};{SANDBOX_JS}</script>"""
    return page("Sandbox", "/sandbox", body, msg)


# ---------------------------------------------------------------- stats

RANGES = (("1d", "24 hours", DAY), ("7d", "7 days", 7 * DAY), ("30d", "30 days", 30 * DAY), ("all", "All time", None))

CHART_JS = """
document.querySelectorAll('.chart[data-pts]').forEach(ch=>{const pts=JSON.parse(ch.dataset.pts),svg=ch.querySelector('svg'),
 cross=svg.querySelector('.cross'),mark=svg.querySelector('.mark'),tip=ch.querySelector('.ctip'),W=+svg.dataset.w;
 svg.addEventListener('mousemove',ev=>{const r=svg.getBoundingClientRect(),x=(ev.clientX-r.left)*W/r.width;
  let best=pts[0];for(const p of pts)if(Math.abs(p[0]-x)<Math.abs(best[0]-x))best=p;
  cross.setAttribute('x1',best[0]);cross.setAttribute('x2',best[0]);cross.style.display='block';
  mark.setAttribute('cx',best[0]);mark.setAttribute('cy',best[1]);mark.style.display='block';
  tip.innerHTML=best[2];tip.style.left=(best[0]*r.width/W)+'px';tip.style.top=(best[1]*r.height/+svg.dataset.h)+'px';tip.style.display='block';});
 svg.addEventListener('mouseleave',()=>{cross.style.display=mark.style.display=tip.style.display='none';});});
"""


def short(n):
    """12345 -> '12.3k'."""
    a = abs(n)
    for div, suffix in ((1_000_000, "m"), (1_000, "k")):
        if a >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + suffix
    return f"{n:,.0f}"


def _ticks(lo, hi, n=4):
    """About n round gridline values covering lo..hi."""
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 1
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = (lo // step) * step
    return [start + i * step for i in range(int((hi - start) / step) + 2)]


def _profit_chart(trades):
    """Cumulative value gained from completed trades, as a line with a hover readout."""
    if len(trades) < 2:
        return '<div class="empty">The profit line appears once you have two or more completed trades in this period.</div>'
    W, H, L, R, T, B = 760, 240, 56, 12, 12, 26
    total, pts = 0, []
    for r in trades:
        total += r["get_worth"] - r["give_worth"]
        pts.append((r["ts"], total, r))
    t0, t1 = pts[0][0], pts[-1][0]
    ticks = _ticks(min(0, *(v for _, v, _ in pts)), max(0, *(v for _, v, _ in pts)))
    lo, hi = ticks[0], ticks[-1]
    x = lambda t: L + (W - L - R) * ((t - t0) / (t1 - t0) if t1 > t0 else 0.5)
    y = lambda v: T + (H - T - B) * (1 - (v - lo) / (hi - lo))
    grid = "".join(f'<line x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>' for v in ticks)
    ylab = "".join(f'<text x="{L - 8}" y="{y(v) + 4:.1f}" text-anchor="end">{short(v)}</text>' for v in ticks)
    xlab = "".join(f'<text x="{x(t):.1f}" y="{H - 6}" text-anchor="{a}">{time.strftime("%d %b", time.localtime(t))}</text>'
                   for t, a in ((t0, "start"), ((t0 + t1) / 2, "middle"), (t1, "end")))
    line = " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v, _ in pts)
    area = f"{x(t0):.1f},{y(0):.1f} {line} {x(t1):.1f},{y(0):.1f}"
    hover = [[round(x(t), 1), round(y(v), 1),
              f'<b>{"+" if v >= 0 else ""}{v:,}</b> total<br>{e(r["partner_name"])}: '
              f'{"+" if r["get_worth"] >= r["give_worth"] else ""}{r["get_worth"] - r["give_worth"]:,} · '
              f'{time.strftime("%d %b %H:%M", time.localtime(t))}'] for t, v, r in pts]
    return (f'<div class="chart" data-pts="{e(json.dumps(hover))}"><svg viewBox="0 0 {W} {H}" data-w="{W}" data-h="{H}" '
            f'role="img" aria-label="Value gained from completed trades over time, ending at {total:+,}">'
            f'<g class="grid">{grid}</g><g class="axis">{ylab}{xlab}</g><line class="zero" x1="{L}" x2="{W - R}" '
            f'y1="{y(0):.1f}" y2="{y(0):.1f}"/><polygon class="area" points="{area}"/><polyline class="line" points="{line}"/>'
            f'<line class="cross" y1="{T}" y2="{H - B}"/><circle class="mark" r="5"/></svg><div class="ctip"></div></div>')


def _sends_chart(sent, start, end):
    """Trades sent per hour (24 hours) or per day, as bars with a hover readout."""
    step = 3600 if end - start <= DAY else DAY
    first = start - start % step if step == 3600 else time.mktime(time.localtime(start)[:3] + (0, 0, 0, 0, 0, -1))
    n = max(1, int((end - first) // step) + 1)
    counts = [0] * n
    for r in sent:
        i = int((r["ts"] - first) // step)
        if 0 <= i < n:
            counts[i] += 1
    if not any(counts):
        return '<div class="empty">No trades sent in this period.</div>'
    W, H, L, R, T, B = 760, 200, 40, 12, 12, 26
    ticks = _ticks(0, max(counts))
    hi = ticks[-1]
    slot = (W - L - R) / n
    bw = max(2.0, slot - 2)
    y = lambda v: T + (H - T - B) * (1 - v / hi)
    fmt = "%H:00" if step == 3600 else "%d %b"
    bars, hover = [], []
    for i, c in enumerate(counts):
        if c:
            bx = L + i * slot + (slot - bw) / 2
            bars.append(f'<rect class="col" x="{bx:.1f}" y="{y(c):.1f}" width="{bw:.1f}" height="{y(0) - y(c):.1f}" rx="{min(4, bw / 2):.1f}"/>')
        hover.append([round(L + (i + .5) * slot, 1), round(y(c), 1),
                      f'<b>{c}</b> sent · {time.strftime(fmt, time.localtime(first + i * step))}'])
    grid = "".join(f'<line x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>' for v in ticks)
    ylab = "".join(f'<text x="{L - 8}" y="{y(v) + 4:.1f}" text-anchor="end">{v:g}</text>' for v in ticks)
    xlab = "".join(f'<text x="{L + (i + .5) * slot:.1f}" y="{H - 6}" text-anchor="{a}">'
                   f'{time.strftime(fmt, time.localtime(first + i * step))}</text>'
                   for i, a in ((0, "start"), (n // 2, "middle"), (n - 1, "end")) if n > 2 or a != "middle")
    return (f'<div class="chart" data-pts="{e(json.dumps(hover))}"><svg viewBox="0 0 {W} {H}" data-w="{W}" data-h="{H}" '
            f'role="img" aria-label="Trades sent per {"hour" if step == 3600 else "day"}">'
            f'<g class="grid">{grid}</g><g class="axis">{ylab}{xlab}</g>{"".join(bars)}'
            f'<line class="cross" y1="{T}" y2="{H - B}"/><circle class="mark" r="0"/></svg><div class="ctip"></div></div>')


def stats_page(msg="", rng="7d"):
    key, label, span = next((r for r in RANGES if r[0] == rng), RANGES[1])
    now = time.time()
    with bot.activity.lock:
        recs = list(bot.activity.data)
    start = now - span if span else (recs[0]["ts"] if recs else now - DAY)
    recs = [r for r in recs if r["ts"] >= start]
    by = {t: [r for r in recs if r["type"] == t] for t in ("sent", "counter", "completed", "cancelled")}
    done = by["completed"]
    value = sum(r["get_worth"] - r["give_worth"] for r in done)
    rap = sum(sum(x.get("rap") or 0 for x in r["get"]) - sum(x.get("rap") or 0 for x in r["give"]) for r in done)
    robux = sum((r.get("get_robux") or 0) - (r.get("give_robux") or 0) for r in done)
    made = len(by["sent"]) + len(by["counter"])
    rate = f"{len(done) / made:.1%}" if made else "–"
    tiles = (("Trades sent", f'{len(by["sent"]):,}', f'+ {len(by["counter"]):,} counters', "var(--t-sent)"),
             ("Completed", f"{len(done):,}", f"{rate} of trades sent or countered", "var(--t-done)"),
             ("Value gained", f"{value:+,}", "from completed trades, at trade-time values",
              "var(--pos)" if value >= 0 else "var(--neg)"),
             ("RAP gained", f"{rap:+,}", f"{robux:+,} Robux" if robux else "from completed trades", "var(--t-counter)"))
    tiles_html = "".join(tile(lbl, e(val), ctx, col) for lbl, val, ctx, col in tiles)
    ranges = "".join(f'<a href="/stats?range={k}" class="{"on" if k == key else ""}">{e(t)}</a>' for k, t, _ in RANGES)
    rows = "".join(
        f'<tr><td>{time.strftime("%d %b %H:%M", time.localtime(r["ts"]))}</td><td>{e(r["account"])}</td>'
        f'<td><a href="https://www.roblox.com/users/{e(r["partner_id"])}/profile" target="_blank" rel="noopener">{e(r["partner_name"])}</a></td>'
        f'<td>{e(", ".join(x["name"] for x in r["give"]))}</td><td>{e(", ".join(x["name"] for x in r["get"]))}</td>'
        f'<td class="num {"pos" if r["get_worth"] >= r["give_worth"] else "neg"}">{r["get_worth"] - r["give_worth"]:+,}</td></tr>'
        for r in reversed(done))
    table = (f'<table class="list"><thead><tr><th>When</th><th>Account</th><th>With</th><th>You gave</th><th>You got</th>'
             f'<th class="num">Value</th></tr></thead><tbody>{rows}</tbody></table>' if done
             else '<div class="empty">No completed trades in this period.</div>')
    body = f"""
<h1>Stats</h1><p class="sub">How your trading has gone, across all accounts.</p>
<nav class="ranges">{ranges}</nav>
<div class="tiles">{tiles_html}</div>
<div class="panel"><h2>Value gained <small>cumulative, last {e(label.lower()) if span else "all time"}</small></h2>{_profit_chart(done)}</div>
<div class="panel"><h2>Trades sent <small>per {"hour" if span == DAY else "day"}</small></h2>{_sends_chart(by["sent"], start, now)}</div>
<div class="panel"><h2>Completed trades <small>{len(done)}</small></h2>{table}</div>
<script>{CHART_JS}</script>"""
    return page("Stats", "/stats", body, msg)


# ---------------------------------------------------------------- settings

AD_JS = """
(()=>{const box=document.getElementById('adb');if(!box)return;
const inOffer=document.getElementById('ad-offer'),inReq=document.getElementById('ad-req'),inTags=document.getElementById('ad-tags');
const TAGS=[['any','Any','✱','#3ee6a8'],['demand','Demand','D','#ffc14d'],['rares','Rares','R','#b08cff'],['robux','Robux','$','#45d483'],
 ['upgrade','Upgrade','↑','#38c8f0'],['downgrade','Downgrade','↓','#5ab0ff'],['rap','RAP','R$','#ff9f6b'],['wishlist','Wishlist','♥','#ff7aa8'],
 ['projecteds','Projecteds','P','#ff6b78'],['adds','Adds','+','#9be36a']];
const TAG=Object.fromEntries(TAGS.map(t=>[t[0],t]));
const split=v=>v.split(',').map(x=>x.trim().toLowerCase()).filter(Boolean),AUTO='auto',real=l=>l.filter(x=>x!==AUTO);
let offer=split(inOffer.value),req=split(inReq.value),tags=split(inTags.value).filter(t=>TAG[t]);
let tab='inv',data=null,loading=false,q='',minDemand=-1,hideProj=false;const thumbs={};
const $=s=>box.querySelector(s),esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt=n=>(+n||0).toLocaleString(),worth=it=>it.value>0?it.value:it.rap;
const info=id=>(data&&data.byId[id])||{id,name:'Item '+id,value:0,rap:0,demand:-1};
const img=id=>thumbs[id]?`<img src="${esc(thumbs[id])}" alt="" loading="lazy">`:'<div class="ph"></div>';
function save(){inOffer.value=offer.join(',');inReq.value=req.join(',');inTags.value=tags.join(',');
 inOffer.dispatchEvent(new Event('change',{bubbles:true}));}
function sides(){
 const side=(list,kind)=>{const out=list.map((id,n)=>{if(id===AUTO)return `<div class="ad-slot tag auto"><div class="ti">?</div><b>Bot auto-picked item</b>
  <span>new each ad</span><button type="button" class="x" data-rm="${kind}:${n}" aria-label="Remove">✕</button></div>`;
  const it=info(id);return `<div class="ad-slot">${img(id).replace('<div class="ph"></div>','<div class="ph" style="width:56%;aspect-ratio:1"></div>')}
  <b title="${esc(it.name)}">${esc(it.name)}</b><span>${fmt(worth(it))}</span><button type="button" class="x" data-rm="${kind}:${n}" aria-label="Remove">✕</button></div>`;});
  if(kind==='req')tags.forEach(t=>out.push(`<div class="ad-slot tag" style="--c:${TAG[t][3]}"><div class="ti">${TAG[t][2]}</div><b>${TAG[t][1]}</b>
   <button type="button" class="x" data-rm="tag:${t}" aria-label="Remove">✕</button></div>`));
  while(out.length<4)out.push(`<button type="button" class="ad-slot empty" data-pick="${kind}" aria-label="Add">+</button>`);return out.join('');};
 $('#ad-offer-slots').innerHTML=side(offer,'offer');$('#ad-req-slots').innerHTML=side(req,'req');
 const tot=list=>real(list).reduce((a,id)=>{const it=info(id);return [a[0]+worth(it),a[1]+it.rap];},[0,0]);
 const o=tot(offer),r=tot(req);
 $('#ad-offer-tot').innerHTML=`<span>Value <b>${fmt(o[0])}</b></span><span>RAP <b>${fmt(o[1])}</b></span>`;
 $('#ad-req-tot').innerHTML=`<span>Value <b>${fmt(r[0])}</b></span><span>RAP <b>${fmt(r[1])}</b></span>`;
 $('#ad-offer-hint').hidden=offer.length>0;
 box.querySelectorAll('.ad-side').forEach(p=>p.classList.toggle('on',p.dataset.side===(tab==='inv'?'offer':'req')));
 box.querySelectorAll('.ad-tags button').forEach(b=>b.classList.toggle('on',tags.includes(b.dataset.tag)));}
function results(){
 if(!data)return `<div class="ad-msg">${loading?'Loading your items…':'Items load when you open this page.'}</div>`;
 const words=q.trim().toLowerCase();
 let list=tab==='inv'?data.inventory:data.catalog;
 list=list.filter(it=>(!words||it.name.toLowerCase().includes(words)||(it.acr&&it.acr.toLowerCase()===words))
  &&(minDemand<0||it.demand>=minDemand)&&!(hideProj&&it.projected));
 if(tab==='all')list=list.slice().sort((a,b)=>(words&&b.acr.toLowerCase()===words)-(words&&a.acr.toLowerCase()===words)||worth(b)-worth(a)).slice(0,72);
 if(!list.length)return `<div class="ad-msg">${tab==='inv'?(data.inventory.length?'No items match.':'No tradable items found on your enabled accounts.'):'No items match. Try another name or acronym.'}</div>`;
 const chosen=new Set(tab==='inv'?offer:req);
 return list.map(it=>`<button type="button" class="ad-item${chosen.has(it.id)?' on':''}" data-add="${esc(it.id)}" title="${esc(it.name)}">${img(it.id)}
  ${it.hold?'<em>ON HOLD</em>':it.projected?'<em class="pj">PROJ</em>':''}<b>${esc(it.name)}</b>
  <span>${it.value>0?'Value '+fmt(it.value):'RAP-only'}<br>RAP ${fmt(it.rap)}</span></button>`).join('');}
function grid(){$('.ad-grid').innerHTML=results();loadThumbs();}
function render(){sides();grid();}
async function loadThumbs(){if(!data)return;const ids=[...box.querySelectorAll('[data-add]')].map(b=>b.dataset.add)
 .concat(real(offer),real(req)).filter(id=>!(id in thumbs)).slice(0,100);if(!ids.length)return;ids.forEach(id=>thumbs[id]=thumbs[id]||'');
 try{Object.assign(thumbs,await (await fetch('/api/thumbs?ids='+ids.join(','))).json());}catch(_){return;}
 box.querySelectorAll('[data-add] .ph').forEach(ph=>{const id=ph.closest('[data-add]').dataset.add;if(thumbs[id])ph.outerHTML=`<img src="${esc(thumbs[id])}" alt="">`;});
 sides();}
async function load(){if(data||loading)return;loading=true;grid();
 try{const d=await (await fetch('/api/ad-items')).json();
  const rows=d.catalog.map(r=>({id:r[0],name:r[1],acr:r[2]||'',value:r[3],rap:r[4],demand:r[5],projected:!!r[6]}));
  data={catalog:rows,byId:Object.fromEntries(rows.map(r=>[r.id,r]))};
  data.inventory=d.inventory.map(i=>({...(data.byId[i.id]||{id:i.id,name:i.name,acr:'',value:0,rap:0,demand:-1}),hold:i.hold}));
  data.inventory.forEach(i=>{if(!data.byId[i.id])data.byId[i.id]=i;});Object.assign(thumbs,d.thumbs||{});
  if(d.errors&&d.errors.length)$('#ad-note').textContent="Couldn't read the inventory of: "+d.errors.join(', ');}
 catch(_){$('#ad-note').textContent="Couldn't load items. Check your internet, then reopen this page.";}
 loading=false;render();}
function setTab(t){tab=t;box.querySelectorAll('.ad-tabs button').forEach(b=>b.classList.toggle('on',b.dataset.tab===t));
 $('.ad-q').placeholder=t==='inv'?'Search your items…':'Search any item by name or acronym (e.g. "bih")…';render();}
function full(kind){return kind==='offer'?offer.length>=4:req.length+tags.length>=4;}
function note(t){const n=$('#ad-note');n.textContent=t;clearTimeout(note.t);note.t=setTimeout(()=>{n.textContent='';},2600);}
box.addEventListener('click',ev=>{const t=ev.target.closest('button,[data-side]');if(!t)return;
 if(t.dataset.rm){const [k,id]=t.dataset.rm.split(':');if(k==='offer')offer.splice(+id,1);else if(k==='req')req.splice(+id,1);
  else tags=tags.filter(x=>x!==id);save();render();return;}
 if('auto' in t.dataset){const kind=tab==='inv'?'offer':'req';
  if(full(kind))return note(kind==='offer'?'An ad offers at most 4 items.':'An ad asks for at most 4 items and tags together.');
  (kind==='offer'?offer:req).push(AUTO);save();render();return note(kind==='offer'?'Added to You offer: a random item of yours each ad.':'Added to You ask for: a random valued item each ad.');}
 if(t.dataset.pick){setTab(t.dataset.pick==='offer'?'inv':'all');$('.ad-q').focus();return;}
 if(t.dataset.tab){setTab(t.dataset.tab);return;}
 if(t.dataset.tag){const g=t.dataset.tag;if(tags.includes(g))tags=tags.filter(x=>x!==g);else if(full('req'))return note('An ad asks for at most 4 items and tags together.');
  else tags.push(g);save();render();return;}
 if(t.dataset.add){const id=t.dataset.add,kind=tab==='inv'?'offer':'req',list=kind==='offer'?offer:req;
  if(list.includes(id)){if(kind==='offer')offer=offer.filter(x=>x!==id);else req=req.filter(x=>x!==id);}
  else if(full(kind))return note(kind==='offer'?'An ad offers at most 4 items.':'An ad asks for at most 4 items and tags together.');
  else list.push(id);save();render();return;}
 if(t.dataset.side)setTab(t.dataset.side==='offer'?'inv':'all');});
for(const n of box.querySelectorAll('.ad-bar input,.ad-bar select')){
 n.addEventListener('input',ev=>{ev.stopPropagation();q=$('.ad-q').value;minDemand=+$('.ad-dem').value;hideProj=$('.ad-proj').checked;grid();});
 n.addEventListener('change',ev=>ev.stopPropagation());
 n.addEventListener('keydown',ev=>{if(ev.key==='Enter')ev.preventDefault();});}
new IntersectionObserver((es,o)=>{if(es.some(e=>e.isIntersecting)){o.disconnect();load();}}).observe(box);
sides();setTab('inv');})();
"""

SETTINGS_JS = """
const sw=document.querySelector('.settings'),q=document.getElementById('q'),form=document.getElementById('sform'),
 bar=form.querySelector('.savebar');
function store(k,v){try{localStorage.setItem(k,v)}catch(_){}}
function load(k){try{return localStorage.getItem(k)}catch(_){return null}}
function show(p){sw.dataset.p=p;document.querySelectorAll('.snav [data-p]').forEach(b=>b.classList.toggle('on',b.dataset.p===p));
 document.querySelectorAll('.spage').forEach(g=>g.classList.toggle('on',g.dataset.p===p));store('settingsPage',p);}
function filter(){const s=q.value.trim().toLowerCase();sw.classList.toggle('searching',!!s);
 form.querySelectorAll('.field').forEach(f=>f.classList.toggle('hidden',!!s&&!f.dataset.q.includes(s)));
 form.querySelectorAll('.card').forEach(c=>c.classList.toggle('hidden',!!s&&!c.querySelector('.field:not(.hidden)')));
 form.querySelectorAll('.spage').forEach(g=>g.classList.toggle('hidden',!!s&&!g.querySelector('.card:not(.hidden)')));}
document.querySelectorAll('.snav [data-p]').forEach(b=>b.addEventListener('click',()=>{q.value='';filter();show(b.dataset.p);window.scrollTo(0,0);}));
q.addEventListener('input',filter);
const start=load('settingsPage');show(document.querySelector('.spage[data-p="'+start+'"]')?start:'trading');
form.addEventListener('input',()=>bar.classList.add('dirty'));form.addEventListener('change',()=>bar.classList.add('dirty'));
const tierOn=document.getElementById('tiers-on'),tierTable=document.querySelector('.tiertable');
if(tierOn&&tierTable){const t=()=>tierTable.classList.toggle('off',!tierOn.checked);tierOn.addEventListener('change',t);t();}
"""


def _option_matches(option, val):
    if option.lower() == val.lower():
        return True
    try:
        return float(option) == float(val)
    except ValueError:
        return False


def _tip(text):
    return f'<span class="tip" tabindex="0" role="note" aria-label="{e(text)}" data-tip="{e(text)}">?</span>' if text else ""


def _spec(name, section, key):
    """The hidden input telling save_settings which setting a form field holds."""
    return f'<input type="hidden" name="{name}.k" value="{e(json.dumps([section, key]))}">'


def _field(name, section, key, default, val, control_id=None):
    label, help_text = config.LABELS[(section, key)], config.HELP.get((section, key), "")
    kind = config.kind_of(section, key, default)
    cid = control_id or name
    if kind == "bool":
        on = val.lower() in ("true", "1", "yes", "on")
        ctl = (f'<input type="hidden" name="{name}" value="False"><label class="switch"><input type="checkbox" id="{cid}" '
               f'name="{name}" value="True"{" checked" if on else ""}><span></span></label>')
    elif kind == "select":
        opts = config.OPTIONS[(section, key)]
        if not any(_option_matches(v, val) for v, _ in opts):
            opts = [*opts, (val, val)]  # keep a value set by hand
        ctl = f'<select id="{cid}" name="{name}">' + "".join(
            f'<option value="{e(v)}"{" selected" if _option_matches(v, val) else ""}>{e(text)}</option>'
            for v, text in opts) + "</select>"
    else:
        mode = ' inputmode="decimal"' if kind == "number" else ""
        ctl = f'<input id="{cid}" name="{name}" value="{e(val)}"{mode} autocomplete="off" spellcheck="false">'
    wide = kind == "text" or (section, key) in WIDE_FIELDS
    cls = "field sw" if kind == "bool" else "field wide" if wide else "field"
    q = f"{label} {help_text} {key}".lower()
    return (f'<div class="{cls}" data-q="{e(q)}"><div class="lbl"><label for="{cid}">{e(label)}</label>'
            f'{_tip(help_text)}</div>{ctl}{_spec(name, section, key)}</div>')


WIDE_FIELDS = {("Trading", "trade mode"), ("Variety", "balance upgrade downgrade"),
               ("Item & trader minimums", "verified filter")}  # dropdowns that lead their card on a row of their own

TIER_COLUMNS = (("top", "Up to total RAP", "The biggest total RAP (both sides together) this row covers. "
                 "Leave the last row blank to cover everything bigger."),
                ("up min", "Upgrade min %", "Lowest gain % for an upgrade of this size."),
                ("up max", "Upgrade max %", "Highest gain % for an upgrade of this size."),
                ("dn min", "Downgrade min %", "Lowest gain % for a downgrade of this size."),
                ("dn max", "Downgrade max %", "Highest gain % for a downgrade of this size."))


def _tier_table(st, defaults, names):
    head = "".join(f'<th>{e(title)} {_tip(tip)}</th>' for _, title, tip in TIER_COLUMNS)
    rows = []
    for n, cols in config.tier_keys():
        cells = []
        for col, title, _ in TIER_COLUMNS:
            key = cols[col]
            name = next(names)
            val = st.p.get("RAP sum tiers", key, fallback=defaults[("RAP sum tiers", key)]).strip()
            cells.append(f'<td><input name="{name}" value="{e(val)}" inputmode="decimal" autocomplete="off" '
                         f'aria-label="Tier {n}: {e(title)}">{_spec(name, "RAP sum tiers", key)}</td>')
        rows.append(f'<tr><td class="tn">Tier {n}</td>{"".join(cells)}</tr>')
    return (f'<div class="field wide" data-q="tier tiers rap sum trade size bands upgrade downgrade">'
            f'<table class="tiertable"><thead><tr><th></th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def _ad_builder(st, names):
    """Settings → Trade ads: pick the ad's offer from your inventory and its request from any item, plus tags.
    The choices live in three hidden fields, saved with the rest of the form."""
    hidden = []
    for (section, key), cid in zip(config.AD_KEYS, ("ad-offer", "ad-req", "ad-tags")):
        name = next(names)
        hidden.append(f'<input type="hidden" id="{cid}" name="{name}" value="{e(st.raw(section, key))}">{_spec(name, section, key)}')
    tags = "".join(f'<button type="button" data-tag="{t}" style="--c:{c}"><i>{g}</i>{label}</button>'
                   for t, label, g, c in AD_TAGS)
    side = lambda kind, title, sub: (f'<div class="ad-side" data-side="{kind}"><h4>{title}<span class="pill">{sub}</span></h4>'
                                     f'<div class="ad-slots" id="ad-{kind}-slots"></div><div class="ad-tot" id="ad-{kind}-tot"></div>')
    return (f'<div class="field wide" data-q="trade ad offer request ask tags items rolimons">{"".join(hidden)}'
            f'<div class="adb" id="adb"><div class="ad-sides">'
            f'{side("offer", "You offer", "your items")}<div class="ad-hint" id="ad-offer-hint">Empty: your 4 most valuable '
            f'tradable items are offered.</div></div>'
            f'{side("req", "You ask for", "items + tags")}<div class="ad-hint">Up to 4 items and tags together.</div></div>'
            f'</div><div class="ad-pick"><div class="ad-bar"><div class="ad-tabs"><button type="button" data-tab="inv">Your items'
            f'</button><button type="button" data-tab="all">All items</button></div><input class="ad-q" autocomplete="off" '
            f'aria-label="Search items"><select class="ad-dem" aria-label="Minimum demand"><option value="-1">Any demand</option>'
            f'<option value="1">Low or better</option><option value="2">Normal or better</option><option value="3">High or better'
            f'</option></select><label><span class="switch"><input type="checkbox" class="ad-proj"><span></span></span>Hide '
            f'projected</label></div><div class="ad-tags"><span>Ask for:</span>{tags}<button type="button" class="auto" data-auto title="Adds a slot '
            f'the bot fills for every ad, on the side you have selected above. You offer: a random tradable item of yours '
            f'(valued first, never one your NFT list keeps). You ask for: random valued items that pass your What to ask for filters, adding up to about '
            f'what the ad offers."><i>?</i>Bot auto-picked item</button></div><div class="ad-grid"></div></div>'
            f'<div class="ad-hint" id="ad-note" role="status"></div></div></div>')


AD_TAGS = (("any", "Any", "✱", "#3ee6a8"), ("demand", "Demand", "D", "#ffc14d"), ("rares", "Rares", "R", "#b08cff"),
           ("robux", "Robux", "$", "#45d483"), ("upgrade", "Upgrade", "↑", "#38c8f0"), ("downgrade", "Downgrade", "↓", "#5ab0ff"),
           ("rap", "RAP", "R$", "#ff9f6b"), ("wishlist", "Wishlist", "♥", "#ff7aa8"), ("projecteds", "Projecteds", "P", "#ff6b78"),
           ("adds", "Adds", "+", "#9be36a"))


INVENTORY_SECONDS = 600  # an account's inventory is re-read for the ad builder at most this often
_inventories, _inventory_lock = {}, threading.Lock()  # {user id: (when read, [instance])}


def _inventory(acc):
    """This account's tradable item copies (read from Roblox at most every INVENTORY_SECONDS)."""
    uid = acc["user_id"]
    with _inventory_lock:
        hit = _inventories.get(uid)
    if hit and time.time() - hit[0] < INVENTORY_SECONDS:
        return hit[1]
    client = RobloxClient(accounts.cookie_of(acc))
    client.login()
    items = client.tradable_items(client.user_id)
    with _inventory_lock:
        _inventories[uid] = (time.time(), items)
    return items


def ad_items():
    """For the ad builder: your tradable items (all enabled accounts) and every Rolimons item, for search."""
    items = bot.rolimons.items()
    inv, errors = {}, []
    for acc in accounts.load():
        if not acc["enabled"]:
            continue
        try:
            for inst in _inventory(acc):
                row = inv.setdefault(inst["asset_id"], {"id": inst["asset_id"], "name": inst["name"], "hold": True})
                row["hold"] = row["hold"] and inst["on_hold"]  # tradable if any copy is
        except Exception as err:  # Roblox down, cookie expired...: the builder still works for requests
            log.warning(f"Ad builder: couldn't read {acc['name']}'s inventory: {err}")
            errors.append(acc["name"])
    rows = sorted(inv.values(), key=lambda r: -(items[r["id"]].worth if r["id"] in items else 0))
    th = thumbs(asset_ids=[r["id"] for r in rows])
    catalog = [[aid, it.name, it.acronym, it.value, it.rap, it.demand, int(it.projected)] for aid, it in items.items()]
    return {"inventory": rows, "catalog": catalog, "errors": errors,
            "thumbs": {a: u for (_, a), u in th.items() if u}}


def custom_values_html():
    cv = bot.rolimons.custom_values()
    try:
        listed = {aid: bot.rolimons.listed(aid) for aid in cv}
    except (OSError, ValueError, KeyError):  # Rolimons unreachable and nothing loaded yet
        listed = {}
    th = thumbs(asset_ids=cv)
    rows = []
    for aid, value in sorted(cv.items(), key=lambda kv: -kv[1]):
        it = listed.get(aid)
        img = th.get(("asset", aid))
        pic = f'<img class="avatar" style="border-radius:8px" src="{e(img)}" alt="">' if img else '<div class="avatar" style="border-radius:8px"></div>'
        if it is None:
            name, roli = f"Item {aid}", "not on Rolimons, so it can't be traded and this value is unused"
        else:
            name = it.name
            roli = (f"Rolimons value {it.value:,} · RAP {it.rap:,}" if it.valued else f"RAP-only · RAP {it.rap:,}")
        rows.append(f'<div class="acct" style="align-items:center">{pic}<div style="flex:1;min-width:0"><div class="nm">{e(name)}</div>'
                    f'<div class="st muted">ID {e(aid)} · {e(roli)}</div></div><div class="cv">{value:,}</div>'
                    f'{post_form("/custom/remove", "Remove", "ghost sm", {"id": aid})}</div>')
    listing = "".join(rows) or '<div class="empty">No custom values. Every item counts at its Rolimons value (or RAP if it has none).</div>'
    return f"""<div class="card"><h3>Your custom values</h3><div style="padding:6px 20px 18px">
{listing}
<form class="cvadd" method="post" action="/custom/set"><input type="hidden" name="t" value="{TOKEN}">
<input name="item" placeholder="Item ID or Roblox / Rolimons link" aria-label="Item" autocomplete="off">
<input name="value" placeholder="Your value, e.g. 12500 or 12.5k" aria-label="Your value" inputmode="decimal" autocomplete="off">
<button>Set value</button></form>
<p class="muted" style="margin-bottom:0;font-size:12.5px">Setting an item that's already listed changes its value. A running bot uses it from the next trader it checks.</p></div></div>"""


PAGE_DOTS = ("var(--t-sent)", "var(--t-good)", "var(--t-counter)", "var(--pos)", "#5865f2", "var(--neg)", "var(--muted)")

BACKUP_INTRO = ("Unless private mode is on, your settings are backed up to the RoliTrade server for this PC every time you save, so a "
                "reinstall can pick up where you left off. Export makes a settings file you can keep, move to another "
                "PC or send to a friend; Import loads one. Your Discord webhook is never included, and stays as it "
                "is when you restore or import.")


def backup_html():
    st = cloudsync.state()
    if cloud.private():
        cloud_card = ('<div class="card"><h3>Cloud backup</h3><div style="padding:6px 20px 18px">'
                      '<div class="twostep"><span class="pill off"><span class="dot"></span>off: private mode</span>'
                      '<span class="muted">Nothing is backed up to the RoliTrade server while private mode is on '
                      '(Settings → Privacy). Export below still makes a settings file you keep yourself.</span>'
                      '</div></div></div>')
    else:
        if st.get("config_error"):
            status = f'<span class="pill bad"><span class="dot"></span>last backup failed</span><span class="muted">{e(st["config_error"])}</span>'
        elif st.get("config_at"):
            status = f'<span class="pill live"><span class="dot"></span>backed up</span><span class="muted">{ago(st["config_at"])}</span>'
        else:
            status = '<span class="pill off"><span class="dot"></span>not backed up yet</span><span class="muted">Saving your settings makes the first backup.</span>'
        cloud_card = f"""<div class="card"><h3>Cloud backup</h3><div style="padding:6px 20px 18px">
<div class="twostep" style="margin-bottom:14px">{status}</div>
<div style="display:flex;gap:8px;flex-wrap:wrap">{post_form("/backup/now", "Back up now", "ghost sm")}
{post_form("/backup/restore", "Restore from cloud", "ghost sm", confirm="Replace your settings and custom values with your cloud backup? Your current settings file is kept as config.cfg.bak.")}</div>
<p class="muted" style="margin-bottom:0;font-size:12.5px">Your completed trades are backed up too, and come back on the Stats page after a reinstall.</p></div></div>"""
    return f"""{cloud_card}
<div class="card"><h3>Import / export</h3><div style="padding:6px 20px 18px">
<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">{post_form("/settings/export", "Export settings", "ghost sm")}
<form class="inline" id="importf" method="post" action="/settings/import"><input type="hidden" name="t" value="{TOKEN}">
<input type="hidden" name="text" id="importtext"><input type="file" id="importfile" accept=".cfg,.txt,.ini" hidden>
<button type="button" class="ghost sm" onclick="document.getElementById('importfile').click()">Import settings…</button></form></div>
<p class="muted" style="margin-bottom:0;font-size:12.5px">Export saves a file in the saved_configs folder next to RoliTrade.exe and shows it.
Importing replaces your settings with the file's (your current file is kept as config.cfg.bak).</p></div></div>
<script>(()=>{{const f=document.getElementById('importfile');f.addEventListener('change',async()=>{{
const file=f.files[0];if(!file)return;if(file.size>200000){{alert('That file is too big to be a RoliTrade settings file.');return;}}
if(!confirm('Replace your settings with the ones in '+file.name+'?'))return;
document.getElementById('importtext').value=await file.text();document.getElementById('importf').submit();}});}})();</script>"""


CUSTOM_INTRO = ("Count items at your own value instead of Rolimons', everywhere: trades the bot sends, counters, good"
                '-inbound alerts and the outbound canceller, on both sides. An item with a custom value counts as valued and skips the demand and value-above-RAP checks; every other filter still applies.')


def settings_page(msg=""):
    st = config.Settings()
    if st.broken and not msg:
        msg = (f"config.cfg can't be read ({st.broken}), so the bot won't trade and this page shows the defaults. "
               f"Fix the file, or press Save here to replace it (the unreadable file is kept as config.cfg.bad).")
    defaults = {(section, key): d for section, keys in config.load_schema() for key, d in keys}
    names = (f"f{i}" for i in itertools.count())
    nav, pages = [], []
    for pid, title, intro, cards in config.LAYOUT:
        nav.append(f'<button type="button" data-p="{pid}"><span class="dot" style="background:{PAGE_DOTS[len(nav) % len(PAGE_DOTS)]}">'
                   f'</span>{e(title)}</button>')
        html_cards = []
        for card_title, fields in cards:
            rows = []
            for f in fields:
                if f == config.TIERS:
                    rows.append(_tier_table(st, defaults, names))
                    continue
                if f == config.AD_BUILDER:
                    rows.append(_ad_builder(st, names))
                    continue
                section, key = f
                cid = "tiers-on" if f == ("RAP sum tiers", "enable rap sum tiers") else None
                rows.append(_field(next(names), section, key, defaults[f],
                                   st.p.get(section, key, fallback=defaults[f]).strip(), cid))
            warning = config.CARD_WARNINGS.get(card_title)
            note = f'<p class="note">{e(warning)}</p>' if warning else ""
            html_cards.append(f'<section class="card{" warn" if warning else ""}"><h3>{e(card_title)}</h3>{note}'
                              f'<div class="fgrid">{"".join(rows)}</div></section>')
        pages.append(f'<div class="spage" data-p="{pid}"><div class="intro">{e(intro)}</div>{"".join(html_cards)}</div>')
    nav.insert(len(nav) - 1, '<button type="button" data-p="custom"><span class="dot" style="background:var(--warn)"></span>'
                             'Custom values</button>')
    nav.append('<button type="button" data-p="backup"><span class="dot" style="background:var(--pos)"></span>'
               'Backup &amp; import</button>')
    body = f"""
<h1>Settings</h1><p class="sub">A running bot picks up saved changes at the start of its next cycle.</p>
<div class="settings"><nav class="snav">{''.join(nav)}
<div class="navfoot">{post_form("/settings/reset", "Reset to defaults", "ghost sm", confirm="Reset every setting to its default? Your current file is kept as config.cfg.bak.")}</div></nav>
<div><input class="search" id="q" placeholder="Search all settings…" autocomplete="off">
<form id="sform" method="post" action="/settings"><input type="hidden" name="t" value="{TOKEN}">
{''.join(pages)}
<div class="savebar"><button>Save settings</button><span class="state"></span></div></form>
<div class="spage" data-p="custom"><div class="intro">{e(CUSTOM_INTRO)}</div>{custom_values_html()}</div>
<div class="spage" data-p="backup"><div class="intro">{e(BACKUP_INTRO)}</div>{backup_html()}</div>
</div></div><script>{SETTINGS_JS}{AD_JS}</script>"""
    return page("Settings", "/settings", body, msg)


# ---------------------------------------------------------------- accounts

def _roli_html(a, uid):
    """The account's Rolimons row: connected (trade ads can post) or how to connect."""
    if a.get("roli_enc"):
        return (f'<span class="pill live"><span class="dot"></span>Rolimons: connected</span>'
                f'<span class="muted">Trade ads post from this account once they are turned on in Settings.</span>'
                f'{post_form("/accounts/roli/remove", "Disconnect", "ghost sm", uid)}')
    return (f'<span class="pill off"><span class="dot"></span>Rolimons: not connected</span>'
            f'{post_form("/accounts/roli/browser", "Connect Rolimons", "sm", uid, title="Opens Rolimons in a fresh window: verify your Roblox account there and RoliTrade saves it")}'
            f'<form class="inline secret" method="post" action="/accounts/roli"><input type="hidden" name="t" value="{TOKEN}">'
            f'<input type="hidden" name="id" value="{e(a["user_id"])}"><input type="password" name="token" '
            f'placeholder="or paste _RoliVerification" autocomplete="off" aria-label="Rolimons verification">'
            f'<button class="ghost sm">Save</button></form>')


ROUTILITY_LOGIN_URL = "https://routility.io/api/auth/roblox?next=%2Ftrade-ads"


def _routility_html(a, uid):
    """The account's RoUtility row: connected (trade ads can post there) or a button to connect."""
    if a.get("routility_enc"):
        return (f'<span class="pill live"><span class="dot"></span>RoUtility: connected</span>'
                f'<span class="muted">RoUtility trade ads post from this account once they are turned on in Settings.</span>'
                f'{post_form("/accounts/routility/remove", "Disconnect", "ghost sm", uid)}')
    return (f'<span class="pill off"><span class="dot"></span>RoUtility: not connected</span>'
            f'{post_form("/accounts/routility/browser", "Connect RoUtility", "sm", uid, title="Opens RoUtility in a fresh window: sign in with this Roblox account there and RoliTrade saves it")}')


def save_routility(user_id, cookies):
    """Check that these routility.io cookies are signed in as this Roblox account, then save them. (ok, message)"""
    acc = next((a for a in accounts.load() if a["user_id"] == user_id), None)
    if not acc:
        return False, "No such account."
    who = RoUtility(cookies).me()
    if who is None:
        return False, "not signed in to RoUtility yet"
    if who[0] != str(user_id):
        return False, (f"that RoUtility sign-in is the Roblox account {who[1] or who[0]}, not {acc['name']}. Sign in "
                       f"with {acc['name']} instead")
    accounts.set_routility(user_id, cookies)
    return True, f"RoUtility connected for {acc['name']}. RoUtility trade ads use it from the next ad."


def save_roli(user_id, token):
    token = token.strip().strip('"').strip()
    acc = next((a for a in accounts.load() if a["user_id"] == user_id), None)
    if not acc:
        return "No such account."
    if not token:
        return "Paste the _RoliVerification cookie first."
    accounts.set_roli(user_id, token)
    return f"Rolimons connected for {acc['name']}. Trade ads use it from the next ad."


def accounts_page(msg=""):
    accs = accounts.load()
    th = thumbs(user_ids=[a["user_id"] for a in accs])
    rows = []
    for a in accs:
        img = th.get(("user", str(a["user_id"])))
        avatar = f'<img class="avatar" src="{e(img)}" alt="">' if img else '<div class="avatar"></div>'
        pill = '<span class="pill live"><span class="dot"></span>enabled</span>' if a["enabled"] else '<span class="pill off"><span class="dot"></span>disabled</span>'
        uid = {"id": a["user_id"]}
        if a.get("secret_enc"):
            two_step = (f'<span class="pill live"><span class="dot"></span>2-step: automatic</span>'
                        f'<span class="muted">Codes come from your saved authenticator secret.</span>'
                        f'{post_form("/accounts/secret/remove", "Remove secret", "ghost sm", uid, confirm="Remove the saved 2-step secret?")}')
        else:
            two_step = (f'<span class="pill off"><span class="dot"></span>2-step: you type codes</span>'
                        f'<form class="inline secret" method="post" action="/accounts/secret"><input type="hidden" name="t" value="{TOKEN}">'
                        f'<input type="hidden" name="id" value="{e(a["user_id"])}"><input type="password" name="secret" '
                        f'placeholder="Authenticator secret (setup key)" autocomplete="off" aria-label="Authenticator secret">'
                        f'<button class="ghost sm">Save secret</button></form>')
        rows.append(
            f'<div class="acct" style="flex-wrap:wrap;align-items:center">{avatar}<div style="flex:1;min-width:0"><div class="nm">{e(a["name"])} {pill}</div>'
            f'<div class="st muted">User ID {e(a["user_id"])}</div></div><div style="display:flex;gap:8px;flex-wrap:wrap">'
            f'{post_form("/accounts/toggle", "Disable" if a["enabled"] else "Enable", "ghost sm", uid)}'
            f'{post_form("/accounts/check", "Check cookie", "ghost sm", uid)}'
            f'{post_form("/accounts/remove", "Remove", "danger sm", uid, confirm="Remove " + a["name"] + "?")}</div>'
            f'<div class="twostep">{two_step}</div>'
            f'<div class="twostep">{_roli_html(a, uid)}</div>'
            f'<div class="twostep">{_routility_html(a, uid)}</div></div>')
    listing = "".join(rows) or '<div class="empty">No accounts yet. Add one below.</div>'
    waiting = ('<div class="flash" style="display:flex;gap:10px;align-items:center"><span class="spinner"></span>'
               f'{e(login.message)}</div>' if login.state == "waiting" else "")
    body = f"""
<h1>Accounts</h1><p class="sub">Every enabled account trades on its own with the same settings. Add as many as you like.</p>
<div class="panel"><h2>Your accounts</h2>{listing}</div>
<div class="panel"><h2>Add or update an account</h2>
{waiting}
<p class="muted" style="margin-top:0">Opens a fresh Chrome (or Edge) window on the Roblox login page. Log in as usual,
including any 2-step code, and RoliTrade saves the account and closes the window.</p>
{post_form("/accounts/browser", "Sign in with browser")}
<details class="other" style="margin-top:18px"><summary>Or paste the cookie manually</summary>
<p class="muted">Paste the account's .ROBLOSECURITY cookie (browser DevTools → Application → Cookies → roblox.com).</p>
<form method="post" action="/accounts/add"><input type="hidden" name="t" value="{TOKEN}">
<textarea name="cookie" rows="3" autocomplete="off" spellcheck="false" placeholder="_|WARNING:-DO-NOT-SHARE-THIS..."></textarea>
<div style="margin-top:10px"><button class="ghost">Add account</button></div></form></details>
<p class="muted" style="margin-bottom:0;font-size:12.5px">Your login stays on this PC, encrypted so only your Windows user can
read it. It's only ever sent to Roblox, never to the RoliTrade server.</p></div>{LOGIN_JS if login.state == "waiting" else ""}"""
    return page("Accounts", "/accounts", body, msg)


LOGIN_JS = """<script>
async function pollLogin(){try{const d=await (await fetch('/api/login')).json();
 if(d.state!=='waiting'){location.href='/accounts?msg='+encodeURIComponent(d.message);return;}}catch(_){}
 setTimeout(pollLogin,2000);}
pollLogin();</script>"""


# ---------------------------------------------------------------- actions

def save_settings(form):
    values = {}
    for field, spec in form.items():
        if field.endswith(".k"):
            section, key = json.loads(spec[0])
            values[(section, key)] = form.get(field[:-2], [""])[-1]  # a ticked switch sends False then True
    st = config.Settings(values)
    st.broken = None  # saving is how an unreadable config.cfg gets replaced
    try:
        engine.Rules(st)  # checked before anything is written: a running bot never sees a bad value
    except (ValueError, KeyError) as err:
        return f"Not saved, fix this first: {err}"
    config.save_values(values)
    return "Settings saved."


def export_settings():
    """Write the settings (without personal ones) to saved_configs/ and show the file in Explorer."""
    folder = os.path.join(config.ROOT, "saved_configs")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("RoliTrade-settings-%Y-%m-%d-%H%M.cfg"))
    with open(path, "w", encoding="utf8") as f:
        f.write(config.export_text())
    subprocess.Popen(["explorer", "/select,", path])
    return f"Exported to saved_configs\\{os.path.basename(path)} (Discord webhook left out)."


def import_settings(text):
    try:
        n = config.import_text(text, keep=config.IMPORT_KEEP, check=engine.Rules)
        rules = engine.Rules(config.Settings())
    except (ValueError, KeyError) as err:
        return f"Not imported, nothing was changed: {err}"
    # a shared file can still be set to overpay: point it out before anything is sent
    odd = [f"{k} trades go as low as {lo:+g}%" for k, (lo, _) in rules.bands.items()
           if lo < (-10 if k == "upgrade" else 0)]
    warn = f" Check Trade rules first: {'; '.join(odd)}, which loses value." if odd else ""
    return (f"Imported {n} settings. Your webhook, auto-accept and Robux settings, never-trade list, blocked users "
            f"and your trade-away-first and focus lists are unchanged.{warn}")


def set_custom_value(item, value):
    m = re.search(r"\d+", item)  # a bare ID, or the ID in a roblox.com/catalog/<id>/... or rolimons.com/item/<id> link
    if not m:
        return "Enter the item's ID or a link to it."
    aid = m.group()
    t = value.strip().lower().replace(",", "").replace(" ", "")
    mult = {"k": 1_000, "m": 1_000_000}.get(t[-1:], 1)
    try:
        v = round(float(t[:-1] if mult > 1 else t) * mult)
    except ValueError:
        return f"{value!r} isn't a value. Use a number like 12500 or 12.5k."
    if v <= 0:
        return "The value must be above 0. To stop trading an item, add it to NFT or NFR instead."
    try:
        it = bot.rolimons.listed(aid)
    except (OSError, ValueError, KeyError) as err:
        return f"Couldn't load Rolimons to check that item: {err}"
    if it is None:
        return f"Item {aid} isn't on Rolimons, so the bot can't trade it."
    bot.rolimons.set_custom_value(aid, v)
    roli = f"Rolimons value {it.value:,}" if it.valued else f"RAP-only, RAP {it.rap:,}"
    return f"{it.name} now counts as {v:,} ({roli})."


def save_cookie(cookie):
    """Check a cookie with Roblox and save the account. (ok, message)."""
    cookie = "".join(cookie.split()).strip('"\'')   # no spaces or line breaks from the copy
    for prefix in (".ROBLOSECURITY=", "ROBLOSECURITY="):
        if cookie.startswith(prefix):
            cookie = cookie[len(prefix):].strip('"\'')
    if not cookie:
        return False, "Paste a cookie first."
    try:
        client = RobloxClient(cookie)
        me = client.login()
        elig = client.can_trade()
    except RobloxError as err:
        return False, f"Roblox rejected that cookie: {err}"
    except requests.RequestException:
        return False, "Couldn't reach Roblox. Check your internet connection and try again."
    except ValueError:  # not something that can be sent as a cookie at all (never echoed: it holds the cookie)
        return False, "That doesn't look like a Roblox cookie."
    accounts.upsert(me["id"], me["name"], cookie)
    note = "" if elig.get("canTrade") else f" Warning: Roblox says it can't trade right now ({elig.get('tradeEligibility')})."
    return True, f"Added {me['name']}.{note}"


login = BrowserLogin(save_cookie)


def check_account(user_id):
    acc = next((a for a in accounts.load() if a["user_id"] == user_id), None)
    if not acc:
        return "No such account."
    try:
        client = RobloxClient(accounts.cookie_of(acc))
        me = client.login()
        elig = client.can_trade()
    except RobloxError as err:
        return f"{acc['name']}: {err}"
    return f"{me['name']}: cookie works. Can trade: {elig.get('canTrade')} ({elig.get('tradeEligibility')})."


def save_secret(user_id, secret):
    if not any(a["user_id"] == user_id for a in accounts.load()):
        return "No such account."
    try:
        secret = twostep.normalize_secret(secret)
    except ValueError as err:
        return str(err)
    accounts.set_secret(user_id, secret)
    return (f"2-step secret saved (encrypted). Current code: {twostep.totp(secret)}. If that matches your "
            f"authenticator app right now, it's the right secret. If it doesn't, double-check the secret, and sync "
            f"your Windows clock (Windows Settings > Time & language > Date & time > Sync now).")


# (not a reset or an import: those would replace a good cloud backup before you've looked at the result)
BACKED_UP = {"/settings", "/custom/set", "/custom/remove"}


def post_action(path, form):
    """Run a POST action; returns (page to go back to, message)."""
    one = lambda k: form.get(k, [""])[0]
    back = one("back") or "/"
    if path == "/bot/start":
        return back, bot.start(one("mode") if one("mode") in ("inbound", "sandbox") else "trade")
    if path == "/bot/stop":
        return back, bot.stop()
    if path == "/quit":
        threading.Thread(target=_quit, daemon=True).start()
        return "/", "RoliTrade is shutting down. You can close this tab."
    if path == "/presence/choice":  # the answer to presence_popup
        if config.Settings().broken:
            return "/settings", ""
        on = one("on") == "1"
        with ui_state.lock:  # recorded first: if the settings can't be saved, the popup mustn't come back over every page
            ui_state.data["presence_asked"] = True
        ui_state.save()
        config.save_values({presence.KEY: str(on)})
        return back, (f"Discord Rich Presence is {'on: it shows on your profile within 15 seconds' if on else 'off'}. "
                      f"You can change it under Settings → Discord.")
    if path == "/open/data":
        os.startfile(config.ROOT)  # the folder with config.cfg, data/ and logs/
        return "/", ""
    if path == "/inbounds/recheck":
        return "/", bot.recheck_inbounds()
    if path == "/2sv/submit":
        return "/", bot.prompts.submit(one("account"), one("code"))
    if path in BACKED_UP:  # every change to settings or custom values is backed up a few seconds later
        cloudsync.backup_soon(bot.rolimons)
    if path == "/settings":
        return "/settings", save_settings(form)
    if path == "/settings/reset":
        config.reset_to_defaults()
        return "/settings", ("Settings reset to defaults (old file saved as config.cfg.bak). Your Discord webhook, "
                             "Rich Presence choice and private mode were kept.")
    if path == "/settings/export":
        return "/settings", export_settings()
    if path == "/settings/import":
        return "/settings", import_settings(one("text"))
    if path == "/backup/now":
        why = cloudsync.backup_now(bot.rolimons)
        return "/settings", f"Backup failed: {why}." if why else "Settings backed up."
    if path == "/backup/restore":
        return "/settings", cloudsync.restore(bot.rolimons)
    if path == "/custom/set":
        return "/settings", set_custom_value(one("item"), one("value"))
    if path == "/custom/remove":
        bot.rolimons.set_custom_value(one("id"), None)
        return "/settings", "Custom value removed; that item counts at its Rolimons value again."
    if path == "/accounts/add":
        return "/accounts", save_cookie(one("cookie"))[1]
    if path == "/accounts/browser":
        return "/accounts", login.start()
    uid = int(one("id") or 0)
    if path == "/accounts/toggle":
        acc = next((a for a in accounts.load() if a["user_id"] == uid), None)
        if acc:
            accounts.set_enabled(uid, not acc["enabled"])
        return "/accounts", "Takes effect next time the bot starts." if bot.running else ""
    if path == "/accounts/remove":
        accounts.remove(uid)
        return "/accounts", "Account removed."
    if path == "/accounts/check":
        return "/accounts", check_account(uid)
    if path == "/accounts/secret":
        return "/accounts", save_secret(uid, one("secret"))
    if path == "/accounts/roli":
        return "/accounts", save_roli(uid, one("token"))
    if path == "/accounts/roli/browser":
        return "/accounts", login.start("https://www.rolimons.com/login", ("_RoliVerification", "rolimons.com"),
                                        "Verify your Roblox account on Rolimons",
                                        on_cookie=lambda token: (True, save_roli(uid, token)))
    if path == "/accounts/routility/browser":
        return "/accounts", login.start(ROUTILITY_LOGIN_URL, ("*", "routility.io"),
                                        "Sign in to RoUtility with this Roblox account",
                                        on_cookie=lambda cookies: save_routility(uid, cookies))
    if path == "/accounts/routility/remove":
        accounts.set_routility(uid, None)
        return "/accounts", "RoUtility disconnected; RoUtility trade ads stop for this account."
    if path == "/accounts/roli/remove":
        accounts.set_roli(uid, None)
        return "/accounts", "Rolimons disconnected; trade ads stop for this account."
    if path == "/accounts/secret/remove":
        accounts.set_secret(uid, None)
        return "/accounts", "2-step secret removed. The bot will ask you for codes on the Dashboard instead."
    return None, None


PAGES = {"/": dashboard, "/stats": stats_page, "/settings": settings_page, "/sandbox": sandbox_page,
         "/accounts": accounts_page}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, body, ctype="text/html; charset=utf-8", status=200, headers=()):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._host_ok():
            return self._send("Bad host", "text/plain", 403)
        try:
            self._get()
        except Exception as err:
            log.exception("Couldn't show a page")
            if urlparse(self.path).path.startswith("/api/"):
                return self._send("{}", "application/json", 500)
            self._send(f'''<!doctype html><meta charset="utf-8"><title>RoliTrade</title>
<body style="font:16px/1.5 system-ui;background:#0d0f14;color:#e8edf2;max-width:640px;margin:60px auto;padding:0 20px">
<h2>RoliTrade couldn't show this page</h2><p>{e(err.__class__.__name__)}: {e(err)}</p>
<p>If this started after changing a setting or editing config.cfg, resetting your settings fixes it
(your current file is kept as config.cfg.bak). Your accounts and trade history are not touched.</p>
<form method="post" action="/settings/reset"><input type="hidden" name="t" value="{TOKEN}">
<button style="font:inherit;padding:10px 18px;border-radius:10px;border:0;cursor:pointer">Reset settings to defaults</button></form>
<p><a href="/" style="color:#3ee6a8">Try again</a> · details are in logs\\rolitrade.log</p>''', status=500)

    def _get(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/api/state":
            since = int(q.get("since", ["-1"])[0])
            state = {"lines": ui_log.since(since), "running": bot.running,
                     "prompts": prompts_html(), "tiles": tiles_html(), "accounts": accounts_html(),
                     "activity": activity_html(q.get("more", ["0"])[0] == "1")}
            return self._send(json.dumps(state), "application/json")
        if url.path == "/api/sandbox":
            return self._send(json.dumps({"running": bot.running, "html": sandbox_html()}), "application/json")
        if url.path == "/api/activity":
            return self._send(activity_html(q.get("more", ["0"])[0] == "1"))
        if url.path == "/api/login":
            return self._send(json.dumps({"state": login.state, "message": login.message}), "application/json")
        if url.path == "/api/ad-items":
            return self._send(json.dumps(ad_items()), "application/json")
        if url.path == "/api/thumbs":
            ids = [i for i in q.get("ids", [""])[0].split(",") if i.isdigit()][:100]
            return self._send(json.dumps({a: u for (_, a), u in thumbs(asset_ids=ids).items() if u}), "application/json")
        if url.path == "/stats":
            return self._send(stats_page(q.get("msg", [""])[0], q.get("range", ["7d"])[0]))
        if url.path in PAGES:
            return self._send(PAGES[url.path](q.get("msg", [""])[0]))
        self._send("Not found", "text/plain", 404)

    def do_POST(self):
        if not self._host_ok():
            return self._send("Bad host", "text/plain", 403)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 2_000_000:  # the biggest real form (an imported settings file) is far smaller
            return self._send("Too large", "text/plain", 413)
        form = parse_qs(self.rfile.read(length).decode(), keep_blank_values=True)
        if not secrets.compare_digest(form.get("t", [""])[0], TOKEN):
            return self._send("Bad or missing form token. Reload the page.", "text/plain", 403)
        if urlparse(self.path).path == "/ui/state":  # the tour finished or the release popup closed, in the background
            with ui_state.lock:
                if "tour_done" in form:
                    ui_state.data["tour_done"] = form["tour_done"][0] == "1"
                if "release_seen" in form:
                    ui_state.data["release_seen"] = form["release_seen"][0][:20]
            ui_state.save()
            return self._send("", "text/plain", 204)
        try:
            back, msg = post_action(urlparse(self.path).path, form)
        except Exception as err:
            log.exception("UI action failed")
            back, msg = "/", f"Something went wrong: {err}"
        if back is None:
            return self._send("Not found", "text/plain", 404)
        if back not in PAGES:
            back = "/"
        # redirect so a refresh doesn't repeat the action
        self._send("", status=303, headers=[("Location", f"{back}?msg={quote(msg)}" if msg else back)])


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows reuse lets a second process bind a port already in use
    daemon_threads = True


def _fatal(text):
    """Tell the user why RoliTrade can't start (there's no console window), then exit."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "RoliTrade", 0x10)
    except Exception:
        pass
    raise SystemExit(text)


_instance = None  # the mutex that marks this folder's RoliTrade as running


def _preflight():
    """Checks before anything is written: not run from inside a zip, the folder can be written to, and no other
    RoliTrade is already running from this folder (two would double-send and overwrite each other's files)."""
    global _instance
    low = config.ROOT.lower()
    if getattr(sys, "frozen", False) and any(mark in low for mark in (".zip\\", "\\7zo", "\\rar$", "\\temp1_")):
        _fatal("RoliTrade is running from inside a zip file, so nothing it saves would be kept.\n\n"
               "Extract RoliTrade.exe to a folder of its own first (for example Documents\\RoliTrade), then start it from there.")
    try:
        os.makedirs(config.DATA_DIR, exist_ok=True)
        probe = os.path.join(config.DATA_DIR, ".write-test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except OSError:
        _fatal(f"RoliTrade can't save files in this folder:\n{config.ROOT}\n\n"
               "Move RoliTrade.exe to a folder of your own (for example Documents\\RoliTrade), not Program Files.")
    import ctypes
    import hashlib
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    name = "RoliTrade-" + hashlib.sha256(low.encode()).hexdigest()[:24]
    _instance = kernel.CreateMutexW(None, False, name)
    # a copy that was just closed can hold it for a moment while it finishes: wait briefly for that, then give up
    if _instance and kernel.WaitForSingleObject(_instance, 3000) not in (0, 0x80):
        _fatal("RoliTrade is already running from this folder.\n\nLook for its window on the taskbar. "
               "If you just closed it, give it a few seconds to finish and try again.")


def _has_webview2():
    """Whether the Edge WebView2 runtime is installed (without it pywebview falls back to an Internet Explorer
    window, which can't show the UI)."""
    import winreg
    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + key),
                       (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + key), (winreg.HKEY_CURRENT_USER, "Software\\" + key)):
        try:
            with winreg.OpenKey(hive, path) as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


def _quit():
    """Quit from the page's own button (browser-tab mode): stop every account, let them finish, exit."""
    bot.stop()
    for t in bot.threads:
        t.join(timeout=15)
    log.info("Shutting down.")
    logging.shutdown()
    os._exit(0)


def main():
    global bot, ui_state, in_browser
    _preflight()
    setup_logging()
    bot = Bot()
    ui_state = JsonStore("ui_state.json", {})
    server = None
    for port in range(PORT, PORT + 20):
        try:
            server = Server(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if server is None:
        _fatal(f"RoliTrade couldn't start: every port from {PORT} to {PORT + 19} on this PC is in use by other programs.")
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=cloudsync.sync_at_start, args=(bot.activity,), daemon=True).start()
    releases.start(log)
    presence.start(bot, log)
    if not _open_window(url):
        in_browser = True
        log.info(f"RoliTrade UI at {url} (Ctrl+C to quit)")
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    bot.stop()
    log.info("Shutting down.")
    for t in bot.threads:  # let each account finish its step and save what it has scanned
        t.join(timeout=15)


def _open_window(url):
    """Show the UI in RoliTrade's own window until it's closed. False if this PC can't (no Edge WebView2
    runtime, which Windows 10/11 normally has), in which case a browser tab is used instead."""
    try:
        if not _has_webview2():
            log.warning("The Edge WebView2 runtime isn't installed, so RoliTrade opens in your browser instead.")
            return False
        import webview
        webview.create_window("RoliTrade", url, width=1320, height=860, min_size=(960, 640),
                              background_color="#0d0f14", confirm_close=True)
        webview.start(gui="edgechromium", localization={
            "global.quitConfirmation": "Close RoliTrade? Any running accounts stop."})
        return True
    except Exception:
        log.exception("Couldn't open RoliTrade's window; using your browser instead.")
        return False


if __name__ == "__main__":
    main()
