# slidecast

`presentations/<name>/`に置いたスライドとスピーカーノートから、読み上げ音声・スライド表示・字幕入りのMP4を作るCLIです。

## 入力

各発表ディレクトリは次の形を想定します。

```text
presentations/icaps2026workshop/
  ICAPS2026_hirayama_final.pdf
  ICAPS2026_hirayama_final.pptx
  note.txt
```

`note.txt`は次のように`Slide N`見出しで区切ります。

```text
Slide 1
First slide speaker note.

Slide 2
Second slide speaker note.
```

PDFがある場合はPDFを正として使います。PDFがなくPPTXだけある場合は、LibreOfficeの`soffice`でPDFに変換してから処理します。

## 必要な外部コマンド

- `uv`
- `ffmpeg`
- `ffprobe`
- `gs`、Ghostscript
- `soffice`、PPTXからPDFへ変換したい場合
- TTSエンジン
  - `piper`: ローカルTTSモデルを使う本番向け。`uv run --extra piper ...`で導入
  - `say`: macOS標準TTSの開発用フォールバック
  - `dummy`: 無音のスモークテスト用

## Piperの準備

PiperモデルはGit管理しません。`models/`または`models/piper/`に`.onnx`と`.onnx.json`を置きます。

```text
models/
  en_US-lessac-medium.onnx
  en_US-lessac-medium.onnx.json
```

標準の英語音声を取得する場合:

```bash
uv run --extra piper slidecast piper-download
```

検出状態は次で確認できます。

```bash
uv run --extra piper slidecast piper-info presentations/icaps2026workshop
```

## 使い方

Piperモデルを`models/`に1つだけ置いている場合:

```bash
uv run --extra piper slidecast build presentations/icaps2026workshop
```

処理中はPDFレンダリング、各スライドのTTS、動画結合、字幕焼き込みの進捗が表示されます。進捗を出したくない場合は`--quiet`を付けます。

読み上げ速度は`--speed`で調整できます。デフォルトは遅めの`0.70`です。

```bash
uv run --extra piper slidecast build presentations/icaps2026workshop --speed 0.85
uv run --extra piper slidecast build presentations/icaps2026workshop --speed 1.05
```

数字を小さくすると遅く、大きくすると速くなります。

モデルを明示する場合:

```bash
uv run --extra piper slidecast build presentations/icaps2026workshop \
  --tts piper \
  --piper-model models/en_US-lessac-medium.onnx
```

macOSの`say`で試す場合:

```bash
uv run slidecast build presentations/icaps2026workshop --tts say --say-voice Samantha
```

パイプラインだけ短時間で確認する場合:

```bash
uv run slidecast build presentations/icaps2026workshop \
  --tts dummy \
  --dummy-seconds-per-chunk 0.05 \
  --chunk-pause 0.01 \
  --slide-gap 0.01 \
  --resolution 1280x720 \
  --fps 10 \
  --dpi 96 \
  --output presentations/icaps2026workshop/build/smoke.mp4
```

通常の出力先は次です。

```text
presentations/<name>/build/<name>.mp4
```

同時に以下も生成されます。

```text
presentations/<name>/build/
  slides/
  audio/
  segments/
  subtitles.ass
  subtitles.srt
  timeline.json
```

## 入力検査

動画を作る前に、スライドファイルとノートを確認できます。

```bash
uv run slidecast inspect presentations/icaps2026workshop
```

PDFページ数と`note.txt`の`Slide N`セクション数が一致しない場合、`build`はエラーになります。

## 実装メモ

- `note.txt`を`Slide N`ごとに分割します。
- 各スライドのノートを1文ずつ字幕/TTS用のチャンクに分けます。
- チャンクごとにTTS音声を作り、音声長から字幕タイミングを作ります。
- 各スライド画像を対応音声の長さだけ表示する短い動画にします。
- 全スライド動画を結合し、ASS字幕を焼き込んでMP4を書き出します。

## テスト

```bash
python3 -m unittest discover -s tests
```
