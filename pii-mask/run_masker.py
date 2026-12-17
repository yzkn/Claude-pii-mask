"""テキストファイル内の PII を仮名化する CLI。画面には原文とファイル名を表示しない。"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from masker.errors import MaskerError
from masker.fileio import read_text, write_text

MAPPING_VERSION = 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="テキストファイル内の個人情報と機微情報を、ローカル環境で仮名化します。"
    )
    parser.add_argument("-i", "--input", required=True, help="入力ファイルまたは入力フォルダー")
    parser.add_argument("-o", "--output", default="output_masked", help="出力先フォルダー (既定値: output_masked)")
    parser.add_argument("-c", "--config", help="設定ファイル (既定値: このスクリプトと同じ場所の config/rules.yaml)")
    parser.add_argument(
        "--save-mapping",
        nargs="?",
        const="",
        metavar="FILE",
        help="復元用の対応表を保存する。FILE を省略すると <出力先>.mapping.json に保存する",
    )
    parser.add_argument("--overwrite", action="store_true", help="既存の対応表を上書きする")
    return parser.parse_args(argv)


def is_inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def resolve_paths(args):
    """原本の上書きと対応表の混入を、処理を始める前に防ぐ"""
    source = Path(args.input).resolve()
    output = Path(args.output).resolve()
    if not source.exists():
        raise MaskerError("入力が見つかりません。-i の指定を確認してください。")
    if output == (source if source.is_dir() else source.parent):
        raise MaskerError("入力と同じフォルダーには出力できません。-o に別のフォルダーを指定してください。")
    if output.exists() and not output.is_dir():
        raise MaskerError("出力先がフォルダーではありません。-o の指定を確認してください。")

    mapping = None
    if args.save_mapping is not None:
        mapping = Path(args.save_mapping or f"{output}.mapping.json").resolve()
        if is_inside(mapping, output):
            raise MaskerError("対応表は出力先フォルダーの外に保存してください。")
        if mapping.suffix.lower() != ".json":
            raise MaskerError("対応表の保存先には、拡張子が .json のファイルを指定してください。")
        if mapping.exists() and not args.overwrite:
            raise MaskerError("対応表がすでにあります。別のファイルを指定するか、--overwrite を付けてください。")
    return source, output, mapping


def collect_files(source: Path, output: Path, extensions):
    """(処理対象の一覧, 対象外の拡張子ごとの件数) を返す"""
    extensions = {e.lower() for e in extensions}
    if source.is_file():
        if source.suffix.lower() not in extensions:
            raise MaskerError(
                f"対応していない形式です ({source.suffix or '拡張子なし'})。"
                f"対応する形式: {', '.join(sorted(extensions))}"
            )
        return [source], Counter()
    targets, skipped = [], Counter()
    for path in sorted(source.rglob("*")):
        if not path.is_file() or is_inside(path.resolve(), output):
            continue
        if path.suffix.lower() in extensions:
            targets.append(path)
        else:
            skipped[path.suffix.lower() or "拡張子なし"] += 1
    return targets, skipped


def unique_path(path: Path, used: set) -> Path:
    """マスクした結果、名前が重複したファイルに番号を付ける"""
    candidate, n = path, 2
    while str(candidate).lower() in used:
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        n += 1
    used.add(str(candidate).lower())
    return candidate


def describe(error: Exception) -> str:
    # 想定外の例外のメッセージには、原文やファイル名が含まれる場合がある
    if isinstance(error, MaskerError):
        return str(error)
    return f"処理中にエラーが発生しました ({type(error).__name__})。"


def run(args) -> int:
    source, output, mapping_path = resolve_paths(args)
    if args.config and not Path(args.config).is_file():
        raise MaskerError("設定ファイルが見つかりません。-c の指定を確認してください。")

    print("NLP モデルを読み込んでいます...")
    from masker.pipeline import DEFAULT_CONFIG, StaticMaskingPipeline

    pipeline = StaticMaskingPipeline(args.config or DEFAULT_CONFIG)
    per_file = pipeline.config.get("reset_counter_per_file", True)
    extensions = pipeline.config.get("extensions") or [".txt", ".csv", ".tsv", ".md", ".log"]

    targets, skipped = collect_files(source, output, extensions)
    base = source if source.is_dir() else source.parent
    originals = {p.resolve() for p in targets}

    if not per_file:
        # 後のファイルにあるタグと重複しないよう、全ファイルのタグを先に予約する
        for path in targets:
            pipeline.reserve(str(path.relative_to(base)))
            try:
                pipeline.reserve(read_text(path).text)
            except (MaskerError, OSError):
                pass  # 読み取れないファイルは、次のループで失敗として報告する

    entries, used, failed = [], set(), 0
    for number, path in enumerate(targets, 1):
        relative = path.relative_to(base)
        progress = f"{number}/{len(targets)}"
        try:
            original = read_text(path)
            if per_file:
                pipeline.reset()
            pipeline.reserve(str(relative))
            masked, _ = pipeline.process_text(original.text, reset_counter=False, suffix=path.suffix)
            out_relative = unique_path(pipeline.process_path(relative), used)
            destination = output / out_relative
            if destination.resolve() in originals:
                raise MaskerError("出力先が原本と同じファイルになるため、書き込みを中止しました。")
            write_text(destination, masked, original)
        except Exception as error:  # 1 件の失敗で、残りのファイルの処理を止めない
            failed += 1
            print(f"[失敗] {progress}: {describe(error)}", file=sys.stderr)
            continue
        mapping = pipeline.pseudonymizer.mapping
        entries.append({"output": out_relative.as_posix(), "source": relative.as_posix(), "mapping": mapping})
        print(f"[完了] {progress}: {out_relative.as_posix()} (対応表のタグ: {len(mapping)} 件)")

    if mapping_path and entries:
        mapping_path.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": MAPPING_VERSION, "files": entries}
        mapping_path.write_bytes(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
        print("[注意] 対応表を保存しました。原文の個人情報を含むため、マスク済みファイルと一緒に共有しないでください。")

    if skipped:
        detail = "、".join(f"{ext} {count} 件" for ext, count in sorted(skipped.items()))
        print(f"[注意] 対応していない形式のため、処理しなかったファイルがあります: {detail}", file=sys.stderr)
    if not targets:
        print("[失敗] 処理できるファイルがありませんでした。", file=sys.stderr)
        return 1
    print(f"完了 {len(entries)} 件、失敗 {failed} 件")
    return 1 if failed else 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = parse_args(argv)
    try:
        return run(args)
    except MaskerError as error:
        print(f"エラー: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
