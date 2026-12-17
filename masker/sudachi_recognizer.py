import re
from typing import Iterable, List, NamedTuple, Tuple

from presidio_analyzer import EntityRecognizer, RecognizerResult
from sudachipy import dictionary, tokenizer


class Token(NamedTuple):
    start: int
    end: int
    surface: str
    pos: Tuple[str, ...]
    oov: bool


class SudachiTokenizer:
    def __init__(self):
        self._tokenizer = dictionary.Dictionary().create()
        self._mode = tokenizer.Tokenizer.SplitMode.C

    def __call__(self, text: str) -> List[Token]:
        return [
            Token(m.begin(), m.end(), m.surface(), tuple(m.part_of_speech()), m.is_oov())
            for m in self._tokenizer.tokenize(text, self._mode)
        ]


class SudachiProperNounRecognizer(EntityRecognizer):
    """
    SudachiPy の品詞情報を使って固有名詞を抽出する Recognizer。
    文脈が薄い箇条書きや CSV のセルにある人名・地名の検出漏れを補う。
    """

    _CAPITALIZED = r"[A-Z][A-Za-z.'-]+"

    def __init__(
        self,
        tokenize: SudachiTokenizer,
        supported_language: str = "ja",
        enable_person: bool = True,
        enable_loc: bool = True,
        enable_general_proper: bool = False,
    ):
        self.tokenize = tokenize
        self.enable_person = enable_person
        self.enable_loc = enable_loc
        self.enable_general_proper = enable_general_proper
        super().__init__(
            supported_entities=["SUDACHI_PERSON", "SUDACHI_LOC", "SUDACHI_PROPER"],
            supported_language=supported_language,
        )

    def load(self) -> None:
        pass

    def analyze(self, text: str, entities: List[str], nlp_artifacts=None) -> List[RecognizerResult]:
        results: List[RecognizerResult] = []
        tokens = self.tokenize(text)
        i = 0
        while i < len(tokens):
            token = tokens[i]
            i += 1
            if token.pos[:2] != ("名詞", "固有名詞"):
                continue
            kind, start, end = token.pos[2], token.start, token.end

            if kind == "人名" and self.enable_person:
                # 「姓 + 名」は 1 人として扱う。間の空白は 1 文字まで許す。
                if token.pos[3] == "姓":
                    j = i
                    if j < len(tokens) and tokens[j].surface in (" ", "\u3000"):
                        j += 1
                    if j < len(tokens) and tokens[j].pos[1:4] == ("固有名詞", "人名", "名"):
                        end = tokens[j].end
                        i = j + 1
                start, end = self._extend_latin_name(text, start, end)
                # 1 文字の語は、SudachiPy が姓と判定した場合だけ採用する
                if end - start == 1 and token.pos[3] != "姓":
                    continue
                entity, score = "SUDACHI_PERSON", 0.85
            elif kind == "地名" and self.enable_loc:
                if end - start == 1:
                    continue
                entity, score = "SUDACHI_LOC", 0.86
            elif kind == "一般" and self.enable_general_proper:
                if end - start == 1:
                    continue
                entity, score = "SUDACHI_PROPER", 0.70
            else:
                continue

            if entity in entities:
                results.append(RecognizerResult(entity_type=entity, start=start, end=end, score=score))
        return results

    def _extend_latin_name(self, text: str, start: int, end: int) -> Tuple[int, int]:
        """「Taro Yamada」のように、片方だけが辞書にあるローマ字の姓名を 1 つにまとめる"""
        if not re.fullmatch(r"[A-Za-z.'-]+", text[start:end]):
            return start, end
        before = re.search(rf"(?<![A-Za-z]){self._CAPITALIZED} $", text[max(0, start - 40) : start])
        if before:
            return start - len(before.group()), end
        after = re.match(rf" {self._CAPITALIZED}", text[end : end + 40])
        return (start, end + after.end()) if after else (start, end)


