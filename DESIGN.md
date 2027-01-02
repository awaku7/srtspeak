# srtspeak 設計書（実装準拠）

**状態:** 実装済み（パッケージ版 `0.2.0`）。本ドキュメントはコードと同期した仕様の正本。  
**目的:** 多言語 SRT を xAI Grok または Fish Audio の TTS で音声化し、各キューの開始・終了時刻へ **強制フィット** したナレーション WAV を生成する。SRT→SRT 翻訳・日本語よみ・用語集提案には Grok 4.7 の Responses REST API を使う。

関連:

- 利用者向け: [README.md](README.md) / [README.ja.md](README.ja.md)
- 翻訳設計: [docs/SRT_TRANSLATE_DESIGN.md](docs/SRT_TRANSLATE_DESIGN.md)
- 実装: `src/srtspeak/`

---

## 1. 概要

| 項目 | 内容 |
|------|------|
| 入力 | SRT（UTF-8 / BOM 可） |
| TTS | xAI Grok unary REST `POST https://api.x.ai/v1/tts`。声が `fish:<ID>` なら Fish Audio `POST https://api.fish.audio/v1/tts`（6-D） |
| 翻訳 / よみ / 用語集 / 言語検出 | Grok 4.7 Responses REST `POST /v1/responses`（`store: false`、同一 `XAI_API_KEY`） |
| フィット | ffmpeg CLI（`atempo` 0.5–2.0 多段 + pad/stretch + hard_trim/pad） |
| タイムライン | 無音キャンバス（または base WAV）へ PCM 配置・加算ミックス |
| UI | CLI（argparse）+ GUI（PySide6、Build / Translate / 音量 タブ。本体依存） |
| 認証 | **`XAI_API_KEY` のみ**（`--api-key` なし / `.env` なし / report・ログに値を出さない） |
| Python | 3.11+ |
| ライセンス | Apache-2.0 |

### 1.1 データフロー

```text
cli.py / gui/app.py
        │
        ├─ TTS ──────────────────────────────────────────────┐
        │                                                    ▼
        │   core/pipeline.py  (run_build / dry_run_build / BuildService)
        │     srt_parser → readings → ja_yomi → text_sanitize(TTS用) → tts_xai(+cache)
        │       → normalize → fit → timeline → report
        │
        ├─ translate ────────────────────────────────────────┐
        │                                                    ▼
        │   core/srt_translate.py  (run_translate)
        │     parse → limit → per target: cache → Responses API batches
        │       → structure lock → format_srt → translate_report.json
        │
        └─ glossary-suggest ─────────────────────────────────┐
                                                             ▼
          core/translate_glossary.py  (suggest_glossary)
```

翻訳は TTS ビルドパイプラインに埋め込まない（別コマンド / 別タブ）。

### 1.2 非スコープ（当面）

- Voice Agent realtime / WebSocket
- Custom voice clone
- 動画 mux
- 文章リライト（ja_yomi の漢字→ひらがな以外。翻訳は別系統）
- Web UI
- `jobs > 1` の並列 TTS
- Google Translate 等の非 Grok の翻訳プロバイダ

---

## 2. 言語

### 2.1 内部キーと API コード

- **内部キー `lang`:** 出力ディレクトリ名・完成ファイル名に使う短いキー（例: `ja`, `en`, `pt`, `zh`）。
- **API `language_code`:** Grok に送る BCP-47（例: `ja`, `en`, `pt-BR`, `pt-PT`, `zh`）。

解決（`core/languages.py`）:

1. CLI/GUI の明示 `--language-code` / コンボ選択
2. `--lang` のデフォルトマップ（`DEFAULT_LANGUAGE_CODE`）
3. SRT ファイル名ヒント（`japan`→`ja`, `english`→`en`, `portug`→`pt` 等）
4. 不明ならエラー

`pt` の API 既定は **`pt-BR`**。`pt-PT` は候補に含め明示指定可能。

GUI は **BCP-47 を1つ選ぶ** UI。内部 `lang` は `internal_lang_from_code()` で導出（`pt-BR`/`pt-PT`→`pt`）。

翻訳のターゲットは BCP-47 を正規化したトークンをディレクトリ名に使う（`pt-BR` と `pt-PT` は別ディレクトリ）。

ファイル名推定（`guess_lang_from_filename`）:

- 現地語ラベル部分一致: `日本語`→ja、`ไทย`→th、`中文`→zh 等
- ラテンは **トークン一致**（`_en` / `-ja` / `japan`）。`tenku` 内の `en` は誤爆しない
- GUI: Browse / パス確定時に Build の Language と Translate の **元言語** へ反映

### 2.2 候補（builtin）

`srtspeak languages` で一覧。代表:

- `ja`, `en`, `pt-BR`, `pt-PT`
- `es`, `fr`, `de`, `it`, `ko`, `zh`, `hi`, `ar`, `ru`, `tr`, `nl`, `pl`, `sv`, `id`, `vi`, `th`
- ほか公式対応分は `languages.py` の定数が正

---

## 3. 声（Grok voices）

### 3.1 カタログ

- **builtin**（`core/voices.py`）: オフライン / dry-run / GUI 初期表示。男性・女性の双方を含む。
- **試聴**（`core/voice_preview.py` / `gui/voice_preview.py`）: 言語別の定型文を選択中の声・話速で合成し、`out/work/voice_preview/{sha256}.wav` に保存して再利用する。再生は QtMultimedia（初回使用時に読み込む）。
- **字幕 1 件の再生**（`core/cue_preview.py` / `gui/cue_preview.py`）: ビルドと同じ関数で文、声、キャッシュキーを決め、音声と日本語よみを同じキャッシュに入れる。`no_cache` は無視する。1 件ずつ処理するので、続けて押しても同じ文に二重に課金されない。ビルドも、作成中の 1 件が終わるのを待ってから始める。再生用のファイルは `out/work/{lang}/cue_preview/`。処理の実行中は使えない。
- **早口の印**（`estimate_speech()`）: `speech_length.spoken_seconds()` ÷ 話速を字幕の時間（前の字幕と重なる分を除く）と比べ、`LENGTH_TOLERANCE`（1.25）を超えたら印を付ける。同じキャッシュキーの音声があれば、その長さを使う。API は呼ばない。
- **ライブ** `GET /v1/tts/voices`: キーがあるとき取得し merge。

