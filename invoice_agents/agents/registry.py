"""Role registry: maps a directive-graph role name to the agent that plays it."""
from __future__ import annotations

from invoice_agents.agents.base import AgentRole

_ROLES: dict[str, AgentRole] = {}


def register(cls: type[AgentRole]) -> type[AgentRole]:
    """Class decorator: make an agent available to the directive graph under `cls.name`."""
    if cls.name in _ROLES:
        raise ValueError(f"role '{cls.name}' is already registered")
    _ROLES[cls.name] = cls()
    return cls


def get_role(name: str) -> AgentRole:
    try:
        return _ROLES[name]
    except KeyError:
        raise KeyError(f"no agent is registered for role '{name}'") from None


def registered_roles() -> dict[str, AgentRole]:
    return dict(_ROLES)
