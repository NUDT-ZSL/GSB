"""加一（Laplace）平滑 n-gram 语言模型。

设计要点：
  - 每句自动包裹 ``<s>`` 与 ``</s>``；阶数 n 可配置（默认 3）；
  - 词表外词统一映射为 ``<unk>``，``<unk>`` 也是词表成员，因此 OOV
    候选永远得到一个稳定、有限的惩罚概率，而不会被丢弃或得到 -inf；
  - 未见历史按层级回退到更短 n-gram（同样加一平滑），保证任意词序列
    都可打分；
  - 全部概率使用自然对数，困惑度按句末 ``</s>`` 包含在内的 token 数计算。
"""

import math
from dataclasses import dataclass, field

from .errors import E_LM_BAD_ORDER, ErrorCollector

BOS = "<s>"
EOS = "</s>"
UNK = "<unk>"


@dataclass
class LanguageModel:
    order: int
    ngram_counts: dict[tuple[str, ...], int] = field(default_factory=dict)
    context_counts: dict[tuple[str, ...], int] = field(default_factory=dict)
    vocab: set[str] = field(default_factory=set)
    train_tokens: int = 0
    train_sentences: int = 0
    raw_sentences: list[tuple[str, ...]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.order < 1:
            raise ValueError("n-gram 阶数必须 >= 1")
        self.vocab.update({BOS, EOS, UNK})

    # ------------------------------------------------------------------ #
    # 训练 / 增量
    # ------------------------------------------------------------------ #
    def train(self, sentences: list[tuple[str, ...]]) -> None:
        self.raw_sentences = list(sentences)
        self.ngram_counts.clear()
        self.context_counts.clear()
        self.vocab = {BOS, EOS, UNK}
        self.train_tokens = 0
        self.train_sentences = 0
        for sentence in sentences:
            self._add_sentence(sentence)

    def _add_sentence(self, sentence: tuple[str, ...]) -> None:
        padded = (BOS,) + tuple(sentence) + (EOS,)
        self.train_sentences += 1
        self.train_tokens += len(sentence) + 1
        self.vocab.update(sentence)
        for n in range(1, self.order + 1):
            for start in range(0, len(padded) - n + 1):
                ngram = padded[start : start + n]
                self.ngram_counts[ngram] = self.ngram_counts.get(ngram, 0) + 1
                if n > 1:
                    context = ngram[:-1]
                    self.context_counts[context] = (
                        self.context_counts.get(context, 0) + 1
                    )

    def append_sentences(
        self, added: list[tuple[str, ...]]
    ) -> set[tuple[str, ...]]:
        """增量更新：把增补句追加到语料末尾并重算 n-gram 计数。

        聚合计数是确定性派生量，因此重算全部计数；返回新旧计数不一致
        的 n 元组集合，供快照记录本次受影响范围。
        """
        affected: set[tuple[str, ...]] = set()
        new_sentences = list(self.raw_sentences) + [
            tuple(sentence) for sentence in added
        ]
        temp = LanguageModel(self.order)
        temp.train(new_sentences)
        for ngram in set(self.ngram_counts) | set(temp.ngram_counts):
            if self.ngram_counts.get(ngram, 0) != temp.ngram_counts.get(ngram, 0):
                affected.add(ngram)
        self.ngram_counts = temp.ngram_counts
        self.context_counts = temp.context_counts
        self.vocab = temp.vocab
        self.train_tokens = temp.train_tokens
        self.train_sentences = temp.train_sentences
        self.raw_sentences = new_sentences
        return affected

    # ------------------------------------------------------------------ #
    # 打分
    # ------------------------------------------------------------------ #
    def _map_token(self, token: str) -> str:
        return token if token in self.vocab else UNK

    def log_prob(self, token: str, history: tuple[str, ...]) -> float:
        """加一平滑条件对数概率；未见历史逐级回退。"""
        mapped = self._map_token(token)
        mapped_history = tuple(self._map_token(word) for word in history)
        for n in range(min(self.order, len(mapped_history) + 1), 0, -1):
            context = mapped_history[-(n - 1):] if n > 1 else ()
            ngram = context + (mapped,)
            if context in self.context_counts or n == 1:
                numerator = self.ngram_counts.get(ngram, 0) + 1
                if n == 1:
                    denominator = self.train_tokens + len(self.vocab)
                else:
                    denominator = (
                        self.context_counts.get(context, 0) + len(self.vocab)
                    )
                return math.log(numerator / denominator)
        # 理论不可达：unigram 层总有加一概率
        return math.log(1 / (self.train_tokens + len(self.vocab)))

    def sentence_log_prob(self, tokens: tuple[str, ...]) -> float:
        padded = (BOS,) + tuple(tokens) + (EOS,)
        total = 0.0
        for idx in range(1, len(padded)):
            history = padded[max(0, idx - self.order + 1) : idx]
            total += self.log_prob(padded[idx], tuple(history))
        return total

    def score_extension(
        self, current: tuple[str, ...], added: tuple[str, ...]
    ) -> float:
        """对追加 added 带来的增量对数概率（最终 EOS 由调用方处理）。"""
        sequence = tuple(current)
        increment = 0.0
        for token in added:
            history = sequence[-(self.order - 1):] if self.order > 1 else ()
            increment += self.log_prob(token, tuple(history))
            sequence = sequence + (token,)
        return increment

    def perplexity(self, sentences: list[tuple[str, ...]] | None = None) -> float:
        """训练语料困惑度（默认）；sentences 给定时计算外部语料困惑度。"""
        data = self.raw_sentences if sentences is None else sentences
        total_log = 0.0
        token_count = 0
        for sentence in data:
            total_log += self.sentence_log_prob(tuple(sentence))
            token_count += len(sentence) + 1
        if token_count == 0:
            return float("nan")
        return math.exp(-total_log / token_count)

    # ------------------------------------------------------------------ #
    # 快照
    # ------------------------------------------------------------------ #
    def to_dict(self) -> dict:
        return {
            "order": self.order,
            "ngram_counts": {
                " ".join(ngram): count
                for ngram, count in sorted(self.ngram_counts.items())
            },
            "context_counts": {
                " ".join(context): count
                for context, count in sorted(self.context_counts.items())
            },
            "vocab": sorted(self.vocab),
            "train_tokens": self.train_tokens,
            "train_sentences": self.train_sentences,
            "raw_sentences": [list(sentence) for sentence in self.raw_sentences],
            "oov_rule": (
                "词表外词映射为 <unk>；<unk> 作为词表成员参与加一平滑，"
                "OOV 候选获得稳定有限惩罚概率而不被丢弃"
            ),
        }

    @classmethod
    def from_dict(cls, data: dict, errors: ErrorCollector | None = None) -> "LanguageModel":
        order = data.get("order")
        if not isinstance(order, int) or order < 1:
            if errors is not None:
                errors.add(E_LM_BAD_ORDER, f"快照中的语言模型阶数非法: {order!r}")
            raise ValueError("非法 n-gram 阶数")
        model = cls(order=order)
        model.ngram_counts = {
            tuple(ngram.split()): int(count)
            for ngram, count in data["ngram_counts"].items()
        }
        model.context_counts = {
            tuple(context.split()): int(count)
            for context, count in data["context_counts"].items()
        }
        model.vocab = set(data["vocab"])
        model.train_tokens = int(data["train_tokens"])
        model.train_sentences = int(data["train_sentences"])
        model.raw_sentences = [
            tuple(sentence) for sentence in data.get("raw_sentences", [])
        ]
        return model
