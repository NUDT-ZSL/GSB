#!/usr/bin/env python3
"""Convenience entry point for deterministic sample generation."""

from battery_lab.sample_generator import DEFAULT_SEED, generate_samples


if __name__ == "__main__":
    for name, path in generate_samples("data/samples", seed=DEFAULT_SEED).items():
        print(f"{name}: {path}")
