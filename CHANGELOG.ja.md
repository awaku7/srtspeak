# 変更履歴

このプロジェクトの主な変更を記録する。

## [未リリース]

### 追加
- SRT編集画面で、字幕ごとに声を設定できるようにした。選択した字幕（連続・ばらばらのどちらも可）へ、抑揚・声・話速をまとめて適用できる。同じ声・抑揚の字幕をまとめて選択することもできる。声も他言語SRTへコピーされる。
- GUIで選択中の声を、現在の言語・話速の短い見本で試聴できるようにした。組み合わせごとに初回だけ音声を生成し（課金あり）、2回目以降は保存済みの音声を再生する。

### 変更
- SRT編集画面: 保存しても画面を閉じずに編集を続けられるようにし、英語表示に対応。字幕番号の振り直しと文字コードの変更は、保存前に知らせる。
- SRT編集画面: SRTを外部で変更したあとも、字幕番号を基準に音声設定を引き継いで開けるようにした。
- GUIの声の一覧に性別を表示。性別が未登録だった10声にも性別を追加し、性別フィルターと `voices --voice-filter` の対象にした。

### 修正
- GUIで入力したAPIキーを、環境変数のキーより優先するようにした。
- 翻訳の長さモード「レポートのみ」で、表示時間に対して長すぎる字幕を報告するようにした（「オフ」と同じ動作だった）。「強制」で短くしても長すぎる場合も報告する。
- 「日本語よみ」の変換対象を、TTS専用本文がある字幕ではその本文にした（漢字のまま送っていた）。ドライランの文字数と費用も、TTS専用本文と音声タグを含めて計算する。
- SRT編集画面: 書式タグと位置指定が消えることを保存前に知らせる。音声設定を引き継いだ・破棄したまま閉じるときは保存を確認する。
- SRT編集画面: 未保存のまま閉じるときに確認する。選択した字幕をすべて削除し、字幕は現在の字幕の後に追加する。時刻欄のEnterでボタンが押されないようにした。
- SRT編集画面: 入力エラーで該当する字幕を選択する。時間が重なるSRTも元の時刻のまま開く。別名保存で、確認していないファイルを上書きしない。
- SRTと音声設定の片方の保存に失敗したら、両方を元に戻す。本文全体を囲むタグと同じ抑揚は二重に付けない。
- 中止・エラー後にTTS／日本語よみの並列リクエストを送り続ける問題を修正。受信済みの結果はキャッシュし、再実行時に再課金されないようにした。
- モノラルの `--base-wav` へのミックスで、ナレーションの開始が遅れ半分の速度になることがある問題を修正。
- 8/24/32bit の `--base-wav` でナレーションの音量が合わない問題を修正。
- SRT本文に書いた `<whisper>` などのxAI音声タグが消える問題を、TTSとSRTエディターで修正。その他のHTML風タグは従来どおり除去し、翻訳はタグなしの本文を使う。
- TTSキャッシュに、`--base-wav` のレートへ変換した音声ではなく受信した音声を保存するよう修正。旧版で低レートのベースWAVを使ったキャッシュは残るため、置き換えるには `--no-cache` で再生成する。
- TTSに加え、翻訳・日本語よみ・用語集でも一時的なエラー（429/500/502/503/504、通信エラー）を再試行。読み取りタイムアウトの再試行は1回。

### ドキュメント
- README の GUI の章を、手順中心に書き直した。SRT編集画面・試聴・音量の説明を追加。

## [0.1.10] - 2026-11-24

### 追加
- 字幕本文・時間と、字幕ごとのGrok音声表現を編集できるGUI SRTエディターを追加。音声専用設定はsidecarに保存。
- SRTエディターで確認付き上書き保存と別名保存に対応。
- エディターで複数字幕を選択し、抑揚スタイルを一括適用可能に。
- 基準SRTから複数の構造一致した翻訳SRTへ、抑揚・字幕別話速を一括反映可能に。
- xAI TTS話速（`0.7`〜`1.5`）を全体・字幕単位で設定可能にし、音声表現タグに対応。

### テスト
- テスト一式成功（269件）。

## [0.1.9] - 2026-11-18

### 変更
- 音量タブでWAVごとの2パスLUFS測定・正規化に対応。ドラッグ＆ドロップ、一覧クリアも追加。
- 日本語よみ変換とTTSの並列APIリクエスト数を設定可能にし、翻訳の既定値を2に変更。
- GUIとCLIヘルプに出力ファイルの命名規則を表示。

### テスト
- テスト一式成功（237件）。

## [0.1.8] - 2026-11-17

### 変更
- GUI の声を男性・女性で絞り込める性別フィルターを追加。
- 性別が未記載の声は推測せず、「すべて」で選択可能。

### テスト
- テスト一式成功（228件）。

## [0.1.7] - 2026-11-08

### 変更
- 翻訳・用語集提案・日本語よみ・言語検出を xAI Responses REST API へ移行。テキスト処理の既定モデルを `grok-4.7` に変更。
- Responses リクエストは保存無効とし、TTS の `/v1/tts` 連携は維持。
- SRT 検証と入力ごとの出力名衝突対策を追加。
- GUI で準備済み API キーを置き換える操作を明示化。

### テスト
- テスト一式成功（212件）。

## [0.1.5] - 2026-07-25

