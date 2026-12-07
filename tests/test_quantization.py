from __future__ import annotations

from pathlib import Path

import numpy as np
import torch

from plankton_compression.config import ModelConfig
from plankton_compression.model import (
    build_model,
    preprocess_array,
    save_baseline_artifact,
)
from plankton_compression.quantization import (
    dequantized_state_dict,
    load_quantized_payload,
    quantize_model_weights,
    save_quantized_artifact,
)


def test_conv_and_linear_weights_are_stored_as_int8_with_scales(tmp_path: Path) -> None:
    torch.manual_seed(7)
    config = ModelConfig(
        input_size=16, channels=(4, 8, 16), hidden_dim=8, num_classes=3
    )
    model = build_model(config)
    baseline_meta = save_baseline_artifact(
        model, tmp_path / "float.pt", meta={"stage": "baseline"}
    )
    payload = quantize_model_weights(
        model,
        model_id_prefix="int8",
        source_model_id=baseline_meta["model_id"],
        meta={"stage": "quantized"},
    )
    quantized_meta = save_quantized_artifact(payload, tmp_path / "int8.pt")

    stored = load_quantized_payload(tmp_path / "int8.pt")
    assert stored["quantization"]["weight_storage"] == "int8"
    assert stored["quantization"]["weight_granularity"] == "per_output_channel"
    assert len(stored["layers"]) == 5
    for layer in stored["layers"].values():
        assert layer["weight_int8"].dtype == torch.int8
        assert layer["weight_scale"].dtype == torch.float32
        assert layer["weight_scale"].numel() == layer["weight_int8"].shape[0]
        assert bool(torch.all(layer["weight_scale"] > 0))

    assert quantized_meta["artifact_size_bytes"] < baseline_meta["artifact_size_bytes"]
    dequantized = dequantized_state_dict(stored)
    assert dequantized["features.0.weight"].dtype == torch.float32

    image = np.zeros((16, 16), dtype=np.uint8)
    image[:, 8:] = 255
    tensor = preprocess_array(image, config.input_size)
    # The quantized/dequantized path should remain numerically close to float inference.
    from plankton_compression.model import model_from_baseline_payload, load_artifact

    float_payload = load_artifact(tmp_path / "float.pt")
    float_model = model_from_baseline_payload(float_payload)
    quantized_model = build_model(config)
    quantized_model.load_state_dict(dequantized)
    with torch.inference_mode():
        difference = torch.max(
            torch.abs(float_model(tensor) - quantized_model(tensor))
        ).item()
    assert difference < 0.05
