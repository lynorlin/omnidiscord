# Adding New AI Operator Tools & Modules

## Adding a Tool
1. Define a Pydantic input schema in `src/operator/schemas.py` and add a `ToolSpec` entry to `TOOL_SPECS`.
2. Implement an `async def handle_<name>(ctx: ExecutionContext, args: <Schema>) -> ToolResult` in `src/operator/tools/`.
3. Register it in `TOOL_HANDLERS` inside `src/operator/tools/__init__.py`.
4. Run `pytest` — `tests/test_operator.py` automatically verifies every `ToolSpec` has a matching handler!

## Adding a Module Cog
1. Create `src/modules/my_feature.py` with `async def setup(bot): await bot.add_cog(...)`.
2. Add `"src.modules.my_feature"` to `COG_EXTENSIONS` in `src/bot.py`.
3. Optionally register its toggle key in `ALL_MODULES` in `src/db/repository.py`.
