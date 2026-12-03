"""依据依存路径抽取地物关系三元组。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .glossary import Glossary, RelationSpec
from .parser import DepToken, DepTree


@dataclass(frozen=True)
class Triple:
    subject: str
    relation: str
    object: str
    relation_surface: str
    direction: str
    subject_token: int
    relation_token: int
    object_token: int
    path: list[str]
    support_tokens: list[int]
    spans: list[dict] = field(default_factory=list)
    registered: bool = True

    def key(self) -> tuple[str, str, str]:
        return (self.subject, self.relation, self.object)

    def to_dict(self) -> dict:
        return {
            "subject": self.subject,
            "relation": self.relation,
            "relation_surface": self.relation_surface,
            "object": self.object,
            "direction": self.direction,
            "subject_token": self.subject_token,
            "relation_token": self.relation_token,
            "object_token": self.object_token,
            "dependency_path": self.path,
            "support_tokens": self.support_tokens,
            "spans": self.spans,
            "registered": self.registered,
        }


def _token_map(tree: DepTree) -> dict[int, DepToken]:
    return {tok.id: tok for tok in tree.tokens}


def _path_to_ancestor(tokens: dict[int, DepToken], start: int, ancestor: int) -> list[str]:
    path: list[str] = []
    node = start
    while node != ancestor:
        tok = tokens[node]
        path.append(f"{tok.form}({tok.id})--{tok.deprel}-->{tokens[tok.head].form if tok.head else 'ROOT'}({tok.head})")
        node = tok.head
    return path


def _span(tree: DepTree, token_id: int) -> dict:
    tok = _token_map(tree)[token_id]
    return {
        "token_id": token_id,
        "form": tok.form,
        "start": tok.start,
        "end": tok.end,
        "doc_start": tok.doc_start,
        "doc_end": tok.doc_end,
    }


def extract_triples(tree: DepTree, glossary: Glossary) -> list[Triple]:
    """从一棵依存树抽取关系三元组，顺序按关系词句内索引稳定排序。"""
    tokens = _token_map(tree)
    triples: list[Triple] = []
    relation_heads = sorted(
        (tok for tok in tree.tokens if tok.pos in {"REL", "DIR"}),
        key=lambda tok: tok.id,
    )
    for rel_tok in relation_heads:
        spec: RelationSpec | None = glossary.lookup_relation(rel_tok.form)
        registered = spec is not None
        relation_name = spec.relation if spec is not None else rel_tok.form
        direction = spec.direction if spec is not None else "unknown"
        children = [tok for tok in tree.tokens if tok.head == rel_tok.id]
        subj = next((tok for tok in children if tok.deprel == "nsubj"), None)
        dobj = next((tok for tok in children if tok.deprel == "dobj"), None)
        if subj is None or dobj is None:
            continue
        if not (glossary.is_terrain(subj.form)):
            continue
        nested_mod = next(
            (tok for tok in tree.tokens
             if tok.head == dobj.id and tok.deprel == "nmod"),
            None,
        )

        def build_path(end_token_id: int) -> list[str]:
            return (
                _path_to_ancestor(tokens, subj.id, rel_tok.id)
                + _path_to_ancestor(tokens, end_token_id, rel_tok.id)
            )

        if dobj.pos == "DIR":
            # 复合方位宾语（如“河谷东侧”）：先出整宾语三元组
            if nested_mod is not None and glossary.is_terrain(nested_mod.form):
                compound_object = nested_mod.form + dobj.form
                support = sorted({subj.id, rel_tok.id, dobj.id, nested_mod.id})
                triples.append(Triple(
                    subject=subj.form,
                    relation=relation_name,
                    relation_surface=rel_tok.form,
                    object=compound_object,
                    direction=direction,
                    subject_token=subj.id,
                    relation_token=rel_tok.id,
                    object_token=dobj.id,
                    path=build_path(nested_mod.id),
                    support_tokens=support,
                    spans=[_span(tree, token_id) for token_id in support],
                    registered=registered,
                ))
            # 再拆嵌套方位三元组（subj, 方位词, 地形宾语）
            dir_spec = glossary.lookup_relation(dobj.form)
            if nested_mod is not None and dir_spec is not None:
                nested_support = sorted({subj.id, rel_tok.id, dobj.id, nested_mod.id})
                triples.append(Triple(
                    subject=subj.form,
                    relation=dir_spec.relation,
                    relation_surface=dobj.form,
                    object=nested_mod.form,
                    direction=dir_spec.direction,
                    subject_token=subj.id,
                    relation_token=dobj.id,
                    object_token=nested_mod.id,
                    path=build_path(nested_mod.id),
                    support_tokens=nested_support,
                    spans=[_span(tree, token_id) for token_id in nested_support],
                    registered=True,
                ))
            continue

        support = sorted({subj.id, rel_tok.id, dobj.id})
        triples.append(Triple(
            subject=subj.form,
            relation=relation_name,
            relation_surface=rel_tok.form,
            object=dobj.form,
            direction=direction,
            subject_token=subj.id,
            relation_token=rel_tok.id,
            object_token=dobj.id,
            path=build_path(dobj.id),
            support_tokens=support,
            spans=[_span(tree, token_id) for token_id in support],
            registered=registered,
        ))
    return triples


def detect_missing_relation(tree: DepTree, glossary: Glossary) -> list[dict]:
    """检测“关系词缺失”：句中出现 >=2 个地形词却没有任何关系谓词覆盖。"""
    terrain_tokens = [tok for tok in tree.tokens if glossary.is_terrain(tok.form)]
    relation_tokens = [tok for tok in tree.tokens if tok.pos in {"REL", "DIR"}]
    findings: list[dict] = []
    if len({tok.form for tok in terrain_tokens}) >= 2 and not relation_tokens:
        for tok in terrain_tokens:
            findings.append({
                "token_id": tok.id,
                "form": tok.form,
                "start": tok.start,
                "end": tok.end,
                "doc_start": tok.doc_start,
                "doc_end": tok.doc_end,
            })
    return findings
