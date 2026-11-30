"""Draws a trade as a PNG card for Discord: each side's items with their thumbnail, RAP and value."""
import io
from concurrent.futures import ThreadPoolExecutor

import requests
from PIL import Image, ImageDraw, ImageFont

from roblox_api import thumbnails

TILE_W, TILE_H, THUMB = 150, 200, 110
PAD, GAP, HEADER_H, MID_H = 16, 10, 34, 56
BG, TILE, LINE = (43, 45, 49), (30, 31, 34), (63, 65, 71)
TEXT, DIM, RAP_C, VALUE_C, ROBUX_C = (242, 243, 245), (148, 155, 164), (190, 196, 204), (88, 214, 141), (0, 176, 111)
GIVE_C, GET_C = (237, 66, 69), (35, 165, 90)
LOSS_C, GAIN_C = (237, 66, 69), (88, 214, 141)


def _font(size, bold=False):
    for name in (("arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


F_NAME, F_NUM, F_HEAD, F_ROBUX = _font(13, True), _font(13), _font(16, True), _font(22, True)
F_GAIN = _font(24, True)


def _fetch(url):
    try:
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        return Image.open(io.BytesIO(r.content)).convert("RGBA").resize((THUMB, THUMB))
    except (requests.RequestException, OSError):
        return None


def _wrap(draw, text, font, width, lines=2):
    """Up to `lines` lines of text that fit `width`, the last cut with an ellipsis if needed."""
    words, out = text.split(), []
    while words and len(out) < lines:
        line = words.pop(0)
        while words and draw.textlength(f"{line} {words[0]}", font=font) <= width:
            line += " " + words.pop(0)
        out.append(line)
    if words or (out and draw.textlength(out[-1], font=font) > width):
        last = out[-1] + (" " + " ".join(words) if words else "")
        while last and draw.textlength(last + "…", font=font) > width:
            last = last[:-1]
        out[-1] = last.rstrip() + "…"
    return out


def _tile(draw, img, x, y, item, thumb):
    draw.rounded_rectangle((x, y, x + TILE_W, y + TILE_H), 8, fill=TILE)
    tx = x + (TILE_W - THUMB) // 2
    if thumb:
        img.paste(thumb, (tx, y + 8), thumb)
    else:
        draw.rounded_rectangle((tx, y + 8, tx + THUMB, y + 8 + THUMB), 6, outline=LINE, width=2)
        draw.text((tx + THUMB / 2, y + 8 + THUMB / 2), "?", font=F_ROBUX, fill=DIM, anchor="mm")
    ty = y + THUMB + 14
    for line in _wrap(draw, item["name"] or "?", F_NAME, TILE_W - 12):
        draw.text((x + TILE_W / 2, ty), line, font=F_NAME, fill=TEXT, anchor="mt")
        ty += 16
    ty = y + TILE_H - 36
    rap = f"{item['rap']:,}" if item.get("rap") is not None else "-"
    draw.text((x + 8, ty), "RAP", font=F_NUM, fill=DIM)
    draw.text((x + TILE_W - 8, ty), rap, font=F_NUM, fill=RAP_C, anchor="ra")
    # unvalued items count at their RAP (as in the header totals), shown dimmed
    value = item.get("value") or item.get("worth")
    draw.text((x + 8, ty + 16), "Value", font=F_NUM, fill=DIM)
    draw.text((x + TILE_W - 8, ty + 16), f"{value:,}" if value is not None else "-", font=F_NUM,
              fill=VALUE_C if item.get("value") else DIM, anchor="ra")


def _robux_tile(draw, x, y, robux):
    draw.rounded_rectangle((x, y, x + TILE_W, y + TILE_H), 8, fill=TILE)
    draw.text((x + TILE_W / 2, y + TILE_H / 2 - 12), "Robux", font=F_NAME, fill=DIM, anchor="mm")
    draw.text((x + TILE_W / 2, y + TILE_H / 2 + 12), f"R$ {robux:,}", font=F_ROBUX, fill=ROBUX_C, anchor="mm")


def _gain(draw, w, y, rec):
    """The trade's gain or loss %, as a pill centred on a divider line between the two sides."""
    pct, cy = rec.get("gain_pct"), y + MID_H / 2
    text = f"{pct:+.1f}%" + (f"  {rec['kind']}" if rec.get("kind") else "") if pct is not None else "gain unknown"
    color = DIM if pct is None else GAIN_C if pct >= 0 else LOSS_C
    tw = draw.textlength(text, font=F_GAIN) + 36
    draw.line((PAD, cy, w - PAD, cy), fill=LINE, width=2)
    draw.rounded_rectangle((w / 2 - tw / 2, cy - 20, w / 2 + tw / 2, cy + 20), 20, fill=TILE, outline=color, width=2)
    draw.text((w / 2, cy), text, font=F_GAIN, fill=color, anchor="mm")


def render(rec):
    """PNG bytes of the trade in an activity record (see Bot._record)."""
    sides = [("YOU GIVE", GIVE_C, rec["give"], rec["give_robux"], rec["give_worth"]),
             ("YOU GET", GET_C, rec["get"], rec["get_robux"], rec["get_worth"])]
    ids = {x["asset_id"] for _, _, items, _, _ in sides for x in items}
    urls = thumbnails(ids)
    with ThreadPoolExecutor(8) as pool:
        thumbs = dict(zip(ids, pool.map(lambda a: _fetch(urls[("asset", a)]) if ("asset", a) in urls else None, ids)))

    cols = max(4, *(len(items) + bool(robux) for _, _, items, robux, _ in sides))
    w = PAD * 2 + cols * TILE_W + (cols - 1) * GAP
    row_h = HEADER_H + TILE_H
    img = Image.new("RGBA", (w, PAD * 2 + row_h * 2 + MID_H), BG)
    draw = ImageDraw.Draw(img)
    y = PAD
    for n, (label, color, items, robux, worth) in enumerate(sides):
        if n:
            _gain(draw, w, y, rec)
            y += MID_H
        draw.rounded_rectangle((PAD, y + 4, PAD + 4, y + 22), 2, fill=color)
        draw.text((PAD + 12, y + 2), label, font=F_HEAD, fill=color)
        rap = sum(x["rap"] or 0 for x in items)
        draw.text((w - PAD, y + 4), f"RAP {rap:,}   Value {worth:,}" + (f"   + R$ {robux:,}" if robux else ""),
                  font=F_HEAD, fill=TEXT, anchor="ra")
        x = PAD
        for item in items:
            _tile(draw, img, x, y + HEADER_H, item, thumbs.get(item["asset_id"]))
            x += TILE_W + GAP
        if robux:
            _robux_tile(draw, x, y + HEADER_H, robux)
        y += row_h
    out = io.BytesIO()
    img.convert("RGB").save(out, "PNG")
    return out.getvalue()
