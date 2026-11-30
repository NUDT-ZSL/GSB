"""Deterministic synthetic propagation-sequence generator.

The generator emulates the early (6h) event stream of topics together with a
future-window (24h) normalized heat label produced by an *explicit* generative
law. The law contains non-linear main effects and account-influence x
content-type interactions, which is exactly the structure the downstream
cross-feature analysis is expected to recover.

No network access or external accounts are used: all accounts and events are
materialized from a seeded numpy random generator.
"""

from __future__ import annotations

import hashlib
import numpy as np
import pandas as pd

from . import config as C

EVENT_COLUMNS = [
    "event_id",
    "topic_id",
    "ts_hour",
    "account_id",
    "followers",
    "prior_posts",
    "is_cold",
    "has_link",
    "has_hashtag",
    "content_type",
    "platform",
]

EDGE_COLUMNS = ["topic_id", "src_event_id", "dst_event_id", "edge_kind"]
TOPIC_COLUMNS = [
    "topic_id",
    "batch",
    "platform",
    "true_heat",
    "latent_influence",
    "latent_link",
    "latent_burst",
]


def _rng(seed: int, *parts: int | str) -> np.random.Generator:
    """Derive an independent child generator deterministically from a seed."""
    key = repr((seed, *parts)).encode("utf-8")
    digest = int.from_bytes(hashlib.sha256(key).digest()[:4], "little")
    return np.random.default_rng(digest)


def _make_account_pool(spec: C.BatchSpec) -> pd.DataFrame:
    rng = _rng(spec.seed, "accounts")
    # Holdout batch gets a disjoint account pool (cold-start against train).
    n_accounts = max(400, spec.n_topics * 4)
    offset = 0 if spec.name == "train" else 100_000
    account_ids = [f"acct_{offset + i:06d}" for i in range(n_accounts)]
    platform = rng.choice(list(C.PLATFORMS), size=n_accounts, p=(0.35, 0.28, 0.22, 0.15))
    log_f = rng.normal(C.LOG_FOLLOWER_MEAN, C.LOG_FOLLOWER_SD, size=n_accounts)
    followers = np.minimum(np.round(np.exp(log_f)).astype(int), C.FOLLOWER_CAP)
    prior_posts = rng.poisson(lam=60, size=n_accounts)

    cold = rng.random(n_accounts) < spec.cold_fraction
    followers = followers.copy()
    prior_posts = prior_posts.copy()
    followers[cold] = rng.integers(1, C.COLD_FOLLOWER_THRESHOLD, size=cold.sum())
    prior_posts[cold] = rng.integers(0, C.COLD_ACTIVITY_THRESHOLD, size=cold.sum())
    return pd.DataFrame(
        {
            "account_id": account_ids,
            "platform": platform,
            "followers": followers,
            "prior_posts": prior_posts,
            "is_cold": cold.astype(int),
        }
    )


def _encode_categorical(
    value: str,
    alias_map: dict[str, str],
    spec: C.BatchSpec,
    rng: np.random.Generator,
) -> str:
    if spec.use_aliases:
        value = alias_map[value]
    if spec.inject_unknown and rng.random() < 0.05:
        return str(rng.choice(C.UNKNOWN_HOLDOUT_VALUES))
    return value