既定 `voice_id`: **`leo`**（ツール側。API 省略時の eve には依存しない。常に明示送信）。

### 3.2 決定優先

1. CLI `--voice-id` / GUI コンボ（単一値 or `lang=voice` を複数回）
2. GUI 前回設定（`gui_settings.json`、シークレット以外）
3. `DEFAULT_VOICE_ID = leo`

### 3.3 バリデーション

| 状況 | 挙動 |
|------|------|
| dry-run で未知 id | **エラー**（builtin にも API にも無い） |
| 実 build で未知 id | **警告**のうえ API に試し、失敗したら TTS エラー |
| API 一覧取得成功 | API 側を正として merge |
| API 失敗 | builtin + 警告 |

`voice_id` は小文字正規化（case-insensitive）。

---

## 4. 認証

```text
優先: env XAI_API_KEY
  → セッション（GUI マスク入力 / CLI 実行中メモリ）
  → OS 資格情報ストア keyring（Win Credential Locker / macOS Keychain / Linux Secret Service）
  → 旧 Windows DPAPI ファイル（%LOCALAPPDATA%\srtspeak\xai_api_key.dpapi・移行用）
  → CLI: getpass（実 TTS / translate / glossary 時）
```

- `BuildConfig` / `TranslateConfig` に `api_key` フィールドは **無い**
- 平文キーを `gui_settings.json` / report / ログ / `.env` に **書かない**
- GUI: **このPCに保存** / **保存したキーを削除**（`core/secrets.py`）。backend 表示は `keyring:<Backend>` または `dpapi`
- keyring 保存成功時は旧 DPAPI ファイルを削除して一本化
- 本体依存: `PySide6>=6.6` / `keyring>=25`（`[dev]` にも keyring）
- キー正規化: `normalize_api_key()` で空白・改行・タブを除去（env / session / prompt / store 共通）
- CLI/GUI 起動時: 未設定なら `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8` を setdefault（stdio も utf-8 reconfigure）
- dry-run: キー任意（ja_yomi / Chat 変換はキー無しならスキップ）
- `api_key_status()`: `set (env)` / `set (keyring)` / `set (dpapi)` / `missing`

---

## 5. BuildConfig（`core/models.py`）

実装フィールド（要約）:

| フィールド | 既定 | 説明 |
|------------|------|------|
| `srt_path` | 必須 | 入力 SRT |
| `lang` | 必須 | 内部キー |
| `language_code` | 必須 | API BCP-47 |
| `out_dir` | 解決後パス | **言語付き最終ディレクトリ**（`resolve_out_dir` 済み） |
| `work_dir` | `out/work` | 作業ルート。実体は `out/work/{lang}/` |
| `provider` | `xai_grok` | Grok の声のキャッシュキー。提供元は声の ID で決まる |
| `fish_model` | `s3-pro` | Fish Audio の声に使うモデル（6-D） |
| `voice_id` | `leo` | |
| `tts_model` | `None` | 予約。**リクエストに載せない** |
| `sample_rate` | `48000` | base_wav 無し時の内部レート |
| `codec` | `wav` | |
| `tts_speed` | `1.0` | xAI API の合成話速。`0.7`〜`1.5`。字幕ごとの sidecar 指定が優先 |
| `text_normalization` | `True` | API へ明示 true |
| `fit` | `force` | |
| `short_mode` | `pad` | `pad` \| `stretch` |
| `max_speed` | `None` | atempo 積の上限。超過は hard_trim + `extreme_speed` |
| `limit` | `None` | 出現順先頭 N キュー |
| `dry_run` | `False` | |
| `keep_raw` | `True` | |
| `also_mp3` | `False` | 完成トラックのみ MP3（128 kbps mono） |
| `strip_emoticons` | `True` | TTS 発話テキストのみ顔文字除去（絵文字保持、SRT 不変） |
| `jobs` | `1` | **1 以外はエラー** |
| `tail_pad_ms` | `0` | 完成尺 = last_end + tail（base_wav 無し時） |
| `ja_yomi` | `True` | `lang=="ja"` のとき漢字→ひらがな前処理 |
| `base_wav` | `None` | 既存 WAV にナレーションをミックス |
| `readings_path` | `None` | 語の読み方の JSON（6-C） |
| `parallel_requests` | `2` | 日本語よみと TTS の同時リクエスト数（1〜4） |
| `target_lufs` | `None` | 完成トラックの音量をそろえる（-36〜-5 LUFS） |
| `no_cache` | `False` | 既存 TTS/ja_yomi キャッシュを読まない。成功後は書く |

`out_dir` 解決（`util.resolve_out_dir`）:

- CLI/GUI の `--out` は **ルート**
- 常に `/{lang}` を付与。既に末尾が同じ lang なら二重化しない  
  例: `out`+`ja`→`out/ja`、`out/ja`+`ja`→`out/ja`

---

## 5-A. TranslateConfig（`core/models.py`）

`BuildConfig` と分離した frozen dataclass。シークレット無し。

