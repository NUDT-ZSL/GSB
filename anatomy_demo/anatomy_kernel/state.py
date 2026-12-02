"""Per-organ runtime state and ancestor propagation."""

from dataclasses import dataclass, asdict

from .model import Hierarchy


@dataclass
class OrgState:
    id: str
    name: str
    parent: str | None
    own_visible: bool
    visible: bool
    hidden_by: str | None
    hide_reason: str | None
    blocking_path: list[str]
    opacity_own: float
    opacity_effective: float

    def to_report(self) -> dict:
        data = asdict(self)
        data["opacity_own"] = round(self.opacity_own, 6)
        data["opacity_effective"] = round(self.opacity_effective, 6)
        return data


def compute_states(
    hier: Hierarchy,
    own_visible: dict[str, bool],
    own_opacity: dict[str, float],
) -> dict[str, OrgState]:
    """Root-first propagation of visibility inheritance and opacity product."""
    states: dict[str, OrgState] = {}
    for organ_id in hier.order:
        organ = hier.organs[organ_id]
        own_v = bool(own_visible[organ_id])
        own_o = float(own_opacity[organ_id])
        blocking = [
            node
            for node in hier.ancestors(organ_id)
            if not own_visible.get(node, True)
        ]
        if organ.parent is None:
            effective_visible = own_v
            hidden_by = organ_id if not own_v else None
            hide_reason = "self_hidden" if not own_v else None
            effective_opacity = own_o
        else:
            parent_state = states[organ.parent]
            effective_visible = own_v and parent_state.visible
            if not own_v:
                hidden_by = organ_id
                hide_reason = "self_hidden"
            elif not parent_state.visible:
                hidden_by = parent_state.hidden_by or organ.parent
                hide_reason = "ancestor_hidden"
            else:
                hidden_by = None
                hide_reason = None
            effective_opacity = own_o * parent_state.opacity_effective
        states[organ_id] = OrgState(
            id=organ_id,
            name=organ.name,
            parent=organ.parent,
            own_visible=own_v,
            visible=effective_visible,
            hidden_by=hidden_by,
            hide_reason=hide_reason,
            blocking_path=blocking,
            opacity_own=own_o,
            opacity_effective=effective_opacity,
        )
    return states
