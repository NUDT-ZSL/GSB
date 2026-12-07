from __future__ import annotations

from pathlib import Path

from isolation_replay.loader import (
    load_accounts,
    load_requests,
    load_visibility_matrix,
    load_write_whitelist,
)
from isolation_replay.policy import BoundaryPolicy
from isolation_replay.simulator import ShadowChannelSimulator


ROOT = Path(__file__).resolve().parents[1]


def _inventory():
    return load_accounts(ROOT / "data" / "shadow_accounts.csv")


def test_missing_channel_fails_after_admission() -> None:
    inventory = _inventory()
    matrix = load_visibility_matrix(ROOT / "data" / "visibility_matrix.csv")
    whitelist = load_write_whitelist(ROOT / "data" / "write_whitelist.csv")
    simulator = ShadowChannelSimulator(inventory, matrix, whitelist)
    policy = BoundaryPolicy(matrix, whitelist, simulator.channel_by_team)
    request = load_requests(ROOT / "data" / "requests.csv", inventory).requests[0]
    decision = policy.decide(request)
    assert decision.admitted is True

    removed = simulator.remove_channel(request.target_team)
    delivery = simulator.deliver(request, decision, 1)
    assert removed is not None
    assert delivery.status == "failed"
    assert delivery.reason_code == "channel_not_found"
    assert delivery.delivered is False


def test_account_not_bound_causes_delivery_failure() -> None:
    inventory = _inventory()
    matrix = load_visibility_matrix(ROOT / "data" / "visibility_matrix.csv")
    whitelist = load_write_whitelist(ROOT / "data" / "write_whitelist.csv")
    simulator = ShadowChannelSimulator(inventory, matrix, whitelist)
    policy = BoundaryPolicy(matrix, whitelist, simulator.channel_by_team)
    requests = load_requests(ROOT / "data" / "requests.csv", inventory).requests
    request = next(
        item
        for item in requests
        if item.labels.get("scenario") == "whitelisted_write"
    )
    decision = policy.decide(request)
    assert decision.admitted is True

    target_accounts = inventory.accounts_for_team(request.target_team)
    for account in target_accounts:
        simulator.disconnect_account(account.account_id)
    delivery = simulator.deliver(request, decision, 1)
    assert delivery.status == "failed"
    assert delivery.reason_code == "account_not_bound"
    assert delivery.delivered is False


def test_unsubscribed_channel_causes_delivery_failure() -> None:
    inventory = _inventory()
    matrix = load_visibility_matrix(ROOT / "data" / "visibility_matrix.csv")
    whitelist = load_write_whitelist(ROOT / "data" / "write_whitelist.csv")
    simulator = ShadowChannelSimulator(inventory)
    policy = BoundaryPolicy(matrix, whitelist, simulator.channel_by_team)
    legal_subscription = next(
        request
        for request in load_requests(
            ROOT / "data" / "requests.csv", inventory
        ).requests
        if request.labels.get("scenario") == "legal_subscription"
    )
    decision = policy.decide(legal_subscription)
    assert decision.admitted is True

    delivery = simulator.deliver(legal_subscription, decision, 1)
    assert delivery.status == "failed"
    assert delivery.reason_code == "channel_not_subscribed"
    assert delivery.delivered is False
