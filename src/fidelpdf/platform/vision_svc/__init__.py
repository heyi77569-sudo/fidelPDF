"""Shared ONNX vision inference microservice package."""

from fidelpdf.platform.vision_svc.app import PriorityInferenceExecutor, create_vision_app

__all__ = ["PriorityInferenceExecutor", "create_vision_app"]