| フィールド | 既定 | 説明 |
|------------|------|------|
| `srt_path` | 必須 | ソース SRT |
| `source_lang` | 必須 | 正規化済みソース言語 |
| `targets` | 必須 | BCP-47 リスト（1 件以上） |
| `out_dir` | 必須 | 出力ルート（CLI 既定 `out/srt_gen`） |
| `work_dir` | `None`→`out/work` | 作業ルート。実体 `out/work/translate/by_out/`（出力ファイル名キー） |
| `model` | `grok-4.7` | Responses API モデル |
| `batch_size` | `20` | Responses API 1 リクエストのキュー数 |
| `parallel_requests` | `4` | 同時リクエスト数の上限（全ターゲット合計） |
| `reasoning_effort` | `low` | `low` \| `medium` \| `high` |
| `glossary_path` | `None` | 用語集 JSON |
| `length_mode` | `hint` | `off` \| `hint` \| `enforce` \| `report-only` |
| `on_empty` | `fail` | `fail` \| `keep-source` |
| `limit` | `None` | 先頭 N キュー |
| `dry_run` | `False` | |
| `fail_fast` | `False` | 最初のターゲット失敗で停止 |
| `prompt_version` | `1` | プロンプト版 |
| `naming` | `stem` | `stem` \| `gran_tenku` |
| `heartbeat_s` | `1.5` | Chat 待ち progress パルス。`0` で off |
| `no_cache` | `False` | 既存翻訳キャッシュ無視。成功後は書く |

詳細契約: `docs/SRT_TRANSLATE_DESIGN.md`。

---

## 6. 日本語よみ（ja_yomi）

実装: `core/ja_yomi.py`（**kanjiconv 依存なし**。`pyproject` に `[ja]` extra は無い）。

| 項目 | 内容 |
|------|------|
| 条件 | `ja_yomi=True` かつ `lang=="ja"` かつ API キーあり |
| 手段 | Grok 4.7 Responses REST `POST /v1/responses`、structured JSON、`store: false` |
| 単位 | 漢字を含む cue のみ。バッチサイズ 10 |
| キャッシュ | `out/work/{lang}/ja_yomi_cache.json`（本文 → よみ。Responses モデル ID 変更で無効化。旧形式は SRT が同一なら引き継ぐ） |
| ログ | `out/work/{lang}/srtspeak_ja_yomi.log`（任意） |
| CLI | `--ja-yomi` / `--no-ja-yomi`（既定オン） |
| GUI | チェックボックス（既定オン、`gui_settings.json` に保存可） |
| doctor | `ja_yomi: xAI Responses REST (Grok 4.7)` |
| dry-run | キー無しなら変換スキップ（変換前の文字数でカウント。読み上げ文と抑揚タグを含む） |
| TTS専用本文 | ある字幕では、字幕本文の代わりにTTS専用本文を変換する |
| `no_cache` | 既存キャッシュを読まない。成功後は書く |

パイプライン上は **parse → limit → 読み方の置き換え → ja_yomi → TTS**。キャッシュキー材料の text はよみ適用後（さらに strip_emoticons 適用後の speak text）。

---

## 6-A. TTS テキスト衛生（`core/text_sanitize.py`）

| 項目 | 内容 |
|------|------|
| 目的 | 発話用テキストから顔文字（kaomoji）のみ除去。**絵文字は保持** |
| 「www」 | `lang=ja` では「www」「ｗ」を `[laugh]` にする（`voice_written_laughs()`）。笑いのタグがすでにある文では除くだけ。よみ変換より前に行う。URL、WWF、「WWWの仕組み」は残す。`[laugh]` などのタグだけの字幕は、音声が空で返ったら無音にする |
| SRT | キュー本文は変更しない（speak text のみ） |
| 空結果 | 除去後が空なら原文にフォールバック（無音キュー回避） |
| CLI | `--strip-emoticons` / `--no-strip-emoticons`（既定オン） |
| 警告 | 有効時 report warnings に方針を1行追加 |

## 6-B. SRT 編集と音声表現

- GUI Build の **SRT編集 / 音声表現** から字幕本文・タイミングを編集し、字幕の追加・削除を行える。元SRTへの上書き（確認あり）と別名保存を選べ、音声設定は sidecar に分けて保存する。SRT本文にも音声タグを書けるが、プレーヤーによっては字幕に表示されるため、編集画面での設定を推奨する。
- エディターでは Ctrl/Shift による複数選択、使用中の声・抑揚による一括選択、選択字幕への抑揚・声・話速の一括適用に対応する。「変更しない」にした項目は各字幕の設定を保つ。
- 字幕ごとの `voice_id` は `--voice-id` / GUI の声より優先する。形式だけを検証し、builtin にない ID はレポートの `warnings` に記録して API に送る。
- Build タブから、保存済みの基準 SRT プロファイルのスタイル/字幕別の話速・声を複数の翻訳 SRT にコピーできる。cue index と start/end が完全一致することを検証し、target の TTS 本文設定は保持する。
- 音声専用の本文、ラップ型スタイル、字幕ごとの話速・声は隣接する `<stem>.srtspeak.json` に保存する。SRT の SHA-256 を照合し、SRTが外部変更された古い設定を誤適用しない。
- 対応スタイルは xAI TTS の `soft`、`whisper`、`loud`、`build-intensity`、`decrease-intensity`、`higher-pitch`、`lower-pitch`、`slow`、`fast`、`sing-song`、`singing`、`emphasis`。インラインタグは `core/speech_tags.py` の `INLINE_SPEECH_TAGS`（`[pause]`、`[sigh]`、`[laugh]` など 14 種）で、編集画面のメニューから 読み上げ文のカーソル位置に入れられる。
- 読み上げ文に書いた `<i>` などの書式タグは、送る前に取り除く。インラインタグは、読み上げの長さの見積もりと翻訳の文字数に数えない。
- GUI は全体の話速、編集画面は字幕単位の話速を指定できる。API許容範囲は `0.7`〜`1.5`。API話速は初期音声に作用し、完成音声は従来どおり ffmpeg で字幕時間へ強制フィットする。
- CLI: `--tts-speed`（既定 `1.0`）。キャッシュキーには実際の話速と、音声タグ込みの読み上げ文が含まれる。

