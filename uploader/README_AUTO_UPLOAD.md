# YouTube 自動アップローダー v3（マルチプロジェクト対応）

`upload_youtube.py` を単発手動実行（v2）から、**複数プロジェクト対応のハイブリッド自動アップロード構成（常駐監視 `--watch` ＋ 定期/単発実行 `--once`）**へ拡張しました。  
既存の `run_upload.bat` によるドラッグ＆ドロップ／単発実行もそのまま使えます。

---

## フォルダ構成

```text
upload/
├─ upload_youtube.py               # 本体（v3: --once / --watch / --status / 単発互換）
├─ upload_youtube_v2_20261107_bak.py # 旧v2バックアップ
├─ client_secret.json              # 既定のGoogle OAuthクライアント設定
├─ token.json                      # 既定の認証トークン
├─ upload_log.jsonl                # アップロード履歴（重複防止にも利用）
├─ run_dry_run.bat                 # ドライラン確認用（YouTube送信・移動なし）
├─ run_auto_once.bat               # 全有効PJを1回スキャンして自動アップ
├─ run_auto_watch.bat              # 常駐監視モード（10秒おきに検知・自動アップ）
├─ register_task.ps1               # Windowsタスクスケジューラ登録補助
├─ _template_project/
│  └─ project.json                 # 新規PJ用の雛形（enabled: false）
└─ movie_antigravity/
   ├─ project.json                 # Antigravity動画用PJ設定
   ├─ antigravity_intro_30s.mp4    # 30秒紹介動画
   ├─ antigravity_intro_30s.meta.json # 動画個別のタイトル・概要欄・タグ
   └─ uploaded/                    # アップロード完了後の自動移動先
```

---

## 使い方

### 1. 事前確認（ドライラン）
YouTubeへは送信せず、検知対象・タイトル・公開設定・重複判定を確認します。
- バッチ実行: `run_dry_run.bat` をダブルクリック
- コマンド: `python upload_youtube.py --once --dry-run`
- ステータス一覧: `python upload_youtube.py --status`

### 2. 自動アップロード（2通りの運用）

1. **常駐監視モード（置いたらすぐ上げる）**
   - `run_auto_watch.bat` を起動しておくと、10秒間隔で各PJフォルダを監視します。
   - `.crswap` / `.part` / `.tmp` の消失、他プロセスのファイルロック解除、5秒間のサイズ安定を確認してからアップロードします。
   - `.watcher.lock` により多重起動を自動防止します。
2. **定期／単発バッチ実行（タスクスケジューラ向け）**
   - `run_auto_once.bat` または `python upload_youtube.py --once` を実行します。
   - Windows タスクスケジューラに登録したい場合は、PowerShell で以下を実行します（5分おき実行の例）:
     ```powershell
     .\register_task.ps1 -Action Register -IntervalMinutes 5
     ```
     解除する場合:
     ```powershell
     .\register_task.ps1 -Action Unregister
     ```

### 3. 特定プロジェクトだけ実行したい場合
```bash
python upload_youtube.py --once --project movie_antigravity
```

---

## 他プロジェクト（PJ）への横展開方法

新しいジャンル・シリーズ・別チャンネルに展開する手順は2ステップです。

1. `_template_project` フォルダをコピーして、好きなPJ名（例: `my_channel_series`）にリネームする。
2. コピーしたフォルダ内の `project.json` を編集する:
   - `"enabled": true` に変更
   - `"project_name"`、`"privacy_status"`（`private` / `unlisted` / `public`）、`"category_id"`、`"default_tags"` を調整
   - 外部フォルダ（例: `D:\\Videos\\project_a`）を監視したい場合は `"watch_dir"` にそのパスを指定

### 動画ごとにタイトルや概要欄を変えたい場合
動画と同じ名前で `.meta.json` を置くと、`project.json` の設定を上書きできます。  
例: `race01.mp4` の横に `race01.meta.json` を作成:
```json
{
  "title": "富士ヒル試走 2026",
  "description": "概要欄のテキスト",
  "tags": ["サイクリング", "富士ヒル"],
  "privacy_status": "unlisted"
}
```

### PJごとに別のYouTubeチャンネルへ上げたい場合
そのPJの `project.json` 内で `client_secret` と `token_file` を専用パス（例: `"./client_secret.json"`, `"./token.json"`）に変更してください。初回実行時のみブラウザ認証が開き、以降は各PJの `token.json` で自動更新されます。
