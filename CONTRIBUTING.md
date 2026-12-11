# Contributing to Sanad

Use Windows 10/11 and install [uv](https://docs.astral.sh/uv/getting-started/installation/).
Clone this repository, then run:

```powershell
cd sanad/hub
uv sync --frozen
uv run python main.py
```

Open `http://localhost:8765/admin`. A phone and AI provider are optional for development.
Stop your development hub before starting another copy. To run the tests:

```powershell
cd sanad/hub
uv run pytest -q
```

Tests must never act on the real PC or phone. Keep every PC action behind `actions.py`,
and fake new side effects in `tests/conftest.py` and the Jarvis evaluation sandbox.
Tests must use temporary state and fake external services, not real settings or accounts.
Do not call live action endpoints to test a change.

The phone panel JavaScript stays plain ES2017: no optional chaining, nullish coalescing,
or modules. Keep Sanad's colours. Admin dialogs use `confirmDialog`, never native
`alert`, `confirm`, or `prompt`.

For new features, update Jarvis's skill and knowledge in `hub/jarvis/skills.py`, its handler,
and the Setup guide if installation is needed. Add focused tests and explain validation
in the pull request. Prefer small changes that address one concrete problem.

Never include personal data, keys, passwords, device serials, private paths, network
addresses, screenshots of personal state, or signing files in a contribution or issue.
Use generic examples and temporary files. See [SECURITY.md](SECURITY.md) for private reports.