## 6-C. 読み方の登録（`core/readings.py`）

| 項目 | 内容 |
|------|------|
| 形式 | `{"ja": {"高野山": "こうやさん"}}`。言語コードごとに、語 → 読み方 |
| 保存先 | GUI は起動フォルダの `readings.json`（SRT とは別で、全 SRT 共通）。CLI は `--readings` |
| 適用 | 字幕本文と 読み上げ文。**ja_yomi より前**（漢字のまま登録できる）。SRT は変更しない |
| 照合 | 長い語を優先。大文字・小文字は区別しない。1 回だけ置き換え、結果は再び照合しない。音声タグは対象外 |
| 語の境界 | 分かち書きする文字は単語全体。日本語・中国語・タイ語・韓国語などは語の途中でも一致 |
| 検証 | 形式の誤り、空の語、重複は、API を使う前にエラー |
| キャッシュ | 置き換えた本文がキーになるので、該当する字幕だけ作り直す |

xAI TTS の `replace` は使わない。ja_yomi との順序が競合し、キーに記号を使えず、200 件の上限があるため。

## 6-D. Fish Audio の声（`core/fish_audio.py`）

提供元は設定ではなく声の ID で決まる。`fish:<32桁の16進数>` なら Fish Audio、ほかは xAI。字幕ごとの声で両方を混ぜられる。

| 項目 | 内容 |
|------|------|
| 必要なキー | `required_api_keys()` が SRT と字幕別設定を読み、実際に使う提供元のキーだけを求める |
| モデル | `s3-pro` / `s3-pro-free` だけを送る。API は知らない名前を有料の別モデルで処理するため |
| 話速 | `s3-pro-free` の API は標準の速さだけ。標準で受け取ってキャッシュし、`atempo` で話速にする（`split_speed()`）。話速を変えても API は呼ばない |
| 音声タグ | `whisper` `emphasis` `soft` `fast` `slow` は同じタグ。ほかは `[speaking loudly]` などの指示に置き換える |
| ja_yomi | 対象外。`language: "ja"` を送れば漢字を読め、ひらがなにすると課金対象のバイト数が増えるため |
| 音声 | WAV 44.1 kHz で受け取る。長さの欄が未確定の WAV は書き直してから保存する |
| 空の音声 | HTTP 200 で音声が空なら、1 秒と 2 秒おいて計 3 回まで試す（`request_wav()`、xAI と共通）。それでも空なら、記号だけの字幕は無音、文字のある字幕は番号と本文を示して止まる（`NoAudioError`）。黙って無音にはしない |
| 記号だけの文 | API に送らず無音にし、`notices` で知らせる（Grok も同じ）。返事が空だったり遅かったりして、全体が止まるのを防ぐ。絵文字は送り、API が断るか音声が空なら無音にする |
| ID の確認 | 形の違う ID は、最初の有料の処理より前（ドライランでも）にエラー |
| 見積もり | 送る文の UTF-8 バイト数 × 単価 |
| キャッシュ | `provider` は `fish_audio/<モデル>`。モデルごとに別 |
| 登録した声 | 起動フォルダの `fish_voices.json`。読めないファイルは上書きしない |
| 声の検索 | `GET /model` を 30 件ずつ。続きのページは、検索したときの条件で取得する。見本は別サーバーの公開ファイルなので、キーを送らずに `out/work/voice_preview/` へ保存する |
| キーの保存 | 環境変数 `FISH_API_KEY` または keyring。DPAPI ファイルは使わない |

---

## 7. TTS（`core/tts_xai.py`）

### 7.1 リクエスト固定

```json
{
  "text": "<cue speak text>",
  "voice_id": "<resolved>",
  "language": "<language_code>",
  "speed": 1.0,
  "text_normalization": true,
  "output_format": {
    "codec": "wav",
    "sample_rate": 48000
  }
}
```

- 成功ボディ: **生 WAV バイト**（`with_timestamps` 不使用）
- タイムアウト目安: 接続 30s / 読み取り 180s
- 空テキスト: パース段階でエラー
- 15,000 文字超: キュー単位エラー（分割しない）
- `speed`: 全体既定または字幕単位設定の `0.7`〜`1.5`。音声表現タグは TTS 本文に含めて送信

### 7.2 リトライ

| HTTP | 動作 |
|------|------|
| 200 | 保存 |
| 400 / 401 / 404 | 即失敗 |
| 429 / 500 / 502 / 503 / 504 | 最大 3 回（1s, 2s, 4s。`Retry-After` は最大 10s まで尊重） |
| 通信エラー | 同上。読み取りタイムアウトは二重課金を抑えるため 1 回のみ |
| 他 | 即失敗 |

### 7.3 キャッシュ（`core/cache.py`）

| 項目 | 値 |
|------|-----|
| 場所 | `out/work/{lang}/cache/{sha256}.wav` |
| キー材料 | provider, voice_id, language_code, **text（speak text）**, sample_rate, codec, tts_speed, text_normalization |
| ハッシュ | キーソート JSON の SHA-256 |
| ヒット | TTS ステージ 1 cue 完了として進捗カウント |
| `no_cache` | 読みスキップ。成功レスポンスは従来どおり書く |

キャッシュには API から受信した音声をそのまま保存する（`base_wav` のレートへ変換する前）。

再試行は `core/http_retry.py` に集約し、Responses API と共用する。GUI の言語検出は UI スレッドで動くため再試行しない。

