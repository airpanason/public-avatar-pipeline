import argparse
import atexit
from dataclasses import dataclass, field
import datetime
import hashlib
import http.client
import json
import os
import shutil
import sys
import time
from typing import Optional

from tqdm import tqdm
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

# Ensure UTF-8 output on Windows consoles even with Japanese paths/titles
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# =============================================================
# YouTube API Upload Launcher v3 (Multi-Project Hybrid Auto-Uploader)
#
# v2からの拡張点:
#  1. 複数プロジェクト対応（各サブフォルダの project.json を自動検出）
#  2. ハイブリッド実行（--once 単発/タスクスケジューラ用 + --watch 常駐監視）
#  3. 動画別メタデータ（<動画名>.meta.json によるタイトル・概要欄・タグ上書き）
#  4. 高速フィンガープリント + upload_log.jsonl による重複アップロード防止
#  5. ドライラン（--dry-run）とステータス確認（--status）で安全な事前検証
#  6. 既存の単発CLI / run_upload.bat との100%後方互換性を維持
# =============================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CLIENT_SECRETS = os.path.join(BASE_DIR, "client_secret.json")
DEFAULT_TOKEN_FILE = os.path.join(BASE_DIR, "token.json")
LOG_FILE = os.path.join(BASE_DIR, "upload_log.jsonl")
LOCK_FILE = os.path.join(BASE_DIR, ".watcher.lock")

# Legacy v2 defaults (used when invoked without --project in single-file mode)
CATEGORY_ID = "22"  # 22 = People & Blogs
DEFAULT_TAGS = ["解説動画", "アバター動画"]
PRIVACY_STATUS = "unlisted"
MADE_FOR_KIDS = False

DEFAULT_EXTENSIONS = [".mp4", ".mov", ".mkv", ".webm"]
TEMP_SUFFIXES = (".crswap", ".part", ".tmp")

CHUNK_SIZE = 1024 * 1024 * 8   # 8MB（256KBの倍数であること）
MAX_RETRIES = 50               # 再試行可能なエラーの上限（v1/v2踏襲）
UNKNOWN_ERROR_RETRIES = 3      # 原因不明のエラーはここまで
RETRY_INTERVAL = 10            # 秒
RETRY_INTERVAL_MAX = 120       # 秒

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

# 再試行して意味があるHTTPステータス（切断・混雑・サーバー側一時障害）
RETRIABLE_STATUS = {408, 429, 500, 502, 503, 504}


@dataclass
class ProjectConfig:
    project_name: str
    project_dir: str
    enabled: bool = True
    watch_dir: str = "."
    extensions: list = field(default_factory=lambda: list(DEFAULT_EXTENSIONS))
    recursive: bool = False
    privacy_status: str = "unlisted"
    category_id: str = "22"
    default_tags: list = field(default_factory=list)
    made_for_kids: bool = False
    title_template: str = "{stem}"
    description_template: str = ""
    after_upload: str = "move"
    uploaded_dir: str = "uploaded"
    failed_dir: str = "failed"
    client_secret: str = ""
    token_file: str = ""
    playlist_id: Optional[str] = None


def resolve_path(path_value: Optional[str], base: str, fallback: str) -> str:
    if not path_value:
        return os.path.abspath(fallback)
    expanded = os.path.expanduser(path_value)
    if os.path.isabs(expanded):
        return os.path.abspath(expanded)
    return os.path.abspath(os.path.join(base, expanded))


def is_retriable_error(error) -> bool:
    """待てば回復する見込みがあるエラーかどうかを判定する。"""
    if isinstance(error, HttpError):
        status = getattr(getattr(error, "resp", None), "status", None)
        return status in RETRIABLE_STATUS
    if isinstance(error, (ConnectionError, TimeoutError, OSError, http.client.HTTPException)):
        return True
    return False


