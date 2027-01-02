# srtspeak

SRT 多言語 TTS。各キューの開始・終了時刻へ音声を強制フィットしたナレーションを生成する（xAI Grok または Fish Audio の TTS + ffmpeg）。

加えて **SRT→SRT 翻訳**（`translate`）と **用語集提案**（`glossary-suggest`）を xAI **Responses REST API**（既定モデル `grok-4.7`、同一 `XAI_API_KEY`）で提供する。

仕様の正本は `DESIGN.md`（実装準拠）。  
翻訳設計: `docs/SRT_TRANSLATE_DESIGN.md`。

**言語:** [English](https://github.com/awaku7/srtspeak/blob/master/README.md) | [日本語](https://github.com/awaku7/srtspeak/blob/master/README.ja.md)

**ユーザーマニュアル（Word）:** [日本語](https://github.com/awaku7/srtspeak/raw/master/docs/srtspeak_manual_ja.docx) | [English](https://github.com/awaku7/srtspeak/raw/master/docs/srtspeak_manual_en.docx)

## 必要環境

| 項目 | 内容 |
|------|------|
| OS | Windows / macOS / Linux（開発・検証は Windows） |
| Python | 3.11 以上 |
| ffmpeg / ffprobe | PATH 上を推奨。無ければ optional `imageio-ffmpeg` |
| API キー | 実 TTS / 翻訳 / 用語集 / ja_yomi 時のみ `XAI_API_KEY`（dry-run ではテキストモデルを呼ばない）。Fish Audio の声を使うときは `FISH_API_KEY` |

パッケージ版: **0.2.2**（`pyproject.toml`）。

## インストール

[PyPI](https://pypi.org/project/srtspeak/) から:

```bat
python -m pip install srtspeak
```

ffmpeg を pip 経由で補う場合（任意・フォールバック）:

```bat
python -m pip install "srtspeak[ffmpeg]"
```

本体依存に **PySide6**（GUI）と **keyring**（OS 資格情報）を含む。

インストール後は `srtspeak` コマンドが使える:

```bat
srtspeak --help
srtspeak doctor
```

### ソースから（開発）

リポジトリを clone し、直下で editable インストール:

```bat
git clone https://github.com/awaku7/srtspeak.git
cd srtspeak
python -m pip install -e ".[ffmpeg,dev]"
```

開発用 extra（`[dev]`）: pytest / ruff / Babel / keyring。

未インストール（checkout のみ）:

```bat
set PYTHONPATH=src
python -m srtspeak --help
```

**`[ja]` extra は無い。** 日本語よみ前処理（`ja_yomi`、漢字→ひらがな）は同じ `XAI_API_KEY` で **Responses REST API** を使う（`lang=ja` のとき既定オン）。テキスト生成の既定モデルは `grok-4.7`。TTS は独立した `/v1/tts` endpoint を引き続き使用し、Responses は `store: false` で送信する。xAI SDK／gRPC 依存は不要。

## 起動

`pip install`（PyPI または editable）後は entry point `srtspeak` を使う:

```bat
srtspeak gui
srtspeak doctor
srtspeak --help
srtspeak dry-run --srt GRAN_TENKU_japan.srt --lang ja
```

```bat
python -m srtspeak gui
```

### 画面が開かないとき（Windows）

`DLL load failed while importing QtCore` と出るときは、PySide6 を入れ直す。古い PySide6 から 6.12 以降へ更新したあとに起きることがある。

```bat
python -m pip install --force-reinstall PySide6
```

開いている srtspeak は、先にすべて閉じる。

## ffmpeg が無いとき

解決順（`core/ffmpeg_resolve.py`）:

1. PATH 上の `ffmpeg` / `ffprobe`（`shutil.which`）
2. optional `imageio-ffmpeg` 同梱バイナリ（`get_ffmpeg_exe()`）
3. それ以外は `FFmpegNotFoundError`

| 状況 | 挙動 |
|------|------|
| `srtspeak doctor` | `ffmpeg: MISSING (...)` を表示。終了コード **0**（診断のみ） |
| `dry-run`（build） | ffmpeg **不要**（パース + 文字数 + コスト見積もりのみ） |
| 実 `build` / `build-all` | 音声合成の前に失敗。CLI 終了コード **2** |
| `translate` / `glossary-suggest` | ffmpeg **不要** |
| `imageio-ffmpeg` のみ | 動作可。ただし `ffprobe` が `(none)` になり得る。PATH の ffmpeg を推奨 |

### インストール例（Windows）

WinGet（推奨）:

```bat
winget install Gyan.FFmpeg
```

**新しい**端末で:

```bat
ffmpeg -version
ffprobe -version
srtspeak doctor
```

PATH を変えたくない場合:

```bat
python -m pip install "srtspeak[ffmpeg]"
srtspeak doctor
```

`doctor` はシステム ffmpeg なら `source: path`、pip 同梱なら `source: imageio_ffmpeg` を表示する。

## xAI（Grok TTS / Responses API）アカウントと API キー

TTS は、既定で **xAI Grok**（`POST https://api.x.ai/v1/tts`）を使う。Fish Audio の声は[下の説明](#fish-audio-の声)を参照。  
日本語よみ・SRT 翻訳・用語集提案・言語検出は Grok 4.7 の Responses REST API（`POST /v1/responses`、`store: false`）を使用する。TTS は独立した `/v1/tts` endpoint を使用する。キーはコンソールで作成する。

### 1. アカウント

1. [https://console.x.ai/](https://console.x.ai/) を開く
2. サインアップ / ログイン
3. 利用規約と課金・クレジット設定に従う  
   - TTS は従量。dry-run 見積もりは **$15 / 1M characters**（実装上の単価）
   - ja_yomi / translate / glossary の Chat 呼び出しは別途従量

### 2. API キー作成

1. コンソールの **API Keys**（相当）を開く
2. 新規キーを作成
3. 値をコピー（多くは `xai-` で始まる）  
   - **再表示されない**ことがある → すぐ環境変数へ
4. キーをチャット・Git・`report.json`・スクリーンショットに載せない

公式ドキュメント:

- [Text to Speech](https://docs.x.ai/developers/model-capabilities/audio/text-to-speech)
- [Voice](https://docs.x.ai/developers/model-capabilities/audio/voice)
- API: `https://api.x.ai/v1/tts` / voices: `https://api.x.ai/v1/tts/voices`

### 3. 本ツールのキー読み取り

| 規則 | 内容 |
|------|------|
| 変数 | **`XAI_API_KEY`**（Fish Audio は `FISH_API_KEY`） |
| CLI フラグ | `--api-key` なし（シェル履歴回避） |
| 永続化 | `.env` なし。report/ログ/`gui_settings.json` に平文キーを書かない |
| 解決順 | CLI: env → **OS keyring** → 旧 Windows DPAPI（移行） → `getpass`。GUI: 画面で入力したキー → env → **OS keyring** → 旧 Windows DPAPI |
| dry-run | キー任意（テキストモデルへのAPIリクエストはスキップ） |
| 実 TTS / 翻訳 / 用語集 | 解決チェーン。無ければ終了コード 2 |
| GUI | キー準備済み時は状態だけを表示し、**変更／上書き** で別のキーを入力すると、終了するまで環境変数や保存済みのキーより優先する。**このPCに保存** はOS資格情報ストアへ保存、**保存したキーを削除** は保存済みキーのみ削除（環境変数／セッションキーは対象外） |

Windows cmd（現在のウィンドウのみ）:

```bat
set "XAI_API_KEY=xai-..."
srtspeak doctor
```

PowerShell:

```powershell
$env:XAI_API_KEY = "xai-..."
srtspeak doctor
```

新しい端末にも残す例（cmd）:

```bat
setx XAI_API_KEY "xai-..."
```

`doctor` の表示は有無と取得元:

```text
XAI_API_KEY: set (env)
```

```text
XAI_API_KEY: set (keyring)
```

```text
XAI_API_KEY: set (dpapi)
```

または:

```text
XAI_API_KEY: missing
```

キー無効・残高不足などは実行中に `TTS error: ...` / `translate error: ...`（終了コード 1）。

## 起動・サブコマンド

```bat
srtspeak --help
srtspeak doctor
srtspeak languages
srtspeak voices
srtspeak gui
srtspeak build --help
srtspeak build-all --help
srtspeak dry-run --help
srtspeak translate --help
srtspeak glossary-suggest --help
```

| コマンド | 用途 |
|----------|------|
| `sample` | 見本の字幕（日本語、英語）を `out/samples` に写す。`--out` 指定時はそのフォルダーを使う。既にあるファイルは上書きしない |
| `doctor` | `XAI_API_KEY`、`FISH_API_KEY`、ffmpeg/ffprobe、ja_yomi、translate、glossary-suggest、PySide6 |
| `languages` | API に送れる言語コード候補 |
| `voices` | Grok ボイス一覧（キーがあれば API、無ければ builtin）。`--voice-filter female` のように、性別・名前・特徴で絞り込める。`--fish` は Fish Audio の自分の声を一覧する |
| `dry-run` | パース + 文字数・TTS 概算コストのみ（ffmpeg 不要） |
| `build` | 1 言語を生成（TTS） |
| `build-all` | 複数言語を順に生成 |
| `translate` | SRT→SRT 多ターゲット翻訳（Grok 4.7 Responses・タイミング固定） |
| `glossary-suggest` | ソース SRT から用語集 JSON を提案 |
| `gui` | PySide6 GUI（ビルド・翻訳・音量タブ） |

グローバルオプション:

```text
--locale en|ja     UI ロケール（既定: SRTSPEAK_LOCALE → LC_ALL/LANG → システム → en）
--verbose / --quiet
```

`--quiet` / `--verbose` はサブコマンドの**前**に置く。`--verbose` は処理時間の記録（`[perf]`）も表示する。

```bat
srtspeak --locale ja doctor
srtspeak --verbose build --srt sample.srt --lang ja --dry-run
```

## 入出力レイアウト

### TTS ビルド

`--out` は**出力ルート**。成果物は常に `{out}/{lang}/` 配下。

```text
out/{lang}/
  cues/{source_token}/       キュー単位（正規化後、入力SRTごと）
  fitted/{source_token}/     尺合わせ後（入力SRTごと）
  {output_stem}_{source_id}_{lang}.wav
  {output_stem}_{source_id}_{lang}.mp3 # --also-mp3 時
  *_first{N}.wav             # --limit で一部だけ処理した結果
  *_partial.wav              # 途中で中止したときの音声
  report_{source_token}.json # 入力SRTごとのレポート（完成した音声）
  report_{source_token}_*.json # _dry_run / _first{N} / _partial のレポート
  report.json            # 最新実行の互換レポート
out/work/{lang}/
  raw/{source_token}/
  cache/
  ja_yomi_cache.json    ja かつ ja_yomi 時
```

- 既定ルート: `out` → 例 `out/ja/`
- `{source_id}` は正規化した絶対SRTパスの SHA-256 先頭12桁、`{source_token}` は `{input_stem}_{source_id}` です。
- `{output_stem}` は入力SRTの拡張子を除いた名前から、末尾の `_{lang}` を取り除いたものです（該当時）。
- `--out out/en` かつ `--lang en` → `out/en/`（二重化しない）
- `--out artifacts` かつ `--lang pt` → `artifacts/pt/`
- `build-all` の `summary.json` は out ルート直下。1 言語が失敗しても残りの言語を作り、失敗した言語と理由を `errors` に書く（終了コードは 0 以外）

### 翻訳

`--out` 既定: `out/srt_gen`。作業キャッシュは `out/work/translate/by_out/`（出力 SRT ファイル名キー）。

```text
out/srt_gen/
  translate_report.json
  {target}/                         # BCP-47 トークン（例: en, pt-BR）
    {source_stem}_{target}.srt      # naming=stem（既定）
    GRAN_TENKU_{target}.srt         # naming=gran_tenku
    *_first{N}.srt                  # --limit で一部だけ翻訳した結果
out/work/translate/by_out/
  {target}__{out_srt_name}.json   # 例: en__GRAN_TENKU_en.srt.json
```

## 基本的な使い方

### 環境確認

```bat
srtspeak doctor
```

期待の目安:

- `XAI_API_KEY: set (env)`（実 TTS / 翻訳前）
- `ffmpeg:` にパスと `source: path`（または `imageio_ffmpeg`）
- `ja_yomi: xAI Responses REST (Grok 4.7)`
- `translate: xAI Responses REST（同一 XAI_API_KEY）`
- `glossary-suggest: xAI Responses REST（同一 XAI_API_KEY）`

### コスト見積もり（ffmpeg 不要）

```bat
srtspeak dry-run --srt GRAN_TENKU_japan.srt --lang ja
```

### 1 言語ビルド

```bat
set "XAI_API_KEY=xai-..."

srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --voice-id leo
srtspeak build --srt GRAN_TENKU_English.srt --lang en --voice-id leo --out out
srtspeak build --srt GRAN_TENKU_Portugus.srt --lang pt --voice-id leo
```

主なオプション:

| オプション | 意味 | 既定 |
|------------|------|------|
| `--srt` | 入力 SRT | 必須 |
| `--lang` | 言語 `ja` / `en` / `pt` など（大文字や `jp` も可） | ファイル名の末尾から推定。できなければ `ja` |
| `--language-code` | API へ送る BCP-47 | lang のデフォルト（`pt`→`pt-BR`） |
| `--out` | 出力ルート（lang を付与） | `out` |
| `--work-dir` | 作業ルート | `out/work` |
| `--voice-id` | ボイス ID（build-all は `lang=id` 可）。字幕ごとに設定した声が優先される。Fish Audio の声は `fish:<ID>` | `leo` |
| `--fish-model` | Fish Audio の声に使うモデル。`s3-pro`（有料）または `s3-pro-free`（試作用） | `s3-pro` |
| `--short-mode` | `pad` / `stretch` | `pad` |
| `--max-speed` | atempo 積の上限（1 以上）。超過は hard_trim | なし |
| `--tts-speed` | 音声合成の話速（`0.7`〜`1.5`）。字幕時間への最終フィットは別途適用 | `1.0` |
| `--tail-pad-ms` | 最終キュー end 後の無音（base_wav 無し時） | `0` |
| `--base-wav` | 既存 WAV にナレーションをミックス（base の rate/ch 維持）。SRT より短いと、はみ出した音声は入らず、警告する | なし |
| `--ja-yomi` / `--no-ja-yomi` | 日本語 漢字→ひらがな（Grok 4.7 Responses REST API） | **オン** |
| `--readings` | 語の読み方を書いた JSON（下の「読み方の登録」を参照） | なし |
| `--strip-emoticons` / `--no-strip-emoticons` | TTS 用のみ顔文字を除去し、日本語の「www」を笑い声にする。絵文字は保持。SRT は変更しない | **オン** |
| `--no-cache` | 既存 TTS/ja_yomi キャッシュを無視（成功後は新規書き込み） | off |
| `--limit N` | 先頭 N キューのみ。結果は `_firstN` を付けた別の名前で保存 | 全件 |
| `--dry-run` | 生成せず見積もり | off |
| `--also-mp3` | 完成トラックの mp3 も出力 | off |
| `--target-lufs` | 重畳後の完成トラックを2パスで測定・正規化（例: `-14`）。True Peak は `-1.5 dBTP` | なし（オフ） |
| `--jobs` | 複数言語ビルドの並列数（MVP は **1** のみ） | `1` |
| `--parallel-requests` | 日本語よみ変換/TTS APIへの同時リクエスト数（1〜4）。音声の尺合わせ・配置は順次処理 | `2` |

試しに数キューだけ:

```bat
srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --limit 3 --voice-id leo
```

ポルトガル語を pt-PT にする例:

```bat
srtspeak build --srt GRAN_TENKU_Portugus.srt --lang pt --language-code pt-PT --voice-id leo
```

既存ベッドにミックス:

```bat
srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --base-wav bed.wav --voice-id leo
```

よみ前処理を切る:

```bat
srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --no-ja-yomi --voice-id leo
```

キャッシュ無視で再生成:

```bat
srtspeak build --srt GRAN_TENKU_japan.srt --lang ja --no-cache --voice-id leo
```

### 複数言語一括

```bat
srtspeak build-all ^
  --map ja=GRAN_TENKU_japan.srt ^
  --map en=GRAN_TENKU_English.srt ^
  --map pt=GRAN_TENKU_Portugus.srt ^
  --voice-id leo ^
  --out out
```

言語別ボイス:

```bat
srtspeak build-all ^
  --map ja=GRAN_TENKU_japan.srt ^
  --map en=GRAN_TENKU_English.srt ^
  --voice-id ja=leo --voice-id en=orion
```

同じ言語の `--map` は 1 回だけ指定できる。最初の要求を送る前に、すべての SRT を確かめる。

### 翻訳（SRT→SRT）

タイミング固定の多ターゲット翻訳。キュー数 / index / start-end ms は同一で、テキストのみ変更。プロバイダは xAI Responses REST の structured JSON（既定 `grok-4.7`、`store: false`）。TTS パイプラインとは分離。翻訳済みの字幕はキャッシュを再利用するため、モデルを変えて訳し直すときは `--no-cache` を指定する。

```bat
set "XAI_API_KEY=xai-..."

srtspeak translate ^
  --srt GRAN_TENKU_japan.srt ^
  --source-lang ja ^
  --to en --to pt-BR --to es ^
  --out out/srt_gen ^
  --glossary glossary.json ^
  --length-mode hint
```

| オプション | 意味 | 既定 |
|------------|------|------|
| `--srt` | 元 SRT | 必須 |
| `--source-lang` | 元言語 | ファイル名推定 / `ja` |
| `--to` | 対象 BCP-47（繰り返し or カンマ区切り） | 必須（1 件以上） |
| `--out` | 出力ルート | `out/srt_gen` |
| `--work-dir` | 作業ルート | `out/work` |
| `--glossary` | 用語集 JSON | なし |
| `--length-mode` | `off`: 長さを考慮しない / `hint`: 元の文と同じくらいの時間で読める長さを、目標として伝える / `enforce`: さらに、長すぎる訳を短くし直す / `report-only`: 長すぎる字幕を報告するだけ | `hint` |
| `--on-empty` | `fail` / `keep-source` | `fail` |
| `--batch-size` | Responses API 1 リクエストのキュー数 | `20` |
| `--parallel-requests` | 同時に実行する翻訳APIリクエスト数（1〜4）。全言語の合計。複数の言語は同時に翻訳する（`--fail-fast` のときは1言語ずつ） | `4` |
| `--reasoning-effort` | モデルが考える深さ（`low` / `medium` / `high`）。深いほど遅く、料金も増える | `low` |
| `--model` | Grok モデル ID | `grok-4.7` |
| `--limit N` | 先頭 N キューのみ。結果は `_firstN` を付けた別の名前で保存 | 全件 |
| `--dry-run` | キュー数・文字数・予算超過・バッチ数のみ（API 呼び出し・トークン数・費用は見積もらない） | off |
| `--fail-fast` | 最初の対象言語エラーで停止 | off |
| `--no-cache` | 既存翻訳キャッシュを無視（成功後は書き込み） | off |
| `--naming` | `stem` → `{source_stem}_{lang}.srt` / `gran_tenku` → `GRAN_TENKU_{lang}.srt` | `stem` |

dry-run:

```bat
srtspeak translate --srt GRAN_TENKU_japan.srt --to en,pt-BR --dry-run
```

生成 SRT を TTS する例:

```bat
srtspeak build-all ^
  --map ja=GRAN_TENKU_japan.srt ^
  --map en=out/srt_gen/en/GRAN_TENKU_japan_en.srt ^
  --voice-id leo --out out
```

（`--naming gran_tenku` なら `out/srt_gen/en/GRAN_TENKU_en.srt`）

### 用語集提案

```bat
srtspeak glossary-suggest ^
  --srt GRAN_TENKU_japan.srt ^
  --source-lang ja ^
  --to en --to pt-BR ^
  --out glossary.json
```

| オプション | 意味 | 既定 |
|------------|------|------|
| `--srt` | 元 SRT | 必須 |
| `--source-lang` | 元言語 | ファイル名推定 / `ja` |
| `--to` | 対象 BCP-47（繰り返し or カンマ区切り） | 必須 |
| `--out` | 出力用語集 JSON | `glossary.json` |
| `--merge` | 既存用語集へマージ（衝突時は既存優先） | なし |
| `--force` | マージせず `--out` を上書き | off |
| `--min-count` | ローカル候補の最小出現回数 | `2` |
| `--model` | Grok モデル ID | `grok-4.7` |
| `--limit N` | 先頭 N キューのみ | 全件 |

`--out` が既に存在し `--force` が無い場合、既存 terms とマージ（既存優先）。既存のファイルが読めないときは、API を使う前にエラーにする。

### GUI

```bat
srtspeak gui
```

タブは **ビルド**（音声の生成）、**翻訳**、**音量** の 3 つ。API キー欄、進捗、「中止」は全タブ共通。ビルドは「開始」、翻訳は「翻訳」ボタンで実行し、音量タブは専用のボタンを使う。画面名とボタン名は日本語表示のもの。

字幕が手元にないときは、ビルドタブの「見本」から選ぶと試せる。2 人が話す約 1 分の会話で、字幕ごとの声、ささやき、笑い声の設定も入っている（声 `eve` を使うので xAI の API キーが要る）。出力フォルダの `samples` に写して使うので、自由に直してよい。

項目の名前や入力欄にマウスを重ねると、短い説明が出る。

めったに変えない項目は、ビルドタブと翻訳タブの「詳細設定」にある（ベース WAV、最大字幕数、同時に処理する数、作り直しなど）。初期値から変えた項目は、閉じていても「変更あり: 最大字幕数」のように見出しに出る。開閉は次回も残る。画面に入りきらないときはスクロールできる。

#### ビルドの流れ

1. 「SRTファイル」で字幕を選ぶ。ファイル名から言語を推定する。違っていれば「言語」で選ぶか「検出」を押す（検出は API を使う）。
2. 「声」を選ぶ。「試聴」で実際の声を確認できる。
3. 必要なら「SRT編集 / 音声表現」で、字幕ごとの声や抑揚を設定する。
4. 「ドライラン」にチェックを入れて「開始」を押すと、課金なしで文字数と費用を見積もれる。
5. チェックを外して「開始」を押す。音声は出力フォルダの `{lang}/` に保存される。

結果の画面で音声やレポートの場所をクリックすると、そのファイルが開く。「フォルダーを開く」もある。

途中で中止しても、受け取った音声はキャッシュに残る。もう一度開始すると続きから生成する。

#### 読み方の登録

固有名詞などの読み間違いを、すべての字幕でまとめて直す。ビルドタブの「読み方」の「登録…」を押し、「高野山」→「こうやさん」のように入れて保存する。画面に出る字幕は変わらない。

- 「言語」で選んでいる言語の一覧を編集する。言語ごとに別の読み方を持てる。
- 起動したフォルダの `readings.json` に保存し、GUI のビルドで自動的に使う。CLI では `--readings readings.json` を指定する。

  ```json
  {
    "ja": {"高野山": "こうやさん"},
    "en": {"nginx": "engine x"}
  }
  ```

- 字幕本文にも 読み上げ文にも効く。日本語よみの変換より先に置き換える。音声タグの中は置き換えない。
- 複数の語が当てはまるときは、長い語を優先する。大文字と小文字は区別しない。
- 英語などは単語全体が一致したときだけ置き換える（`Go` は `Google` に一致しない）。日本語などは語の途中でも一致する。「山」のような短い語は「山田」にも効くので、読み方が違う語は一緒に登録する。
- 読み方を変えると、その語を含む字幕だけ音声を作り直す（料金がかかる）。文字数と料金は、置き換えたあとの本文で数える。

#### Fish Audio の声

[Fish Audio](https://fish.audio/ja/) の声でも読み上げられる。Fish Audio のサイトで自分の声を複製すれば、その声も使える。Grok の声と、字幕ごとに混ぜてもよい。

1. Fish Audio のサイトで、使う声と API キーを用意する。声の作成は Fish Audio の画面で行う。
2. ビルドタブの「Fish Audioの声…」を押し、API キーとモデルを設定する。
3. 「声を探す…」で公開されている声から選ぶか、「自分の声を読み込む」を押す。声のページの URL または ID を貼って「追加」してもよい。最後に「保存」する。
4. 登録した声は、ビルドタブと SRT編集画面の「声」の一覧に出る。

| 項目 | 内容 |
|------|------|
| API キー | `FISH_API_KEY`。画面の入力 → 環境変数 → このPCに保存したキーの順に使う。Fish Audio の声だけなら `XAI_API_KEY` は不要 |
| `s3-pro` | 有料。100 万バイトあたり 15 ドル（2026-12 時点）。日本語は 1 文字がおよそ 3 バイトなので、約 33 万文字分 |
| `s3-pro-free` | 無料、試作用。話速は、受け取った音声を ffmpeg で変える |
| 日本語よみ | Fish Audio の声の字幕は、漢字のまま送る。読み間違いは「読み方の登録」で直す |
| 「www」 | 日本語の字幕の「www」「ｗ」は笑い声（`[laugh]`）にする（字幕には「www」のまま残る）。時間の短い字幕では、笑い声の分だけ声が速くなる。笑い声が要らない字幕は、読み上げ文に「www」を除いた文を入れる。`--no-strip-emoticons` で無効 |
| 記号だけの字幕 | 「♪」や「……」だけの字幕など、読めるものがない字幕は、API に送らず無音にして知らせる（Grok、Fish Audio とも） |
| 抑揚・タグ | ささやく、強調などは同じタグで送り、ほかは `[speaking loudly]` のような英語の指示に置き換える。本文の `[…]` は、読み上げずに指示として扱われる |

「声を探す…」では、言葉・言語・性別・並び順で公開されている声を探し、見本を聴いて追加できる。見本の再生に料金はかからない。「Fish Audioが許諾を得た声だけ」にすると、Fish Audio が声の持ち主から権利を得ている声に絞れる。見本は `out/work/voice_preview/` に保存する。

登録した声は、起動したフォルダの `fish_voices.json` に保存する。キーは入らない。

```bat
set "FISH_API_KEY=..."
srtspeak voices --fish
srtspeak build --srt talk_ja.srt --lang ja --voice-id fish:<声のID> --fish-model s3-pro-free
```

公開や収益化の前に「[作った音声を使うときの注意](#作った音声を使うときの注意)」を読むこと。

#### 声の試聴

選択中の声・言語・話速で、短い定型文を再生する。

- 組み合わせごとに、初回だけ TTS API の料金がかかる。2 回目以降は `out/work/voice_preview/` に保存した音声を再生する。
- 生成中は「中止」、再生中は「停止」に変わる。

#### SRT編集画面

ビルドタブでSRTを選び、「SRT編集 / 音声表現」を押す。

**字幕ごとの設定**

| 項目 | 内容 |
|------|------|
| 開始時刻・終了時刻 | `HH:MM:SS,mmm` |
| 字幕本文 | 必須。途中に空行は入れられない |
| 読み上げ文 | 読み上げ専用の文。空欄なら字幕本文を読む。「日本語よみ」の変換対象になる |
| 間や音を読み上げ文に入れる | ため息や笑いなど 14 種のタグを、読み上げ文のカーソルの位置に入れる。読み上げ文が空なら、先に字幕本文を写す |
| 抑揚・スタイル | ささやく、強調など 12 種。「通常」は指定なし |
| 声 | 「ビルドで選んだ声」なら、ビルドタブまたは `--voice-id` の声を使う |
| 話速 | `0.7`〜`1.5`。チェックを外すと全体の話速（ビルドタブの話速 / `--tts-speed`）を使う |

一覧には、個別に設定した声が `[eve]` のように表示される。

**この字幕を聴く**

選んでいる字幕を、保存前でも今の内容で再生する。言語、全体の声と話速、日本語よみ、読み方などは、ビルドタブの設定を使う。

- 音声が字幕の時間より長いときは、本番と同じように速めて再生し、何倍に速めたかを表示する
- 新しい文は API の料金がかかる。作った音声は本番で使い回すので、同じ内容なら二重にはかからない
- 「前に作った音声とよみを使わず、作り直す」がオンのときは、聴くだけなら作り直さないが、本番では作り直す

**早口になる字幕の印**

時間に対して文が長く、1.25 倍より速くなりそうな字幕には、一覧に `⚠1.6×` のような印が付く。「声・抑揚で字幕を選択…」の「早口になりそうな字幕」で、まとめて選べる。長さは文からの見積もりで、すでに作った音声があれば実際の長さを使う。目安なので、保存や音声作成は止めない。

**字幕を選ぶ**

| 操作 | 選択される字幕 |
|------|------|
| クリック | その 1 件。右側で編集できる |
| Shift + クリック | 連続した範囲 |
| Ctrl + クリック（Mac は Command） | 離れた字幕を追加・解除 |
| 一覧の上の「声・抑揚で字幕を選択…」 | 同じ声または同じ抑揚の字幕すべて |

**まとめて変更する**

字幕を選び、「選択した字幕をまとめて変更」で抑揚・声・話速を選んで「選択字幕へ適用」を押す。「変更しない」の項目は、各字幕の設定が残る。

例: 声が eve の字幕をすべて ara に変える

1. 一覧の上の欄で「声: eve（n件）」を選ぶ
2. まとめて変更の「声」で ara を選び、「選択字幕へ適用」を押す

**追加と削除**

- 「現在の字幕の後に追加」は、編集中の字幕の直後に追加する。長さは 2 秒で、次の字幕までの空きが短ければそれに合わせる。
- 「選択字幕を削除」は、選択中の字幕をすべて削除する。2 件以上のときは確認する。元に戻す機能はない。

**保存**

- 「上書き保存」または「別名でSRT保存」を使う。保存しても画面は閉じない。別名で保存したあとは、新しいファイルを編集する。
- SRT は常に UTF-8 で保存し、字幕番号は 1 からの連番になる。`<i>` などの書式タグと、時刻の後ろの位置指定は削除される。元から変わる場合は、保存前に知らせる。
- 読み上げ文・抑揚・声・話速は、SRT と同じ場所の `.srtspeak.json` に保存する。SRT を移動するときは一緒に移す。CLI のビルドでも使われる。
- SRT を別のアプリで編集すると、`.srtspeak.json` と一致しなくなりビルドがエラーになる。編集画面で開き、音声設定を引き継ぐか破棄するかを選んで保存し直す。編集画面を開いている間に変更されたときは、上書きの前に知らせる。
- 声を設定した `.srtspeak.json` は、0.1.10 以前では読み込めない。

**保存できない場合**

該当する字幕に移動し、理由を表示する。

- 時刻の形式が正しくない、または終了が開始より後になっていない
- 前の字幕より開始が早い
- 前の字幕の時間内に完全に収まっている
- 本文が空、または途中に空行がある

一部だけ重なる字幕は、確認のうえで保存できる。ビルド時に、後の字幕の開始が自動で遅れる。

#### 翻訳SRTへ声・抑揚・話速をコピー

元の SRT に設定した字幕ごとの声・抑揚・話速を翻訳SRTへ引き継ぎ、訳文を直さずに音声表現をそろえる機能。

1. 翻訳版の SRT を用意する
2. 元の SRT を「SRT編集 / 音声表現」で開き、字幕ごとの声・抑揚・話速を設定して保存する
3. ビルドタブの「SRTファイル」で元の SRT を選ぶ
4. 「翻訳SRTへ声・抑揚・話速をコピー…」を押し、コピー先の翻訳SRTを選ぶ（複数可）。確認画面で内容を確かめて続行する

- 字幕番号と開始・終了時刻がすべて一致する SRT だけが対象。一致しないファイルは変更せず、結果に表示する。
- コピー先に保存済みの字幕ごとの声・抑揚・話速は、元の設定に置き換わる。翻訳版の字幕本文と読み上げ文は保たれる。

#### 複数の言語をまとめて作る

ビルドタブの「複数の言語をまとめて作る…」で、複数の SRT の音声を続けて作る。

1. 「SRTを追加…」で SRT を選ぶ（複数可）。言語はファイル名から決まる。違っていれば選び直す
2. SRT ごとに声を選ぶ。最初はビルドタブの声になっている
3. 「開始」を押す

- 話速、ベース WAV、最大字幕数、ドライランなど、ほかの設定はビルドタブのものを使う
- SRT の誤りと必要な API キーは、料金がかかる前にすべて確かめる
- 1 つが失敗しても、残りは続ける。結果は SRT ごとに表示し、できた音声を開ける
- 選んだ SRT、言語、声は、srtspeak を閉じるまで残る

#### 音量

選択した対応 WAV の音量を個別に測定・調整する。srtspeak 以外で作成した WAV も扱える（ffmpeg が必要）。これは、`build` / `build-all` の生成最終音声に適用するターゲット LUFS とは別の機能。

1. 「音声を追加」またはドラッグ＆ドロップで WAV を追加し、一覧で選ぶ
2. 「目標ラウドネス」を決める（既定 `-14` LUFS）
3. 「選択音声を測定」または「選択音声を調整」を押す

調整した音声は、同じフォルダーに `{元の名前}_lufs_-14.wav` のような別名で保存する。元のファイルは変わらない。結果の画面で保存先をクリックすると開ける。

#### 翻訳

元の SRT、元言語、対象言語（複数可）、出力フォルダを選んで「翻訳」を押す。用語集は「提案」で SRT から作れる。詳細設定の「訳文の長さ」は、読み上げの長さを元の言語にどこまで合わせるかの設定。長さをよりそろえたいときは「強制」を選ぶ。

各設定の意味は「翻訳（SRT→SRT）」の表を参照。

#### 設定とログ

- API キー以外の設定は、起動したフォルダの `gui_settings.json` に保存する。キーは書き込まない。
- API キーの空白と改行は自動で取り除く。
- 進捗の診断が必要なときは `SRTSPEAK_GUI_PROGRESS_LOG=1` を設定する。`out/work/gui_progress.log` に記録する。

## 処理の要点

### TTS ビルド

- パイプライン: parse → limit → **ja_yomi**（ja）→ TTS/cache → 正規化 → fit → timeline → report
- TTS: xAI Grok の unary REST、声が `fish:<ID>` なら Fish Audio の REST（`speed` は `--tts-speed` / 字幕別設定、既定 1.0）
- ja_yomi: Grok 4.7 Responses REST の structured JSON、バッチ 10、`out/work/{lang}/` に本文ごとにキャッシュ（変更した字幕だけを変換し直す）
- strip_emoticons: **TTS 発話テキストのみ**顔文字を除去し、日本語の「www」を `[laugh]` にする。絵文字は保持。SRT キュー本文は変更しない。既定 **オン**
- インライン音声タグ: SRT本文に xAI のタグを記述できます。例: `<whisper>秘密です。</whisper>[pause]`。`[long-pause]`、`[breath]`、`[inhale]`、`[exhale]`、`[sigh]`、`[laugh]`、`[chuckle]`、`[giggle]`、`[cry]`、`[tsk]`、`[tongue-click]`、`[lip-smack]`、`[hum-tune]` など。日本語読み変換ではタグを保護し、読み変換後に元のタグを戻します。本文のタグはプレーヤーによっては字幕に表示されるため、編集画面での設定を推奨します。
- 尺合わせ: ffmpeg CLI のみ（`atempo` 0.5–2.0 多段、不足は pad 既定）
- タイムライン: 無音キャンバスまたは base_wav。配置区間は半開 `[start, end)`。**PCM 加算ミックス**（サンプル幅ごとの表現範囲でクリップ。無音キャンバスの s16le 範囲: `[-32768, 32767]`）
- SRT の文字コード: UTF-8、UTF-16（BOM 付き）、日本語の Shift_JIS（CP932）と EUC-JP。それ以外は UTF-8 で保存し直す
- 言語の判定: ファイル名の末尾の言語を優先する（`talk_ja_en.srt` は `en`）
- 途中で中止した音声は `_partial` を付けて保存し、完成済みの音声は変えない
- トラック長: 最終キュー end + `tail_pad_ms`。`--base-wav` 時は base の長さ
- 音声（base 無し）: mono s16le 48 kHz WAV。base 有り時は base の rate/ch を維持
- 料金目安（dry-run）: $15 / 1M chars（TTS 文字。Chat よみ分は含まない）
- ボイス: xAI公式カタログの声質・用途と性別を表示（一覧にない声の性別は推測しない）。既定 `leo`
- `--no-cache`: TTS/ja_yomi キャッシュ読みをスキップ。成功後は書き込む

### 翻訳

- パイプライン: parse → limit → ターゲット毎: cache → Responses API バッチ → 構造ロック → SRT 書き出し → `translate_report.json`
- 構造ロック: キュー数 / index / start_ms / end_ms がソースと同一
- glossary 任意（`terms` / `do_not_translate` / `tone`）
- length_mode `hint`（既定）は、元の文を話す時間を見積もり、同じ時間で話せる文字数を字幕ごとに渡す（表示時間に収まる文字数が上限）。`enforce` は長すぎる訳をもう一度短くする
- 結果の「読み上げの長さ」は、元の文に対する倍率。言語ごとの平均的な話速から求めた見積もりで、実際の音声を測った値ではない
- 翻訳済みの字幕はキャッシュを使う。長さモード・モデル・用語集・考える深さを変えて訳し直すときは `--no-cache`（GUI は「前の翻訳結果を使わず、訳し直す」）を指定する
- 別のフォルダーにある同名の SRT を翻訳しても、前の翻訳は上書きせず、`{元の名前}_{識別子}_{lang}.srt` に保存して警告する
- 手で直した訳文と、音声設定（`.srtspeak.json`）のある訳文は、訳し直しても上書きしない。新しい訳が違うときは `{元の名前}_new_{lang}.srt` に保存して知らせる
- モデル既定 `grok-4.7`、batch_size 既定 20

## 終了コード

| コード | 意味 |
|--------|------|
| 0 | 成功（`doctor` は ffmpeg 欠落でも 0） |
| 1 | 実行時エラー（TTS / 日本語よみ / 翻訳 / 用語集 / ffmpeg など） |
| 2 | 設定・引数・不正 SRT・**ffmpeg 欠落**・キー欠落 |
| 130 | キャンセル（Ctrl+C） |

## 開発

```bat
git clone https://github.com/awaku7/srtspeak.git
cd srtspeak
python -m pip install -e ".[dev,ffmpeg]"
set PYTHONPATH=src
python -m pytest -q
python -m ruff check src tests
python -m ruff format src tests
```

i18n（メッセージ変更時）:

```bat
python scripts/update_i18n.py
```

## 同梱サンプル字幕

| ファイル | lang |
|----------|------|
| `src/srtspeak/samples/sample_ja.srt` | `ja` |
| `src/srtspeak/samples/sample_en.srt` | `en` |

同梱サンプルは GUI の「見本」メニューと `srtspeak sample` で利用できる。コマンドは両方のファイルを既定で `out/samples` に、`--out` 指定時はそのフォルダーにコピーし、既存ファイルは上書きしない。

## 作った音声を使うときの注意

公開、収益化、仕事に使う前に確かめる。画面では、右上の「利用上の注意…」から見られる。

- **字幕**: 翻訳や読み上げをしてよい文だけを使う。映画や他の人の動画の字幕には、権利者の許可が必要
- **Grok の声**: xAI の規約では、作った音声の権利は利用者にある。音声には、AI で作ったことを示す、耳に聞こえない透かしが入る
- **Fish Audio の声**: 有料のモデル `s3-pro` で作った音声は商用に使える。無料の `s3-pro-free` はテストと試作用なので、収益化や仕事には使わない
- **声の権利**: 他の人の声を、許可なく複製しない。料金を払っても、他の人の声の権利は得られない。商用に使うときは、自分の声、Fish Audio で「Safe to use」と表示された声、持ち主が許可した声のどれかを選ぶ
- **AI の表示**: Fish Audio は、AI で作った音声だと示すことを勧めている。動画サイトが表示を求めることもあるので、その規則にも従う

2026年12月時点の内容。規約は変わることがあり、この説明は法律上の助言ではない。最新の規約を確かめること: [xAI](https://x.ai/legal/terms-of-service-enterprise)、[Fish Audio](https://fish.audio/terms/)

## ライセンス

Apache License 2.0（`LICENSE` 参照）。srtspeak というソフトのライセンスで、作った音声には関係しない。

## 作者

Hirofumi Ukawa <hirofumi@ukawa.biz>
