"""文字数を変えない正規化と、長いテキストの分割。"""

import re
import unicodedata
from typing import Iterator, List, Tuple

# 全角の英数字・記号 (！ から ～) と全角スペースを半角にする。1 文字を 1 文字に
# 置き換えるので、正規化後の位置をそのまま原文の位置として使える。
_TABLE = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_TABLE[0x3000] = 0x20
_TABLE[0xA0] = 0x20
for _c in "‐‑‒–—―−":
    _TABLE[ord(_c)] = ord("-")

_DIGIT_LONG_VOWEL = re.compile(r"(?<=\d)[ーｰ](?=\d)")

# SudachiPy の上限は 49,149 バイト。UTF-8 は 1 文字が最大 4 バイトなので余裕を持たせる。
MAX_CHUNK = 10_000


def normalize_width(text: str) -> str:
    return _DIGIT_LONG_VOWEL.sub("-", text.translate(_TABLE))


def normalize_key(text: str) -> str:
    """空白と全角・半角の違いを無視して、同じ対象かどうかを比べるためのキー"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def iter_chunks(text: str, limit: int = MAX_CHUNK) -> Iterator[Tuple[int, str]]:
    """(開始位置, 部分文字列) を返す。改行、句読点、空白の順に区切りを探す。"""
    start = 0
    while len(text) - start > limit:
        end = start + limit
        for separators in ("\n", "。", "、,\t", " "):
            cut = max(text.rfind(s, start, end) for s in separators)
            if cut > start:
                end = cut + 1
                break
        yield start, text[start:end]
        start = end
    if start < len(text):
        yield start, text[start:]


def csv_rows(text: str, delimiter: str) -> List[List[Tuple[int, int]]]:
    """CSV の各セルの範囲を返す。引用符で囲まれたセルは、引用符の内側の範囲になる。"""
    rows: List[List[Tuple[int, int]]] = []
    row: List[Tuple[int, int]] = []
    i, n = 0, len(text)
    while i < n:
        if text[i] == '"':
            start = i + 1
            i = start
            while i < n:
                if text[i] == '"':
                    if text[i + 1 : i + 2] != '"':
                        break
                    i += 1
                i += 1
            row.append((start, min(i, n)))
            i += 1
            while i < n and text[i] not in (delimiter, "\r", "\n"):
                i += 1
        else:
            start = i
            while i < n and text[i] not in (delimiter, "\r", "\n"):
                i += 1
            row.append((start, i))
        if i < n and text[i] == delimiter:
            i += 1
            if i == n:
                row.append((i, i))
            elif text[i] in "\r\n":
                row.append((i, i))
            else:
                continue
        if text[i : i + 2] == "\r\n":
            i += 2
        else:
            i += 1
        rows.append(row)
        row = []
    if row:
        rows.append(row)
    return rows