def _topic_events(
    topic_id: str,
    spec: C.BatchSpec,
    accounts: pd.DataFrame,
    rng: np.random.Generator,
) -> tuple[list[dict], list[dict], dict]:
    platform = str(rng.choice(list(C.PLATFORMS), p=(0.35, 0.28, 0.22, 0.15)))
    is_burst = rng.random() < spec.burst_fraction

    n_events = int(rng.poisson(45 if not is_burst else 70))
    n_events = max(12, n_events)
    if is_burst:
        # A concentrated burst inside the first hour.
        burst_count = int(rng.integers(18, 32))
        burst_ts = rng.uniform(0.0, 1.0, size=burst_count)
        rest_ts = rng.uniform(0.0, C.EARLY_WINDOW_HOURS, size=max(0, n_events - burst_count))
        timestamps = np.concatenate([burst_ts, rest_ts])
    else:
        timestamps = rng.uniform(0.0, C.EARLY_WINDOW_HOURS, size=n_events)
    timestamps = np.round(np.sort(timestamps), 6)

    pool_idx = rng.integers(0, len(accounts), size=n_events)
    chosen = accounts.iloc[pool_idx].reset_index(drop=True)
    latent_link = float(rng.beta(2.0, 3.0))
    latent_influence = float(np.clip(np.log1p(chosen["followers"].mean()) / np.log1p(C.FOLLOWER_CAP), 0, 1))

    probs = np.array([0.45 - 0.3 * latent_link, 0.15 + 0.55 * latent_link, 0.18, 0.22])
    probs = np.clip(probs, 0.02, None)
    probs = probs / probs.sum()
    content_codes = rng.choice(list(C.CONTENT_TYPES), size=n_events, p=probs)
    has_link = (content_codes == "LNK").astype(int)
    # Occasional mismatch so the boolean flag is not a perfect proxy of type.
    flip = rng.random(n_events) < 0.03
    has_link = np.where(flip, 1 - has_link, has_link)
    has_hashtag = (rng.random(n_events) < (0.35 + 0.3 * latent_link)).astype(int)

    events: list[dict] = []
    event_ids: list[str] = []
    for j in range(n_events):
        canonical_content = str(content_codes[j])
        content = _encode_categorical(canonical_content, C.CONTENT_ALIASES, spec, rng)
        plat = _encode_categorical(platform, C.PLATFORM_ALIASES, spec, rng)
        followers = int(chosen.loc[j, "followers"])
        prior_posts = int(chosen.loc[j, "prior_posts"])
        is_cold = int(chosen.loc[j, "is_cold"])
        # Inject missing numeric values deterministically.
        if rng.random() < spec.missing_fraction:
            followers = -1  # sentinel for missing, remapped during feature build
        event_id = f"{topic_id}_ev{j:04d}"
        event_ids.append(event_id)
        events.append(
            {
                "event_id": event_id,
                "topic_id": topic_id,
                "ts_hour": float(timestamps[j]),
                "account_id": str(chosen.loc[j, "account_id"]),
                "followers": followers,
                "prior_posts": prior_posts,
                "is_cold": is_cold,
                "has_link": int(has_link[j]),
                "has_hashtag": int(has_hashtag[j]),
                "content_type": content,
                "platform": plat,
            }
        )

    # Retweet / quote edges referencing earlier events (may dangle on purpose).
    edges: list[dict] = []
    for j in range(1, n_events):
        if rng.random() < 0.55:
            parent = int(rng.integers(0, j))
            kind = "retweet" if rng.random() < 0.7 else "quote"
            edges.append(
                {
                    "topic_id": topic_id,
                    "src_event_id": event_ids[parent],
                    "dst_event_id": event_ids[j],
                    "edge_kind": kind,
                }
            )
    if rng.random() < 0.25 and edges:
        # Deterministic dangling edge: references an event that never existed.
        victim = edges[int(rng.integers(0, len(edges)))]
        victim["src_event_id"] = f"{topic_id}_ev9999"

    # Known generative law for future heat (interactions included).
    link_rate = float(np.mean(has_link))
    hashtag_rate = float(np.mean(has_hashtag))
    platform_effect = {"P0": 0.10, "P1": 0.0, "P2": -0.05, "P3": 0.02}[platform]
    burst_effect = 0.18 if is_burst else 0.0
    noise = float(rng.normal(0.0, 0.04))
    # Explicit non-linear threshold effects: heat only breaks out once influence
    # passes a critical level and link density is simultaneously high. A linear
    # / bilinear model cannot represent these step-and-saturate pieces, but a
    # gradient boosted tree can split on them directly.
    influence_threshold = 0.55
    high_influence = max(0.0, latent_influence - influence_threshold)
    threshold_kick = 0.28 * (high_influence**2) * np.tanh(3.0 * link_rate)
    hashtag_saturation = 0.08 * np.tanh(4.0 * hashtag_rate) * latent_influence
    y = (
        0.12
        + 0.30 * latent_influence
        + 0.22 * link_rate
        + platform_effect
        + burst_effect
        # Key interactions the cross-feature analysis should surface.
        + 0.30 * latent_influence * link_rate
        + 0.12 * latent_influence * hashtag_rate
        + threshold_kick
        + hashtag_saturation
        + noise
    )
    y = float(np.clip(y, 0.0, 1.0))

    latent = {
        "topic_id": topic_id,
        "batch": spec.name,
        "platform": platform,
        "true_heat": y,
        "latent_influence": latent_influence,
        "latent_link": link_rate,
        "latent_burst": int(is_burst),
    }
    return events, edges, latent


def generate_batch(spec: C.BatchSpec) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return (events, edges, topics) for one seeded batch."""
    accounts = _make_account_pool(spec)
    rng = _rng(spec.seed, "topics")
    all_events: list[dict] = []
    all_edges: list[dict] = []
    latents: list[dict] = []
    for i in range(spec.n_topics):
        topic_id = f"{spec.name}_topic_{i:04d}"
        events, edges, latent = _topic_events(topic_id, spec, accounts, rng)
        all_events.extend(events)
        all_edges.extend(edges)
        latents.append(latent)

    events_df = pd.DataFrame(all_events, columns=EVENT_COLUMNS)
    edges_df = pd.DataFrame(all_edges, columns=EDGE_COLUMNS)
    topics_df = pd.DataFrame(latents, columns=TOPIC_COLUMNS)

    # Deterministic exact-duplicate injection (full-row duplicate rows).
    dup_rng = _rng(spec.seed, "duplicates")
    n_dup = int(round(spec.duplicate_fraction * len(events_df)))
    if n_dup:
        dup_rows = events_df.sample(n=n_dup, random_state=dup_rng.integers(0, 2**31))
        events_df = pd.concat([events_df, dup_rows], ignore_index=True)

    # Stable, deterministic row order.
    events_df = events_df.sort_values(
        ["topic_id", "ts_hour", "event_id"], kind="mergesort"
    ).reset_index(drop=True)
    edges_df = edges_df.sort_values(
        ["topic_id", "dst_event_id", "src_event_id"], kind="mergesort"
    ).reset_index(drop=True)
    return events_df, edges_df, topics_df


def write_batch(
    spec: C.BatchSpec, out_dir: str
) -> tuple[str, str, str, str]:
    """Persist a batch as CSV files and return their paths."""
    import os

    os.makedirs(out_dir, exist_ok=True)
    events, edges, topics = generate_batch(spec)
    paths = (
        f"{out_dir}/{spec.name}_events.csv",
        f"{out_dir}/{spec.name}_edges.csv",
        f"{out_dir}/{spec.name}_topics.csv",
        f"{out_dir}/{spec.name}_latent.csv",
    )
    events.to_csv(paths[0], index=False)
    edges.to_csv(paths[1], index=False)
    # topics.csv is the modeling table; latent.csv keeps generator diagnostics.
    topics.to_csv(paths[2], index=False)
    topics.to_csv(paths[3], index=False)
    return paths