def check_local_credentials(client_secrets_file: str, token_file: str) -> tuple[bool, str]:
    """シークレット内容を出力せず、ローカル認証ファイルの存在とJSON妥当性だけ確認する。"""
    issues = []
    if not os.path.exists(client_secrets_file):
        issues.append(f"client_secret missing: {client_secrets_file}")
    else:
        try:
            with open(client_secrets_file, "r", encoding="utf-8") as f:
                json.load(f)
        except Exception as e:
            issues.append(f"client_secret invalid JSON ({e})")

    if not os.path.exists(token_file):
        issues.append(f"token missing (browser OAuth needed on first live run): {token_file}")
    else:
        try:
            with open(token_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or ("refresh_token" not in data and "token" not in data):
                issues.append(f"token missing expected fields: {token_file}")
        except Exception as e:
            issues.append(f"token invalid JSON ({e})")

    if issues:
        return False, "; ".join(issues)
    return True, "OK (client_secret & token valid JSON)"


def load_credentials(client_secrets_file: str = DEFAULT_CLIENT_SECRETS, token_file: str = DEFAULT_TOKEN_FILE):
    client_secrets_file = resolve_path(client_secrets_file, BASE_DIR, DEFAULT_CLIENT_SECRETS)
    token_file = resolve_path(token_file, BASE_DIR, DEFAULT_TOKEN_FILE)
    credentials = None

    token_has_all_scopes = False
    if os.path.exists(token_file):
        try:
            with open(token_file, "r", encoding="utf-8") as tf_r:
                token_scopes = set(json.load(tf_r).get("scopes", []))
            token_has_all_scopes = set(SCOPES).issubset(token_scopes)
        except Exception:
            token_has_all_scopes = False
        credentials = Credentials.from_authorized_user_file(token_file, SCOPES)

    if not credentials or not credentials.valid or not token_has_all_scopes:
        if credentials and credentials.expired and credentials.refresh_token and token_has_all_scopes:
            print("\n[Auth] Refreshing access token...")
            credentials.refresh(Request())
        else:
            print("\n[Auth] Launching browser for authentication...")
            flow = InstalledAppFlow.from_client_secrets_file(client_secrets_file, SCOPES)
            credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")

        token_parent = os.path.dirname(token_file)
        if token_parent:
            os.makedirs(token_parent, exist_ok=True)
        with open(token_file, "w", encoding="utf-8") as token:
            token.write(credentials.to_json())

    return credentials


def get_authenticated_service(client_secrets_file: str = DEFAULT_CLIENT_SECRETS, token_file: str = DEFAULT_TOKEN_FILE):
    credentials = load_credentials(client_secrets_file, token_file)
    service = build("youtube", "v3", credentials=credentials)
    try:
        service.channels().list(part="id", mine=True).execute()
        print("[Auth] Authentication Successful! Connection verified.")
    except Exception as e:
        print(f"[Auth Error] Authentication failed: {e}")
        sys.exit(1)

    return service, credentials


def discover_projects(project_filter: Optional[str] = None) -> list[ProjectConfig]:
    """BASE_DIR 直下のサブディレクトリから project.json を検出して読み込む。"""
    projects: list[ProjectConfig] = []
    if not os.path.isdir(BASE_DIR):
        return projects

    for entry in sorted(os.listdir(BASE_DIR)):
        proj_dir = os.path.join(BASE_DIR, entry)
        if not os.path.isdir(proj_dir):
            continue
        cfg_path = os.path.join(proj_dir, "project.json")
        if not os.path.isfile(cfg_path):
            continue
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception as e:
            print(f"[Warning] Failed to parse {cfg_path}: {e}")
            continue

        pname = str(raw.get("project_name") or entry)
        if project_filter and pname != project_filter and entry != project_filter:
            continue

        watch_dir = resolve_path(raw.get("watch_dir", "."), proj_dir, proj_dir)
        uploaded_dir = resolve_path(raw.get("uploaded_dir", "uploaded"), watch_dir, os.path.join(watch_dir, "uploaded"))
        failed_dir = resolve_path(raw.get("failed_dir", "failed"), watch_dir, os.path.join(watch_dir, "failed"))
        client_secret = resolve_path(raw.get("client_secret"), proj_dir, DEFAULT_CLIENT_SECRETS)
        token_file = resolve_path(raw.get("token_file"), proj_dir, DEFAULT_TOKEN_FILE)

        exts = raw.get("extensions", DEFAULT_EXTENSIONS)
        norm_exts = [e.lower() if e.startswith(".") else f".{e.lower()}" for e in exts]

        projects.append(
            ProjectConfig(
                project_name=pname,
                project_dir=proj_dir,
                enabled=bool(raw.get("enabled", True)),
                watch_dir=watch_dir,
                extensions=norm_exts,
                recursive=bool(raw.get("recursive", False)),
                privacy_status=str(raw.get("privacy_status", "unlisted")),
                category_id=str(raw.get("category_id", "22")),
                default_tags=[str(t) for t in raw.get("default_tags", [])],
                made_for_kids=bool(raw.get("made_for_kids", False)),
                title_template=str(raw.get("title_template", "{stem}")),
                description_template=str(raw.get("description_template", "")),
                after_upload=str(raw.get("after_upload", "move")),
                uploaded_dir=uploaded_dir,
                failed_dir=failed_dir,
                client_secret=client_secret,
                token_file=token_file,
                playlist_id=raw.get("playlist_id") or None,
            )
        )
    return projects


def scan_project_videos(proj: ProjectConfig) -> list[str]:
    """watch_dir 内の動画ファイルを検出する（uploaded_dir / failed_dir / 一時ファイルは除外）。"""
    if not os.path.isdir(proj.watch_dir):
        return []

    excluded_dirs = {
        os.path.normcase(os.path.abspath(proj.uploaded_dir)),
        os.path.normcase(os.path.abspath(proj.failed_dir)),
    }
    ext_set = set(proj.extensions)
    found: list[str] = []

    def is_candidate(fname: str) -> bool:
        if fname.startswith(".") or fname.startswith("~"):
            return False
        lower = fname.lower()
        if any(lower.endswith(suf) for suf in TEMP_SUFFIXES):
            return False
        _, ext = os.path.splitext(lower)
        return ext in ext_set

    if proj.recursive:
        for root, dirs, files in os.walk(proj.watch_dir):
            dirs[:] = [
                d for d in sorted(dirs)
                if not d.startswith(".")
                and os.path.normcase(os.path.abspath(os.path.join(root, d))) not in excluded_dirs
            ]
            for fn in sorted(files):
                if is_candidate(fn):
                    found.append(os.path.join(root, fn))
    else:
        for fn in sorted(os.listdir(proj.watch_dir)):
            full = os.path.join(proj.watch_dir, fn)
            if os.path.isfile(full) and is_candidate(fn):
                found.append(full)

    return found


def compute_file_fingerprint(file_path: str) -> str:
    """file_size + 先頭1MB + 末尾1MB から高速にSHA-256フィンガープリントを計算する。"""
    size = os.path.getsize(file_path)
    chunk = 1024 * 1024
    h = hashlib.sha256()
    h.update(str(size).encode("utf-8"))
    with open(file_path, "rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(0, size - chunk))
            h.update(f.read(chunk))
    return h.hexdigest()[:24]


def load_uploaded_index() -> tuple[set[str], set[tuple[str, int]], list[dict]]:
    """upload_log.jsonl を読み込み、フィンガープリントと (正規化パス, サイズ) を索引化する。"""
    fingerprints: set[str] = set()
    path_sizes: set[tuple[str, int]] = set()
    records: list[dict] = []

    if not os.path.exists(LOG_FILE):
        return fingerprints, path_sizes, records

    with open(LOG_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            records.append(rec)
            fp = rec.get("fingerprint")
            if fp:
                fingerprints.add(str(fp))
            fpath = rec.get("file_path")
            fsize = rec.get("file_size")
            if fpath and isinstance(fsize, int):
                norm_p = os.path.normcase(os.path.abspath(str(fpath)))
                path_sizes.add((norm_p, fsize))

    return fingerprints, path_sizes, records


def is_already_uploaded(file_path: str, file_size: int, fingerprint: str, fp_set: set, ps_set: set) -> bool:
    if fingerprint and fingerprint in fp_set:
        return True
    norm_p = os.path.normcase(os.path.abspath(file_path))
    return (norm_p, file_size) in ps_set


def resolve_video_metadata(video_path: str, proj: ProjectConfig) -> dict:
    """project.json のテンプレートと <stem>.meta.json サイドカーを統合してメタデータを決定する。"""
    filename = os.path.basename(video_path)
    stem, _ = os.path.splitext(filename)
    today_str = datetime.date.today().isoformat()
    placeholders = {
        "stem": stem,
        "filename": filename,
        "project": proj.project_name,
        "date": today_str,
    }

    try:
        title = proj.title_template.format(**placeholders)
    except Exception:
        title = stem
    try:
        description = proj.description_template.format(**placeholders)
    except Exception:
        description = proj.description_template

    tags = list(proj.default_tags)
    category_id = proj.category_id
    privacy_status = proj.privacy_status
    made_for_kids = proj.made_for_kids
    playlist_id = proj.playlist_id
    meta_source = "project.json"

    sidecar_path = os.path.splitext(video_path)[0] + ".meta.json"
    sc: dict = {}
    if os.path.isfile(sidecar_path):
        try:
            with open(sidecar_path, "r", encoding="utf-8") as f:
                sc = json.load(f)
            if sc.get("title"):
                title = str(sc["title"])
            if "description" in sc and sc["description"] is not None:
                description = str(sc["description"])
            if "tags" in sc and isinstance(sc["tags"], list):
                tags = [str(t) for t in sc["tags"]]
            if sc.get("category_id"):
                category_id = str(sc["category_id"])
            if sc.get("privacy_status"):
                privacy_status = str(sc["privacy_status"])
            if "made_for_kids" in sc:
                made_for_kids = bool(sc["made_for_kids"])
            if "playlist_id" in sc:
                playlist_id = sc["playlist_id"] or None
            meta_source = os.path.basename(sidecar_path)
        except Exception as e:
            print(f"[Warning] Failed to parse sidecar {sidecar_path}: {e}")

    title = title.strip() or stem
    if len(title) > 100:
        print(f"[Warning] Title exceeds 100 chars ({len(title)}). Truncating to 100 chars.")
        title = title[:100]

    thumbnail_path = resolve_thumbnail_path(video_path, sc)

    return {
        "title": title,
        "description": description,
        "tags": tags,
        "category_id": category_id,
        "privacy_status": privacy_status,
        "made_for_kids": made_for_kids,
        "playlist_id": playlist_id,
        "sidecar_path": sidecar_path if os.path.isfile(sidecar_path) else None,
        "thumbnail_path": thumbnail_path,
        "meta_source": meta_source,
    }


def resolve_thumbnail_path(video_path: str, sc: Optional[dict] = None) -> Optional[str]:
    """サイドカーの thumbnail 指定または標準命名規則からサムネイル画像パスを解決する。"""
    video_dir = os.path.dirname(os.path.abspath(video_path))
    stem = os.path.splitext(os.path.basename(video_path))[0]
    exts = (".jpg", ".jpeg", ".png", ".webp")

    if sc and sc.get("thumbnail"):
        cand = resolve_path(str(sc["thumbnail"]), video_dir, str(sc["thumbnail"]))
        if os.path.isfile(cand):
            return cand

    candidates = [os.path.join(video_dir, f"{stem}{ext}") for ext in exts]
    if stem.startswith("video_"):
        short_stem = stem[len("video_"):]
        candidates.extend(os.path.join(video_dir, f"thumb_{short_stem}{ext}") for ext in exts)
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def is_file_ready(video_path: str, settle_seconds: float = 5.0) -> tuple[bool, int, str]:
    """単発チェックで動画が書き出し完了・ロック解除済みかを確認する。"""
    for suf in TEMP_SUFFIXES:
        if os.path.exists(video_path + suf):
            return False, 0, f"temp file exists ({suf})"

    if not os.path.exists(video_path):
        return False, 0, "file missing"

    try:
        size_first = os.path.getsize(video_path)
    except OSError as e:
        return False, 0, f"stat failed ({e})"

    if size_first <= 0:
        return False, 0, "file is empty (0 bytes)"

    # test_lock.py 由来: 他プロセスが書き込みロックを保持していないか確認
    try:
        with open(video_path, "a+b"):
            pass
    except OSError:
        return False, size_first, "file locked by another process"

    if settle_seconds > 0:
        time.sleep(settle_seconds)

    for suf in TEMP_SUFFIXES:
        if os.path.exists(video_path + suf):
            return False, 0, f"temp file appeared ({suf})"

    try:
        size_second = os.path.getsize(video_path)
        with open(video_path, "a+b"):
            pass
    except OSError:
        return False, size_first, "file locked during settle check"

    if size_first != size_second:
        return False, size_second, f"file still growing ({size_first} -> {size_second})"

    return True, size_second, "ready"


def wait_for_export_complete(video_path: str, swap_path: str, settle_seconds: float = 5.0) -> int:
    """レガシー単発モード用: 書き出し完了（.crswap消失 + ロック解除 + サイズ安定）を待機する。"""
    last_state = None
    last_print_at = 0.0

    def report(state: str, message: str):
        nonlocal last_state, last_print_at
        now = time.time()
        if state != last_state or now - last_print_at >= 60:
            print(f"[{time.strftime('%H:%M:%S')}] {message}")
            last_state = state
            last_print_at = now

    while True:
        if os.path.exists(swap_path):
            report("exporting", "[Waiting] .crswap exists (exporting)...")
            time.sleep(10)
            continue

        if not os.path.exists(video_path):
            report("no_file", "[Waiting] Swap disappeared but target video not found yet...")
            time.sleep(5)
            continue

        ready, size_now, reason = is_file_ready(video_path, settle_seconds=settle_seconds)
        if ready:
            print(f"\n[{time.strftime('%H:%M:%S')}] [Ready] Export complete. File size stable at {size_now:,} bytes.")
            return size_now

        report(reason, f"[Waiting] {reason}...")
        time.sleep(5)


def append_upload_log(entry: dict):
    """アップロード結果を upload_log.jsonl に1行追記する（失敗しても本処理は止めない）。"""
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print(f"[Log] Saved to {LOG_FILE}")
    except OSError as e:
        print(f"[Log Warning] Could not write log file: {e}")


def move_to_archive(
    video_path: str,
    sidecar_path: Optional[str],
    dest_dir: str,
    thumbnail_path: Optional[str] = None,
) -> str:
    """アップロード済み動画（と存在すれば .meta.json / サムネイル）を dest_dir へ移動する。"""
    os.makedirs(dest_dir, exist_ok=True)
    base_name = os.path.basename(video_path)
    target_path = os.path.join(dest_dir, base_name)
    if os.path.exists(target_path):
        stem, ext = os.path.splitext(base_name)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target_path = os.path.join(dest_dir, f"{stem}_{stamp}{ext}")

    shutil.move(video_path, target_path)
    if sidecar_path and os.path.isfile(sidecar_path):
        side_dest = os.path.splitext(target_path)[0] + ".meta.json"
        shutil.move(sidecar_path, side_dest)
    if thumbnail_path and os.path.isfile(thumbnail_path):
        thumb_ext = os.path.splitext(thumbnail_path)[1]
        thumb_dest = os.path.join(dest_dir, os.path.basename(thumbnail_path))
        if os.path.exists(thumb_dest):
            thumb_dest = os.path.splitext(target_path)[0] + thumb_ext
        shutil.move(thumbnail_path, thumb_dest)
    return target_path


def set_video_thumbnail(youtube, video_id: str, thumbnail_path: str):
    """サムネイル画像を設定する（失敗しても動画アップロード成功自体は維持する）。"""
    ext = os.path.splitext(thumbnail_path)[1].lower()
    mime_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }
    mimetype = mime_map.get(ext, "image/jpeg")
    try:
        youtube.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(thumbnail_path, mimetype=mimetype),
        ).execute()
        print(f"[Thumbnail] Set thumbnail for {video_id}: {os.path.basename(thumbnail_path)}")
    except Exception as e:
        print(f"[Thumbnail Warning] Upload succeeded, but could not set thumbnail ({os.path.basename(thumbnail_path)}): {e}")


def add_video_to_playlist(youtube, video_id: str, playlist_id: str):
    """再生リストIDが指定されている場合に追加を試みる（スコープ不足等でもアップロード成功は維持）。"""
    try:
        youtube.playlistItems().insert(
            part="snippet",
            body={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
        ).execute()
        print(f"[Playlist] Added {video_id} to playlist {playlist_id}")
    except Exception as e:
        print(f"[Playlist Warning] Upload succeeded, but could not add to playlist {playlist_id}: {e}")


def initialize_upload(
    youtube,
    file_path: str,
    title: str,
    description: str,
    tags: Optional[list] = None,
    category_id: str = CATEGORY_ID,
    privacy_status: str = PRIVACY_STATUS,
    made_for_kids: bool = MADE_FOR_KIDS,
    project_name: str = "legacy",
    fingerprint: Optional[str] = None,
    playlist_id: Optional[str] = None,
    thumbnail_path: Optional[str] = None,
):
    tags = DEFAULT_TAGS if tags is None else tags
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": category_id,
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": made_for_kids,
        },
    }

    media = MediaFileUpload(file_path, chunksize=CHUNK_SIZE, resumable=True, mimetype="video/*")

    print(f"\n[API] Starting upload ({project_name}): {title}")
    request = youtube.videos().insert(
        part=",".join(body.keys()),
        body=body,
        media_body=media,
    )

    total_size = os.path.getsize(file_path)
    if fingerprint is None:
        fingerprint = compute_file_fingerprint(file_path)

    retry_count = 0
    unknown_count = 0
    response = None
    last_bytes_sent = 0

    with tqdm(total=total_size, unit="B", unit_scale=True, desc="Uploading",
              bar_format="{l_bar}{bar:40}{r_bar}") as pbar:
        while response is None:
            try:
                status, response = request.next_chunk(num_retries=10)
                if status:
                    current_bytes = status.resumable_progress
                    if current_bytes > last_bytes_sent:
                        pbar.update(current_bytes - last_bytes_sent)
                        last_bytes_sent = current_bytes
                retry_count = 0
                unknown_count = 0

            except Exception as e:
                if is_retriable_error(e):
                    retry_count += 1
                    if retry_count > MAX_RETRIES:
                        print(f"\n[Error] Maximum retry limit ({MAX_RETRIES}) reached. Upload failed.")
                        raise
                    wait = min(RETRY_INTERVAL * (2 ** min(retry_count - 1, 3)), RETRY_INTERVAL_MAX)
                    print(f"\n[Warning] Temporary error ({e}). Retrying ({retry_count}/{MAX_RETRIES}) in {wait}s...")
                    time.sleep(wait)
                    continue

                if not isinstance(e, HttpError):
                    unknown_count += 1
                    if unknown_count <= UNKNOWN_ERROR_RETRIES:
                        print(f"\n[Warning] Unexpected error ({e}). Retrying ({unknown_count}/{UNKNOWN_ERROR_RETRIES}) in {RETRY_INTERVAL}s...")
                        time.sleep(RETRY_INTERVAL)
                        continue

                print(f"\n[Error] Non-retriable error. Stopping without retry: {e}")
                raise

        pbar.n = total_size
        pbar.refresh()

    video_id = response.get("id")
    print(f"\n[Success] Upload completed! Video ID: {video_id}")
    print(f"          Watch ({privacy_status}): https://youtu.be/{video_id}")
    print(f"          Studio: https://studio.youtube.com/video/{video_id}/edit")

    if playlist_id:
        add_video_to_playlist(youtube, video_id, playlist_id)

    if thumbnail_path and os.path.isfile(thumbnail_path):
        set_video_thumbnail(youtube, video_id, thumbnail_path)

    append_upload_log({
        "uploaded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "video_id": video_id,
        "title": title,
        "file_path": file_path,
        "file_size": total_size,
        "privacy": privacy_status,
        "url": f"https://youtu.be/{video_id}",
        "project": project_name,
        "fingerprint": fingerprint,
        "category_id": category_id,
        "tags": tags,
        "thumbnail": os.path.basename(thumbnail_path) if (thumbnail_path and os.path.isfile(thumbnail_path)) else None,
    })

    return video_id


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def acquire_watcher_lock() -> bool:
    """多重起動を防ぐためのシングルインスタンスロックを取得する。"""
    if os.path.exists(LOCK_FILE):
        try:
            with open(LOCK_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            old_pid = int(data.get("pid", 0))
            if _is_pid_running(old_pid):
                print(f"[Watcher] Another watcher instance is already running (PID {old_pid}). Exiting.")
                return False
            print(f"[Watcher] Removing stale lock file (PID {old_pid} not running).")
        except Exception:
            print("[Watcher] Removing unreadable stale lock file.")
        try:
            os.remove(LOCK_FILE)
        except OSError:
            pass

    with open(LOCK_FILE, "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, f)

    atexit.register(release_watcher_lock)
    return True


def release_watcher_lock():
    try:
        if os.path.exists(LOCK_FILE):
            with open(LOCK_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if int(data.get("pid", 0)) == os.getpid():
                os.remove(LOCK_FILE)
    except Exception:
        pass


def print_dry_run_summary(proj: ProjectConfig, video_path: str, file_size: int, fp: str, meta: dict, status_label: str, cred_msg: str):
    desc_preview = meta["description"].replace("\r\n", "\n").strip().splitlines()
    desc_head = desc_preview[0] if desc_preview else "(empty)"
    if len(desc_head) > 70:
        desc_head = desc_head[:70] + "..."
    dest_preview = os.path.join(proj.uploaded_dir, os.path.basename(video_path)) if proj.after_upload == "move" else "(keep in place)"

    print("  -------------------------------------------------")
    print(f"  [DRY-RUN] Status       : {status_label}")
    print(f"  Project                : {proj.project_name}")
    print(f"  File                   : {video_path}")
    print(f"  Size / Fingerprint     : {file_size:,} bytes / {fp}")
    print(f"  Metadata Source        : {meta['meta_source']}")
    print(f"  Title ({len(meta['title'])}/100)       : {meta['title']}")
    print(f"  Privacy / Category     : {meta['privacy_status']} / category {meta['category_id']} (kids={meta['made_for_kids']})")
    print(f"  Tags                   : {meta['tags']}")
    print(f"  Thumbnail              : {os.path.basename(meta['thumbnail_path']) if meta.get('thumbnail_path') else '(none)'}")
    print(f"  Description (1st line) : {desc_head} ({len(meta['description'])} chars total)")
    print(f"  After Upload           : {proj.after_upload} -> {dest_preview}")
    print(f"  Local Credentials      : {cred_msg}")
    print("  -------------------------------------------------")


def process_scan_cycle(
    projects: list[ProjectConfig],
    dry_run: bool = False,
    settle_seconds: float = 5.0,
    force: bool = False,
    check_auth: bool = False,
    session_failed: Optional[set] = None,
) -> dict:
    fp_set, ps_set, _ = load_uploaded_index()
    service_cache: dict[tuple[str, str], tuple] = {}
    stats = {"scanned": 0, "new": 0, "uploaded": 0, "skipped": 0, "waiting": 0, "failed": 0}

    for proj in projects:
        if not proj.enabled:
            continue
        videos = scan_project_videos(proj)
        for vp in videos:
            if session_failed and vp in session_failed:
                continue
            stats["scanned"] += 1
            ready, fsize, reason = is_file_ready(vp, settle_seconds=settle_seconds)
            if not ready:
                stats["waiting"] += 1
                print(f"[{time.strftime('%H:%M:%S')}] [Waiting] {proj.project_name}/{os.path.basename(vp)}: {reason}")
                continue

            fp = compute_file_fingerprint(vp)
            dup = is_already_uploaded(vp, fsize, fp, fp_set, ps_set)
            meta = resolve_video_metadata(vp, proj)

            if dup and not force:
                stats["skipped"] += 1
                if dry_run:
                    _, cred_msg = check_local_credentials(proj.client_secret, proj.token_file)
                    print_dry_run_summary(proj, vp, fsize, fp, meta, "SKIP (already in upload_log.jsonl)", cred_msg)
                else:
                    print(f"[{time.strftime('%H:%M:%S')}] [Skip] Already uploaded: {os.path.basename(vp)}")
                continue

            stats["new"] += 1

            if dry_run:
                ok_cred, cred_msg = check_local_credentials(proj.client_secret, proj.token_file)
                if check_auth and ok_cred:
                    key = (proj.client_secret, proj.token_file)
                    if key not in service_cache:
                        service_cache[key] = get_authenticated_service(proj.client_secret, proj.token_file)
                    cred_msg = "OK (live YouTube OAuth verified)"
                print_dry_run_summary(proj, vp, fsize, fp, meta, "NEW (ready to upload)", cred_msg)
                continue

            # Live upload
            key = (proj.client_secret, proj.token_file)
            try:
                if key not in service_cache:
                    service_cache[key] = get_authenticated_service(proj.client_secret, proj.token_file)
                service, creds = service_cache[key]
                if not creds.valid:
                    print("\n[Auth] Access token expired. Refreshing before upload...")
                    service_cache[key] = get_authenticated_service(proj.client_secret, proj.token_file)
                    service, creds = service_cache[key]

                initialize_upload(
                    service,
                    vp,
                    meta["title"],
                    meta["description"],
                    tags=meta["tags"],
                    category_id=meta["category_id"],
                    privacy_status=meta["privacy_status"],
                    made_for_kids=meta["made_for_kids"],
                    project_name=proj.project_name,
                    fingerprint=fp,
                    playlist_id=meta["playlist_id"],
                    thumbnail_path=meta.get("thumbnail_path"),
                )
                fp_set.add(fp)
                ps_set.add((os.path.normcase(os.path.abspath(vp)), fsize))
                stats["uploaded"] += 1

                if proj.after_upload == "move":
                    moved_to = move_to_archive(
                        vp,
                        meta["sidecar_path"],
                        proj.uploaded_dir,
                        thumbnail_path=meta.get("thumbnail_path"),
                    )
                    print(f"[Archive] Moved to {moved_to}")

            except Exception as e:
                stats["failed"] += 1
                if session_failed is not None:
                    session_failed.add(vp)
                print(f"[Error] Upload failed for {vp}: {e}")

    return stats


def run_status(project_filter: Optional[str] = None):
    print("===================================================")
    print("  YouTube Auto-Uploader v3  |  Project Status")
    print("===================================================")
    print(f"Base Dir : {BASE_DIR}")
    print(f"Log File : {LOG_FILE}")

    _, _, records = load_uploaded_index()
    print(f"Logged Uploads : {len(records)} record(s)")
    if os.path.exists(LOCK_FILE):
        print(f"Watcher Lock   : PRESENT ({LOCK_FILE})")
    else:
        print("Watcher Lock   : None")

    projects = discover_projects(project_filter)
    if not projects:
        print("\nNo project.json profiles found.")
        return

    print(f"\nDiscovered Projects ({len(projects)}):")
    for p in projects:
        state = "ENABLED " if p.enabled else "DISABLED"
        vids = scan_project_videos(p)
        ok_cred, cred_msg = check_local_credentials(p.client_secret, p.token_file)
        print(f"  [{state}] {p.project_name}")
        print(f"    watch_dir : {p.watch_dir}")
        print(f"    pending   : {len(vids)} file(s)")
        print(f"    settings  : privacy={p.privacy_status}, category={p.category_id}, after_upload={p.after_upload}")
        print(f"    auth      : {cred_msg}")


def run_once_mode(args):
    mode_tag = "DRY-RUN" if args.dry_run else "LIVE"
    print("===================================================")
    print(f"  YouTube Auto-Uploader v3  |  --once ({mode_tag})")
    print("===================================================")
    projects = discover_projects(args.project)
    enabled_projects = [p for p in projects if p.enabled]
    if not enabled_projects:
        print("[Info] No enabled projects matched.")
        return
    stats = process_scan_cycle(
        enabled_projects,
        dry_run=args.dry_run,
        settle_seconds=args.settle_seconds,
        force=args.force,
        check_auth=args.check_auth,
    )
    print(f"\n[Summary] scanned={stats['scanned']} new={stats['new']} uploaded={stats['uploaded']} skipped={stats['skipped']} waiting={stats['waiting']} failed={stats['failed']}")


def run_watch_mode(args):
    mode_tag = "DRY-RUN" if args.dry_run else "LIVE"
    print("===================================================")
    print(f"  YouTube Auto-Uploader v3  |  --watch ({mode_tag})")
    print("===================================================")
    if not acquire_watcher_lock():
        sys.exit(1)

    session_failed: set[str] = set()
    cycle = 0
    try:
        while True:
            cycle += 1
            projects = [p for p in discover_projects(args.project) if p.enabled]
            print(f"\n[{time.strftime('%H:%M:%S')}] [Cycle {cycle}] Scanning {len(projects)} enabled project(s)...")
            stats = process_scan_cycle(
                projects,
                dry_run=args.dry_run,
                settle_seconds=args.settle_seconds,
                force=args.force,
                check_auth=args.check_auth,
                session_failed=session_failed,
            )
            print(f"[{time.strftime('%H:%M:%S')}] [Cycle {cycle}] scanned={stats['scanned']} new={stats['new']} uploaded={stats['uploaded']} skipped={stats['skipped']} waiting={stats['waiting']} failed={stats['failed']}")

            if args.max_cycles and cycle >= args.max_cycles:
                print(f"[Watcher] Reached --max-cycles ({args.max_cycles}). Stopping cleanly.")
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n[Watcher] Stopped by user (Ctrl+C).")
    finally:
        release_watcher_lock()


def run_legacy_single_mode(args, positional: list[str]):
    print("===================================================")
    print("  YouTube API Upload Launcher v3 (Single-File Mode)")
    print("===================================================")

    video_path = positional[0].strip() if len(positional) > 0 and positional[0].strip() != "" else ""
    title = positional[1].strip() if len(positional) > 1 and positional[1].strip() != "" else ""
    description = positional[2] if len(positional) > 2 and positional[2].strip() != "" else ""

    if not video_path:
        print("")
        video_path = input("Input Video Path (or Drag and Drop file here): ")
    video_path = video_path.strip('"').strip()

    proj: Optional[ProjectConfig] = None
    if args.project:
        matches = discover_projects(args.project)
        if not matches:
            print(f"[Error] Project '{args.project}' not found.")
            sys.exit(1)
        proj = matches[0]
    else:
        proj = ProjectConfig(
            project_name="legacy",
            project_dir=BASE_DIR,
            privacy_status=args.privacy or PRIVACY_STATUS,
            category_id=CATEGORY_ID,
            default_tags=list(DEFAULT_TAGS),
            made_for_kids=MADE_FOR_KIDS,
            client_secret=DEFAULT_CLIENT_SECRETS,
            token_file=DEFAULT_TOKEN_FILE,
        )

    if args.privacy:
        proj.privacy_status = args.privacy

    if not title:
        print("")
        title = input("Input Video Title: ")
    while not title.strip() or len(title) > 100:
        if len(title) > 100:
            print(f"[Error] Title is {len(title)} characters. YouTube allows up to 100.")
        else:
            print("[Error] Title is required.")
        title = input("Input Video Title: ")

    if not description:
        print("")
        description = input("Input Video Description (Optional): ")

    swap_path = f"{video_path}.crswap"
    if args.dry_run:
        ready, fsize, reason = is_file_ready(video_path, settle_seconds=args.settle_seconds)
        if not ready:
            print(f"[DRY-RUN] File not ready ({reason}): {video_path}")
            sys.exit(1)
        fp = compute_file_fingerprint(video_path)
        _, cred_msg = check_local_credentials(proj.client_secret, proj.token_file)
        meta = {
            "title": title.strip(),
            "description": description,
            "tags": proj.default_tags,
            "category_id": proj.category_id,
            "privacy_status": proj.privacy_status,
            "made_for_kids": proj.made_for_kids,
            "meta_source": "CLI/Interactive",
        }
        print_dry_run_summary(proj, video_path, fsize, fp, meta, "NEW (single-file dry-run)", cred_msg)
        return

    print("\nChecking Google Account Authentication...")
    service, credentials = get_authenticated_service(proj.client_secret, proj.token_file)

    print("\n---------------------------------------------------")
    print("  Monitoring temporary file...")
    print(f"  Target Video: {video_path}")
    print(f"  Watching Swap: {swap_path}")
    print("---------------------------------------------------")

    try:
        wait_for_export_complete(video_path, swap_path, settle_seconds=args.settle_seconds)
    except KeyboardInterrupt:
        print("\n[Stopped] Cancelled while waiting for the export.")
        sys.exit(130)

    if not credentials.valid:
        print("\n[Auth] Access token expired during the wait. Refreshing before upload...")
        service, credentials = get_authenticated_service(proj.client_secret, proj.token_file)

    try:
        initialize_upload(
            service,
            video_path,
            title.strip(),
            description,
            tags=proj.default_tags,
            category_id=proj.category_id,
            privacy_status=proj.privacy_status,
            made_for_kids=proj.made_for_kids,
            project_name=proj.project_name,
        )
    except Exception as e:
        print(f"\n[Error] API Execution failed: {e}")
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="YouTube API Upload Launcher v3 (Multi-Project Hybrid Auto-Uploader)")
    p.add_argument("--once", action="store_true", help="Scan enabled projects once and upload pending videos")
    p.add_argument("--watch", action="store_true", help="Continuously watch enabled projects for new videos")
    p.add_argument("--status", action="store_true", help="Show discovered projects, pending files, and credential status")
    p.add_argument("--project", type=str, default=None, help="Filter to a specific project name or folder")
    p.add_argument("--dry-run", action="store_true", help="Preview uploads without calling YouTube API or moving files")
    p.add_argument("--check-auth", action="store_true", help="Verify live OAuth connection even in --dry-run mode")
    p.add_argument("--force", action="store_true", help="Ignore upload_log.jsonl duplicate check")
    p.add_argument("--interval", type=float, default=10.0, help="Polling interval in seconds for --watch (default: 10)")
    p.add_argument("--settle-seconds", type=float, default=5.0, help="Seconds to confirm file size stability (default: 5)")
    p.add_argument("--max-cycles", type=int, default=0, help="Stop --watch after N cycles (0 = run indefinitely)")
    p.add_argument("--privacy", choices=["private", "unlisted", "public"], default=None, help="Override privacy in single-file mode")
    return p


if __name__ == "__main__":
    parser = build_parser()
    args, positional = parser.parse_known_args()

    if args.status:
        run_status(args.project)
    elif args.once:
        run_once_mode(args)
    elif args.watch:
        run_watch_mode(args)
    else:
        run_legacy_single_mode(args, positional)
