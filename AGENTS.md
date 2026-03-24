# AGENTS.md - Repository Instructions for Coding Agents

This repo now contains a local MVP chatbot demo workspace.
Stack is Python + FastAPI backend with a static web frontend.

Use this file as the operating contract for autonomous coding agents.

## 1) Repository Reality Check (Run First)

- Confirm actual files before suggesting any command.
- Do not assume stack/tooling without metadata proof.
- Verify commands from real config files (`package.json`, `Makefile`, `go.mod`, etc.).
- If missing, report: `Not configured in this repo`.

### Verified state (as of this file)

- Present: `.gga`, `requirements.txt`, `README.md`, `app/`, `data/`, `knowledge/`, `web/`, `tests/`
- Missing: `package.json`, `Makefile`, `go.mod`, `pyproject.toml`, `Cargo.toml`
- Missing CI metadata: no `.github/workflows/*.yml`
- Cursor rule files: not found (`.cursor/rules/`, `.cursorrules`)
- Copilot rule file: not found (`.github/copilot-instructions.md`)

## 2) Command Matrix (Verified Only)

Run from repo root: `/mnt/a/Proyectos/ProyectoGolozur/chat-bot`

| Workflow | Command | Status | Verification Source |
|---|---|---|---|
| Install deps | `pip install -r requirements.txt` | Configured | `requirements.txt` |
| Run API | `uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` | Configured | `README.md`, `app/main.py` |
| Run web (static) | `python3 -m http.server 5500 --directory web` | Configured | `README.md`, `web/` |
| Build | `N/A` | Not configured | No build config present |
| Lint | `N/A` | Not configured | No lint config/scripts present |
| Test (all) | `N/A` | Not configured | No test framework config present |
| Test (single) | `N/A` | Not configured | No test framework config present |
| AI review rules file | `AGENTS.md` | Configured | `.gga` -> `RULES_FILE="AGENTS.md"` |

### Command policy

- Never claim `npm test`, `go test`, `pytest`, `make test`, or similar unless matching metadata exists.
- If tooling is introduced later, update this matrix in the same change.
- Every tool introduction must include install, all-tests, single-test, lint/format commands.

## 3) Agent Workflow for This Repo

1. Inspect files and detect stack from metadata.
2. If no metadata exists, propose minimal bootstrap options with tradeoffs.
3. Implement only user-requested scope (no speculative scaffolding).
4. Re-verify command availability after each relevant change.
5. Keep docs/config synchronized with behavior changes.

## 4) Code Style and Implementation Standards

Apply these to all new code until language-specific tooling is added.

### 4.1 Imports and dependencies

- Prefer standard library/built-ins before external packages.
- Add dependencies one at a time with explicit rationale.
- Avoid wildcard imports.
- Keep imports used and ordered by ecosystem defaults once formatter exists.
- Use path aliases only when toolchain config explicitly supports them.

### 4.2 Formatting and structure

- Follow formatter defaults (never fight the formatter).
- Keep line length readable (target <= 100 unless ecosystem standard differs).
- Keep functions focused and single-purpose.
- Prefer guard clauses/early returns over deep nesting.
- Organize file flow predictably: types/constants/helpers/main exports.

### 4.3 Types and contracts

- Use explicit types at module/API boundaries.
- Avoid `any` and untyped escape hatches unless justified inline.
- Model domain concepts with named types, not loose dictionaries.
- Validate untrusted inputs at boundaries.
- Make nullability/optionality explicit.

### 4.4 Naming conventions

- Choose intent-revealing names, not implementation noise.
- Types/classes: `PascalCase`.
- Functions/variables: `camelCase`.
- Constants: `UPPER_SNAKE_CASE` for true constants only.
- Filenames: follow ecosystem norm; prefer one style consistently.

### 4.5 Error handling

- Never swallow errors.
- Propagate with context (`what failed` and `why it matters`).
- Return typed/domain errors where callers can recover.
- Log once at the correct boundary; avoid duplicate logs.
- Keep operator-facing messages actionable.

### 4.6 Testing expectations

- Add tests with every behavior change once framework exists.
- Prefer deterministic tests; control time/network/randomness.
- Cover happy path, validation failure, and at least one edge case.
- Keep fixtures small and local.
- If no framework exists, state it explicitly in reports.

## 5) Single-Test Guidance (When Tooling Is Added)

Single-test execution is mandatory for fast feedback.
Use these as templates only after corresponding tooling is installed.

- Node + Jest: `npm test -- path/to/file.test.ts -t "test name"`
- Node + Vitest: `npx vitest run path/to/file.test.ts -t "test name"`
- Python + pytest: `pytest path/to/test_file.py::test_case_name`
- Go: `go test ./path/to/pkg -run TestName`

Important:

- Do not run template commands before tooling exists.
- Replace templates with verified repo-specific commands immediately after setup.

## 6) Guidance from Existing Repo Config (`.gga`)

The `.gga` file currently defines these review constraints:

- Provider default: `claude`
- Included patterns: `*.ts,*.tsx,*.js,*.jsx`
- Excluded patterns: `*.test.*`, `*.spec.*`, `*.d.ts`
- Rules source: `AGENTS.md`
- Strict mode: enabled

Agent implications:

- If adding new languages, update `FILE_PATTERNS` intentionally.
- If test files should be reviewed, adjust `EXCLUDE_PATTERNS` intentionally.
- Keep `.gga` and this file aligned to avoid policy drift.

## 7) Cursor/Copilot Rule Integration

No additional rule files were found in this repository scan:

- `.cursor/rules/` -> missing
- `.cursorrules` -> missing
- `.github/copilot-instructions.md` -> missing

If any appear later:

1. Merge guidance into this file.
2. Resolve conflicts using the stricter safe default.
3. Document precedence explicitly.

## 8) Definition of Done (Current Repo)

A task is done only when:

- Requested changes are complete and scoped.
- Claimed commands are verified from real config files.
- Command matrix in this file is still accurate.
- Any newly introduced tooling includes documented single-test usage.

---

Maintainer note: This policy is intentionally strict because the repo is not scaffolded.
Accuracy beats assumptions. If tooling does not exist, say so clearly.
