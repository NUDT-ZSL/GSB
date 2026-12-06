from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np
from scipy import sparse


PUNCTUATION_OR_SPACE = set(" \t\r\n，。；：、！？（）()[]【】“”‘’《》<>-—/\\,.!?:;'\"")
UNKNOWN_FEATURE = "<UNK>"


def extract_document_features(tokens: Sequence[dict]) -> set[str]:
    features: set[str] = set()
    clean = [
        token
        for token in tokens
        if token.get("normalized")
        and not all(char in PUNCTUATION_OR_SPACE for char in token["normalized"])
    ]

    for token in clean:
        features.add(f"w1:{token['normalized']}")
        if token.get("kind") in {"seed", "parent", "quality", "trait"}:
            features.add(f"wtype:{token.get('kind')}:{token['normalized']}")
        if token.get("pos"):
            features.add(f"wp:{token['pos']}:{token['normalized']}")

    for left, right in zip(clean, clean[1:]):
        features.add(f"w2:{left['normalized']}|{right['normalized']}")

    char_text = "".join(token["normalized"] for token in clean)
    for size in (2, 3, 4):
        for index in range(0, max(0, len(char_text) - size + 1)):
            features.add(f"c{size}:{char_text[index:index + size]}")
    return features


@dataclass
class FeatureSpace:
    max_features: int | None = None
    vocabulary: dict[str, int] = field(default_factory=dict)
    unknown_index: int = 0
    fitted: bool = False

    def fit(self, token_documents: Iterable[Sequence[dict]]) -> "FeatureSpace":
        counts: dict[str, int] = {}
        for tokens in token_documents:
            for feature in extract_document_features(tokens):
                counts[feature] = counts.get(feature, 0) + 1
        ordered = sorted(counts)
        if self.max_features is not None and len(ordered) > self.max_features:
            ordered = sorted(sorted(counts, key=lambda key: (-counts[key], key))[: self.max_features])
        self.vocabulary = {UNKNOWN_FEATURE: 0}
        for index, feature in enumerate(ordered, start=1):
            self.vocabulary[feature] = index
        self.unknown_index = 0
        self.fitted = True
        return self

    @property
    def dimension(self) -> int:
        return len(self.vocabulary)

    def encode(self, tokens: Sequence[dict]) -> tuple[sparse.csr_matrix, list[str], int]:
        if not self.fitted:
            raise RuntimeError("feature space must be fitted before encoding")
        unknown: list[str] = []
        row: dict[int, float] = {}
        for feature in extract_document_features(tokens):
            index = self.vocabulary.get(feature)
            if index is None:
                unknown.append(feature)
                index = self.unknown_index
            row[index] = row.get(index, 0.0) + 1.0
        matrix = sparse.csr_matrix(
            (list(row.values()), ([0] * len(row), list(row.keys()))),
            shape=(1, self.dimension),
            dtype=np.float64,
        )
        return matrix, unknown, len(unknown)

    def transform(self, token_documents: Iterable[Sequence[dict]]) -> tuple[sparse.csr_matrix, list[list[str]]]:
        matrices = []
        unknowns: list[list[str]] = []
        for tokens in token_documents:
            matrix, unknown, _ = self.encode(tokens)
            matrices.append(matrix)
            unknowns.append(unknown)
        if matrices:
            return sparse.vstack(matrices, format="csr"), unknowns
        return sparse.csr_matrix((0, self.dimension)), []
