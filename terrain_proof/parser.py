"""基于 NumPy 打分矩阵的确定性依存句法分析器。

打分矩阵 score[i][j]（i 为候选中心词 1 基索引，j 为修饰词，i=0 为虚拟根）
由离散特征加权得到；解码采用带环检测的贪心选弧，并保证单一自洽根。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .preprocess import Sentence, Token


@dataclass(frozen=True)
class DepToken:
    id: int
    form: str
    pos: str
    head: int
    deprel: str
    start: int
    end: int
    doc_start: int
    doc_end: int

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "form": self.form,
            "pos": self.pos,
            "head": self.head,
            "deprel": self.deprel,
            "start": self.start,
            "end": self.end,
            "doc_start": self.doc_start,
            "doc_end": self.doc_end,
        }


@dataclass(frozen=True)
class DepTree:
    sid: int
    text: str
    doc_start: int
    doc_end: int
    tokens: list[DepToken]

    def heads(self) -> list[int]:
        return [tok.head for tok in self.tokens]

    def to_dict(self) -> dict:
        return {
            "sid": self.sid,
            "text": self.text,
            "doc_start": self.doc_start,
            "doc_end": self.doc_end,
            "tokens": [tok.to_dict() for tok in self.tokens],
            "tree_ascii": self.render(),
        }

    def render(self) -> str:
        children: dict[int, list[int]] = {idx: [] for idx in range(len(self.tokens) + 1)}
        for tok in self.tokens:
            children[tok.head].append(tok.id)
        for ids in children.values():
            ids.sort()
        lines: list[str] = []

        def walk(node_id: int, prefix: str, branch: str) -> None:
            if node_id == 0:
                lines.append("ROOT(0)")
                child_ids = children[0]
                for pos, child in enumerate(child_ids):
                    walk(child, "", "└── " if pos == len(child_ids) - 1 else "├── ")
                return
            tok = self.tokens[node_id - 1]
            lines.append(
                f"{prefix}{branch}{tok.form}({tok.id}/{tok.pos}/head={tok.head}/{tok.deprel})"
            )
            child_ids = children[node_id]
            for pos, child in enumerate(child_ids):
                extension = "    " if branch.startswith("└") else "│   "
                next_branch = "└── " if pos == len(child_ids) - 1 else "├── "
                walk(child, prefix + extension, next_branch)

        walk(0, "", "")
        return "\n".join(lines)


def _score_matrix(tokens: list[Token]) -> np.ndarray:
    """构建 (n+1) x n 打分矩阵：行为候选中心词（0=虚拟根），列为修饰词。"""
    n = len(tokens)
    score = np.zeros((n + 1, n), dtype=np.float64)
    for j, dep in enumerate(tokens, start=1):
        for i in range(n + 1):
            value = 0.0
            if i == 0:
                if dep.pos == "REL":
                    value += 6.0
                elif dep.pos in {"NOUN", "TER", "DIR"}:
                    value += 1.0
                else:
                    value -= 3.0
            else:
                head = tokens[i - 1]
                distance = abs(j - i)
                value += 0.4 - 0.05 * distance
                if head.pos == "REL":
                    if dep.pos == "TER" and j < i:
                        value += 8.0
                    if dep.pos == "DIR":
                        value += 8.0
                    if dep.pos == "TER" and j > i:
                        value += 3.0
                if head.pos == "DIR":
                    if dep.pos == "TER" and j < i:
                        value += 7.0
                    if dep.pos == "DE":
                        value += 6.0
                if head.pos == "TER":
                    if dep.pos == "TER" and j < i:
                        value += 1.5
                    if dep.pos == "CONJ":
                        value += 5.0
                    if dep.pos == "DE":
                        value += 5.0
                if head.pos == "NOUN":
                    if dep.pos in {"TER", "NOUN", "DE"}:
                        value += 1.0
                if dep.pos == "PUNCT":
                    value += 4.0
                if dep.pos == "CONJ" and head.pos in {"TER", "NOUN"}:
                    value += 2.0
            score[i, j - 1] = value
    return score


def _creates_cycle(head: list[int], start: int, candidate: int) -> bool:
    node = candidate
    seen: set[int] = set()
    while node != 0:
        if node == start:
            return True
        if node in seen:
            return True
        seen.add(node)
        node = head[node - 1]
    return False


def _label(head_tok: Token | None, dep: Token) -> str:
    if head_tok is None:
        return "root"
    if dep.pos == "PUNCT":
        return "punct"
    if head_tok.pos == "REL":
        if dep.pos == "TER" and dep.id < head_tok.id:
            return "nsubj"
        if dep.pos in {"DIR", "TER"}:
            return "dobj"
        if dep.pos == "ADP":
            return "case"
    if head_tok.pos == "DIR":
        if dep.pos == "TER":
            return "nmod"
        if dep.pos == "DE":
            return "case"
    if head_tok.pos in {"TER", "NOUN"}:
        if dep.pos == "TER":
            return "nmod"
        if dep.pos == "DE":
            return "case"
        if dep.pos == "CONJ":
            return "cc"
    if dep.pos == "CONJ":
        return "cc"
    if dep.pos == "DE":
        return "case"
    return "dep"


def parse(sentence: Sentence) -> DepTree:
    """对单句执行依存分析，返回带单一根且无环的依存树。"""
    tokens = [tok for tok in sentence.tokens if tok.pos != "PUNCT"]
    n = len(tokens)
    if n == 0:
        return DepTree(sentence.sid, sentence.text, sentence.doc_start,
                       sentence.doc_end, [])
    score = _score_matrix(tokens)
    heads = [0] * n
    for j in range(1, n + 1):
        candidates = np.argsort(-score[:, j - 1], kind="stable")
        chosen = 0
        for candidate in candidates:
            candidate = int(candidate)
            if candidate == j:
                continue
            if candidate != 0 and _creates_cycle(heads, j, candidate):
                continue
            chosen = candidate
            break
        heads[j - 1] = chosen

    # 强制单根：非 REL 根挂靠到唯一根，保证根索引句内自洽
    root_nodes = [idx for idx, head in enumerate(heads, start=1) if head == 0]
    main_root = next(
        (idx for idx in root_nodes if tokens[idx - 1].pos == "REL"),
        root_nodes[0],
    )
    for idx in root_nodes:
        if idx != main_root:
            heads[idx - 1] = main_root

    dep_tokens: list[DepToken] = []
    for idx, tok in enumerate(tokens, start=1):
        head = heads[idx - 1]
        head_tok = tokens[head - 1] if head != 0 else None
        dep_tokens.append(
            DepToken(
                id=idx,
                form=tok.form,
                pos=tok.pos,
                head=head,
                deprel=_label(head_tok, tok),
                start=tok.start,
                end=tok.end,
                doc_start=tok.doc_start,
                doc_end=tok.doc_end,
            )
        )
    return DepTree(sentence.sid, sentence.text, sentence.doc_start,
                   sentence.doc_end, dep_tokens)


def validate_tree(tree: DepTree) -> list[str]:
    """根索引自洽性校验：单根、无环、head 指向合法。"""
    errors: list[str] = []
    n = len(tree.tokens)
    ids = {tok.id for tok in tree.tokens}
    roots = [tok.id for tok in tree.tokens if tok.head == 0]
    if len(roots) != 1:
        errors.append(f"根数量={len(roots)}，要求恰好 1 个根")
    for tok in tree.tokens:
        if tok.head != 0 and tok.head not in ids:
            errors.append(f"词 {tok.form}({tok.id}) 的 head={tok.head} 越界")
        if tok.head == tok.id:
            errors.append(f"词 {tok.form}({tok.id}) 自指成环")
    for root in roots:
        seen: set[int] = set()
        stack = [root]
        while stack:
            node = stack.pop()
            if node in seen:
                errors.append(f"自根 {root} 出发存在环")
                break
            seen.add(node)
            stack.extend(tok.id for tok in tree.tokens if tok.head == node)
    if n and len(seen) != n:
        errors.append("存在不可达节点，依存树不连通")
    return errors


def parse_document(sentences: list[Sentence]) -> list[DepTree]:
    return [parse(sentence) for sentence in sentences]
