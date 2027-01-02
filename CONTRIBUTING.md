# Contributing to NEON

Thank you for your interest in contributing to NEON! Contributions that improve documentation, testing, reliability, and usability are welcome.

Please read this guide before submitting a pull request.

## 1. Project Overview

NEON is a voice-first personal AI assistant for Windows. It supports text and voice interactions, configurable AI providers, and local Windows automation with permission checks.

The project uses Python and is organized into separate modules for core assistant logic, AI providers, tools, desktop operations, security, and voice features.

## 2. Development Requirements

Before getting started, make sure you have:

- Windows 10 or Windows 11
- Python 3.12
- Git
- Visual Studio Code or another Python-compatible editor

Some optional voice and wake-word features require additional dependencies. Follow the relevant project documentation before installing them.

## 3. Setting Up the Development Environment

Fork this repository on GitHub, clone your fork, and open the project directory. Run the setup commands below from the repository root.

Create a virtual environment using PowerShell:

```powershell
py -3.12 -m venv .venv
```

Install the project dependencies:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Create your local environment configuration:

```powershell
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

Leave provider API keys unset when running offline development checks. Configure credentials in your local `.env` only if you intend to use live AI features; see the [Windows setup](README.md#windows-setup) and [user manual](docs/USER_MANUAL.md) for provider configuration.

**Never commit `.env` or share API keys and other credentials.**

To start NEON for an intentional manual session (not required for offline tests):

```powershell
.\.venv\Scripts\python.exe main.py
```

## 4. Project Structure

The main project directories are:

| Path | Purpose |
|---|---|
| `main.py` | Application entry point |
| `neon/core/` | Core assistant logic, configuration, prompts, and context |
| `neon/intent/` | Intent detection and routing |
| `neon/llm/` | AI provider integrations and routing |
| `neon/tools/` | Tool registration and execution |
| `neon/desktop/` | Windows desktop capabilities |
| `neon/security/` | Permission and security checks |
| `neon/voice/` | Voice input, speech output, and wake-word functionality |
| `tests/` | Automated tests and test support |
| `docs/` | Project documentation |

When contributing, try to keep changes within the module responsible for the functionality you are modifying.

## 5. Running Tests

Run the automated test suite from the project root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Check installed dependencies:

```powershell
.\.venv\Scripts\python.exe -m pip check
```

Check the registered tool and workflow inventory (this command does not modify the snapshot):

```powershell
.\.venv\Scripts\python.exe -m scripts.update_tool_inventory
```

After an intentional tool or workflow registration change, regenerate the snapshot explicitly:

```powershell
.\.venv\Scripts\python.exe -m scripts.update_tool_inventory --write
git diff -- tests/tool_inventory.json
```

Review the snapshot diff, then rerun the offline tests and inventory check before committing.

Check your changes for whitespace errors before committing:

```powershell
git diff --check
```

## 6. Safe Testing Guidelines

NEON can interact with the local Windows environment and configured AI providers. Take care when testing functionality that could have real-world effects.

- Prefer automated tests, mocks, and test fixtures.
- Do not use real API credentials in automated tests.
- Do not trigger real desktop actions merely to test a code change.
- Do not run tests that may make paid API calls unless the maintainer explicitly requests it.
- Review the relevant test before running it if you are unsure whether it uses a real provider or desktop operation.
- Use a test environment and test data rather than personal files or accounts.
- Never include private logs, credentials, or personal information in test reports.

If you are unsure whether a test is safe, ask the maintainers before running it.

## 7. Contribution Guidelines

Before making a change:

1. Check existing documentation and related code.
2. Keep the change focused on one issue.
3. Follow the existing code style and project structure.
4. Add or update tests when appropriate.
5. Update documentation if the change affects user-facing behavior.
6. Avoid unrelated refactoring.

Do not commit local configuration, generated files, API keys, tokens, or private user data.

## 8. Branch and Pull Request Workflow

Create a separate branch for your contribution:

```bash
git switch -c docs/short-description
```

Make your changes and review them:

```bash
git status
git diff
git diff --check
```

Stage and commit only the relevant files (replace `CONTRIBUTING.md` with the actual paths you changed):

```bash
git add CONTRIBUTING.md
git commit -m "docs: describe your change"
```

Push your branch to your fork:

```bash
git push -u origin docs/short-description
```

Then open a pull request against the project's default branch.

In your pull request:

- Explain what you changed and why.
- Reference the related issue.
- Mention the tests you ran and their results.
- Include screenshots only when necessary and ensure they contain no sensitive information.
- Clearly mention anything you could not test.

Keep pull requests focused and small so that maintainers can review them easily.

## 9. Good First Contributions

If you are new to the project, consider starting with:

- Improving setup instructions or troubleshooting documentation.
- Adding unit tests using mocks and fixtures.
- Improving error messages and validation.
- Documenting existing modules and tools.
- Adding tests for provider-routing edge cases.

Thank you for helping improve NEON!
