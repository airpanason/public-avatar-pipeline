---
name: youtube-avatar-video-ops
description: >-
  2人掛け合いアバター解説動画のローカル音声生成（AivisSpeech Engine）、
  口パク・字幕・BGM合成（render_local_avatar.py）、および YouTube 自動アップロード
  （upload_youtube.py v3）を一気通貫で実行するための標準運用スキルテンプレート。
---

# YouTube 2人アバター動画制作＆アップロード運用スキル（テンプレート）

## 1. パス・構成（環境に合わせて設定）

- **ローカル実行キット**: `./renderer/`
  - 話者設定: `./renderer/local_speakers.json`（`local_speakers.example.json` をコピーして作成）
  - 立ち絵素材: `./renderer/assets/`
  - BGM素材: `./renderer/bgm/`
- **YouTube アップローダー**: `./uploader/upload_youtube.py`
  - プロジェクト雛形: `./uploader/project.example.json`

---

## 2. 標準実行フロー

### Step 1: AivisSpeech 起動確認 & `tts-check`（文字表記QAゲート＋音声生成）
1. `http://127.0.0.1:10101/speakers` への疎通を確認する。
2. `tts-check` を実行する（冒頭で文字表記系QAゲートが必須実行される）:
   ```powershell
   python renderer/render_local_avatar.py tts-check `
     --job "<JOB_DIR>/job.json" --work-dir "<JOB_DIR>/work_out"
   ```
   - 途中で AivisSpeech Engine が切断した場合は、再起動後に `--force` なしで再実行すれば生成済み `line_XXX.wav` を再利用して続きから再開できる。
   - 単体で文字表記チェックのみ回したい場合は `render_local_avatar.py text-qa --job "<JOB_DIR>/job.json"` を使用する。

### Step 2: `render`（文字表記QA + 口パク・字幕・BGM合成 + 音量QA + ステージング）
音声確認後、以下を実行する:
```powershell
python renderer/render_local_avatar.py render `
  --job "<JOB_DIR>/job.json" --work-dir "<JOB_DIR>/work_out" `
  --stage-to "<UPLOAD_PROJECT_DIR>"
```
- **文字表記系QAゲート（必須）**: フォント未対応グリフ（`☒` 等）・視聴者向け禁止文字列・括弧未閉鎖・バックスラッシュ漏れ・行頭禁則違反を自動検証し、1件でも違反があれば停止する。
- **音量QA（`VIDEO-QA-001`）**: 15秒刻み `volumedetect`（`mean >= -35.0 dB` かつ `max < -0.5 dB`）を通過し、実測チャプター入りの `.meta.json` が生成・ステージングされる。

### Step 3: AI自己検収（任意: `self-qa`）
Gemini API（`GEMINI_API_KEY`）を使って 60点出荷基準の検収レポート（`self_qa_report.md`）を生成できる:
```powershell
python renderer/render_local_avatar.py self-qa --job "<JOB_DIR>/job.json"
```
- **A（公開ゲート）**: 事実誤認・文字化け・QA不合格・公開範囲ミス → 0件になるまで公開へ進まない。
- **B（次回メモ）**: 言い回しやテンポの好み等 → `next_memo_log.jsonl` へ残して次回改善に活かす。

### Step 4: ドライラン検証 & 本番アップロード
```powershell
python uploader/upload_youtube.py --once --project <PROJECT_NAME> --dry-run --settle-seconds 0
```
タイトル・概要欄・タグ・公開設定を確認したうえで、本番アップロードを実行する:
```powershell
python uploader/upload_youtube.py --once --project <PROJECT_NAME> --settle-seconds 0
```
