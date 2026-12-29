# Contributing to OmniDiscord Bot

Thanks for contributing! Keep these standards in mind:
1. **No AI slop or dead stubs**: Every tool, command, and workflow must be fully wired and tested.
2. **Never commit `.env`, `data/`, or secrets**: Run `pytest` and `ruff check .` before opening a PR.
3. **Analyzer stays strictly read-only**: Files under `src/analyzer/` must never mutate Discord state.
4. See [docs/ADDING_TOOLS_AND_MODULES.md](docs/ADDING_TOOLS_AND_MODULES.md) for adding new AI tools or Cogs cleanly.
