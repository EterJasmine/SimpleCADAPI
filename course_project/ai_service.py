"""Preserve the v1 parser injection point and mock mode."""
from collections.abc import Callable
from .config import Settings
from .contracts import ModelSpec
from .errors import ServiceError

Parser = Callable[[str], ModelSpec]


def parse_prompt(prompt: str, settings: Settings, real_parser: Parser | None = None):
    if settings.ai_mode == "mock":
        spec = ModelSpec.model_validate_json(
            (settings.mock_dir / "model_spec.json").read_text(encoding="utf-8"))
        return spec, ["AI 演示模式：未解析文字，使用固定的 100×60×10 mm 长方体参数。"]
    if real_parser is None:
        raise ServiceError("AI_NOT_IMPLEMENTED", "请在服务端配置 DEEPSEEK_API_KEY 或注入解析器。", 501)
    try:
        return ModelSpec.model_validate(real_parser(prompt)), []
    except ServiceError:
        raise
    except Exception as exc:
        raise ServiceError("AI_SERVICE_ERROR", "AI 调用失败或返回值不符合 ModelSpec。", 502) from exc
