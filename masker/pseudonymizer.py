import re
from typing import Dict, List, Tuple
from presidio_analyzer import RecognizerResult


class ConsistentPseudonymizer:
    """
    検出されたエンティティに対して一貫性のある連番仮名化（[人名_1], [人名_2] 等）を行うクラス。
    """

    def __init__(self, tag_map: Dict[str, str]):
        self.tag_map = tag_map
        # (表示ラベル, 正規化した元文字列) -> 連番
        self._id_registry: Dict[Tuple[str, str], int] = {}
        # 表示ラベル -> 現在の最大連番
        self._counters: Dict[str, int] = {}

    def reset(self) -> None:
        self._id_registry.clear()
        self._counters.clear()

    def _normalize(self, raw_text: str) -> str:
        """表記ゆれを吸収して同一人物・同一組織と判定しやすくする"""
        s = re.sub(r"\s+", "", raw_text)
        s = re.sub(r"(様|さん|氏|殿|部長|課長|社長)$", "", s)
        return s

    def _resolve_overlapping(self, results: List[RecognizerResult]) -> List[RecognizerResult]:
        """重複検出範囲をスコア順・文字長順で解決し、重なりを排除する"""
        sorted_res = sorted(
            results,
            key=lambda r: (r.score, r.end - r.start),
            reverse=True,
        )
        accepted: List[RecognizerResult] = []
        for current in sorted_res:
            is_overlap = any(
                not (current.end <= existing.start or current.start >= existing.end)
                for existing in accepted
            )
            if not is_overlap:
                accepted.append(current)
        return accepted

    def pseudonymize(self, text: str, results: List[RecognizerResult]) -> Tuple[str, Dict[str, str]]:
        """
        テキストを仮名化し、(置換後テキスト, {置換タグ: 元の正規化文字列} の対応表) を返す
        """
        clean_results = self._resolve_overlapping(results)

        # 上から出現順に 1, 2, 3... と採番するため開始位置の昇順で登録
        for res in sorted(clean_results, key=lambda r: r.start):
            label = self.tag_map.get(res.entity_type, "MASK")
            norm_val = self._normalize(text[res.start : res.end])
            key = (label, norm_val)
            if key not in self._id_registry:
                next_num = self._counters.get(label, 0) + 1
                self._counters[label] = next_num
                self._id_registry[key] = next_num

        # インデックスずれを防ぐため後ろから置換
        clean_results.sort(key=lambda r: r.start, reverse=True)
        masked_text = text
        for res in clean_results:
            label = self.tag_map.get(res.entity_type, "MASK")
            norm_val = self._normalize(text[res.start : res.end])
            num = self._id_registry[(label, norm_val)]
            replacement = f"[{label}_{num}]"
            masked_text = masked_text[: res.start] + replacement + masked_text[res.end :]

        mapping = {
            f"[{label}_{num}]": norm_val
            for (label, norm_val), num in sorted(self._id_registry.items(), key=lambda x: (x[0][0], x[1]))
        }
        return masked_text, mapping
