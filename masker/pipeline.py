from pathlib import Path
from typing import Dict, List, Set, Tuple
import yaml
from presidio_analyzer import (
    AnalyzerEngine,
    Pattern,
    PatternRecognizer,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpEngineProvider

from .sudachi_recognizer import SudachiProperNounRecognizer
from .pseudonymizer import ConsistentPseudonymizer


class StaticMaskingPipeline:
    """
    4段階ハイブリッドパイプラインによる静的PIIマスク処理クラス
      Step 1: 正規表現 (ID, 電話番号, メール等)
      Step 2: アンカー方式 (ラベル直後, 法人格接尾辞等)
      Step 3: GiNZA (文脈NER) + SudachiPy (品詞フィルタ)
      Step 4: ホワイトリスト除外 + 一貫性のある連番仮名化
    """

    def __init__(self, config_path: str = "config/rules.yaml"):
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = yaml.safe_load(f)

        self.score_threshold: float = self.config.get("score_threshold", 0.65)
        self.whitelist: Set[str] = set(self.config.get("whitelist", []))

        # Step 3-A: GiNZA ローカルNLPエンジンの初期化
        nlp_configuration = {
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "ja", "model_name": "ja_ginza"}],
        }
        nlp_engine = NlpEngineProvider(nlp_configuration=nlp_configuration).create_engine()

        self.analyzer = AnalyzerEngine(
            nlp_engine=nlp_engine,
            supported_languages=["ja"],
        )

        self._register_recognizers()

        tag_map = self.config.get("tag_map", {})
        self.pseudonymizer = ConsistentPseudonymizer(tag_map=tag_map)

    def _register_recognizers(self) -> None:
        # Step 1: 正規表現パターンの登録
        regex_by_entity: Dict[str, List[Pattern]] = {}
        for item in self.config.get("regex_patterns", []):
            ent = item["entity"]
            regex_by_entity.setdefault(ent, []).append(
                Pattern(name=item["name"], regex=item["regex"], score=item["score"])
            )
        for ent, patterns in regex_by_entity.items():
            self.analyzer.registry.add_recognizer(
                PatternRecognizer(
                    supported_entity=ent,
                    patterns=patterns,
                    supported_language="ja",
                )
            )

        # Step 2: アンカーパターンの登録
        anchor_by_entity: Dict[str, List[Pattern]] = {}
        for item in self.config.get("anchor_patterns", []):
            ent = item["entity"]
            anchor_by_entity.setdefault(ent, []).append(
                Pattern(name=item["name"], regex=item["regex"], score=item["score"])
            )
        for ent, patterns in anchor_by_entity.items():
            self.analyzer.registry.add_recognizer(
                PatternRecognizer(
                    supported_entity=ent,
                    patterns=patterns,
                    supported_language="ja",
                )
            )

        # Step 3-B: SudachiPy 品詞フィルタ Recognizer の登録
        sudachi_cfg = self.config.get("sudachi", {})
        self.analyzer.registry.add_recognizer(
            SudachiProperNounRecognizer(
                supported_language="ja",
                enable_person=sudachi_cfg.get("enable_person", True),
                enable_loc=sudachi_cfg.get("enable_loc", True),
                enable_general_proper=sudachi_cfg.get("enable_general_proper", False),
            )
        )

    def _filter_whitelist(self, text: str, results: List[RecognizerResult]) -> List[RecognizerResult]:
        return [
            res
            for res in results
            if text[res.start : res.end].strip() not in self.whitelist
        ]

    def process_text(self, text: str, reset_counter: bool = True) -> Tuple[str, Dict[str, str]]:
        if reset_counter:
            self.pseudonymizer.reset()

        target_entities = list(self.config.get("tag_map", {}).keys())

        raw_results = self.analyzer.analyze(
            text=text,
            entities=target_entities,
            language="ja",
            score_threshold=self.score_threshold,
        )

        # Step 4: ホワイトリスト除外
        clean_results = self._filter_whitelist(text, raw_results)

        return self.pseudonymizer.pseudonymize(text, clean_results)

    @staticmethod
    def restore_text(masked_text: str, mapping: Dict[str, str]) -> str:
        """マッピング表を用いてマスク済みテキストを元の文字列に復元する"""
        restored = masked_text
        # タグ長の降順で置換し、部分一致誤置換を防止
        for tag in sorted(mapping.keys(), key=len, reverse=True):
            restored = restored.replace(tag, mapping[tag])
        return restored
