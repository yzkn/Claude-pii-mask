# 静的PII・機微情報マスク処理パイプライン

生成AI（LLM）を呼び出さず、ローカル環境で完結する静的スクリプト（Microsoft Presidio + GiNZA + SudachiPy + 正規表現）によって、テキスト・CSV・ログファイル内の個人情報・機微情報・個社固有IDを仮名化（`[人名_1]`, `[組織名_1]` 等）するツールです。

## ディレクトリ構成

```text
pii-mask/
├── config/
│   └── rules.yaml            # 正規表現・アンカー・タグ名・ホワイトリストの設定
├── masker/
│   ├── __init__.py
│   ├── pipeline.py           # 4段階パイプライン統合クラス
│   ├── pseudonymizer.py      # 一貫性のある連番仮名化（[人名_1]等）＆復元ロジック
│   └── sudachi_recognizer.py # SudachiPy品詞フィルタによる固有名詞抽出器
├── sample_input/
│   └── meeting_and_list.txt  # 動作確認用サンプルデータ
├── requirements.txt          # 依存ライブラリ一覧
├── run_masker.py             # CLIバッチ実行スクリプト
└── README.md
```

## セットアップ手順

Python 3.9〜3.12 環境を推奨します。仮想環境を作成し、依存ライブラリをインストールしてください。

```bash
python -m venv .venv
source .venv/bin/activate  # Windows の場合: .venv\Scripts\activate

pip install -r requirements.txt
```
※ 初回インストール時に `ja_ginza` と `sudachidict-core` の辞書データがローカルにダウンロードされます。以降は完全にオフラインで動作します。

## 使い方

### 1. サンプルデータで動作確認
```bash
python run_masker.py -i sample_input -o output_masked
```
実行後、`output_masked/meeting_and_list.txt` にマスク結果が出力されます。

### 2. オプション一覧
* `-i`, `--input`: 入力ファイル、または入力ディレクトリ（配下の `.txt`, `.csv`, `.md`, `.log` を再帰処理）
* `-o`, `--output`: 出力先ディレクトリ（デフォルト: `output_masked`）
* `-c`, `--config`: 設定YAMLファイルパス（デフォルト: `config/rules.yaml`）
* `--save-mapping`: `[人名_1]` と元の文字列の対応表（`mapping.json`）を出力する（※機微情報を含むため厳重に管理してください）

```bash
# 対応表付きで実行する例
python run_masker.py -i ./target_logs -o ./masked_logs --save-mapping
```

## ルールのカスタマイズ (`config/rules.yaml`)
* **社内固有IDの追加**: `regex_patterns` に正規表現を追加します。
* **誤検知の除外**: 一般名詞が過剰にマスクされる場合は `whitelist` に単語を追加します。
* **ファイル横断での連番維持**: `reset_counter_per_file: false` に変更すると、複数ファイルをまたいで「佐藤 ＝ `[人名_1]`」の番号を維持します。
