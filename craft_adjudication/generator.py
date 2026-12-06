"""Fixed-seed synthetic process samples and candidate responses.

The generator never touches external files or services.  Re-running with the
same integer seed reproduces every sample, candidate text and mutation log
field-for-field.
"""

from __future__ import annotations

import numpy as np

from .models import Candidate, InputPackage, PendingItem, ProcessSample, StepTruth
from .terminology import DOMAINS, DomainSpec, build_lexicon

DEFAULT_SEED = 20241207

# Mutation operation tuples.  The plan table guarantees the three required
# contradiction families: term-only, step-only and both-wrong.
PLAN: dict[str, tuple[str, ...]] = {
    "correct": (),
    "misuse": ("misuse",),
    "soften": ("soften",),
    "drop": ("drop",),
    "swap": ("swap",),
    "extra": ("extra",),
    "merge": ("merge",),
    "merge_soften": ("merge", "soften"),
    "merge_drop": ("merge", "drop"),
    "both": ("misuse", "drop"),
    "both_extra": ("misuse", "extra"),
    "all_bad": ("misuse", "drop", "swap"),
    "blank": ("blank",),
}

ADAPTERS = ("AD_A", "AD_B", "AD_C", "AD_D")

# process_id -> (domain, step count, per-adapter plan)
PROCESS_LAYOUT: dict[str, tuple[str, int, dict[str, str]]] = {
    "P01": ("ceramic", 6, {"AD_A": "correct", "AD_B": "misuse",
                          "AD_C": "drop", "AD_D": "both"}),
    "P02": ("metal", 5, {"AD_A": "correct", "AD_B": "soften",
                        "AD_C": "swap", "AD_D": "both_extra"}),
    "P03": ("lacquer", 6, {"AD_A": "correct", "AD_B": "misuse",
                          "AD_C": "merge_soften", "AD_D": "both"}),
    # Entire group rejected: missing/swap/extra/misuse all block acceptance.
    "P04": ("wood", 7, {"AD_A": "drop", "AD_B": "all_bad",
                       "AD_C": "swap", "AD_D": "both_extra"}),
    "P05": ("ceramic", 4, {"AD_A": "correct", "AD_B": "soften",
                          "AD_C": "merge_drop", "AD_D": "both"}),
    # Step truth withheld on purpose -> pending re-entry, never judged.
    "P06": (
        "lacquer",
        0,
        {
            "AD_A": "correct",
            "AD_B": "misuse",
            "AD_C": "drop",
            "AD_D": "both",
        },
    ),
}


def _truth_sentence(template, spec: DomainSpec) -> str:
    entry = spec.term_index()[template.term_id]
    return f"使用{template.tool}{entry.canonical}，{template.keyword}"


def _build_sample(
    process_id: str, rng: np.random.Generator
) -> ProcessSample:
    domain, step_count, _ = PROCESS_LAYOUT[process_id]
    spec = DOMAINS[domain]
    tools = [template.tool for template in spec.steps[:step_count]]
    shuffled_tools = list(tools)
    rng.shuffle(shuffled_tools)
    steps = [
        StepTruth(
            seq=template.seq,
            term_id=template.term_id,
            canonical=spec.term_index()[template.term_id].canonical,
            keyword=template.keyword,
            tool=template.tool,
            truth_sentence=_truth_sentence(template, spec),
        )
        for template in spec.steps[:step_count]
    ]
    record_no = int(rng.integers(1000, 9999))
    paragraph = (
        f"{spec.domain_label}工艺工序{process_id}，共编排{step_count}个带顺序号步骤，"
        f"作品记录编号WR-{process_id}-{record_no}，工具随步骤真值一并登记。"
    )
    work_record = f"WR-{process_id}-{record_no}"
    return ProcessSample(
        process_id=process_id,
        domain=domain,
        domain_label=spec.domain_label,
        paragraph=paragraph,
        tools=shuffled_tools,
        work_record=work_record,
        steps=steps,
    )


def _render_step(template, spec: DomainSpec, mode: str) -> str:
    entry = spec.term_index()[template.term_id]
    lexicon = build_lexicon(spec.domain)
    if mode == "canonical":
        surface = entry.canonical
    elif mode == "alias":
        surface = entry.aliases[0]
    elif mode == "misuse":
        wrong, _ = entry.misuses[0]
        surface = wrong
    elif mode == "soften":
        surface = template.keyword
    else:  # pragma: no cover - defensive
        raise ValueError(f"unknown render mode {mode}")
    _ = lexicon  # lexicon reserved for renderer-level cross checks
    return f"使用{template.tool}{surface}，{template.keyword}"


