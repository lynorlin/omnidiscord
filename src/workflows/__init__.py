"""Event-driven Automated Workflows engine (Trigger -> Condition -> Chained Actions)."""

from src.workflows.engine import WorkflowContext, WorkflowEngine
from src.workflows.templates import WORKFLOW_TEMPLATES, WorkflowTemplate

__all__ = [
    "WORKFLOW_TEMPLATES",
    "WorkflowContext",
    "WorkflowEngine",
    "WorkflowTemplate",
]
