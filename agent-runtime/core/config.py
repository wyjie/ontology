"""
agent-runtime 服务配置中心
优先读取 agent-runtime/.env，未单独配置时自动回退读取 ../service/.env 中的共享配置
（如 DEEPSEEK_API_KEY、DB_*、INTERNAL_SERVICE_TOKEN、LANGFUSE_*）。
"""
from pathlib import Path
from typing import Literal

from psycopg.conninfo import make_conninfo
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_DIR = Path(__file__).resolve().parent.parent
_SERVICE_ENV = _ROOT_DIR.parent / "service" / ".env"
_LOCAL_ENV = _ROOT_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # 后面的文件优先级更高：agent-runtime/.env 覆盖 service/.env
        env_file=(_SERVICE_ENV, _LOCAL_ENV),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    agent_port: int = 8081
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:3000,http://localhost:5173"

    # ontology-service 内网桥接配置
    ontology_service_url: str = "http://localhost:8080"
    internal_service_token: str = ""

    # DeepSeek LLM 配置（OpenAI 兼容接口）
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    # PostgreSQL 配置（用于 LangGraph AsyncPostgresSaver，写入独立 schema 隔离）
    db_host: str = "localhost"
    db_port: int = 5435
    db_name: str = "ontology"
    db_user: str = "postgres"
    db_password: str = ""
    checkpoint_schema: str = "langgraph"

    # Agent Loop 最大推理步数（防无限工具调用死循环）
    agent_max_steps: int = 12

    # 大规模元模型 / 动作渐进式发现配置（#12）
    # progressive: 始终通过 search_actions + execute_action 渐进式发现与执行（最省 Token 且支持数百动作）
    # auto: ActionType <= action_inline_threshold 时平铺 action__<code>，超过时自动切渐进式
    # inline: 始终平铺所有 action__<code>
    action_tool_mode: Literal["progressive", "auto", "inline"] = "progressive"
    schema_inline_threshold: int = 20
    link_inline_threshold: int = 25
    action_inline_threshold: int = 12
    schema_local_cache_ttl_seconds: int = 15

    # SSRF 安全防线配置（供画布 http 节点使用）
    ssrf_allow_private_urls: bool = False
    ssrf_allowed_hosts: str = ""

    # Langfuse 全链路可观测配置
    langfuse_enabled: bool = True
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def ssrf_allowed_host_set(self) -> set[str]:
        return {h.strip().lower() for h in self.ssrf_allowed_hosts.split(",") if h.strip()}

    @property
    def postgres_conninfo(self) -> str:
        """构造 psycopg3 连接串，并将 search_path 锁定到独立 schema，不污染 service/ 的 public 表"""
        return make_conninfo(
            host=self.db_host,
            port=self.db_port,
            dbname=self.db_name,
            user=self.db_user,
            password=self.db_password,
            options=f"-c search_path={self.checkpoint_schema},public",
        )


settings = Settings()