def _apply_mutations(
    process_id: str,
    adapter_id: str,
    spec: DomainSpec,
    step_count: int,
    plan_name: str,
) -> tuple[str, list[str]]:
    operations = PLAN[plan_name]
    if "blank" in operations:
        return "   ", ["blank"]
    templates = list(spec.steps[:step_count])
    if not templates:
        return "无步骤真值的占位候选文本。", ["missing_truth_placeholder"]
    render_mode = {template.seq: "canonical" for template in templates}
    kept = {template.seq for template in templates}
    extra = False
    logs: list[str] = []

    if "misuse" in operations:
        first = templates[0]
        render_mode[first.seq] = "misuse"
        entry = spec.term_index()[first.term_id]
        logs.append(
            f"misuse:{entry.misuses[0][0]}->应作{entry.canonical}@step{first.seq}"
        )

    if "soften" in operations:
        first = templates[0]
        render_mode[first.seq] = "soften"
        logs.append(f"soften:术语降级为中性关键词@step{first.seq}")

    if "drop" in operations:
        # Drop a guaranteed interior step so "missing middle step" is exercised.
        drop_seq = 2 if step_count >= 3 else 1
        kept.discard(drop_seq)
        logs.append(f"drop:step{drop_seq}")

    if "swap" in operations:
        swap_seq = min(3, step_count - 1)
        ordered = [
            template.seq for template in templates if template.seq in kept
        ]
        index = ordered.index(swap_seq)
        ordered[index], ordered[index + 1] = ordered[index + 1], ordered[index]
        templates = sorted(
            [template for template in templates if template.seq in kept],
            key=lambda item, order=ordered: order.index(item.seq),
        )
        logs.append(f"swap:step{swap_seq}-step{swap_seq + 1}")

    if "extra" in operations:
        extra = True
        logs.append(f"extra:{spec.extra_step_phrase}")

    if "merge" in operations:
        logs.append("merge:前两个相邻保留步同句表达")

    sentences: list[str] = []
    kept_seqs = sorted(kept)
    merge_target = (
        frozenset(kept_seqs[:2]) if "merge" in operations else frozenset()
    )
    for template in templates:
        if template.seq not in kept:
            continue
        sentence = _render_step(template, spec, render_mode[template.seq])
        kept_index = kept_seqs.index(template.seq)
        adjacent_partner = (
            kept_seqs[kept_index - 1] if kept_index >= 1 else None
        )
        if (
            adjacent_partner is not None
            and frozenset((adjacent_partner, template.seq)) == merge_target
        ):
            # Strip the leading tool prefix and join into the previous sentence
            # so two truth steps share one punctuation-delimited sentence.
            entry = spec.term_index()[template.term_id]
            surface = (
                entry.canonical
                if render_mode[template.seq] == "canonical"
                else entry.aliases[0]
            )
            sentences[-1] = f"{sentences[-1]}，随后{surface}并{template.keyword}"
            continue
        sentences.append(sentence)

    if extra:
        sentences.append(f"附加工序{spec.extra_step_phrase}，不在真值之内")
    text = "；".join(sentences) + "。"
    return text, logs


def generate_package(seed: int = DEFAULT_SEED) -> InputPackage:
    rng = np.random.default_rng(seed)
    samples: list[ProcessSample] = []
    candidates: list[Candidate] = []
    pending: list[PendingItem] = []

    for process_id, (domain, step_count, plans) in PROCESS_LAYOUT.items():
        if step_count:
            samples.append(_build_sample(process_id, rng))
        spec = DOMAINS[domain]
        for adapter_id in ADAPTERS:
            plan_name = plans[adapter_id]
            text, logs = _apply_mutations(
                process_id, adapter_id, spec, step_count, plan_name
            )
            candidate_id = f"{adapter_id}-{process_id}"
            if not step_count:
                pending.append(
                    PendingItem(
                        reason_code="PENDING_MISSING_TRUTH",
                        reason="工序缺失步骤真值，候选暂挂待补录",
                        process_id=process_id,
                        adapter_id=adapter_id,
                        candidate_id=candidate_id,
                        detail=f"plan={plan_name}",
                    )
                )
                continue
            if not text.strip():
                pending.append(
                    PendingItem(
                        reason_code="PENDING_BLANK_TEXT",
                        reason="候选说明文本为空白，暂挂待补录",
                        process_id=process_id,
                        adapter_id=adapter_id,
                        candidate_id=candidate_id,
                        detail="blank candidate text",
                    )
                )
                continue
            candidates.append(
                Candidate(
                    candidate_id=candidate_id,
                    adapter_id=adapter_id,
                    process_id=process_id,
                    text=text,
                    mutations=logs,
                )
            )

    # Orphan candidate whose process id has no sample package entry.
    orphan = Candidate(
        candidate_id="AD_E-P99",
        adapter_id="AD_E",
        process_id="P99",
        text="使用未知工具未知工艺，无法映射任何真值。",
        mutations=["orphan"],
    )
    pending.append(
        PendingItem(
            reason_code="PENDING_ORPHAN_CANDIDATE",
            reason="候选无对应工序样本，暂挂待补录",
            process_id=orphan.process_id,
            adapter_id=orphan.adapter_id,
            candidate_id=orphan.candidate_id,
            detail="no matching ProcessSample",
        )
    )

    # Blank-text candidate attached to a real but truth-missing process; it is
    # retained in pending rather than silently dropped.
    pending.append(
        PendingItem(
            reason_code="PENDING_BLANK_TEXT",
            reason="空白候选暂挂待补录",
            process_id="P06",
            adapter_id="AD_E",
            candidate_id="AD_E-P06",
            detail="blank candidate text",
        )
    )

    return InputPackage(
        seed=seed,
        samples=samples,
        candidates=candidates,
        pending=pending,
    )
