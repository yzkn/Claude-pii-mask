import argparse
import json
from pathlib import Path
from masker import StaticMaskingPipeline


def main():
    parser = argparse.ArgumentParser(
        description="テキスト/CSVファイル内の個人情報・機微情報を静的パイプラインで仮名化します。"
    )
    parser.add_argument(
        "-i", "--input", default="sample_input", help="入力ファイルまたはディレクトリのパス"
    )
    parser.add_argument(
        "-o", "--output", default="output_masked", help="マスク済みファイルの出力先ディレクトリ"
    )
    parser.add_argument(
        "-c", "--config", default="config/rules.yaml", help="ルール設定YAMLファイルのパス"
    )
    parser.add_argument(
        "--save-mapping",
        action="store_true",
        help="復元用の対応表(mapping.json)を出力ディレクトリに保存する（取り扱い注意）",
    )
    args = parser.parse_args()

    input_path = Path(args.input)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    print("NLPモデルとパイプラインを初期化中...")
    pipeline = StaticMaskingPipeline(config_path=args.config)
    reset_per_file = pipeline.config.get("reset_counter_per_file", True)

    target_files = []
    if input_path.is_file():
        target_files = [input_path]
    elif input_path.is_dir():
        for ext in ("*.txt", "*.csv", "*.md", "*.log"):
            target_files.extend(input_path.rglob(ext))
    else:
        raise FileNotFoundError(f"入力パスが見つかりません: {input_path}")

    if not target_files:
        print("処理対象のテキストファイルが見つかりませんでした。")
        return

    all_mappings = {}
    for file_path in sorted(target_files):
        rel_path = file_path.name if input_path.is_file() else file_path.relative_to(input_path)
        out_file = output_dir / rel_path
        out_file.parent.mkdir(parents=True, exist_ok=True)

        raw_text = file_path.read_text(encoding="utf-8")
        masked_text, mapping = pipeline.process_text(raw_text, reset_counter=reset_per_file)

        out_file.write_text(masked_text, encoding="utf-8")
        all_mappings[str(rel_path)] = mapping
        print(f"[完了] {rel_path} -> {out_file} (検出ユニーク数: {len(mapping)})")

    if args.save_mapping:
        mapping_path = output_dir / "mapping.json"
        mapping_path.write_text(
            json.dumps(all_mappings, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"[注意] 対応表を保存しました: {mapping_path}")


if __name__ == "__main__":
    main()
