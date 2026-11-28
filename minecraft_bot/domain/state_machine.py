from __future__ import annotations

from minecraft_bot.domain.models import ServerState

ALLOWED_TRANSITIONS: dict[ServerState, frozenset[ServerState]] = {
    ServerState.IDLE: frozenset(
        {ServerState.PROMPT_PENDING, ServerState.STARTING, ServerState.ONLINE, ServerState.ERROR}
    ),
    ServerState.PROMPT_PENDING: frozenset(
        {
            ServerState.CREATING,
            ServerState.STARTING,
            ServerState.IDLE,
            ServerState.STOPPED,
            ServerState.ONLINE,
            ServerState.STOPPING,
            ServerState.ERROR,
        }
    ),
    ServerState.CREATING: frozenset({ServerState.STARTING, ServerState.ERROR}),
    ServerState.STARTING: frozenset({ServerState.ONLINE, ServerState.ERROR, ServerState.STOPPING}),
    ServerState.ONLINE: frozenset(
        {
            ServerState.SHUTDOWN_PENDING,
            ServerState.STOPPING,
            ServerState.STOPPED,
            ServerState.ERROR,
        }
    ),
    ServerState.SHUTDOWN_PENDING: frozenset(
        {ServerState.ONLINE, ServerState.STOPPING, ServerState.STOPPED, ServerState.ERROR}
    ),
    ServerState.STOPPING: frozenset({ServerState.STOPPED, ServerState.ERROR}),
    ServerState.STOPPED: frozenset(
        {
            ServerState.PROMPT_PENDING,
            ServerState.CREATING,
            ServerState.STARTING,
            ServerState.ONLINE,
            ServerState.ERROR,
        }
    ),
    ServerState.ERROR: frozenset(
        {
            ServerState.PROMPT_PENDING,
            ServerState.CREATING,
            ServerState.STARTING,
            ServerState.ONLINE,
            ServerState.SHUTDOWN_PENDING,
            ServerState.STOPPING,
            ServerState.STOPPED,
            ServerState.ERROR,
        }
    ),
}


def transition(current: ServerState, target: ServerState) -> ServerState:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise ValueError(f"Invalid server state transition: {current} -> {target}")
    return target
