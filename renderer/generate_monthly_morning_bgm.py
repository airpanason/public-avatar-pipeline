#!/usr/bin/env python3
"""
Monthly Seasonal Morning News BGM Generator (Lyria 3.5)

Usage:
  # Preview prompt, output paths, and cost (~$0.08) without calling the API:
  python generate_monthly_morning_bgm.py --month 2027-01 --dry-run

  # Generate monthly seasonal BGM and update morning_news_current.mp3 (local + Drive):
  python generate_monthly_morning_bgm.py --month 2027-01

  # Generate without overwriting morning_news_current.mp3 (preview candidate only):
  python generate_monthly_morning_bgm.py --month 2027-01 --no-apply
"""

import argparse
import base64
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_KIT_BGM = SCRIPT_DIR / "bgm"
MIRROR_BGM_DIR = Path(os.environ["BGM_MIRROR_DIR"]) if os.environ.get("BGM_MIRROR_DIR") else None
ENV_PATH = Path(os.environ.get("ENV_FILE") or (SCRIPT_DIR.parent / ".env"))

SEASONAL_PRESETS = {
    1: {
        "label_ja": "1月：新年の清々しい朝（凛としたピアノと透明感のあるベル・軽快なリズム）",
        "bpm": 116,
        "key": "G major",
        "mood": "Fresh, hopeful, crisp New Year winter morning, bright and uplifting",
        "instruments": "bright acoustic piano, delicate glockenspiel accents, clean muted electric guitar, crisp light drums with shaker, warm bassline, airy winter sunrise synth pad",
    },
    2: {
        "label_ja": "2月：早春の兆しを感じる澄んだ冬の朝（軽やかなピアノとアコースティックギター）",
        "bpm": 115,
        "key": "F major",
        "mood": "Clear, crisp late-winter morning with subtle warmth and forward energy",
        "instruments": "crisp acoustic piano, warm strummed acoustic guitar, light marimba plucks, tight soft percussion, gentle upright-style bass",
    },
    3: {
        "label_ja": "3月：春の訪れ・軽やかで前向きな朝（弾むピアノとアコースティックギター・フルート風パッド）",
        "bpm": 118,
        "key": "D major",
        "mood": "Breezy, optimistic early spring morning, refreshing and lively",
        "instruments": "bouncy acoustic piano chords, bright acoustic guitar, subtle airy flute-like synth accents, light crisp snare and shaker, clean melodic bass",
    },
    4: {
        "label_ja": "4月：新生活・桜風の爽やかな朝（煌めくエレピと軽快なギターカッティング）",
        "bpm": 118,
        "key": "E major",
        "mood": "Sparkling, fresh spring morning, energetic new-beginning feel, clean and intelligent",
        "instruments": "sparkling acoustic and electric piano blend, clean rhythmic electric guitar, bright marimba, tight light pop percussion, warm bassline",
    },
    5: {
        "label_ja": "5月：新緑の風・抜ける青空の朝（爽快なアコースティックギターとピアノ）",
        "bpm": 120,
        "key": "A major",
        "mood": "Crisp, sunny, refreshing May breeze, upbeat and invigorating",
        "instruments": "bright strummed acoustic guitar, crisp piano arpeggios, light tambourine and tight drums, clean groovy bassline, subtle sunlit synth pad",
    },
    6: {
        "label_ja": "6月：雨上がりの瑞々しい朝（透明感のあるエレピと軽快なマリンバ）",
        "bpm": 114,
        "key": "C major",
        "mood": "Fresh, translucent, clear morning after rain, calm yet alert and crisp",
        "instruments": "crystalline electric piano, light marimba droplets, clean muted guitar, soft crisp rimshot and shaker groove, smooth warm bass",
    },
    7: {
        "label_ja": "7月：初夏の青い朝（シャキッと爽快なピアノと軽快なパーカッション）",
        "bpm": 120,
        "key": "G major",
        "mood": "Bright, vibrant early-summer morning, crisp, sunny, and energizing",
        "instruments": "bright rhythmic piano, clean funky muted electric guitar, light congas and crisp drums, bouncy clean bass, airy bright synth plucks",
    },
    8: {
        "label_ja": "8月：盛夏の爽やかな朝風（清涼感のあるアコースティック＆リゾート寄りニュースBGM）",
        "bpm": 118,
        "key": "D major",
        "mood": "Refreshing, cool summer morning breeze, upbeat, clean, and breezy",
        "instruments": "crisp acoustic guitar, bright vibraphone and marimba, clean piano chords, light tight percussion with shaker, warm bouncy bassline",
    },
    9: {
        "label_ja": "9月：初秋のすっきりした朝（知的で軽快なジャズポップ寄りピアノ）",
        "bpm": 115,
        "key": "B-flat major",
        "mood": "Crisp, smart, refreshing early-autumn morning, focused and pleasant",
        "instruments": "clean jazzy acoustic piano chords, subtle muted electric guitar, tight brushed-and-crisp light drums, walking-inspired warm bass, light vibraphone",
    },
    10: {
        "label_ja": "10月：秋晴れの心地よい朝（温かみのあるアコースティックピアノとストリングス風パッド）",
        "bpm": 114,
        "key": "F major",
        "mood": "Clear, golden autumn sky morning, warm, crisp, and intelligent",
        "instruments": "warm crisp acoustic piano, fingerpicked acoustic guitar, light pizzicato-like plucks, steady clean percussion, warm bassline, airy gentle strings pad",
    },
    11: {
        "label_ja": "11月：晩秋の凛とした朝（落ち着いた知性とキレのあるリズム）",
        "bpm": 115,
        "key": "E-flat major",
        "mood": "Crisp, composed, brisk late-autumn morning, sharp and clear",
        "instruments": "articulate acoustic piano, clean electric guitar harmonics, light marimba, tight modern percussion with shaker, deep clean bassline",
    },
    12: {
        "label_ja": "12月：澄んだ冬の朝（凛としたピアノとマリンバの爽やかなニュース解説BGM）",
        "bpm": 116,
        "key": "D major",
        "mood": "Bright, crisp, clear winter morning, refreshing, upbeat, and intelligent",
        "instruments": "crisp acoustic piano chords, light marimba plucks, clean rhythmic muted electric guitar, tight light percussion with shaker and soft snare, warm subtle bassline, airy light synth pads",
    },
}


