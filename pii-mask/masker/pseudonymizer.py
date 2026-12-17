import re
from typing import Dict, List, NamedTuple, Set, Tuple

from presidio_analyzer import RecognizerResult

from .restore import TAG_RE
from .textutil import normalize_key

# 人名の末尾にある敬称と役職。マスクせずに原文に残す。
HONORIFIC_RE = re.compile(
    r"\s*(?:様|さん|氏|殿|くん|君|先生|代表取締役|取締役|部長|課長|係長|主任|社長|専務|常務|会長)$"
)
PERSON_ENTITIES = {"ANCHOR_PERSON", "PERSON", "SUDACHI_PERSON"}

# この値以上のスコアは、正規表現などの根拠が明確な検出とみなす
STRONG_SCORE = 0.88


class Span(NamedTuple):
    start: int
    end: int
    label: str
    score: float


class ConsistentPseudonymizer:
    """
    検出された範囲を、一貫した連番のタグ ([人名_1]、[人名_2] など) に置き換えるクラス。

    空白や全角・半角だけが違う表記は同じ番号にし、2 つ目以降の表記には枝番を付ける
    (「山田太郎」= [人名_1]、「山田 太郎」= [人名_1-2])。対応表には原文の表記を
    そのまま保存するので、完全に復元できる。
    """

    def __init__(self, tag_map: Dict[str, str]):
        self.tag_map = tag_map
        self.reset()

    def reset(self) -> None:
        self._numbers: Dict[Tuple[str, str], int] = {}
        self._counters: Dict[str, int] = {}
        # (ラベル, キー) -> {原文の表記: タグ}
        self._surfaces: Dict[Tuple[str, str], Dict[str, str]] = {}
        self._mapping: Dict[str, str] = {}
        self._reserved: Set[Tuple[str, int]] = set()

    @property
    def mapping(self) -> Dict[str, str]:
        """{置換タグ: 原文の表記}"""
        return dict(self._mapping)

    def reserve(self, text: str) -> None:
        """原文にもともとあるタグと同じ番号を、採番の対象から外す"""
        for match in TAG_RE.finditer(text):
            self._reserved.add((match.group("label"), int(match.group("num"))))

    def _tag_for(self, label: str, surface: str) -> str:
        key = (label, normalize_key(surface))
        surfaces = self._surfaces.setdefault(key, {})
        if surface in surfaces:
            return surfaces[surface]
        if key not in self._numbers:
            number = self._counters.get(label, 0) + 1
            while (label, number) in self._reserved:
                number += 1
            self._counters[label] = self._numbers[key] = number
        branch = f"-{len(surfaces) + 1}" if surfaces else ""
        tag = f"[{label}_{self._numbers[key]}{branch}]"
        surfaces[surface] = tag
        self._mapping[tag] = surface
        return tag

    def _to_spans(self, text: str, results: List[RecognizerResult]) -> List[Span]:
        spans = []
        for res in results:
            start, end = res.start, res.end
            if res.entity_type in PERSON_ENTITIES:
                while True:
                    trimmed = HONORIFIC_RE.sub("", text[start:end])
                    if len(trimmed) == end - start:
                        break
                    end = start + len(trimmed)
            while start < end and text[start].isspace():
                start += 1
            while end > start and text[end - 1].isspace():
                end -= 1
            if start < end:
                spans.append(Span(start, end, self.tag_map[res.entity_type], res.score))
        return spans

    @staticmethod
    def _merge_same_label(spans: List[Span]) -> List[Span]:
        """同じラベルで重なる範囲を 1 つにまとめる。根拠の強さが違うものは混ぜない。"""

        def group(s: Span):
            return s.label, s.score >= STRONG_SCORE

        merged: List[Span] = []
        for span in sorted(spans, key=lambda s: (group(s), s.start, s.end)):
            last = merged[-1] if merged else None
            if last and group(last) == group(span) and span.start < last.end:
                merged[-1] = last._replace(end=max(last.end, span.end), score=max(last.score, span.score))
            else:
                merged.append(span)
        return merged

    @staticmethod
    def _worth_masking(fragment: str) -> bool:
        """優先する範囲を除いた残りが、助詞や記号だけではないか"""
        if re.fullmatch(r"[\W_]*", fragment):
            return False
        return not re.fullmatch(r"[\W_]*[ぁ-ん]{1,2}[\W_]*", fragment)

    @staticmethod
    def _join_neighbor(text, accepted: List[Span], owned: List[bool], span: Span, start: int, end: int) -> bool:
        """
        はみ出した部分を、同じ検出範囲の中で隣り合う同じラベルの範囲につなげる。
        アンカーが「山田」、GiNZA が「山田さくら」を検出した場合に 1 人として扱うため。
        """
        for k, other in enumerate(accepted):
            if other.label != span.label or other.end <= span.start or other.start >= span.end:
                continue
            if other.end <= start and not text[other.end : start].strip():
                accepted[k] = other._replace(end=end)
            elif end <= other.start and not text[end : other.start].strip():
                accepted[k] = other._replace(start=start)
            else:
                continue
            owned[accepted[k].start : accepted[k].end] = [True] * (accepted[k].end - accepted[k].start)
            return True
        return False

    def _resolve_overlapping(self, text: str, spans: List[Span]) -> List[Span]:
        """
        重なりを解消する。根拠が明確な検出をスコア順に優先し、残りは長い方を優先する。
        採用しなかった範囲のはみ出した部分も、マスク漏れを防ぐために別の範囲として残す。
        """

        def priority(s: Span):
            length = s.end - s.start
            return (1, s.score, length) if s.score >= STRONG_SCORE else (0, length, s.score)

        owned = [False] * len(text)
        accepted: List[Span] = []
        for span in sorted(self._merge_same_label(spans), key=priority, reverse=True):
            i = span.start
            while i < span.end:
                if owned[i]:
                    i += 1
                    continue
                j = i
                while j < span.end and not owned[j]:
                    j += 1
                start, end = i, j
                i = j
                if (start, end) != (span.start, span.end):
                    while start < end and text[start].isspace():
                        start += 1
                    while end > start and text[end - 1].isspace():
                        end -= 1
                    if re.fullmatch(r"[\W_]*", text[start:end]):
                        continue
                    if self._join_neighbor(text, accepted, owned, span, start, end):
                        continue
                    if not self._worth_masking(text[start:end]):
                        continue
                accepted.append(span._replace(start=start, end=end))
                owned[start:end] = [True] * (end - start)
        return accepted

    def pseudonymize(self, text: str, results: List[RecognizerResult]) -> str:
        spans = self._resolve_overlapping(text, self._to_spans(text, results))
        parts, position = [], 0
        for span in sorted(spans):
            parts.append(text[position : span.start])
            parts.append(self._tag_for(span.label, text[span.start : span.end]))
            position = span.end
        parts.append(text[position:])
        return "".join(parts)
