"""
程序基本配置
作用: 读取.env 文件中的配置项, 供整个项目使用
相当于整个系统的"配置读取中心"
"""

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # 用绝对路径定位 service/.env，无论从哪个目录启动（uvicorn / alembic）都能读到
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parent.parent / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 数据库配置
    db_host: str = "localhost"
    db_port: int = 5435
    db_name: str = "ontology"
    db_user: str = "postgres"
    db_password: str = ""

    # 后端端口
    server_port: int = 8080
    # 日志级别: DEBUG / INFO / WARNING / ERROR
    log_level: str = "INFO"
    # 允许跨域的前端源, 多个用逗号分隔 (如 http://localhost:5174,http://localhost:5173,http://localhost:3000)
    cors_origins: str = "http://localhost:3000,http://localhost:5173,http://localhost:5174"

    # token配置
    # 请求头的字段名: 前端需要在请求头携带此字段传递token
    token_header: str = "Authorization"
    # 令牌密钥: 前后端约定好的"暗号", 用于加密/解密token (必填)
    token_secret: str
    # 令牌有效期(分钟), 过期后需要重新登录
    token_expire_time: int = 3000

    # 内部服务间鉴权密钥（供 agent-runtime / 可选外部文档解析服务调用 /api/internal/* 接口，留空则关闭内部接口）
    internal_service_token: str = ""
    # LangGraph Agent 运行时服务地址（M3 下用于事件驱动自动触发流程）
    agent_runtime_base_url: str = "http://localhost:8081"
    # 可选：外部文档解析与分片服务地址（留空时使用内置阅读顺序解析器直接支持 MD / TXT；配置后额外支持 DOCX / PDF）
    doc_parser_base_url: str = ""

    # 文件对象存储配置（支持阿里云 OSS；storage_backend=auto 时未配 OSS 自动回退本地共享存储目录）
    storage_backend: str = "auto"  # auto / oss / local
    local_storage_dir: str = str(Path(__file__).resolve().parent.parent / "storage")
    oss_endpoint: str = ""  # 例如 https://oss-cn-beijing.aliyuncs.com
    oss_bucket: str = ""
    oss_access_key_id: str = ""
    oss_access_key_secret: str = ""
    oss_security_token: str = ""  # 可选：STS 临时令牌
    oss_prefix: str = "ontology-knowledge"

    # deepseek开放平台的密钥
    deepseek_api_key: str = ""
    # deepseek的openai兼容接口地址
    deepseek_base_url: str = "https://api.deepseek.com"
    # 轻量提问重写默认模型
    deepseek_model: str = "deepseek-chat"

    # 阿里云百炼平台的密钥
    embedding_api_key: str = ""
    # 百炼的 OpenAI 兼容接口地址（或任意 OpenAI 兼容 Embedding 服务地址）
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    # 向量模型名
    embedding_model: str = "text-embedding-v4"
    # 向量维度: 必须与数据库里向量列的定义(如 pgvector 的 vector(1024))保持一致
    # text-embedding-v4 可选: 2048 / 1536 / 1024(默认) / 768 / 512 / 256 / 128 / 64
    embedding_dim: int = 1024

    # 可选：阿里云百炼 Rerank 精排模型配置（留空时不启用外部精排，自动走 RRF 融合排序）
    rerank_api_key: str = ""
    rerank_base_url: str = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
    rerank_model: str = "gte-rerank-v2"

    # Redis 配置（Schema 缓存、事件限流与 API Key 刷写节流；不可用时自动平滑降级）
    redis_url: str = "redis://localhost:6379/0"
    schema_cache_ttl_seconds: int = 300
    api_key_last_used_throttle_seconds: int = 60

    # pgvector HNSW 多租户迭代扫描配置（防后过滤召回坍塌）
    pgvector_iterative_scan: str = "relaxed_order"  # off / strict_order / relaxed_order
    pgvector_max_scan_tuples: int = 20000

    # 知识库双版本分块旧版本宽限期（秒）
    chunk_gc_grace_seconds: int = 300

    # SSRF 防护配置（默认禁止私网与云元数据地址）
    ssrf_allow_private_urls: bool = False
    ssrf_allowed_hosts: str = ""  # 逗号分隔白名单域名（用于本地联调）

    # 事件触发防死循环与限流、Transactional Outbox 轮询配置
    max_trigger_depth: int = 3
    tenant_trigger_rate_limit_per_min: int = 60
    outbox_poll_interval_seconds: float = 5.0
    outbox_batch_size: int = 50
    outbox_enabled: bool = True

    # Langfuse v3+/v5 可观测配置（配置了 public_key 与 secret_key 时默认自动启用）
    langfuse_enabled: bool = True
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"

    @property
    def ssrf_allowed_host_set(self) -> set[str]:
        return {h.strip().lower() for h in self.ssrf_allowed_hosts.split(",") if h.strip()}

    @field_validator("token_secret")
    @classmethod
    def validate_token_secret(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("TOKEN_SECRET 不能为空，请在 service/.env 中配置")
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def database_url(self) -> str:
        """
        数据库连接地址(psycopg3格式)
        """
        return (
            f"postgresql+psycopg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )


# 创建全局配置对象: 其他文件直接 from core.config import settings 使用即可
settings = Settings()