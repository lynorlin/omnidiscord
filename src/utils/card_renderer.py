"""Pillow-based PNG card generator for Rank, Welcome, Profile, and Birthday cards."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for candidate in ("arial.ttf", "DejaVuSans.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (88, 101, 242)) -> tuple[int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return fallback


def render_rank_card(
    username: str,
    level: int,
    rank: int,
    current_xp: int,
    needed_xp: int,
    total_xp: int,
    accent_hex: str = "#5865F2",
) -> bytes:
    """Render a crisp 800x240 PNG rank card."""
    width, height = 800, 240
    accent = _hex_to_rgb(accent_hex)
    img = Image.new("RGB", (width, height), (24, 26, 32))
    draw = ImageDraw.Draw(img)

    # Subtle outer card & accent stripe
    draw.rounded_rectangle([(16, 16), (width - 16, height - 16)], radius=20, fill=(33, 36, 44))
    draw.rounded_rectangle([(16, 16), (28, height - 16)], radius=6, fill=accent)

    font_lg = _load_font(34)
    font_md = _load_font(22)
    font_sm = _load_font(18)

    draw.text((54, 40), username[:24], fill=(245, 247, 250), font=font_lg)
    draw.text((54, 90), f"RANK #{rank}   |   LEVEL {level}", fill=accent, font=font_md)
    draw.text((54, 126), f"Total XP: {total_xp:,}", fill=(175, 182, 196), font=font_sm)

    # Progress bar
    bar_x1, bar_y1, bar_x2, bar_y2 = 54, 168, width - 54, 198
    draw.rounded_rectangle([(bar_x1, bar_y1), (bar_x2, bar_y2)], radius=15, fill=(52, 56, 68))
    ratio = min(1.0, max(0.0, current_xp / max(1, needed_xp)))
    fill_x2 = bar_x1 + max(24, int((bar_x2 - bar_x1) * ratio))
    draw.rounded_rectangle([(bar_x1, bar_y1), (fill_x2, bar_y2)], radius=15, fill=accent)
    draw.text((bar_x1 + 14, bar_y1 + 4), f"{current_xp:,} / {needed_xp:,} XP", fill=(255, 255, 255), font=font_sm)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def render_banner_card(
    title: str,
    subtitle: str,
    footer: str,
    accent_hex: str = "#57F287",
) -> bytes:
    """Render a reusable 800x220 PNG welcome / birthday / profile banner."""
    width, height = 800, 220
    accent = _hex_to_rgb(accent_hex, (87, 242, 135))
    img = Image.new("RGB", (width, height), (22, 24, 30))
    draw = ImageDraw.Draw(img)

    draw.rounded_rectangle([(14, 14), (width - 14, height - 14)], radius=20, fill=(32, 35, 43))
    draw.rounded_rectangle([(14, 14), (width - 14, 24)], radius=6, fill=accent)

    font_lg = _load_font(34)
    font_md = _load_font(22)
    font_sm = _load_font(18)

    draw.text((48, 52), title[:34], fill=(248, 250, 252), font=font_lg)
    draw.text((48, 108), subtitle[:54], fill=(205, 211, 222), font=font_md)
    draw.text((48, 156), footer[:64], fill=accent, font=font_sm)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