HTTP は **stdlib `urllib`** のみ。

---

## 8. フィット（`core/fit.py`）

`force_fit_wav`:

- 長い: `atempo` 連鎖（各段 0.5–2.0）
- 短い: 既定 `pad`、または `stretch`（減速）
- 許容: fitted が window ±10ms なら合格。外れは hard_trim / hard_pad
- `max_speed`: 指定時は必要速度が上限超なら hard_trim + フラグ
- API `speed` は合成時の話速を調整する。字幕窓への**最終尺合わせは ffmpeg のみ**で行う
- pydub / av / ffmpeg-python は使わない

---

## 9. タイムライン（`core/timeline.py`）

> 実装の正は `timeline.py`。`timeline_new.py` は副次/実験用でパイプライン非参照。

### 9.1 base_wav 無し

1. 無音キャンバス長 = `last_end_ms + tail_pad_ms`（sample 換算）
2. 各 fitted を `[start_ms, end_ms)` に配置
3. フォーマット: mono / s16le / `sample_rate`（既定 48 kHz）
4. 配置は **サンプル加算ミックス**。無音キャンバスは mono s16le で、加算結果を `[-32768, 32767]` にクリップする。窓外は書かない

### 9.2 base_wav 有り（`--base-wav` / GUI）

1. base の PCM のサンプル幅・チャンネル数・サンプルレートを維持し、サンプル幅に応じた範囲で加算結果をクリップする
2. キャンバス = base 全長（tail_pad で伸ばさない）
3. fitted は base と同じ rate の mono s16le 前提でミックス
4. ナレーションが base 長を超える start はスキップ

完成トラック名: `{output_stem}_{source_id}_{lang}.wav`。例: `clip.srt` → `clip_<source_id>_ja.wav`。

---

## 10. ffmpeg 解決（`core/ffmpeg_resolve.py`）

1. PATH の `ffmpeg` / `ffprobe`
2. optional `imageio-ffmpeg.get_ffmpeg_exe()`
3. どちらも無ければ `FFmpegNotFoundError`

| 場面 | 挙動 |
|------|------|
| doctor | MISSING 表示でも終了 0 |
| dry-run（build） | ffmpeg 不要 |
| translate / glossary-suggest | ffmpeg 不要 |
| 実 build | 終了コード 2 |

---

## 11. 進捗・中断

- `ProgressEvent`: percent, stage, current, total, message, lang, cue_index
- stage 例（TTS）: `parse` / `ja_yomi` / `tts` / `fit` / `timeline` / `report` / `done` / `cancelled` / `error`
- stage 例（translate）: `translate` / `translate_write` 等 + Chat 待ち heartbeat
- `CancellationToken` + cue / バッチ境界 check。GUI 中断ボタン / CLI Ctrl+C → 130
- 部分 raw/fitted / 部分翻訳は残してよい。report `status: cancelled` 可
- GUI: 下部共有ステータス + `QProgressBar`（0–1000 スケール）、約 80ms coalesce
- GUI のジョブは `threading.Thread` で動かす。worker は画面に触れず、進捗を **`queue.SimpleQueue`** に、結果を `outcome` に置く。画面側の `QTimer`（80ms）が取りに行き、スレッドの終了を見て結果を表示する  
  **スレッド間で Qt の Signal を使わない**: PySide6 では、`@Slot` のないメソッドを接続すると、受け側が作業用スレッドで実行されることがある（結果の消失と異常終了の原因になった）  
  （translate/glossary の Chat heartbeat が「実行中…」固定にならないようにする）
- 診断ログ: 既定 OFF。`SRTSPEAK_GUI_PROGRESS_LOG=1` のときのみ `out/work/gui_progress.log`（ビルド成果物ツリー外）

重み（1 言語 = 100%、実装で微調整可）: parse 小 + tts 大 + fit 中 + timeline/report 小。build-all は言語数で等分。

---

## 12. 入出力レイアウト

### 12.1 TTS

```text
{out}/
  summary.json              # build-all
  {lang}/
    cues/{source_token}/{index:04d}.wav    # 正規化後、入力SRTごと
    fitted/{source_token}/{index:04d}.wav # 尺合わせ後、入力SRTごと
    {output_stem}_{source_id}_{lang}.wav
    {output_stem}_{source_id}_{lang}.mp3 # --also-mp3
    report_{source_token}.json            # 入力SRTごとのレポート
    report.json                       # 最新実行の互換レポート
out/work/{lang}/
  raw/{source_token}/{index:04d}.wav
  cache/{sha256}.wav
  ja_yomi_cache.json        # ja かつ ja_yomi 時
  srtspeak_ja_yomi.log      # ja_yomi ログ
```

- `{index:04d}` は SRT 元 index（limit でも詰めない）
- `{source_id}` は正規化した絶対SRTパスの SHA-256 先頭12桁。
- `{source_token}` は `{input_stem}_{source_id}`、`{output_stem}` は末尾の `_{lang}` を除いた `{input_stem}`（該当時）。
- 上書き可。cancel/limit で欠番可

### 12.2 Translate

```text
{out}/                      # 既定 out/srt_gen
  translate_report.json
  {target}/                 # BCP-47 正規化トークン
    {source_stem}_{target}.srt   # naming=stem（既定）
    GRAN_TENKU_{target}.srt      # naming=gran_tenku
    {source_stem}_new_{target}.srt # 手直し・音声設定のある訳文を残したとき
out/work/translate/by_out/
  {target}__{out_srt_name}.json   # 例: en__GRAN_TENKU_en.srt.json
  {target}__{out_srt_name}.written.json # 書き出した内容のハッシュ
```

---

## 13. report.json（要点）

