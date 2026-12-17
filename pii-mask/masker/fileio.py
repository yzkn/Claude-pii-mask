"""文字コード、BOM、改行コードを保つファイル入出力。"""

import codecs
import re
from pathlib import Path
from typing import NamedTuple

from .errors import MaskerError

_HALF_KANA = re.compile(r"[\uff61-\uff9f]")


class TextFile(NamedTuple):
    text: str
    encoding: str
    bom: bytes


def decode(data: bytes) -> TextFile:
    for bom, encoding in (
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if data.startswith(bom):
            try:
                return TextFile(data[len(bom) :].decode(encoding), encoding, bom)
            except UnicodeDecodeError:
                raise MaskerError("BOM と内容の文字コードが一致しません。") from None
    if b"\0" in data:
        raise MaskerError("テキストファイルではないか、BOM のない UTF-16 です。")

    candidates = {}
    for encoding in ("utf-8", "cp932", "euc_jp"):
        try:
            candidates[encoding] = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == "utf-8":
            break
    # EUC-JP の文章を cp932 で読むと、半角カタカナが並ぶ
    if "cp932" in candidates and "euc_jp" in candidates:
        text = candidates["cp932"]
        non_ascii = sum(ord(c) > 0x7F for c in text)
        if len(_HALF_KANA.findall(text)) * 3 > non_ascii:
            del candidates["cp932"]
    for encoding, text in candidates.items():
        return TextFile(text, encoding, b"")
    raise MaskerError("文字コードを判定できません。UTF-8、Shift_JIS、EUC-JP のいずれかに変換してください。")


def read_text(path: Path) -> TextFile:
    return decode(path.read_bytes())


def write_text(path: Path, text: str, like: TextFile) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(like.bom + text.encode(like.encoding))
