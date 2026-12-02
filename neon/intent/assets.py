"""Pinned, explicitly installed CPU model assets."""

from pathlib import Path

REPOSITORY = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
MODEL = "model_quint8_avx2.onnx"
TOKENIZER = "tokenizer.json"
TOKENIZER_SHA256 = "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8"
ONNX_SHA256 = "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f"
DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[2] / "data" / "intent-model" / REVISION