| フィールド | 内容 |
|------------|------|
| `status` | `ok` / `error` / `cancelled` / `dry_run` |
| `lang` / `language_code` / `voice_id` / `provider` | |
| `tts_speed` / `cues[].tts_speed` | 全体の話速設定 / キューごとの実効話速 |
| `ja_yomi` | 実際に適用対象だったか（bool） |
| `base_wav` | 使った場合パス |
| `sample_rate` / `short_mode` / `fit` / `limit` | |
| `cue_count` / `processed_count` / `total_chars` | |
| `estimated_cost_usd` | dry-run 等。単価 **$15 / 1M chars** |
| `track_path` / duration 系 | 中止時は `_partial`、`limit` が全件未満なら `_firstN` を付けた別名 |
| `readings_path` / `reading_cues` | 読み方のファイル / 読み方を使った字幕の件数 |
| `notices` | 利用者に知らせる内容（ベース WAV が短く音声が切れる、など） |
| `cues[]` | index, window, raw/fitted ms, ratio, cache_hit, hard_trim/pad, extreme_speed, flags |
| `warnings` | strip_emoticons / ja_yomi / base_wav 等 |
| シークレット | **一切書かない** |

`summary.json`（build-all）: `status`（`ok` / `partial` / `error` / `cancelled`）、成功した言語、各 `report.json` のパス、`errors{lang: 理由}`。1 言語が失敗しても残りを続ける（ffmpeg が無いときは止める）。終了コードは最初の失敗のもの。

`translate_report.json`: `status`, `source_lang`, `targets{lang: {ok, path, cache_hits, warnings, errors}}`, `summary`。

---

## 14. CLI

```text
srtspeak [--locale en|ja] [--verbose|--quiet] <command>
```

| コマンド | 役割 |
|----------|------|
| `sample` | 同梱の見本 SRT（`src/srtspeak/samples/`、ja と en で時刻と番号は同じ。2 人の会話）を、声の設定と一緒に `out/samples` に写す。既存は上書きしない |
| `doctor` | キー有無・ffmpeg・ja_yomi・translate・glossary-suggest・PySide6 |
| `languages` | 言語候補 |
| `voices` | ボイス一覧 |
| `dry-run` | パース + 文字数 + TTS 概算（ffmpeg 不要） |
| `build` | 1 言語 TTS |
| `build-all` | `--map lang=file` 複数 |
| `translate` | SRT→SRT 多ターゲット翻訳 |
| `glossary-suggest` | 用語集 JSON 提案 |
| `gui` | PySide6 |

### build / build-all 主なオプション

| オプション | 既定 | 説明 |
|------------|------|------|
| `--srt` | 必須 (build) | |
| `--map L=path` | build-all 必須 | 複数可 |
| `--lang` | ファイル名推定可 | 内部キー |
| `--language-code` | lang 既定 | BCP-47 |
| `--out` | `out` | 出力ルート |
| `--work-dir` | `out/work` | |
| `--voice-id` | `leo` | 単一 or `lang=id` 複数 |
| `--short-mode` | `pad` | `pad`\|`stretch` |
| `--max-speed` | なし | |
| `--tail-pad-ms` | `0` | |
| `--base-wav` | なし | ミックス先 WAV |
| `--readings` | なし | 語の読み方の JSON |
| `--fish-model` | `s3-pro` | `s3-pro`\|`s3-pro-free` |
| `--tts-speed` | `1.0` | `0.7`〜`1.5` |
| `--target-lufs` | なし | 完成トラックの音量 |
| `--parallel-requests` | `2` | よみと TTS の同時リクエスト数 |
| `--ja-yomi` / `--no-ja-yomi` | オン | |
| `--strip-emoticons` / `--no-strip-emoticons` | オン | TTS 用顔文字除去 |
| `--no-cache` | off | TTS/ja_yomi キャッシュ読みスキップ |
| `--limit N` | 全件 | |
| `--dry-run` | off | build サブコマンド内でも可 |
| `--also-mp3` | off | |
| `--jobs` | `1` | 1 のみ |

### translate 主なオプション

| オプション | 既定 | 説明 |
|------------|------|------|
| `--srt` | 必須 | ソース |
| `--source-lang` | ファイル名推定 / `ja` | |
| `--to` | 必須 | 複数回 / カンマ区切り |
| `--out` | `out/srt_gen` | |
| `--work-dir` | `out/work` | |
| `--glossary` | なし | |
| `--length-mode` | `hint` | off\|hint\|enforce\|report-only |
| `--on-empty` | `fail` | fail\|keep-source |
| `--batch-size` | `20` | |
| `--parallel-requests` | `4` | 全ターゲット合計 |
| `--reasoning-effort` | `low` | low\|medium\|high |
| `--model` | `grok-4.7` | |
| `--limit` | 全件 | |
| `--dry-run` | off | |
| `--fail-fast` | off | |
| `--no-cache` | off | |
| `--naming` | `stem` | stem\|gran_tenku |

### glossary-suggest 主なオプション

| オプション | 既定 | 説明 |
|------------|------|------|
| `--srt` | 必須 | |
| `--source-lang` | ファイル名推定 / `ja` | |
| `--to` | 必須 | 複数可 |
| `--out` | `glossary.json` | |
| `--merge` | なし | 既存優先マージ |
| `--force` | off | 上書き（マージ無し） |
| `--min-count` | `2` | |
| `--model` | `grok-4.7` | |
| `--limit` | 全件 | |

終了コード: `0` 成功 / `1` 実行時 / `2` 設定・ffmpeg・キー・SRT / `130` キャンセル。  
`doctor` は欠落があっても **0**。

---

## 15. GUI（`gui/app.py`）

