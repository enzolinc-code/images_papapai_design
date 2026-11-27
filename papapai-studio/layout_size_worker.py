from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--meta", required=True)
    args = parser.parse_args()

    runtime = Path(args.runtime)
    sys.path.insert(0, str(runtime / "packages"))
    import numpy as np
    import onnxruntime as ort
    from scipy.special import expit

    model = runtime / "BiRefNet_HR-matting.onnx"
    if not model.is_file():
        raise FileNotFoundError("BiRefNet_HR-matting.onnx not found")

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.enable_cpu_mem_arena = False
    session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])
    entry = session.get_inputs()[0]
    height, width = [
        value if isinstance(value, int) and value > 0 else 2048
        for value in entry.shape[-2:]
    ]
    source = Image.open(args.scene).convert("RGB")
    pixels = np.asarray(source.resize((width, height), Image.Resampling.BICUBIC), np.float32) / 255.0
    pixels = (pixels - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
    raw = np.squeeze(session.run(None, {entry.name: np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])})[-1])
    if raw.ndim != 2:
        raise ValueError("Unexpected BiRefNet output shape")
    if raw.min() < 0 or raw.max() > 1:
        raw = expit(raw)
    alpha = Image.fromarray((np.clip(raw, 0, 1) * 255).astype("uint8")).resize(source.size, Image.Resampling.BILINEAR)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    alpha.save(output)
    Path(args.meta).write_text(json.dumps({"version": 1, "size": list(source.size)}, ensure_ascii=False), "utf-8")
    print(json.dumps({"status": "ok", "mask": str(output), "size": list(source.size)}))


if __name__ == "__main__":
    main()