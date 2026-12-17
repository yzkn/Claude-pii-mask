"""対応表を使った復元。NLP ライブラリに依存しない。"""

import re
from typing import Dict, Tuple

TAG_RE = re.compile(r"\[(?P<label>[^\[\]_\r\n]+)_(?P<num>\d+)(?:-\d+)?\]")


def restore_text(masked_text: str, mapping: Dict[str, str]) -> Tuple[str, int]:
    """
    (復元したテキスト, 対応表にないタグの数) を返す。
    1 回の走査で置き換えるので、復元した文字列がさらに置き換えられることはない。
    """
    unknown = 0

    def replace(match):
        nonlocal unknown
        tag = match.group()
        if tag in mapping:
            return mapping[tag]
        unknown += 1
        return tag

    return TAG_RE.sub(replace, masked_text), unknown