- タブ: **Build**（TTS）/ **Translate** / **音量**
- Build: SRT・Language（BCP-47 + Detect）・Voice（試聴付き）・SRT編集・他言語 SRT へのスタイルコピー・**絶対パス** Output folder + ディレクトリ選択・Base WAV・Max cues・並列数・Grok話速・読み方の登録・Dry-run・ja_yomi・strip kaomoji・no-cache
- Translate: ソース SRT・元言語・多ターゲット・**絶対パス** Output folder + ディレクトリ選択・glossary + Suggest・length mode・batch size・naming・fail-fast・no-cache・dry-run
- 詳細設定（`gui/form_parts.py` の `DetailsSection`）: めったに変えない項目を畳む。Build は Base WAV・Max cues・並列数・ja_yomi・strip kaomoji・no-cache、Translate は length mode・Max cues・batch size・並列数・考える深さ・fail-fast・no-cache・naming。初期値から変えた項目の名前は、閉じていても見出しに出す（戻し忘れを防ぐ）。開閉は `gui_settings.json` に保存
- Build / Translate の中身は縦にスクロールする（`Page`）。スクロール中に値が変わらないよう、コンボとスピンはホイールを受けない（`WheelGuard`）
- 説明（`gui/tooltips.py`）: 設定の項目には必ずツールチップを付ける。「何か」と「いつ変えるか」を 1〜2 文で書き、料金がかかるボタンはそう書く。項目の名前にも同じ説明を出す（`explain_rows()`）
- 共有: API キー（マスク。準備済みなら状態と「変更／上書き」だけ）・読み込み元ステータス/プレースホルダ・**このPCに保存** / **保存したキーを削除**（keyring / DPAPI）
- キー解決: 入力欄 / セッション / env / keyring / DPAPI を `_current_api_key()` で統一（言語検出含む）
- 完了通知: 非モーダル。メイン窓は閉じない。実在するファイルはリンクにし、クリックでファイルやフォルダーを開く（`gui/result_links.py`）
- 利用上の注意（`gui/usage_notes.py`）: 公開、収益化の前に確かめる権利と、規約へのリンク。規約を確かめた時期を本文に書く。直すときは README とマニュアル 4.10 も合わせる
- 読み方の登録（`gui/readings_dialog.py`）: 選択中の言語の一覧を編集する。読めないファイルは上書きしない
- ジョブ中に閉じたときは中止を伝え、最大 5 秒待って窓を閉じる。受信中の音声は、キャッシュに保存してからプロセスを終える
- Browse / パス確定: ファイル名から言語推定 → Build Language / Translate 元言語
- 進捗: 下部共有ラベル + `QProgressBar`（0–1000）+ Cancel（`CancellationToken`）+ progress queue
- 非シークレットを **`gui_settings.json`** に保存。**キー平文は保存しない**
- 本体依存（`pip install srtspeak`）。開発時は `pip install -e ".[ffmpeg,dev]"`

---

## 16. パッケージ構成（実装）

```text
src/srtspeak/
  __init__.py
  __main__.py
  cli.py
  i18n.py
  progress_i18n.py
  locales/
  gui/
    app.py
    settings.py            # gui_settings.json の検証と保存
    srt_editor.py
    cue_preview.py         # 「この字幕を聴く」ボタン
    form_parts.py          # 詳細設定、スクロール、入力欄の行
    multi_build_dialog.py  # 複数の SRT、言語、声の選択
    background.py          # 画面に触れない作業用スレッド
    fish_dialog.py         # Fish Audio のキー・モデル・声の登録
    fish_search_dialog.py  # 公開されている声の検索
    tooltips.py            # 項目の説明（ツールチップ）
    usage_notes.py         # 作った音声を使うときの注意
    readings_dialog.py     # 読み方の登録
    result_links.py        # 結果の画面のリンク
    voice_preview.py
  core/
    models.py              # BuildConfig + TranslateConfig
    languages.py
    voices.py
    srt_parser.py
    speech_tags.py         # 音声タグと書式タグの判定
    speech_profiles.py     # .srtspeak.json
    speech_length.py       # 読み上げの長さの見積もり
    readings.py            # 読み方の置き換え
    ja_yomi.py
    text_sanitize.py       # strip_emoticons / tts_speak_text
    tts_xai.py
    cue_preview.py         # 字幕 1 件の音声
    samples.py             # 見本の SRT を写す
    multi_build.py         # 複数の SRT を続けてビルド（GUI）
    fish_audio.py          # Fish Audio の TTS と声の一覧
    voice_preview.py
    xai_responses.py
    http_retry.py
    parallel.py
    perf.py
    secrets.py
    cache.py
    ffmpeg_resolve.py
    progress.py
    cancel.py
    fit.py
    timeline.py
    timeline_new.py        # パイプライン非使用
    report.py
    pipeline.py
    srt_translate.py
    translate_glossary.py
    util.py
```

optional extras（`pyproject.toml`）:

- 本体依存: PySide6 + keyring
- `ffmpeg` → imageio-ffmpeg
- `dev` → pytest / ruff / Babel + keyring  
- **`gui` / `ja` extra は存在しない**（GUI は標準。旧 kanjiconv は廃止。よみは Responses REST API）

---

## 17. 品質・依存方針

- pytest / ruff、行幅 88、py311、LF
- 必須: stdlib 中心。numpy/scipy/requests **禁止**
- シークレット非保存・非ログ
- 言語解決・config に api_key が無いことのテストを推奨
- 翻訳: 構造ロック（count/index/ms）を機械保証。TDD テスト群あり

---

## 18. 正規化パイプライン順序（1 言語 TTS）

