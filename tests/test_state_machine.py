import pytest

from minecraft_bot.domain.models import ServerState
from minecraft_bot.domain.state_machine import transition


def test_valid_lifecycle_transitions() -> None:
    assert transition(ServerState.IDLE, ServerState.PROMPT_PENDING) == ServerState.PROMPT_PENDING
    assert transition(ServerState.SHUTDOWN_PENDING, ServerState.ONLINE) == ServerState.ONLINE
    assert transition(ServerState.STOPPING, ServerState.STOPPED) == ServerState.STOPPED


def test_invalid_transition_is_rejected() -> None:
    with pytest.raises(ValueError, match="Invalid server state transition"):
        transition(ServerState.IDLE, ServerState.STOPPED)
