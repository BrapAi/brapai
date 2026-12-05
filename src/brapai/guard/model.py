"""Future checksum-verified ONNX model loader interface.

TODO:
- Verify model checksums before loading.
- Load ONNX Runtime only in the optional model path.
"""

from pathlib import Path


def load_model(path: str | Path, expected_checksum: str) -> object:
    """Load a model only after verifying its expected checksum.

    TODO:
    - Verify the model file checksum.
    - Load the model through the optional ONNX Runtime dependency.
    """
    raise NotImplementedError
