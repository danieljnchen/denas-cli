# denas-cli

Command line for [DENAS](https://github.com/danieljnchen/denas-docs) (Double
Entry Accounting System), a small double-entry ledger backed by DynamoDB. It
will invoke the interface Lambda from
[denas-services](https://github.com/danieljnchen/denas-services) through the
Lambda `Invoke` API, authenticated with your AWS credentials, and print one
JSON document per command. DENAS has no UI; this is how people and agents
use it.

> **Status:** pre-alpha. Only `denas --version` exists. The command set will
> be designed in [denas-docs](https://github.com/danieljnchen/denas-docs)
> before it is implemented here.

## Repositories

| Repo | What it is |
| --- | --- |
| [denas-docs](https://github.com/danieljnchen/denas-docs) | User docs and architecture docs |
| [denas-services](https://github.com/danieljnchen/denas-services) | OpenTofu infrastructure and Lambda code you deploy |
| [denas-cli](https://github.com/danieljnchen/denas-cli) | This repo: the `denas` command line |
| [denas-base](https://github.com/danieljnchen/denas-base) | Python data layer and source of truth for the data model |

## Development

```bash
uv sync
uv run ruff check .
uv run pytest
```

Releases publish to PyPI when a `vX.Y.Z` tag matching `pyproject.toml`'s
version is pushed.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