class CompanyNameRecognizer(EntityRecognizer):
    """
    「株式会社」などの語を起点に、前後に続く名詞を会社名として抽出する Recognizer。
    助詞や記号で止まるので、「株式会社サンプル商事の鈴木様」では「の」の手前までになる。
    """

    ENTITY = "ANCHOR_ORG"

    def __init__(
        self,
        tokenize: SudachiTokenizer,
        markers: Iterable[str],
        suffixes: Iterable[str],
        stop_words: Iterable[str],
        supported_language: str = "ja",
    ):
        self.tokenize = tokenize
        self.suffixes = tuple(suffixes)
        self.stop_words = tuple(stop_words)
        markers = sorted(markers, key=len, reverse=True)
        self.marker_re = re.compile("|".join(map(re.escape, markers))) if markers else None
        super().__init__(supported_entities=[self.ENTITY], supported_language=supported_language)

    def load(self) -> None:
        pass

    def _is_name_part(self, token: Token) -> bool:
        if token.surface.startswith(self.stop_words):
            return False
        return token.pos[0] in ("名詞", "接頭辞", "接尾辞", "形状詞", "記号") or token.surface in ("・", "&", "-", ".", "ー")

    def _extend_right(self, tokens: List[Token], i: int) -> int:
        """tokens[i] から右に続く会社名の、最後の次の添字を返す"""
        start = i
        while i < len(tokens) and self._is_name_part(tokens[i]):
            i += 1
        # 「株式会社はなまる」のように、名詞以外に解析された社名を 1 語だけ取る
        if i == start and i < len(tokens) and not tokens[i].surface.startswith(self.stop_words):
            if tokens[i].pos[0] in ("動詞", "形容詞", "副詞", "感動詞", "連体詞") and len(tokens[i].surface) >= 2:
                i += 1
        return i

    def _extend_left(self, tokens: List[Token], i: int) -> int:
        """tokens[i] の左に続く会社名の、先頭の添字を返す"""
        while i > 0:
            prev = tokens[i - 1]
            if not self._is_name_part(prev) or prev.pos[1] == "数詞" or prev.pos[2] == "副詞可能":
                break
            i -= 1
        return i

    def analyze(self, text: str, entities: List[str], nlp_artifacts=None) -> List[RecognizerResult]:
        if self.ENTITY not in entities:
            return []
        tokens = self.tokenize(text)
        spans: List[Tuple[int, int]] = []

        if self.marker_re:
            for match in self.marker_re.finditer(text):
                covered = [k for k, t in enumerate(tokens) if t.start < match.end() and t.end > match.start()]
                if not covered:
                    continue
                first, after = covered[0], covered[-1] + 1
                right = after
                if right < len(tokens) and tokens[right].surface in (" ", "\u3000"):
                    right += 1
                new_after = self._extend_right(tokens, right)
                if new_after > right:
                    after = new_after
                first = self._extend_left(tokens, first)
                start = min(tokens[first].start, match.start())
                end = max(tokens[after - 1].end, match.end())
                # 「株式会社の件」のように、社名が続かない場合は対象にしない
                if (start, end) != match.span():
                    spans.append((start, end))

        for k, token in enumerate(tokens):
            if not self.suffixes or not token.surface.endswith(self.suffixes):
                continue
            if token.surface not in self.suffixes:
                # 「みずほ銀行」は固有名詞、「地方銀行」は普通名詞として辞書にある
                if token.pos[1] == "固有名詞":
                    spans.append((token.start, token.end))
                continue
            first = self._extend_left(tokens, k)
            name = tokens[first:k]
            if any(t.pos[1] == "固有名詞" or t.oov or re.fullmatch(r"[ァ-ヶー・A-Za-z]+", t.surface) for t in name):
                spans.append((tokens[first].start, token.end))

        return [RecognizerResult(entity_type=self.ENTITY, start=s, end=e, score=0.90) for s, e in spans]
