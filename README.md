# AI × Local Avatar Video Pipeline
**「動画を1本作れる」から「毎日・毎週、事故らず回し続けられる」へ。**

2人掛け合いアバター解説動画の生成（AivisSpeech × FFmpeg）から多段 QA ゲート、YouTube 自動アップロードまでを一気通貫で自動化するパイプラインの**設計思想と実装コード**です。

> [!NOTE]
> 本リポジトリは、実運用中の動画制作パイプラインから**設計思想・エンジン・品質担保（QA）機構**を公開用に切り出したものです。キャラクター立ち絵画像・BGM音源・APIキー・OAuth認証情報は含まれていません。

---

## なぜこのパイプラインを作ったのか？（一般的な自動化との違い）

「LLM で台本を作り、VOICEVOX / AivisSpeech と FFmpeg で MP4 を生成する」仕組み自体は多くの OSS で実現できます。しかし、**継続運用**を始めると以下のような地雷を必ず踏みます。

| 課題領域 | 一般的な PoC スクリプト | 本パイプラインの設計（実運用向け） |
| :--- | :--- | :--- |
| **字幕・文字表記** | そのまま描画して出力後に崩れに気づく | 合成前に**行頭禁則・未対応グリフ（`☒`）・メタ表記漏れ**を自動検知して即停止 |
| **音声合成・音量** | `ffmpeg amix` の音量減衰や、後半の無音欠落に気づけない | `numpy` で直接 WAV 合成＋**15秒刻み `volumedetect`（`VIDEO-QA-001`）**で全区間を機械検査 |
| **AI による品質確認** | AI が毎回細かい言い回し改善を出し、修正ループが終わらない | **60点出荷基準の A/B 2分類（`self-qa`）**で「致命ミス（A）」のみ止め、「好み（B）」は次回メモへ逃がす |
| **長時間処理・投稿** | 途中クラッシュで最初からやり直し／書き出し中に誤投稿 | 行単位キャッシュで**途中再開可能**＋ファイルロック安定待ち＆`--dry-run` 人間承認ゲート |

---

## 設計思想（Architecture & Design Principles）

### 1. クラウドAI（Stage 1）とローカル実行（Stage 2）の責務分離
```mermaid
flowchart LR
    A["Stage 1: クラウドAI / エージェント\n台本・スライドPNG・job.json生成"] --> B["Stage 2-1: tts-check\n文字表記QA + AivisSpeech音声合成"]
    B --> C{"人間による音声確認"}
    C -->|OK| D["Stage 2-2: render\n口パク・字幕・BGM合成 + 音量QA"]
    D --> E["Stage 3: self-qa / dry-run\nA/B2分類検収 + 事前ドライラン確認"]
    E -->|承認 go| F["Stage 4: upload_youtube.py\nYouTube Data API v3 限定公開"]
```

- **Stage 1（構成・台本）**：AI が得意な「調査・台本作成・スライド生成・`job.json` 出力」を担当。
- **Stage 2（音声・動画合成）**：コストゼロかつ決定論的に再現可能なローカルPC（AivisSpeech Engine + Python/numpy + FFmpeg）で実行。

### 2. 「作りっぱなし」にしない 4 つの品質担保機構

1. **日本語2人掛け合い向け 文字表記 QA ゲート（`text-qa`）**
   - `tts-check` および `render` 冒頭で必須実行。
   - 行頭禁則文字（`。、．，・！？!?」』）〕】》〉…ー〜`）の自動調整に加え、フォント未対応グリフ（`☒` 等）、視聴者向け禁止文字列、括弧未閉鎖、エスケープ漏れを検知し、**1件でも違反があれば合成前に即停止**します。
   - 映像面でも、OPアバン・ワイプ演出や、最初/最後の立ち絵と中盤のちびキャラ丸アイコンの自動切替（`avatar_mode: "auto"`）に対応しています。

2. **音声の安全設計 ＋ 15秒刻み音量 QA（`VIDEO-QA-001`）**
   - FFmpeg の `amix` + `adelay` による音量減衰・音ズレを避けるため、`numpy` で 44.1kHz Stereo WAV を直接結合。
   - AivisSpeech Engine が途中で切断されても、生成済み `line_XXX.wav` をキャッシュして途中から再開できます。
   - BGM は指定ターゲット（既定 `-14.0 dB`）へ自動正規化し、2.5秒クロスフェードでループ。
   - 完成した MP4 に対して **15秒ごとのスライスすべて** で `ffmpeg volumedetect` を実行し、`mean < -35.0 dB`（無音欠落）または `max >= -0.5 dB`（音割れ）を検知すると出荷をブロックします。

3. **AI 自己検収の A/B 2分類（`self-qa`）**
   - Gemini API に台本とスライド画像を渡し、**60点出荷基準**で指摘を 2 つに強制分類します。
     - **Rank A（公開ゲート）**：個人情報混入・事実誤り・文字化け・公開範囲ミス → **0件になるまで公開へ進まない**。
     - **Rank B（次回メモ）**：言い回し・テンポ・デザインの好み → **今回は直さずそのまま出荷し、`next_memo_log.jsonl` に蓄積して次回改善に活かす**。

4. **人間承認ゲート（`--dry-run` → `go`）と安全な自動アップロード**
   - `uploader/upload_youtube.py` は常駐監視（`--watch`）や単発実行（`--once`）に対応。
   - `.crswap` / `.part` / `.tmp` の消失、ファイルロック解除、5秒間のサイズ安定を確認し、`upload_log.jsonl` のフィンガープリントで重複投稿を防止します。
   - 全自動公開はせず、必ず `--dry-run` でタイトル・概要欄・タグ・実測チャプター・公開設定（既定 `unlisted`）を確認して人間の承認後にアップロードします。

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