def load_api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        return key
    candidates = []
    if ENV_PATH.is_file():
        candidates.append(ENV_PATH)
    elif ENV_PATH.is_dir():
        for p in sorted(ENV_PATH.iterdir()):
            if p.is_file():
                candidates.append(p)
    for path in candidates:
        with open(path, "r", encoding="utf-8-sig") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if "=" in s:
                    k, v = s.split("=", 1)
                    if "GEMINI" in k.upper() or "API" in k.upper():
                        val = v.strip().strip('"').strip("'")
                        if val:
                            return val
                elif len(s) > 20:
                    return s
    return ""


def build_prompt(month_num: int, theme_note: str = "") -> str:
    preset = SEASONAL_PRESETS[month_num]
    extra = f"\nAdditional seasonal nuance: {theme_note.strip()}" if theme_note.strip() else ""
    return f"""Instrumental background music for a crisp, refreshing morning news commentary show.
Strictly instrumental, no vocals, no singing, no voice, purely instrumental throughout.
Duration: 2 minutes 55 seconds (175 seconds).
Tempo: {preset['bpm']} BPM, key of {preset['key']}.
Mood: {preset['mood']}. Wakes the listener up while staying smooth and unobtrusive behind spoken narration.
Instrumentation: {preset['instruments']}. Balanced studio mix with clear mid-range space for voiceover.{extra}

[0:00 - 0:12] Intro: Bright crisp motif with gentle rhythmic lift, signaling the start of a fresh morning news broadcast.
[0:12 - 0:55] Section A (Main Groove): Steady, energetic, clean morning groove ideal for news commentary and two-host dialogue.
[0:55 - 1:35] Section B (Uplifting Lift): Slightly brighter chord progression with sparkling seasonal accents, keeping positive forward momentum without overpowering speech.
[1:35 - 2:10] Section C (Focused Commentary): Clean, crisp groove slightly pulled back in the mid-range for voice clarity, then smoothly rebuilding energy.
[2:10 - 2:42] Section D (Refreshed Main Groove): Full bright return to the main morning groove with confident, refreshing feel and crisp rhythmic drive.
[2:42 - 2:55] Outro: Smooth, clean wind-down resolving brightly on the tonic chord."""


def measure_audio(path: Path) -> tuple[float, float]:
    dur = 0.0
    mean_db = -14.0
    try:
        out = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        dur = round(float(out), 2)
    except Exception:
        pass
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "NUL" if os.name == "nt" else "/dev/null"],
            capture_output=True,
            text=True,
        )
        m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", proc.stderr)
        if m:
            mean_db = round(float(m.group(1)), 1)
    except Exception:
        pass
    return dur, mean_db


def call_lyria35(api_key: str, prompt: str) -> bytes:
    url = "https://generativelanguage.googleapis.com/v1beta/interactions"
    payload = json.dumps({"model": "lyria-3.5", "input": prompt}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Api-Revision": "2026-05-20",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    audio_blocks = []

    def walk(obj):
        if isinstance(obj, dict):
            t = obj.get("type", "")
            mime = obj.get("mime_type", "") or obj.get("mimeType", "")
            if (t == "audio" or str(mime).startswith("audio/")) and isinstance(obj.get("data"), str):
                audio_blocks.append((mime or "audio/mpeg", obj["data"]))
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)
    if not audio_blocks:
        raise RuntimeError(f"No audio block returned. status={data.get('status')}")
    return base64.b64decode(audio_blocks[-1][1])


