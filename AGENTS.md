# Developing LLM Bridge

- Read [README.md](README.md) for the Owner workflow and [SPECIALIST.md](SPECIALIST.md) for Protocol 3 and the offline workflow.
- `bridge.py` is the standard-library exchange engine and standalone specialist CLI. `app.py` is the Tkinter Owner interface. `Launch.cmd` starts the stable Windows copy using uv.
- `stage_package.py` and `stage_lifecycle.py` implement [stage branches](docs/STAGES.md), `exchange.py` and `github_cli.py` the [general exchange](docs/EXCHANGE.md), and `ci_result.py` the [CI evidence](docs/CI.md). Keep the Stage packages and the general exchange separate.
- Run `uv run --locked python tests/run_suite.py --json suite-result.json` with a file outside the checkout. It runs every test and also fails for a missing result or an unexpected skip. GitHub Actions runs it on Linux and Windows and qualifies the built operational ZIP with a real exchange using its emitted Handoff tool.
- Use real Git fixtures and compare exact file bytes to independently specified expectations. Keep valid Protocol 3 inputs working and exercise both success and safe rejection.
- Capture and apply require a clean checkout. Preserve Owner changes, reject unsafe paths and stale identities, and verify recovery before reporting restoration. Use a separate stable copy when testing self-development.
- Keep real snapshots, missions, credentials and private engineering references outside the public source tree. Scope work to the current assignment and report the host, commit and checks actually observed.
