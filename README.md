# AI × Local Avatar Video Pipeline

2人掛け合いアバター解説動画の生成から QA・YouTube アップロードまでを一気通貫で自動化するパイプラインの**設計思想と実装コード**です。

> [!NOTE]
> 本リポジトリは、実運用中の動画制作パイプラインから**設計思想・エンジン・QA機構**を公開用に切り出したものです。キャラクター立ち絵画像・BGM音源・APIキー・OAuth認証情報は含まれていません。

---

## 設計思想（Architecture & Design Principles）

### 1. クラウドAI（Stage 1）とローカル実行（Stage 2）の責務分離
```mermaid
flowchart LR
    A["Stage 1: クラウドAI / エージェント\n台本・スライドPNG・job.json生成"] --> B["Stage 2-1: tts-check\n文字表記QA + AivisSpeech音声合成"]
    B --> C{"人間による音声確認"}
    C -->|OK| D["Stage 2-2: render\n口パク・字幕・BGM合成 + 音量QA"]
    D --> E["Stage 3: self-qa / dry-run\nAI自己検収 + 事前ドライラン確認"]
    E -->|承認 go| F["Stage 4: upload_youtube.py\nYouTube Data API v3 限定公開"]
```

- **Stage 1（構成・台本）**：AI が得意な「調査・台本作成・スライド生成・`job.json` 出力」を担当。
- **Stage 2（音声・動画合成）**：コストゼロかつ決定論的に再現可能なローカルPC（AivisSpeech Engine + Python/numpy + FFmpeg）で実行。

### 2. 「作りっぱなし」にしない多段 QA ゲート設計
生成パイプラインの途中・最後に自動検査を組み込み、手戻りを最小化しています。

1. **文字表記 QA ゲート（`text-qa`）**
   - `tts-check` および `render` 冒頭で必須実行。
   - フォント未対応グリフ（`☒` 等）、視聴者向け禁止メタ表記、括弧未閉鎖、エスケープ漏れ、日本語の行頭禁則違反（`NO_LINE_START`）を自動検知し、1件でも違反があれば即停止します。
2. **音声合成の安全設計（`numpy` 結合 ＋ 再開可能キャッシュ）**
   - FFmpeg の `amix` + `adelay` による音量減衰・音ズレ問題を避けるため、`numpy` で 44.1kHz Stereo WAV を直接結合。
   - 音声生成中の Engine 切断に備え、生成済み `line_XXX.wav` をキャッシュして途中再開できます。
3. **音量 QA（`VIDEO-QA-001`）**
   - BGM は指定ターゲット（既定 `-14.0 dB`）へ自動正規化し、2.5秒クロスフェードでループ。
   - 出力 MP4 に対して 15秒刻みで `ffmpeg volumedetect` を実行し、無音区間欠落や音割れ（`mean >= -35.0 dB` かつ `max < -0.5 dB`）を自動検査します。
4. **AI 自己検収の 2分類（`self-qa`）**
   - Gemini API を用いて 60点出荷基準でチェックし、指摘を以下に自動分類します。
     - **Rank A（公開ゲート）**：事実誤認・文字化け・QA不合格・公開範囲ミス → 0件になるまで公開へ進まない。
     - **Rank B（次回メモ）**：言い回し・テンポ・好みの改善案 → 今回は直さず `next_memo_log.jsonl` に蓄積して次回へ活かす。

### 3. 人間承認ゲート（Human-in-the-Loop）
全自動アップロードは行わず、必ず `--dry-run` でタイトル・概要欄・タグ・チャプター・公開設定（既定 `unlisted`）を確認し、人間の明示的な承認後に本番アップロードを実行します。

---

## ディレクトリ構成

```text
.
├── .gitignore
├── README.md
├── requirements.txt
├── renderer/
│   ├── render_local_avatar.py           # 音声合成(tts-check) / 動画合成(render) / QA(text-qa, self-qa)
│   ├── motion_fx.py                     # OPアバン・ワイプトランジション・見出しバー演出
│   ├── generate_monthly_morning_bgm.py  # Lyria 3.5 による月次季節BGM自動生成（任意）
│   ├── local_speakers.example.json      # AivisSpeech style_id 設定テンプレート
│   ├── assets/                          # [要配置] 透過PNG立ち絵素材
│   └── bgm/                             # [要配置] BGM音源
├── uploader/
│   ├── upload_youtube.py                # YouTube Data API v3 マルチPJ自動アップローダー
│   ├── README_AUTO_UPLOAD.md            # アップローダー詳細仕様
│   └── project.example.json             # プロジェクト設定テンプレート
├── examples/
│   └── sample_job/job.json              # 入力データ(job.json)の構造サンプル
└── skills/
    └── youtube-avatar-video-ops/
        └── SKILL.md                     # AIエージェント向け運用スキルテンプレート
```

---

## 前提条件（必要な環境・素材）

### 必須（ローカル動画生成）
- **Python 3.10+**（`pip install -r requirements.txt` で `numpy`, `pillow` を導入）
- **FFmpeg / ffprobe**（`PATH` が通っていること）
- **AivisSpeech**（ローカル起動し、`http://127.0.0.1:10101` で待機）
- **透過PNGアバター素材**（`renderer/assets/` 配下に各自で配置）
- **BGM 音源**（`renderer/bgm/` 配下に各自で配置）

### オプション（拡張機能を使う場合）
- **YouTube Data API v3**：Google Cloud Console で `client_secret.json` を取得（`uploader/` 利用時）
- **Gemini API キー（`GEMINI_API_KEY`）**：`self-qa` や `generate_monthly_morning_bgm.py` を利用する場合に `.env` または環境変数に設定
- **faster-whisper**：`--whisper` によるローカル文字起こし差分チェックを使う場合

---

## クイックスタート

1. **依存パッケージの導入**
   ```bash
   pip install -r requirements.txt
   ```
2. **話者設定の準備**
   AivisSpeech を起動した状態で利用可能な `style_id` を確認します。
   ```bash
   python renderer/render_local_avatar.py list-speakers --base-url http://127.0.0.1:10101
   ```
   `renderer/local_speakers.example.json` を `renderer/local_speakers.json` にコピーし、`style_id` を記入します。
3. **音声生成＆文字表記QA（`tts-check`）**
   ```bash
   python renderer/render_local_avatar.py tts-check --job examples/sample_job/job.json --work-dir work_out
   ```
4. **動画合成＆音量QA（`render`）**
   ```bash
   python renderer/render_local_avatar.py render --job examples/sample_job/job.json --work-dir work_out --output out.mp4
   ```
   ※ 実行前に `examples/sample_job/slides/` にサンプルスライド PNG と `renderer/bgm/` に音源を配置してください。
