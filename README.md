# pii-mask

テキストファイルに含まれる個人情報と機微情報を、ローカル環境で仮名化するツールです。人名や会社名を `[人名_1]`、`[組織名_1]` のようなタグに置き換えます。生成 AI (LLM) は呼び出しません。検出には Microsoft Presidio、GiNZA、SudachiPy、正規表現を使います。

Claude Code のスキルとしても、単独の CLI としても使えます。

> [!WARNING]
> 自動検出には漏れがあります。マスク済みファイルを共有する前に、目視で確認してください。

## ディレクトリ構成

```text
Claude-pii-mask/
├── pii-mask/                     # スキル本体
│   ├── SKILL.md                  # Claude Code 向けの手順
│   ├── config/
│   │   └── rules.yaml            # 検出ルール、タグ名、ホワイトリスト
│   ├── masker/
│   │   ├── pipeline.py           # 検出と仮名化の全体の流れ
│   │   ├── sudachi_recognizer.py # SudachiPy による固有名詞と会社名の検出
│   │   ├── pseudonymizer.py      # 重複の解消と連番のタグ付け
│   │   ├── restore.py            # 対応表を使った復元
│   │   ├── textutil.py           # 全角と半角の正規化、分割、CSV の解析
│   │   ├── fileio.py             # 文字コードと改行コードを保つ入出力
│   │   └── errors.py
│   ├── requirements.txt
│   ├── run_masker.py             # マスク用の CLI
│   └── run_restore.py            # 復元用の CLI
├── sample_input/                 # 動作確認用のサンプル (架空のデータ)
└── tests/
```

## セットアップ

Windows の Python 3.13 で動作を確認しています。インストール時に、GiNZA のモデルと Sudachi の辞書もダウンロードされます。インストール後の処理は、オフラインで動作します。

### Claude Code のスキルとして使う

`pii-mask` フォルダーを `~/.claude/skills/` にコピーし、その中に仮想環境を作成します。

```bash
mkdir -p ~/.claude/skills
cp -r pii-mask ~/.claude/skills/
cd ~/.claude/skills/pii-mask
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt  # Windows の場合: .venv/Scripts/python
```

### CLI として使う

リポジトリのルートで、仮想環境を作成します。以降のコマンドも、リポジトリのルートで実行します。

```bash
python -m venv .venv
source .venv/bin/activate  # Windows の場合: .venv\Scripts\activate
pip install -r pii-mask/requirements.txt
```

## マスクする

```bash
python pii-mask/run_masker.py -i sample_input -o output_masked
```

| オプション | 説明 |
| :--- | :--- |
| `-i`, `--input` | 入力ファイルまたは入力フォルダー (必須)。フォルダーの場合は、下位のフォルダーも処理します |
| `-o`, `--output` | 出力先フォルダー。既定値は `output_masked` です。入力と同じフォルダーは指定できません |
| `-c`, `--config` | 設定ファイル。既定値は `pii-mask/config/rules.yaml` です |
| `--save-mapping [FILE]` | 復元用の対応表を保存します。`FILE` を省略すると `<出力先>.mapping.json` に保存します |
| `--overwrite` | 既存の対応表を上書きします |

- 対応する形式は `.txt`、`.csv`、`.tsv`、`.md`、`.log` です。ほかの形式は処理せず、件数を表示します。
- 対応する文字コードは UTF-8、Shift_JIS (CP932)、EUC-JP、BOM 付きの UTF-16 です。文字コード、BOM、改行コードは原文のまま出力します。
- ファイル名とフォルダー名もマスクします。マスクした結果、名前が重複した場合は `_2` のような番号を付けます。
- 終了コードは、0 が成功、1 が一部または全部の失敗、2 が指定の誤りです。1 件が失敗しても、残りのファイルは処理します。

> [!CAUTION]
> 対応表には原文の個人情報が含まれます。マスク済みファイルと一緒に共有しないでください。

## 元に戻す

```bash
python pii-mask/run_masker.py -i sample_input -o output_masked --save-mapping
python pii-mask/run_restore.py -i output_masked -m output_masked.mapping.json -o output_restored
```

マスク済みファイルの名前を変えた場合や、要約などの新しいファイルを作った場合は、`--as` で元の出力ファイルの相対パスを指定します。

```bash
python pii-mask/run_restore.py -i summary.md -m output_masked.mapping.json --as meeting_and_list.txt
```

空白や全角・半角だけが違う表記は、同じ番号に枝番を付けて区別します。たとえば、`山田太郎` が `[人名_1]` の場合、`山田 太郎` は `[人名_1-2]` になります。

## ルールを変更する

`pii-mask/config/rules.yaml` を編集します。

| 目的 | 項目 |
| :--- | :--- |
| 特定の語を必ずマスクする | `custom_terms` |
| 社内 ID の形式を追加する | `regex_patterns` |
| CSV の見出しを追加する | `csv_columns` |
| 一般語をマスクの対象から外す | `whitelist` |
| 複数のファイルで同じ番号を使う | `reset_counter_per_file: false` |
| 製品名などの固有名詞も広くマスクする | `sudachi` の `enable_general_proper: true` |

新しいエンティティを追加した場合は、`tag_map` にも登録します。登録していないと、起動時にエラーになります。

## 検出の制限

次の情報は、漏れる場合があります。

- 辞書にない人名、会社名、地名。固有の語は `custom_terms` に登録してください。
- ひらがなの社名のうち、助詞と区別できないもの。例: `株式会社はなまる`
- 文中にある 1 文字の姓のうち、敬称もラベルも付かないもの。例: `林が対応`
- 番地から離れた場所に書かれた建物名
- ラベルがなく、検査数字も合わないカード番号とマイナンバー
- 病歴や信条のように、文章で書かれた機微情報

反対に、番号の並びや一般語を誤ってマスクする場合もあります。

## テスト

```bash
python -m unittest discover -s tests
```

## ライセンス

Apache License 2.0 です。詳細は `LICENSE` を参照してください。