def main():
    parser = argparse.ArgumentParser(description="Generate monthly seasonal morning news BGM using Lyria 3.5")
    parser.add_argument("--month", default="", help="Target month in YYYY-MM format (default: current month, or next month if --next-month is set)")
    parser.add_argument("--next-month", action="store_true", help="Target next calendar month automatically (ideal for end-of-month cron runs)")
    parser.add_argument("--theme-note", default="", help="Optional extra English/Japanese seasonal nuance to append to prompt")
    parser.add_argument("--dry-run", action="store_true", help="Print prompt, targets, and estimated cost without calling Lyria 3.5 API")
    parser.add_argument("--no-apply", action="store_true", help="Save monthly archive file only; do not overwrite morning_news_current.mp3")
    args = parser.parse_args()

    if args.month.strip():
        target_ym = args.month.strip()
    elif args.next_month:
        today = dt.date.today()
        ny, nm = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        target_ym = f"{ny:04d}-{nm:02d}"
    else:
        target_ym = dt.date.today().strftime("%Y-%m")

    m = re.fullmatch(r"(\d{4})-(\d{2})", target_ym)
    if not m or not (1 <= int(m.group(2)) <= 12):
        print(f"ERROR: --month must be YYYY-MM (got: {target_ym})", file=sys.stderr)
        sys.exit(2)

    year_str, month_str = m.group(1), m.group(2)
    month_num = int(month_str)
    ym = f"{year_str}-{month_str}"
    preset = SEASONAL_PRESETS[month_num]
    prompt = build_prompt(month_num, args.theme_note)
    monthly_filename = f"morning_news_{ym}_lyria35.mp3"

    print(f"=== Monthly Seasonal Morning BGM ({ym}) ===")
    print(f"Theme      : {preset['label_ja']}")
    print(f"Model      : lyria-3.5 (Paid tier ~$0.08 / track)")
    print(f"Archive    : {monthly_filename}")
    print(f"Apply curr : {'NO (--no-apply)' if args.no_apply else 'YES (overwrite morning_news_current.mp3)'}")
    targets_str = str(LOCAL_KIT_BGM) + (f" & {MIRROR_BGM_DIR}" if MIRROR_BGM_DIR else "")
    print(f"Targets    : {targets_str}")
    print("--- Prompt ---")
    print(prompt)

    if args.dry_run:
        print("\n[DRY-RUN] No API call was made. Run without --dry-run after user 'go' approval.")
        return

    api_key = load_api_key()
    if not api_key:
        print("ERROR: GEMINI_API_KEY not found in environment or .env", file=sys.stderr)
        sys.exit(1)

    print("\nCalling Lyria 3.5 API...", flush=True)
    try:
        audio_bytes = call_lyria35(api_key, prompt)
    except urllib.error.HTTPError as e:
        print(f"HTTP ERROR {e.code}: {e.read().decode('utf-8', errors='replace')}", file=sys.stderr)
        sys.exit(1)

    candidates = [LOCAL_KIT_BGM]
    if MIRROR_BGM_DIR:
        candidates.append(MIRROR_BGM_DIR)
    target_dirs = [d for d in candidates if d.parent.exists()]
    if not target_dirs:
        target_dirs = [Path.cwd() / "bgm"]

    saved_paths = []
    for d in target_dirs:
        d.mkdir(parents=True, exist_ok=True)
        out_file = d / monthly_filename
        out_file.write_bytes(audio_bytes)
        saved_paths.append(out_file)

    dur_sec, mean_db = measure_audio(saved_paths[0])
    print(f"\nGenerated: {monthly_filename} | size={len(audio_bytes):,} bytes | duration={dur_sec:.2f}s | mean_volume={mean_db:.1f} dB")

    if not args.no_apply:
        meta = {
            "month": ym,
            "season_theme": preset["label_ja"],
            "source_file": monthly_filename,
            "current_file": "morning_news_current.mp3",
            "model": "lyria-3.5",
            "duration_sec": dur_sec,
            "mean_volume_db": mean_db,
            "recommended_job_bgm": {
                "paths": ["bgm/morning_news_current.mp3"],
                "target_db": -14.0,
                "volume": 0.09,
                "crossfade": 2.5,
                "credits": [f"朝刊オリジナルBGM {year_str}年{month_num}月版（Google Lyria 3.5 生成）"],
            },
            "updated_at": dt.date.today().isoformat(),
        }
        meta_json = json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
        for d in target_dirs:
            shutil.copy2(d / monthly_filename, d / "morning_news_current.mp3")
            (d / "morning_news_current.json").write_text(meta_json, encoding="utf-8")
        print("Updated morning_news_current.mp3 and morning_news_current.json in:")
        for d in target_dirs:
            print(f"  - {d}")


if __name__ == "__main__":
    main()
