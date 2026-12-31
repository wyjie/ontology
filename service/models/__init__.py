"""汇总导出所有模型，Alembic autogenerate 通过 import models 发现它们"""
from models.action import ActionType
from models.feedback import AgentFeedback
from models.integration import ApiKey, WebhookDelivery, WebhookTrigger
from models.knowledge import KnowledgeChunk, KnowledgeDocument, KnowledgeDocumentLink
from models.ontology import (
    LinkType,
    ObjectType,
    OntologyEvent,
    OntologyLink,
    OntologyObject,
)
from models.tenant import Tenant
from models.user import User
from models.workflow import Workflow, WorkflowRun, WorkflowTrigger, WorkflowVersion

__all__ = [
    "Tenant",
    "User",
    "ObjectType",
    "LinkType",
    "OntologyObject",
    "OntologyLink",
    "OntologyEvent",
    "ApiKey",
    "WebhookTrigger",
    "WebhookDelivery",
    "ActionType",
    "AgentFeedback",
    "Workflow",
    "WorkflowVersion",
    "WorkflowTrigger",
    "WorkflowRun",
    "KnowledgeDocument",
    "KnowledgeChunk",
    "KnowledgeDocumentLink",
]
