"""
DeepSeek LLM 工厂（基于 LangChain ChatOpenAI 兼容协议）
"""
from langchain_openai import ChatOpenAI

from core.config import settings
from core.exceptions import ServerError


def create_chat_llm(
        *,
        model: str | None = None,
        temperature: float = 0.1,
        streaming: bool = True,
) -> ChatOpenAI:
    if not settings.deepseek_api_key.strip():
        raise ServerError("未配置 DEEPSEEK_API_KEY，无法调用大模型")

    return ChatOpenAI(
        model=model or settings.deepseek_model,
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        temperature=temperature,
        streaming=streaming,
        timeout=60,
        max_retries=2,
    )
