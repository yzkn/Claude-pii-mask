"""対応表を使って、マスク済みファイルを復元する CLI。画面には原文とファイル名を表示しない。"""

import argparse
import json
import sys
from pathlib import Path

from masker.errors import MaskerError
from masker.fileio import read_text, write_text
from masker.restore import restore_text


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="マスク済みファイルのタグを、対応表を使って元の文字列に戻します。"
    )
    parser.add_argument("-i", "--input", required=True, help="マスク済みのファイルまたはフォルダー")
    parser.add_argument("-m", "--mapping", required=True, help="--save-mapping で保存した対応表")
    parser.add_argument("-o", "--output", default="output_restored", help="出力先フォルダー (既定値: output_restored)")
    parser.add_argument(
        "--as",
        dest="as_name",
        metavar="NAME",
        help="マスク済みファイルの名前を変えた場合に、元の出力ファイルの相対パスを指定する",
    )
    parser.add_argument("--overwrite", action="store_true", help="既存のファイルを上書きする")
    return parser.parse_args(argv)


def load_entries(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] != 1:
            raise MaskerError("対応していないバージョンの対応表です。")
        return {entry["output"]: entry for entry in data["files"]}
    except OSError:
        raise MaskerError("対応表を読み取れません。-m の指定を確認してください。") from None
    except (ValueError, KeyError, TypeError):
        raise MaskerError("対応表の形式が正しくありません。") from None


def find_entry(entries: dict, name: str, as_name, by_file_name: bool) -> dict:
    entry = entries.get(as_name.replace("\\", "/") if as_name else name)
    if entry is None and by_file_name and not as_name:
        # 下位フォルダーのファイルを直接指定した場合は、ファイル名で探す
        matches = [e for e in entries.values() if Path(e["output"]).name == name]
        entry = matches[0] if len(matches) == 1 else None
    if entry is None:
        raise MaskerError("対応表に記録がありません。--as で、マスクしたときの出力ファイルの相対パスを指定してください。")
    return entry


def run(args) -> int:
    source, output = Path(args.input).resolve(), Path(args.output).resolve()
    if not source.exists():
        raise MaskerError("入力が見つかりません。-i の指定を確認してください。")
    if args.as_name and not source.is_file():
        raise MaskerError("--as は、入力にファイルを指定した場合だけ使えます。")
    base = source if source.is_dir() else source.parent
    if output == base:
        raise MaskerError("入力と同じフォルダーには出力できません。-o に別のフォルダーを指定してください。")
    entries = load_entries(Path(args.mapping))

    if source.is_file():
        targets = [source]
    else:
        targets = [p for p in sorted(source.rglob("*")) if p.is_file() and output not in p.resolve().parents]

    done = failed = 0
    for number, path in enumerate(targets, 1):
        progress = f"{number}/{len(targets)}"
        try:
            name = path.relative_to(base).as_posix()
            entry = find_entry(entries, name, args.as_name, source.is_file())
            masked = read_text(path)
            restored, unknown = restore_text(masked.text, entry["mapping"])
            destination = (output / (name if args.as_name else entry["source"])).resolve()
            if output not in destination.parents:
                raise MaskerError("対応表に、出力先フォルダーの外を指すパスが含まれています。")
            if destination.exists() and not args.overwrite:
                raise MaskerError("出力先に同じ名前のファイルがあります。上書きするには --overwrite を付けてください。")
            write_text(destination, restored, masked)
        except Exception as error:  # 1 件の失敗で、残りのファイルの処理を止めない
            failed += 1
            known = isinstance(error, MaskerError)
            reason = str(error) if known else f"処理中にエラーが発生しました ({type(error).__name__})。"
            print(f"[失敗] {progress}: {reason}", file=sys.stderr)
            continue
        done += 1
        print(f"[完了] {progress}" + (f" (対応表にないタグ: {unknown} 件)" if unknown else ""))

    print(f"完了 {done} 件、失敗 {failed} 件")
    return 0 if done and not failed else 1


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        return run(args)
    except MaskerError as error:
        print(f"エラー: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