```text
1. validate config / cancel.check
2. resolve ffmpeg（dry-run 以外。有料の処理より前）
3. parse SRT → apply limit → 読み上げ文の適用 → 読み方の置き換え
4. ja_yomi（条件付き、no_cache 可）
5. per cue:
   cancel.check → speak_text=tts_speak_text(strip_emoticons)
   → cache(no_cache 可) → TTS → mono s16le 正規化
   → cues/ + raw/ + cache → force_fit → fitted/
6. timeline（± base_wav）→ {output_stem}_{source_id}_{lang}.wav → optional mp3
7. report.json
```

### 18-A. 翻訳パイプライン

```text
1. validate TranslateConfig
2. parse SRT → apply limit
3. load glossary（任意）
4. ターゲットごとに並行（fail_fast は直列。リクエスト数の上限は全体で共有）:
   a. resolve out_path / out_name（別の SRT の翻訳があれば別名）
   b. load by_out cache（no_cache なら使わないが、ほかの字幕の訳は残す。既存の出力 SRT からは補わない）
   c. pending を batch_size で Chat（structured JSON）
   d. merge + structure lock → by_out 保存
   e. length_mode=enforce なら compress pass（同一 index 上書き）
   f. format_srt → write → re-parse 検証。前回アプリが書いたままの訳文だけを置き換え、
      手直しか音声設定のある訳文は残して `_new_` の別名に書く
5. translate_report.json
```

---

## 19. 受け入れ条件（実装済みの目安）

- CLI/GUI で language_code と voice_id を指定できる
- キーは env / keyring / DPAPI / getpass / GUI セッション
- report に language_code を残しキーを残さない
- fitted ±10ms、完成尺目標 ±50ms（base 無し）
- short_mode 既定 pad
- ffmpeg PATH → imageio-ffmpeg
- 全体進捗と GUI 中断
- ja_yomi 既定オン（ja）
- strip_emoticons 既定オン（kaomoji のみ、SRT 不変）
- no_cache（build / translate）
- base_wav ミックス可
- jobs=1、API speed=1.0、生 WAV 保存
- translate / glossary-suggest CLI + GUI Translate タブ
- doctor が translate / glossary-suggest を表示

---

## 20. 既知リスク

| リスク | 対策 |
|--------|------|
| キー漏洩 | env 優先・非引数・非ファイル・非ログ |
| 429 | jobs=1、backoff、cache |
| 短尺×長文 | 警告、pad 既定 / translate length_mode |
| 不明 voice | dry-run エラー / build は警告後 API |
| 同梱 ffmpeg フィルタ不足 | PATH フルビルド推奨 |
| PySide6 を 6.12 へ更新すると QtCore を読み込めないことがある（Windows） | `pip install --force-reinstall PySide6`。README に記載 |
| ja_yomi API 失敗 | バッチ単位エラー。キャッシュで再開 |
| translate バッチ失敗 | fail_fast または partial status。キャッシュ再開 |
| base と fitted の rate 不一致 | fit/正規化側で base rate に合わせる前提。不一致はエラー |

---

## 改訂

| 版 | 内容 |
|----|------|
| 設計初期 | 要件・凍結仕様 |
| 0.1.x 同期 | 実装反映: 多言語、男女 voice、ja_yomi（Grok Chat）、base_wav、CLI 全フラグ、out ルート解決、timeline 加算ミックス、extras 修正 |
| 0.1.2 同期 | 版番号 0.1.2。strip_emoticons 実装（既定オン）。no_cache。TranslateConfig / translate / glossary-suggest。GUI Build+Translate タブ。gui_settings.json。doctor 拡張。パッケージ構成更新 |
| 0.1.3 同期 | 版番号 0.1.3。API キー OS 資格情報保存（keyring + Windows DPAPI 移行）。ファイル名から元言語推定強化。glossary 薄型化。translate cache を `out/work/translate/by_out/`（出力 SRT ファイル名キー + out SRT シード）に再設計 |
| 0.1.4 同期 | 版番号 0.1.4。`__version__` を pyproject と同期。PySide6/keyring を本体依存化（`[gui]` extra 廃止）。API キー空白正規化。GUI キー状態表示・絶対パス出力フォルダ・非モーダル完了。UTF-8 既定。Windows bat ヘルパ削除 |
| 0.1.5 同期 | 版番号 0.1.5。既定 work/srt_gen を out/ 配下へ（out/work, out/srt_gen）。gettext en/ja 修復 |
| 0.1.6 同期 | 版番号 0.1.6。track_filename に入力SRT stem 採用。重複cue clip-last 自動修正。GUI Browse 開始フォルダ改善。設定自動保存。 |
| 0.1.7 同期 | テキスト処理を xAI Responses REST (`grok-4.7`) へ移行。SRT 検証、出力名衝突対策、GUI API キー置換操作を追加 |
| 0.1.8 同期 | GUI に声の性別フィルターを追加。性別不明の声は推測せず「すべて」で選択可能 |
| 0.1.9 同期 | WAV の LUFS 測定・正規化、よみ変換/TTS API の並列数設定、翻訳並列数の既定値変更、出力命名規則の表示を追加 |
| 0.1.10 同期 | SRT 編集・確認付き上書き、Grok 音声タグ/話速、字幕スタイル一括適用と多言語SRTへの反映を追加 |
| 0.1.11 同期 | 字幕別の声・試聴、SRT編集の保存と引き継ぎ、翻訳の並行実行・考える深さ・読み上げの長さ合わせ、よみキャッシュの本文単位化、息などの音声タグ、読み方の登録、Fish Audio の声、結果の画面のリンク、再翻訳での手直しの保護、build-all の継続、GUI のスレッド間通信の変更を反映 |
| 0.2.0 同期 | 版番号 0.2.0（PyPI 公開済みの版に合わせる）。見本SRTの同梱は 0.2.1 で公開する |
| 0.2.2 | 空の音声の再試行と字幕番号の表示、記号だけの字幕を API に送らない。日本語の「www」を笑い声にする |