### 変更
- 既定の work / 翻訳出力ルートを `out/` 配下へ:
  - `DEFAULT_WORK_DIR` → `out/work`
  - `DEFAULT_SRT_GEN_DIR` → `out/srt_gen`
  - ビルド出力ルートは従来どおり `out`（`DEFAULT_OUT_ROOT`）
- CLI / GUI / pipeline / translate は `util.py` の共有定数を使用。
- `.gitignore` はトップレベル旧 `work/` / `srt_gen/` も無視継続。

### ドキュメント
- DESIGN / README 類 / SRT_TRANSLATE_DESIGN / CHANGELOG のパス表記を `out/work`・`out/srt_gen` に同期。
- en/ja gettext カタログ修復（ヘッダ・obsolete 削除）。work-dir / out ヘルプ文字列更新。

## [0.1.4] - 2026-07-23

### 変更
- パッケージ版を 0.1.4 に上げ。
- `src/srtspeak/__init__.py` の `__version__` を `pyproject.toml` に同期（旧 0.1.1）。
- 本体依存に `PySide6>=6.6` と `keyring>=25` を追加（optional `[gui]` extra 廃止）。
- API キーの空白・改行を `normalize_api_key()` で全経路正規化。
- GUI の API キー状態/プレースホルダに読み込み元（env / keyring / DPAPI / session）を表示。
- GUI 出力フォルダを絶対パス化し、ディレクトリ選択ダイアログを追加（Build / Translate）。
- GUI 完了ダイアログを非モーダル化。ジョブ完了後もメイン窓を維持。
- 言語検出も build/translate と同じ API キー解決チェーンを使用。
- CLI/GUI は未設定時に `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8` を既定化。
- Windows 補助スクリプト `run_gui.bat` / `run_doctor.bat` / `run_srtspeak.bat` を削除。

### ドキュメント
- `DESIGN.md` / `README.md` / `README.ja.md` を本体 GUI 依存・キー UX・絶対パス出力・UTF-8 既定・bat 削除に同期。

## [0.1.3] - 2026-03-22

### 追加
- OS 資格情報ストアによる API キー永続化（`keyring`）: Windows Credential Locker / macOS Keychain / Linux Secret Service・KWallet。
- GUI **Save on this PC** / **Clear saved**（`gui_settings.json` に平文を書かない）。
- 旧 Windows DPAPI ファイルは読取・移行フォールバックとして維持（`%LOCALAPPDATA%\srtspeak\`）。
- ファイル名言語推定: 現地語ラベル（`日本語` / `ไทย` / `中文` 等）とトークン単位コード（`_en` / `-ja`）。`tenku` 内の `en` 誤爆なし。
- GUI は Browse / パス確定時にファイル名から言語を反映（Build の Language と Translate の元言語）。

### 変更
- `glossary.json` を固有名詞中心に薄型化（翻訳プロンプト高速化）。
- GUI 翻訳進捗をスレッド安全キュー経由にし、Chat 待機中もステータス更新。
- 診断用 GUI 進捗ログは既定 OFF。有効時のみ `out/work/gui_progress.log`。
- optional: `[gui]` / `[dev]` に `keyring>=25`。
- 翻訳キャッシュ再設計: `out/work/translate/by_out/{tgt}__{out_name}.json`（index→`{src,tgt}`）、既存出力 SRT からシード。旧キュー単位 sha256 キーは不使用。

### 修正
- Translate タブが Grok Chat 待ち中に「実行中…」のまま固まる問題。
- 本番で翻訳キャッシュヒットが常に 0（ハッシュキー不一致）→ 出力ファイル名キー + SRT シードで解消。

## [0.1.2] - 2026-07-19

### 追加
- `srtspeak translate`: Grok Chat による多ターゲット SRT→SRT 翻訳（タイミング固定、`TranslateConfig`）。
- `srtspeak glossary-suggest`: ソース SRT から用語集 JSON を提案。
- GUI **Translate** タブ（ターゲット、glossary + Suggest、length mode、naming、fail-fast、no-cache）。
- build/translate の `--no-cache`（読みスキップ、成功後は書き込み）。
- build の `--strip-emoticons` / `--no-strip-emoticons`（既定オン）: TTS 発話テキストのみ顔文字除去。絵文字保持。SRT 不変（`core/text_sanitize.py`）。

### 変更
- `BuildConfig.strip_emoticons` 既定 **True**（旧ドキュメントの MVP no-op 記述を廃止）。
- GUI 設定ファイル: `gui_settings.json`（`gui.json` ではない）。
- `doctor` が translate / glossary-suggest を表示。

### ドキュメント
- `DESIGN.md` / `README.md` / `README.ja.md` を現行実装に同期（translate、glossary-suggest、strip_emoticons、no_cache、GUI タブ、パッケージ構成）。
- `docs/SRT_TRANSLATE_DESIGN.md`: 実装済み CLI/GUI/設定フィールドを反映（naming、no_cache、fail_fast、heartbeat）。

## [0.1.1] - 以前

### 変更
- バージョン 0.1.0 → 0.1.1。

## [0.1.0] - 以前

### 追加
- Apache-2.0 リリース準備と PyPI メタデータ。
- 多言語 SRT TTS パイプライン（parse → ja_yomi → TTS → fit → timeline）。
- CLI / GUI エントリポイント。
