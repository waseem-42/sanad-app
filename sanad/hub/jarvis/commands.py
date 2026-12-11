"""Step helpers for a button's "Several steps" (routes_phone.run_command, deck.py).

Until 2026-12-08 this was "My commands" (your own phrases -> steps, admin -> My commands): deleted after the user's
Jarvis Q&A (0 commands saved; the page, the phrase matching, Jarvis's run_command tool and the Brain stars are gone).
"""

# step actions the hub runs itself (everything else goes to actions.py / main.special_action)
HUB_STEPS = {"wait", "say", "jarvis", "button"}


def fill(value, caught: str):
    """Puts the words caught by "*" where a step says {} (no command catches words any more: caught is "")."""
    if isinstance(value, str):
        return value.replace("{}", caught)
    if isinstance(value, dict):
        return {k: fill(v, caught) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, caught) for v in value]
    return value
