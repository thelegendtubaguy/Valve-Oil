# Contributing

Thanks for helping with Valve Oil. Fixes, translations, and new features are all welcome.

- **Open an issue first** for a new feature, a new printer, or a change to something that already works. Say in the issue if you plan to work on it. Fixes and translations can come straight as a pull request.
- **Branch from `dev`** and open the pull request against `dev`.
- **Read [`AGENTS.md`](AGENTS.md)** before you start, whether or not you use an AI agent. It says where each kind of change goes and lists the product rules reviews hold changes to. Then read the spec for the area you're changing in [`openspec/specs/`](openspec/specs/).
- **Run `python3 scripts/check_changed.py`** before you push. It runs the same checks CI runs on your pull request. [`DEVELOPMENT.md`](DEVELOPMENT.md) says what you need installed.
- **Changed `rust/`?** Run `python3 scripts/build_vo_services.py --install` (it needs Docker) and commit the program it builds, or CI fails.
- **Operators see the change?** Add a line to [`CHANGELOG.md`](CHANGELOG.md) under the version at the top, and update [`docs/`](docs/README.md).
- **Translating?** Follow [`ui/README.md`](ui/README.md#translations) and the terms in [`ui/src/i18n/GLOSSARY.md`](ui/src/i18n/GLOSSARY.md).
- **Open the pull request with the template** and fill it in with as much as you can about what changed and how you tested it.
