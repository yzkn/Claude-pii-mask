import logging
import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import yaml
from presidio_analyzer import (
    AnalyzerEngine,
    Pattern,
    PatternRecognizer,
    RecognizerRegistry,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import SpacyRecognizer

from .errors import MaskerError
from .pseudonymizer import ConsistentPseudonymizer
from .restore import TAG_RE, restore_text
from .sudachi_recognizer import (
    CompanyNameRecognizer,
    SudachiProperNounRecognizer,
    SudachiTokenizer,
)
from .textutil import csv_rows, iter_chunks, normalize_key, normalize_width

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "rules.yaml"

GINZA_ENTITIES = ["PERSON", "ORGANIZATION", "LOCATION"]
LOCATION_ENTITIES = {"LOCATION", "SUDACHI_LOC"}
CSV_DELIMITERS = {".csv": ",", ".tsv": "\t"}

# 地名の直後に続く番地。空白を挟む場合は、スコアなどと区別するため 3 つの数字を求める。
HOUSE_NUMBER_RE = re.compile(
    r"(?!\s?(?:19|20)\d{2}[-年])"
    r"(?:\s?[0-9一二三四五六七八九十]{1,3}丁目(?:\s?\d{1,5}(?:番地?|号|-)?){0,3}"
    r"|\d{1,5}(?:-\d{1,5}){1,3}|\s\d{1,5}(?:-\d{1,5}){2,3}|\s?\d{1,5}番地?(?:の?\d{1,5}号?)?)(?!\d)"
)

# 小文字だけの英単語は、ローマ字のつづりに合う場合だけ人名とみなす (sato は対象、list は対象外)
ROMAJI_RE = re.compile(r"(?:(?:[kgnhbpmr]y|sh|ch|ts|([kstpc])(?=\1)|[kstnhmyrwgzdbpjf])?[aiueo]*h?|n)+")


def _is_english_word(value: str) -> bool:
    words = re.findall(r"[A-Za-z]+", value)
    if not words or value != value.lower() or re.search(r"[^\x00-\x7f]", value):
        return False
    return not all(re.search(r"[aiueo]n?h?$", w) and ROMAJI_RE.fullmatch(w) for w in words)


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, d in enumerate(map(int, reversed(digits))):
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _my_number_ok(digits: str) -> bool:
    body = list(map(int, reversed(digits[:11])))
    total = sum(d * (n + 2 if n < 6 else n - 4) for n, d in enumerate(body))
    remainder = total % 11
    return int(digits[11]) == (0 if remainder <= 1 else 11 - remainder)


CHECK_DIGITS = {"CREDIT_CARD": _luhn_ok, "MY_NUMBER": _my_number_ok}


class StaticMaskingPipeline:
    """
    4 段階のパイプラインで PII を仮名化するクラス。
      Step 1: 正規表現 (ID、電話番号、メールアドレスなど)
      Step 2: アンカー (ラベルの直後、敬称の直前、CSV の見出し)
      Step 3: GiNZA (文脈による固有表現抽出) + SudachiPy (品詞、会社名)
      Step 4: ホワイトリストの除外 + 一貫した連番での仮名化
    """

    def __init__(self, config_path=DEFAULT_CONFIG):
        with open(config_path, "r", encoding="utf-8") as f:
            self.config = yaml.safe_load(f) or {}

        self.score_threshold: float = self.config.get("score_threshold", 0.65)
        self.whitelist: Set[str] = {normalize_key(w) for w in self.config.get("whitelist") or []}
        self.tag_map: Dict[str, str] = self.config.get("tag_map") or {}
        self._csv_headers: Dict[str, str] = {
            normalize_key(header).lower(): entity
            for entity, headers in (self.config.get("csv_columns") or {}).items()
            for header in headers
        }
        company = self.config.get("company") or {}
        self._company_markers: Set[str] = {normalize_key(m) for m in company.get("markers") or []}
        self._validate_config()

        # 使わない固有表現ラベルについての警告を抑える
        logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)
        self.analyzer = self._build_analyzer()
        self.pseudonymizer = ConsistentPseudonymizer(tag_map=self.tag_map)

    def _pattern_items(self) -> List[dict]:
        return (self.config.get("regex_patterns") or []) + (self.config.get("anchor_patterns") or [])

    def _validate_config(self) -> None:
        """tag_map にないエンティティは検出されないまま見落とされるため、起動時に止める"""
        used = {item["entity"] for item in self._pattern_items()}
        used |= {item["entity"] for item in self.config.get("custom_terms") or []}
        used |= set(self._csv_headers.values()) | set(self.config.get("ginza_labels") or {})
        used |= {"ANCHOR_ORG", "STREET_ADDRESS", "SUDACHI_PERSON", "SUDACHI_LOC", "SUDACHI_PROPER"}
        missing = sorted(used - set(self.tag_map))
        if missing:
            raise MaskerError(f"設定ファイルの tag_map に次のエンティティを追加してください: {', '.join(missing)}")
        unknown = sorted(set(self.config.get("ginza_labels") or {}) - set(GINZA_ENTITIES))
        if unknown:
            raise MaskerError(f"ginza_labels に使えないエンティティがあります: {', '.join(unknown)}")
        for label in self.tag_map.values():
            if not TAG_RE.fullmatch(f"[{label}_1]"):
                raise MaskerError("tag_map のラベルには、角括弧、アンダースコア、改行を使えません。")

    def _build_analyzer(self) -> AnalyzerEngine:
        label_map = {
            label: entity
            for entity, labels in (self.config.get("ginza_labels") or {}).items()
            for label in labels
        }
        nlp_engine = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "ja", "model_name": "ja_ginza"}],
                "ner_model_configuration": {
                    "model_to_presidio_entity_mapping": label_map,
                    "labels_to_ignore": [],
                    "low_score_entity_names": [],
                },
            }
        ).create_engine()

        # 既定の Recognizer は読み込まない。ドメイン一覧の取得で通信するものが含まれる。
        registry = RecognizerRegistry(supported_languages=["ja"])
        registry.add_recognizer(SpacyRecognizer(supported_language="ja", supported_entities=GINZA_ENTITIES))

        patterns: Dict[str, List[Pattern]] = {}
        for item in self._pattern_items():
            patterns.setdefault(item["entity"], []).append(
                Pattern(name=item["name"], regex=item["regex"], score=item["score"])
            )
        for item in self.config.get("custom_terms") or []:
            terms = sorted((normalize_width(t) for t in item["terms"] if t), key=len, reverse=True)
            if terms:
                patterns.setdefault(item["entity"], []).append(
                    Pattern(name="custom_terms", regex="|".join(map(re.escape, terms)), score=1.0)
                )
        for entity, items in patterns.items():
            registry.add_recognizer(
                PatternRecognizer(
                    supported_entity=entity,
                    patterns=items,
                    supported_language="ja",
                    name=f"pattern_{entity}",
                )
            )

        tokenize = SudachiTokenizer()
        registry.add_recognizer(SudachiProperNounRecognizer(tokenize, **(self.config.get("sudachi") or {})))
        company = self.config.get("company") or {}
        registry.add_recognizer(
            CompanyNameRecognizer(
                tokenize,
                markers=company.get("markers") or [],
                suffixes=company.get("suffixes") or [],
                stop_words=company.get("stop_words") or [],
            )
        )
        return AnalyzerEngine(registry=registry, nlp_engine=nlp_engine, supported_languages=["ja"])

    def _detect(self, text: str, csv_delimiter: Optional[str]) -> List[RecognizerResult]:
        """正規化済みのテキストから検出する"""
        results: List[RecognizerResult] = []
        for offset, chunk in iter_chunks(text):
            if not chunk.strip():
                continue
            for res in self.analyzer.analyze(
                text=chunk,
                entities=list(self.tag_map),
                language="ja",
                score_threshold=self.score_threshold,
            ):
                results.extend(
                    self._clean(text, res.entity_type, res.start + offset, res.end + offset, res.score)
                )
        if csv_delimiter:
            results.extend(self._detect_csv_columns(text, csv_delimiter))
        return results

    def _clean(self, text: str, entity: str, start: int, end: int, score: float) -> List[RecognizerResult]:
        value = text[start:end]
        check = CHECK_DIGITS.get(entity)
        if check and not check(re.sub(r"\D", "", value)):
            return []
        if entity in ("PERSON", "SUDACHI_PERSON") and _is_english_word(value):
            return []
        if entity in LOCATION_ENTITIES:
            match = HOUSE_NUMBER_RE.match(text, end)
            if match:
                return [RecognizerResult("STREET_ADDRESS", start, match.end(), 0.93)]
        if entity not in GINZA_ENTITIES:
            return [RecognizerResult(entity, start, end, score)]
        # GiNZA の範囲は、セルや行をまたぐ場合がある
        return [
            RecognizerResult(entity, start + m.start(), start + m.end(), score)
            for m in re.finditer(r"[^\r\n\t,、]+", value)
            if re.search(r"[^\W\d_]", m.group()) and normalize_key(m.group()) not in self._company_markers
        ]

    def _detect_csv_columns(self, text: str, delimiter: str) -> List[RecognizerResult]:
        rows = csv_rows(text, delimiter)
        # 見出しの前に表題の行がある場合に備えて、先頭の 10 行から探す
        for index, row in enumerate(rows[:10]):
            columns = {}
            for column, (start, end) in enumerate(row):
                entity = self._csv_headers.get(normalize_key(text[start:end]).lower())
                if entity:
                    columns[column] = entity
            if columns:
                return [
                    RecognizerResult(entity, *data_row[column], 1.0)
                    for data_row in rows[index + 1 :]
                    for column, entity in columns.items()
                    if column < len(data_row) and re.search(r"\w", text[slice(*data_row[column])])
                ]
        return []

    def _mask(self, text: str, csv_delimiter: Optional[str] = None, detection_text: Optional[str] = None) -> str:
        normalized = normalize_width(detection_text or text)
        existing_tags = [m.span() for m in TAG_RE.finditer(text)]
        results = [
            res
            for res in self._detect(normalized, csv_delimiter)
            if normalize_key(text[res.start : res.end]) not in self.whitelist
            and not any(res.start < end and res.end > start for start, end in existing_tags)
        ]
        return self.pseudonymizer.pseudonymize(text, results)

    def reset(self) -> None:
        self.pseudonymizer.reset()

    def reserve(self, text: str) -> None:
        """原文にあるタグと重複しないよう、その番号を予約する"""
        self.pseudonymizer.reserve(text)

    def process_text(
        self, text: str, reset_counter: bool = True, suffix: str = ""
    ) -> Tuple[str, Dict[str, str]]:
        """(マスク済みテキスト, 対応表) を返す。suffix が .csv か .tsv なら見出しも使う。"""
        if reset_counter:
            self.reset()
        self.reserve(text)
        masked = self._mask(text, CSV_DELIMITERS.get(suffix.lower()))
        return masked, self.pseudonymizer.mapping

    def process_path(self, path: Path) -> Path:
        """ファイル名とフォルダー名を、直前の process_text と同じ連番でマスクする"""
        *folders, name = path.parts
        suffix = Path(name).suffix
        stem = name[: len(name) - len(suffix)]
        masked = [self._mask(part, detection_text=part.replace("_", " ")) for part in (*folders, stem)]
        return Path(*masked[:-1], masked[-1] + suffix)

    @staticmethod
    def restore_text(masked_text: str, mapping: Dict[str, str]) -> str:
        return restore_text(masked_text, mapping)[0]
