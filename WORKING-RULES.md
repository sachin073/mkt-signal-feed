# Working rules for this project

These rules apply to every chat in the mkt-signal-feed project.

1. When I (the user) or you (the assistant) think a file is needed during a discussion, create it right away. Do not wait to be asked again.
2. Put the file in the folder it belongs to in the project structure. For example: design notes in `docs/`, code in `src/signalfeed/`, tests in `tests/`.
3. If the folder is not clear, use the closest existing folder, or create a new one with a clear name.
4. Always create files as `.md` (Markdown) when the content is text: notes, plans, rules, guides, task lists, decisions. Use another format only when the content needs it (for example code files).
5. Keep each file in simple English and short sentences.
6. When a new file is created, tell the user its name and where it is.
7. **Secrets guardrail:** never send a config value, token, key, password or `.env` content to an LLM. Send only names (for example `TELEGRAM_BOT_TOKEN`) when you talk about them. If a secret is needed for a task, ask the user for permission first and wait for a clear yes. In code, all LLM input must pass through `signalfeed.guardrail.prepare_llm_text()`.
8. **No plain secrets in git:** never commit or push `.env`, decrypted secret files, keys, tokens or passwords. `config.toml` holds settings only and must not hold a secret. The git hooks in `.githooks/` block commits and pushes when they find one. They also scan `config.toml` and `.env.example` for plain secrets. Enable them once with `git config core.hooksPath .githooks`.
9. **Clean code:** follow `AGENTS.md` for small files, package grouping, sensible names, testing the critical path only, and no negative tests.

## Environment: Linux Ubuntu in WSL

The project files live on Linux Ubuntu inside WSL. The assistant terminal runs on Windows. Do not mix the two.

- **Always run commands in Ubuntu.** Use `wsl.exe -d Ubuntu -- bash -lc 'cd /home/sachin/stock-mkt/mkt-signal-feed && <command>'`.
- **Never use Windows tools** for this project: no Windows `uv`, Windows `python`, PowerShell, `cmd.exe`, or `.venv/Scripts`. They can break the Linux virtual env (`.venv/bin`) and the files.
- **Project path in Ubuntu:** `/home/sachin/stock-mkt/mkt-signal-feed`.
- **Use `/` in paths**, never `\`. Do not use `C:\` paths.
- The file edit tools of the assistant are fine. They write to the same Ubuntu files through `\\wsl.localhost\Ubuntu\...`.
- Virtual env: `uv` in Ubuntu created `.venv` with Python 3.12. Run tests with `uv run python -m unittest discover -s tests -v` inside Ubuntu.
