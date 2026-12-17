from typing import List
from presidio_analyzer import EntityRecognizer, RecognizerResult
from presidio_analyzer.nlp_engine import NlpEngine
from sudachipy import dictionary, tokenizer


class SudachiProperNounRecognizer(EntityRecognizer):
    """
    SudachiPy の形態素解析（品詞情報）を利用して固有名詞を抽出する Recognizer。
    文脈が薄い箇条書きや CSV のセル内の人名・地名などの検出漏れを補完する。
    """

    def __init__(
        self,
        supported_language: str = "ja",
        enable_person: bool = True,
        enable_loc: bool = True,
        enable_general_proper: bool = False,
    ):
        super().__init__(
            supported_entities=["SUDACHI_PERSON", "SUDACHI_LOC", "SUDACHI_PROPER"],
            supported_language=supported_language,
        )
        self.enable_person = enable_person
        self.enable_loc = enable_loc
        self.enable_general_proper = enable_general_proper
        self.tokenizer_obj = dictionary.Dictionary().create()
        self.mode = tokenizer.Tokenizer.SplitMode.C

    def load(self) -> None:
        pass

    def analyze(
        self, text: str, entities: List[str], nlp_artifacts: NlpEngine = None
    ) -> List[RecognizerResult]:
        results: List[RecognizerResult] = []
        tokens = self.tokenizer_obj.tokenize(text, self.mode)

        for token in tokens:
            pos = token.part_of_speech()
            surface = token.surface()

            # 1文字のみのトークン誤検知を抑制
            if len(surface.strip()) <= 1:
                continue

            if pos[0] == "名詞" and pos[1] == "固有名詞":
                entity_type = None
                score = 0.75

                if pos[2] == "人名" and self.enable_person:
                    entity_type = "SUDACHI_PERSON"
                    score = 0.85
                elif pos[2] == "地名" and self.enable_loc:
                    entity_type = "SUDACHI_LOC"
                    score = 0.80
                elif pos[2] == "一般" and self.enable_general_proper:
                    entity_type = "SUDACHI_PROPER"
                    score = 0.70

                if entity_type and entity_type in entities:
                    results.append(
                        RecognizerResult(
                            entity_type=entity_type,
                            start=token.begin(),
                            end=token.end(),
                            score=score,
                        )
                    )
        return results
