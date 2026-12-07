"""In-process shadow-channel simulator with independent team accounts."""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any, Iterable, Mapping, Optional

from .models import (
    Account,
    AccountInventory,
    Decision,
    DeliveryRecord,
    NormalizedRequest,
    VisibilityRule,
    WhitelistRule,
)


@dataclass
class ShadowChannel:
    team: str
    channel_name: str
    subscription_patterns: tuple[str, ...]
    accounts: tuple[Account, ...]
    inbox: list[dict[str, Any]] = field(default_factory=list)

    def has_subscription(self, topic: str) -> bool:
        return any(
            fnmatchcase(topic, pattern) for pattern in self.subscription_patterns
        )

    def add_subscription(self, topic_pattern: str) -> None:
        if topic_pattern not in self.subscription_patterns:
            self.subscription_patterns = (*self.subscription_patterns, topic_pattern)

    def snapshot(self, connections: Mapping[str, bool]) -> dict[str, Any]:
        return {
            "team": self.team,
            "channel_name": self.channel_name,
            "subscription_patterns": list(self.subscription_patterns),
            "accounts": [
                {
                    "account_id": account.account_id,
                    "connected": connections.get(
                        account.account_id, account.connected
                    ),
                    "equipment_ids": list(account.equipment_ids),
                }
                for account in self.accounts
            ],
            "inbox_count": len(self.inbox),
            "inbox": list(self.inbox),
        }


