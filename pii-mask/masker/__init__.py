"""PII マスク処理パッケージ。

復元処理だけを使うときに NLP ライブラリを読み込まないよう、パイプラインは遅延して読み込む。
"""

__all__ = ["StaticMaskingPipeline"]


def __getattr__(name):
    if name == "StaticMaskingPipeline":
        from .pipeline import StaticMaskingPipeline

        return StaticMaskingPipeline
    raise AttributeError(name)
