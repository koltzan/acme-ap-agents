"""The agents on the desk, one module each. Importing this package registers them with the role registry."""
from invoice_agents.agents import approver, auditor, intake, treasury, validator  # importing registers each role
from invoice_agents.agents.base import AgentRole, AgentServices, TurnContext
from invoice_agents.agents.registry import get_role, register, registered_roles

__all__ = ["approver", "auditor", "intake", "treasury", "validator", "AgentRole", "AgentServices", "TurnContext", "get_role", "register", "registered_roles"]
