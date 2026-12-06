#!/usr/bin/env python3
"""
motion_fx.py
ローカルアバター動画レンダラー（render_local_avatar.py）向けの
OPアバン・画面トランジション（斜め帯ワイプ／シャッターバー）・チャプター見出し・SE合成モジュール。
"""

from __future__ import annotations

import math
import wave
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

SAMPLE_RATE = 44100


# ==============================================================================
# Easing functions (0.0 -> 1.0)
# ==============================================================================
def clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def ease_out_cubic(x: float) -> float:
    x = clamp01(x)
    return 1.0 - (1.0 - x) ** 3


def ease_in_out_cubic(x: float) -> float:
    x = clamp01(x)
    if x < 0.5:
        return 4.0 * x * x * x
    return 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


def ease_out_expo(x: float) -> float:
    x = clamp01(x)
    return 1.0 if x >= 1.0 else 1.0 - (2.0 ** (-10.0 * x))


def ease_out_back(x: float, s: float = 1.4) -> float:
    x = clamp01(x)
    t = x - 1.0
    return 1.0 + (s + 1.0) * (t ** 3) + s * (t ** 2)


# ==============================================================================
# Font & Color helpers
# ==============================================================================
def resolve_jp_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        r"C:\Windows\Fonts\NotoSansJP-VF.ttf",
        r"C:\Windows\Fonts\BIZ-UDGothicB.ttc",
        r"C:\Windows\Fonts\meiryob.ttc",
        r"C:\Windows\Fonts\YuGothB.ttc",
        r"C:\Windows\Fonts\msgothic.ttc",
    ]
    for p in candidates:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def lerp_color(c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    t = clamp01(t)
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def make_vertical_gradient(w: int, h: int, top_rgb: Tuple[int, int, int], bot_rgb: Tuple[int, int, int]) -> Image.Image:
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    t = np.linspace(0.0, 1.0, h)[:, None, None]
    top = np.array(top_rgb, dtype=np.float32)[None, None, :]
    bot = np.array(bot_rgb, dtype=np.float32)[None, None, :]
    arr[:] = np.clip(top * (1.0 - t) + bot * t, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def wrap_lines_simple(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: float, max_lines: int = 2) -> List[str]:
    lines: List[str] = []
    for para in str(text).split("\n"):
        if not para:
            continue
        cur = ""
        for ch in para:
            cand = cur + ch
            if cur and draw.textlength(cand, font=font) > max_w:
                lines.append(cur)
                cur = ch
                if len(lines) >= max_lines:
                    break
            else:
                cur = cand
        if cur and len(lines) < max_lines:
            lines.append(cur)
        if len(lines) >= max_lines:
            break
    if not lines:
        return [""]
    return lines[:max_lines]


def truncate_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: float) -> str:
    s = str(text).strip()
    if draw.textlength(s, font=font) <= max_w:
        return s
    while len(s) > 1 and draw.textlength(s + "…", font=font) > max_w:
        s = s[:-1]
    return s + "…"


# ==============================================================================
# Transitions (img_a -> img_b)
# ==============================================================================
def transition_crossfade(
    img_a: Image.Image,
    img_b: Image.Image,
    progress: float,
    zoom: bool = False,
) -> Image.Image:
    p = ease_in_out_cubic(progress)
    if zoom:
        w, h = img_b.size
        scale = 1.04 - 0.04 * p
        zw, zh = int(round(w * scale)), int(round(h * scale))
        b_scaled = img_b.resize((zw, zh), Image.Resampling.BILINEAR)
        x0 = (zw - w) // 2
        y0 = (zh - h) // 2
        b_crop = b_scaled.crop((x0, y0, x0 + w, y0 + h))
    else:
        b_crop = img_b
    return Image.blend(img_a, b_crop, p)


def transition_slide_push(
    img_a: Image.Image,
    img_b: Image.Image,
    progress: float,
    direction: str = "up",
    parallax: float = 0.35,
) -> Image.Image:
    p = ease_out_cubic(progress)
    w, h = img_a.size
    canvas = Image.new("RGB", (w, h))
    dim_a = ImageEnhance.Brightness(img_a).enhance(1.0 - 0.35 * p)

    if direction == "left":
        bx = int(round(w * (1.0 - p)))
        ax = -int(round(w * p * parallax))
        canvas.paste(dim_a, (ax, 0))
        canvas.paste(img_b, (bx, 0))
        if 0 < bx < w:
            ImageDraw.Draw(canvas).rectangle((max(0, bx - 4), 0, bx, h), fill=(15, 23, 42))
    elif direction == "up":
        by = int(round(h * (1.0 - p)))
        ay = -int(round(h * p * parallax))
        canvas.paste(dim_a, (0, ay))
        canvas.paste(img_b, (0, by))
        if 0 < by < h:
            ImageDraw.Draw(canvas).rectangle((0, max(0, by - 4), w, by), fill=(15, 23, 42))
    else:
        return transition_crossfade(img_a, img_b, progress)
    return canvas


def transition_diagonal_wipe(
    img_a: Image.Image,
    img_b: Image.Image,
    progress: float,
    band_colors: Sequence[Tuple[int, int, int]] = ((14, 165, 233), (244, 114, 182), (248, 250, 252)),
) -> Image.Image:
    """
    斜めカラー帯（3層）が画面を横切って切り替わるモーショングラフィックスワイプ。
    """
    p = clamp01(progress)
    w, h = img_a.size
    slant = int(w * 0.24)
    total_span = w + slant + int(w * 0.55)

    base = img_a.copy() if p < 0.50 else img_b.copy()
    draw = ImageDraw.Draw(base)

    lead_x = -slant + ease_in_out_cubic(p) * (w + total_span)
    band_widths = [int(w * 0.65), int(w * 0.42), int(w * 0.22)]
    offsets = [0.0, int(w * 0.14), int(w * 0.28)]

    for color, bw, off in zip(band_colors, band_widths, offsets):
        rx_top = lead_x - off
        rx_bot = rx_top - slant
        lx_top = rx_top - bw
        lx_bot = rx_bot - bw
        poly = [(lx_top, 0), (rx_top, 0), (rx_bot, h), (lx_bot, h)]
        draw.polygon(poly, fill=color)

    return base


def transition_shutter_bars(
    img_a: Image.Image,
    img_b: Image.Image,
    progress: float,
    num_bars: int = 6,
    accent: Tuple[int, int, int] = (56, 189, 248),
) -> Image.Image:
    """
    複数の横バーが時間差で開いて次画面に切り替わるニュース番組風トランジション。
    """
    p = clamp01(progress)
    w, h = img_a.size
    out = img_a.copy()
    bar_h = math.ceil(h / num_bars)
    draw = ImageDraw.Draw(out)

    for i in range(num_bars):
        delay = (i / max(1, num_bars - 1)) * 0.28
        local_p = clamp01((p - delay) / (1.0 - 0.28))
        e = ease_out_expo(local_p)
        cur_w = int(round(w * e))
        if cur_w <= 0:
            continue
        y0 = i * bar_h
        y1 = min(h, (i + 1) * bar_h)
        crop_b = img_b.crop((0, y0, cur_w, y1))
        out.paste(crop_b, (0, y0))
        if 4 < cur_w < w - 2:
            draw.rectangle((cur_w - 6, y0, cur_w, y1), fill=accent)
    return out


def render_transition(
    img_a: Image.Image,
    img_b: Image.Image,
    progress: float,
    style: str = "diagonal_wipe",
    accent: Tuple[int, int, int] = (56, 189, 248),
) -> Image.Image:
    if style == "crossfade":
        return transition_crossfade(img_a, img_b, progress, zoom=True)
    if style == "slide_left":
        return transition_slide_push(img_a, img_b, progress, direction="left")
    if style == "slide_up":
        return transition_slide_push(img_a, img_b, progress, direction="up")
    if style == "diagonal_wipe":
        return transition_diagonal_wipe(img_a, img_b, progress)
    if style == "shutter_bars":
        return transition_shutter_bars(img_a, img_b, progress, accent=accent)
    return transition_diagonal_wipe(img_a, img_b, progress)


# ==============================================================================
# Avan (Opening Intro) Generators
# ==============================================================================
def render_avan_tech_16x9(
    t: float,
    dur: float,
    w: int,
    h: int,
    title: str,
    subtitle: str,
    tag: str,
    av_left: Optional[Image.Image] = None,
    av_right: Optional[Image.Image] = None,
) -> Image.Image:
    """
    横型 16:9 解説動画向け OP アバンアニメーション。
    長いタイトルも自動で2行折り返し＆フォントサイズ調整する。
    """
    p = clamp01(t / max(0.01, dur))
    bg = make_vertical_gradient(w, h, (9, 17, 36), (17, 34, 68))
    draw = ImageDraw.Draw(bg)

    grid_step = 48
    offset_x = int((t * 24) % grid_step)
    for gx in range(-grid_step + offset_x, w, grid_step):
        draw.line((gx, 0, gx, h), fill=(24, 46, 86), width=1)
    for gy in range(0, h, grid_step):
        draw.line((0, gy, w, gy), fill=(24, 46, 86), width=1)

    cx = w // 2

    # 上部タグピル
    tag_p = ease_out_back(clamp01((p - 0.06) / 0.28))
    f_tag = resolve_jp_font(int(h * 0.030))
    tb = draw.textbbox((0, 0), tag, font=f_tag)
    tw = (tb[2] - tb[0]) + 44
    th = (tb[3] - tb[1]) + 20
    tag_y = int(h * 0.20 - (1.0 - tag_p) * 32)
    if tag_p > 0.05:
        draw.rounded_rectangle((cx - tw // 2, tag_y, cx + tw // 2, tag_y + th), radius=th // 2, fill=(56, 189, 248))
        draw.text((cx - (tb[2] - tb[0]) // 2, tag_y + 8 - tb[1]), tag, font=f_tag, fill=(10, 22, 42))

    # メインタイトル（最大2行まで自動折り返し）
    title_p = ease_out_cubic(clamp01((p - 0.12) / 0.34))
    max_tw = int(w * 0.72)
    base_fs = int(h * 0.068)
    f_title = resolve_jp_font(base_fs)
    if draw.textlength(title, font=f_title) > max_tw * 1.8:
        f_title = resolve_jp_font(int(h * 0.052))
    title_lines = wrap_lines_simple(draw, title, f_title, max_tw, max_lines=2)
    title_col = lerp_color((17, 34, 68), (248, 250, 252), title_p)
    line_step = int(f_title.size * 1.25)
    start_ty = int(h * 0.30 + (1.0 - title_p) * 26)
    for li, line in enumerate(title_lines):
        lb = draw.textbbox((0, 0), line, font=f_title)
        lx = cx - (lb[2] - lb[0]) // 2
        draw.text((lx, start_ty + li * line_step), line, font=f_title, fill=title_col)

    # アクセントライン
    line_y = start_ty + len(title_lines) * line_step + int(h * 0.025)
    line_p = ease_out_expo(clamp01((p - 0.08) / 0.38))
    line_w = int(w * 0.50 * line_p)
    if line_w > 4:
        draw.rectangle((cx - line_w // 2, line_y - 2, cx + line_w // 2, line_y + 3), fill=(56, 189, 248))

    # サブタイトル
    if subtitle:
        sub_p = ease_out_cubic(clamp01((p - 0.24) / 0.34))
        f_sub = resolve_jp_font(int(h * 0.032))
        sub_txt = truncate_text(draw, subtitle, f_sub, int(w * 0.72))
        stb = draw.textbbox((0, 0), sub_txt, font=f_sub)
        sub_x = cx - (stb[2] - stb[0]) // 2
        sub_y = line_y + int(h * 0.030 + (1.0 - sub_p) * 20)
        sub_col = lerp_color((17, 34, 68), (186, 230, 253), sub_p)
        draw.text((sub_x, sub_y), sub_txt, font=f_sub, fill=sub_col)

    # 左右アバタースライドイン
    av_p = ease_out_cubic(clamp01((p - 0.32) / 0.42))
    if av_left is not None and av_p > 0.01:
        target_lx = int(w * 0.025)
        lx = int(-av_left.width + (target_lx + av_left.width) * av_p)
        ly = h - av_left.height
        bg.paste(av_left, (lx, ly), av_left)
    if av_right is not None and av_p > 0.01:
        target_rx = w - av_right.width - int(w * 0.025)
        rx = int(w + (target_rx - w) * av_p)
        ry = h - av_right.height
        bg.paste(av_right, (rx, ry), av_right)

    # 下部プログレスバー
    bar_w = int(w * 0.34)
    bx0 = cx - bar_w // 2
    by0 = int(h * 0.72)
    draw.rounded_rectangle((bx0, by0, bx0 + bar_w, by0 + 6), radius=3, fill=(30, 58, 100))
    fill_w = int(bar_w * clamp01((p - 0.05) / 0.85))
    if fill_w > 2:
        draw.rounded_rectangle((bx0, by0, bx0 + fill_w, by0 + 6), radius=3, fill=(244, 114, 182))

    return bg


def render_avan_morning_9x16(
    t: float,
    dur: float,
    w: int,
    h: int,
    date_str: str,
    title: str,
    topics: List[str],
    av_left: Optional[Image.Image] = None,
    av_right: Optional[Image.Image] = None,
) -> Image.Image:
    """
    縦型 9:16 朝刊アバター向け OP アバン（ニュース番組風オープニング）。
    """
    p = clamp01(t / max(0.01, dur))
    bg = make_vertical_gradient(w, h, (240, 249, 255), (219, 234, 254))
    draw = ImageDraw.Draw(bg)

    hdr_p = ease_out_expo(clamp01(p / 0.35))
    hdr_h = int(h * 0.016)
    draw.rectangle((0, 0, int(w * hdr_p), hdr_h), fill=(14, 165, 233))

    cx = w // 2

    # 日付ピル
    d_p = ease_out_back(clamp01((p - 0.06) / 0.28))
    f_date = resolve_jp_font(int(w * 0.042))
    db = draw.textbbox((0, 0), date_str, font=f_date)
    dw = (db[2] - db[0]) + 48
    dh = (db[3] - db[1]) + 22
    dy = int(h * 0.13 - (1.0 - d_p) * 30)
    if d_p > 0.05:
        draw.rounded_rectangle((cx - dw // 2, dy, cx + dw // 2, dy + dh), radius=dh // 2, fill=(14, 165, 233))
        draw.text((cx - (db[2] - db[0]) // 2, dy + 10 - db[1]), date_str, font=f_date, fill=(255, 255, 255))

    # 番組タイトル
    t_p = ease_out_cubic(clamp01((p - 0.12) / 0.32))
    f_title = resolve_jp_font(int(w * 0.082))
    title_txt = truncate_text(draw, title, f_title, int(w * 0.88))
    tb = draw.textbbox((0, 0), title_txt, font=f_title)
    tx = cx - (tb[2] - tb[0]) // 2
    ty = int(h * 0.20 + (1.0 - t_p) * 24)
    t_col = lerp_color((219, 234, 254), (15, 23, 42), t_p)
    draw.text((tx, ty), title_txt, font=f_title, fill=t_col)

    # 今日のトピックカード（最大3件）
    f_topic = resolve_jp_font(int(w * 0.038))
    card_w = int(w * 0.86)
    card_h = int(h * 0.068)
    start_y = int(h * 0.31)
    gap = int(h * 0.018)

    for idx, topic in enumerate(topics[:3]):
        tp = ease_out_cubic(clamp01((p - (0.18 + idx * 0.10)) / 0.28))
        if tp <= 0.02:
            continue
        cy = start_y + idx * (card_h + gap)
        cx_left = int((w - card_w) // 2 + (1.0 - tp) * 80)
        draw.rounded_rectangle(
            (cx_left, cy, cx_left + card_w, cy + card_h),
            radius=16,
            fill=(255, 255, 255),
            outline=(186, 230, 253),
            width=2,
        )
        badge_col = (14, 165, 233) if idx % 2 == 0 else (236, 72, 153)
        draw.rounded_rectangle((cx_left + 14, cy + 14, cx_left + 58, cy + card_h - 14), radius=10, fill=badge_col)
        f_num = resolve_jp_font(int(w * 0.034))
        num_str = f"0{idx+1}"
        nb = draw.textbbox((0, 0), num_str, font=f_num)
        draw.text(
            (cx_left + 36 - (nb[2] - nb[0]) // 2, cy + card_h // 2 - (nb[3] - nb[1]) // 2 - nb[1]),
            num_str,
            font=f_num,
            fill=(255, 255, 255),
        )
        t_trimmed = truncate_text(draw, topic, f_topic, card_w - 96)
        draw.text((cx_left + 76, cy + card_h // 2 - int(w * 0.022)), t_trimmed, font=f_topic, fill=(30, 41, 59))

    # アバター登場（本編スライドのちびキャラ座標 int(w*0.05), int(h*0.768) に一致させる）
    av_p = ease_out_cubic(clamp01((p - 0.38) / 0.42))
    if av_left is not None and av_p > 0.01:
        lx = int(-av_left.width + (int(w * 0.05) + av_left.width) * av_p)
        ly = int(h * 0.768) - av_left.height
        bg.paste(av_left, (lx, ly), av_left)
    if av_right is not None and av_p > 0.01:
        target_rx = w - av_right.width - int(w * 0.05)
        rx = int(w + (target_rx - w) * av_p)
        ry = int(h * 0.768) - av_right.height
        bg.paste(av_right, (rx, ry), av_right)

    return bg


# ==============================================================================
# Chapter / Topic Banner Overlay
# ==============================================================================
def draw_chapter_banner(
    frame: Image.Image,
    local_t: float,
    dur: float,
    label: str,
    accent: Tuple[int, int, int] = (56, 189, 248),
) -> None:
    if local_t < 0.0 or local_t > dur:
        return
    w, h = frame.size
    if local_t < 0.28:
        p = ease_out_back(local_t / 0.28, s=1.1)
    elif local_t > dur - 0.28:
        p = 1.0 - ease_in_out_cubic((local_t - (dur - 0.28)) / 0.28)
    else:
        p = 1.0

    draw = ImageDraw.Draw(frame)
    f_ch = resolve_jp_font(int(min(w, h) * 0.030))
    lbl = truncate_text(draw, label, f_ch, int(w * 0.75))
    tb = draw.textbbox((0, 0), lbl, font=f_ch)
    bw = (tb[2] - tb[0]) + 46
    bh = (tb[3] - tb[1]) + 22
    x0 = int(w * 0.025)
    target_y = int(h * 0.025)
    y0 = int(-bh + (target_y + bh) * p)

    draw.rounded_rectangle((x0, y0, x0 + bw, y0 + bh), radius=12, fill=(15, 23, 42), outline=accent, width=2)
    draw.rectangle((x0 + 12, y0 + 10, x0 + 18, y0 + bh - 10), fill=accent)
    draw.text((x0 + 28, y0 + 10 - tb[1]), lbl, font=f_ch, fill=(248, 250, 252))


def build_circle_icon(
    src_path: Path,
    out_size: int,
    ring_rgb: Tuple[int, int, int],
    crop_box_ratio: Tuple[float, float, float, float] = (0.06, 0.02, 0.94, 0.90),
    active: bool = True,
) -> Image.Image:
    """ちびキャラ画像をアンチエイリアス付きの丸枠アイコン（RGBA）に変換する。"""
    im = Image.open(src_path).convert("RGBA")
    w, h = im.size
    cb = (
        int(w * crop_box_ratio[0]),
        int(h * crop_box_ratio[1]),
        int(w * crop_box_ratio[2]),
        int(h * crop_box_ratio[3]),
    )
    im = im.crop(cb)
    if not active:
        rgb = ImageEnhance.Brightness(im.convert("RGB")).enhance(0.72).convert("RGBA")
        rgb.putalpha(im.getchannel("A"))
        im = rgb

    ss = out_size * 4
    im = im.resize((ss, ss), Image.Resampling.LANCZOS)
    mask = Image.new("L", (ss, ss), 0)
    md = ImageDraw.Draw(mask)
    pad = int(ss * 0.04)
    md.ellipse((pad, pad, ss - pad, ss - pad), fill=255)

    canvas = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    canvas.paste(im, (0, 0), mask)
    cd = ImageDraw.Draw(canvas)
    ring_w = int(ss * (0.045 if active else 0.030))
    col = ring_rgb if active else (100, 116, 139)
    cd.ellipse((pad, pad, ss - pad, ss - pad), outline=(*col, 255), width=ring_w)
    return canvas.resize((out_size, out_size), Image.Resampling.LANCZOS)


# ==============================================================================
# Audio / SFX Helpers (44.1kHz Stereo float32)
# ==============================================================================
def load_wav_stereo(path: Path, gain: float = 0.5) -> Optional[np.ndarray]:
    if not path.exists():
        return None
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)
    if sw == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        return None
    if ch == 1:
        stereo = np.stack([data, data], axis=1)
    else:
        stereo = data.reshape(-1, ch)[:, :2]
    if sr != SAMPLE_RATE:
        old_len = len(stereo)
        new_len = int(round(old_len * SAMPLE_RATE / sr))
        xp = np.linspace(0, old_len - 1, old_len)
        x_new = np.linspace(0, old_len - 1, new_len)
        stereo = np.stack([np.interp(x_new, xp, stereo[:, 0]), np.interp(x_new, xp, stereo[:, 1])], axis=1).astype(
            np.float32
        )
    return stereo * gain


def synth_whoosh(dur: float = 0.45, gain: float = 0.16) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0, dur, n, dtype=np.float32)
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 1, n).astype(np.float32)
    kernel = np.ones(18, dtype=np.float32) / 18.0
    smooth = np.convolve(noise, kernel, mode="same")
    env = np.maximum(0.0, np.sin(np.pi * (t / dur))) ** 1.8
    wave_mono = smooth * env * gain
    return np.stack([wave_mono, wave_mono], axis=1)


def synth_sasa(dur: float = 0.32, gain: float = 0.18) -> np.ndarray:
    """画面切り替わり用の軽快な『ササッ』スウィッシュ音。"""
    n = int(SAMPLE_RATE * dur)
    t = np.linspace(0, dur, n, dtype=np.float32)
    rng = np.random.default_rng(108)
    noise = rng.normal(0, 1, n).astype(np.float32)
    # 軽めのローパス（高域のザラつきを丸める）＋ 1次差分で低域をカットし「ササッ」の帯域だけ残す
    lp = np.convolve(noise, np.ones(6, dtype=np.float32) / 6.0, mode="same")
    bp = np.diff(lp, prepend=lp[0])
    # 2段の「サ・サッ」エンベロープ（前半小さめ、後半シャープ）
    p = t / dur
    env1 = np.exp(-((p - 0.24) / 0.10) ** 2) * 0.55
    env2 = np.exp(-((p - 0.62) / 0.14) ** 2) * 1.00
    env = env1 + env2
    wave_mono = bp * env * gain
    peak = float(np.max(np.abs(wave_mono)))
    if peak > 1e-6:
        wave_mono = wave_mono / peak * gain
    return np.stack([wave_mono, wave_mono], axis=1)


def synth_chime(
    freqs: Sequence[float] = (523.25, 659.25, 783.99, 1046.5),
    step: float = 0.08,
    dur: float = 0.9,
    gain: float = 0.14,
) -> np.ndarray:
    n = int(SAMPLE_RATE * dur)
    out = np.zeros(n, dtype=np.float32)
    t_all = np.arange(n, dtype=np.float32) / SAMPLE_RATE
    for i, f in enumerate(freqs):
        start_s = int(i * step * SAMPLE_RATE)
        if start_s >= n:
            break
        lt = t_all[: n - start_s]
        env = np.exp(-lt * 5.5) * np.minimum(1.0, lt / 0.01)
        tone = (np.sin(2 * np.pi * f * lt) + 0.25 * np.sin(4 * np.pi * f * lt)) * env
        out[start_s:] += tone.astype(np.float32)
    out *= gain
    return np.stack([out, out], axis=1)


def mix_sfx_at(track: np.ndarray, sfx: Optional[np.ndarray], start_sec: float) -> None:
    if sfx is None or len(sfx) == 0:
        return
    idx = int(round(start_sec * SAMPLE_RATE))
    if idx < 0:
        sfx = sfx[-idx:]
        idx = 0
    if idx >= len(track):
        return
    end = min(len(track), idx + len(sfx))
    track[idx:end] += sfx[: end - idx]