class ShadowChannelSimulator:
    """Keeps all channels isolated in memory; no production channel is exposed."""

    def __init__(
        self,
        inventory: AccountInventory,
        visibility_rules: Iterable[VisibilityRule] = (),
        whitelist_rules: Iterable[WhitelistRule] = (),
    ) -> None:
        self.inventory = inventory
        self._channels: dict[str, ShadowChannel] = {}
        self._connections: dict[str, bool] = {
            account.account_id: account.connected for account in inventory.accounts
        }

        allowed_subscriptions: dict[str, list[str]] = {}
        for rule in visibility_rules:
            if rule.allowed:
                allowed_subscriptions.setdefault(rule.team, []).append(
                    rule.topic_pattern
                )
        for rule in whitelist_rules:
            if rule.allowed:
                allowed_subscriptions.setdefault(rule.target_team, []).append(
                    rule.topic_pattern
                )

        for team in inventory.teams:
            channel_name = inventory.channel_by_team[team]
            accounts = tuple(
                sorted(
                    inventory.accounts_for_team(team),
                    key=lambda account: account.account_id,
                )
            )
            patterns: list[str] = []
            for pattern in allowed_subscriptions.get(team, []):
                if pattern not in patterns:
                    patterns.append(pattern)
            self._channels[team] = ShadowChannel(
                team=team,
                channel_name=channel_name,
                subscription_patterns=tuple(patterns),
                accounts=accounts,
            )

    @property
    def channel_by_team(self) -> dict[str, str]:
        return {team: channel.channel_name for team, channel in self._channels.items()}

    def channel_exists(self, team: str) -> bool:
        return team in self._channels

    def get_channel(self, team: str) -> Optional[ShadowChannel]:
        return self._channels.get(team)

    def remove_channel(self, team: str) -> Optional[ShadowChannel]:
        """Remove a channel to exercise the no-landing failure path."""

        return self._channels.pop(team, None)

    def restore_channel(self, channel: ShadowChannel) -> None:
        self._channels[channel.team] = channel

    def set_account_connection(self, account_id: str, connected: bool) -> None:
        if account_id not in self._connections:
            raise KeyError(f"影子账号不存在: {account_id}")
        self._connections[account_id] = connected

    def disconnect_account(self, account_id: str) -> None:
        self.set_account_connection(account_id, False)

    def connect_account(self, account_id: str) -> None:
        self.set_account_connection(account_id, True)

    def _account_connected(self, account: Account) -> bool:
        return self._connections.get(account.account_id, account.connected)

    def deliver(
        self,
        request: NormalizedRequest,
        decision: Decision,
        delivery_seq: int,
    ) -> DeliveryRecord:
        sender = self.inventory.account_for_equipment(
            request.source_team, request.equipment_id
        )
        sender_account_id = sender.account_id if sender else None
        message_id = f"MSG-{delivery_seq:04d}-{request.request_id}"

        channel = self._channels.get(request.target_team)
        channel_name = (
            channel.channel_name if channel is not None else decision.target_channel
        )

        if not decision.admitted:
            reason_code = _primary_non_delivery_reason(decision.reason_code)
            reason = {
                "not_visible": "不可见",
                "whitelist_not_covered": "白名单未覆盖",
                "channel_not_found": "通道不存在",
            }.get(reason_code, decision.reason or "准入未通过")
            return DeliveryRecord(
                delivery_seq=delivery_seq,
                request_id=request.request_id,
                channel_name=channel_name,
                status="not_delivered",
                delivered=False,
                reason_code=reason_code,
                reason=reason,
                message_id=message_id,
                sender_account_id=sender_account_id,
                receiver_account_id=None,
            )

        if channel is None:
            return DeliveryRecord(
                delivery_seq=delivery_seq,
                request_id=request.request_id,
                channel_name=channel_name,
                status="failed",
                delivered=False,
                reason_code="channel_not_found",
                reason="目标影子通道不存在",
                message_id=message_id,
                sender_account_id=sender_account_id,
                receiver_account_id=None,
            )

        if sender is None or not self._account_connected(sender):
            return DeliveryRecord(
                delivery_seq=delivery_seq,
                request_id=request.request_id,
                channel_name=channel.channel_name,
                status="failed",
                delivered=False,
                reason_code="sender_account_disconnected",
                reason="来源账号不存在或未连接",
                message_id=message_id,
                sender_account_id=sender_account_id,
                receiver_account_id=None,
            )

        if not channel.has_subscription(request.topic):
            return DeliveryRecord(
                delivery_seq=delivery_seq,
                request_id=request.request_id,
                channel_name=channel.channel_name,
                status="failed",
                delivered=False,
                reason_code="channel_not_subscribed",
                reason="目标影子通道未订阅该话题",
                message_id=message_id,
                sender_account_id=sender_account_id,
                receiver_account_id=None,
            )

        bound_accounts = sorted(
            (
                account
                for account in channel.accounts
                if account.channel_name == channel.channel_name
                and self._account_connected(account)
            ),
            key=lambda account: account.account_id,
        )
        if not bound_accounts:
            return DeliveryRecord(
                delivery_seq=delivery_seq,
                request_id=request.request_id,
                channel_name=channel.channel_name,
                status="failed",
                delivered=False,
                reason_code="account_not_bound",
                reason="影子账号未绑定该通道",
                message_id=message_id,
                sender_account_id=sender_account_id,
                receiver_account_id=None,
            )

        receiver = bound_accounts[0]
        channel.inbox.append(
            {
                "delivery_seq": delivery_seq,
                "request_id": request.request_id,
                "message_id": message_id,
                "topic": request.topic,
                "sender_account_id": sender.account_id,
                "receiver_account_id": receiver.account_id,
            }
        )
        return DeliveryRecord(
            delivery_seq=delivery_seq,
            request_id=request.request_id,
            channel_name=channel.channel_name,
            status="delivered",
            delivered=True,
            reason_code="delivered",
            reason="投递成功",
            message_id=message_id,
            sender_account_id=sender.account_id,
            receiver_account_id=receiver.account_id,
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "channels": [
                channel.snapshot(self._connections)
                for channel in sorted(
                    self._channels.values(), key=lambda item: item.team
                )
            ],
            "channel_count": len(self._channels),
            "production_channel_used": False,
        }


def _primary_non_delivery_reason(reason_code: str) -> str:
    if reason_code.startswith("not_visible"):
        return "not_visible"
    if reason_code.startswith("whitelist_not_covered"):
        return "whitelist_not_covered"
    if reason_code.startswith("channel_not_found"):
        return "channel_not_found"
    return reason_code or "not_admitted"
