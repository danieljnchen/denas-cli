# denas-cli

Agent-friendly command line for
[DENAS](https://github.com/danieljnchen/denas-docs) (Double Entry Accounting
System), a double-entry ledger backed by DynamoDB. It invokes the
`denas-interface` Lambda from
[denas-services](https://github.com/danieljnchen/denas-services) through the
Lambda `Invoke` API, authenticated with your AWS credentials, and prints one
JSON document per command. DENAS has no UI; this is how people and agents
use it.

> **Status:** pre-alpha. The commands follow the design in denas-docs; the
> interface they call is being built in denas-services.

## Getting started

Run it without installing, with [uv](https://docs.astral.sh/uv/):

```bash
uvx denas-cli --env prod ledger list
```

or install the shorter `denas` command:

```bash
uv tool install denas-cli
denas --env prod ledger list
```

To run an unreleased revision, point uvx at the repo:
`uvx --from git+https://github.com/danieljnchen/denas-cli denas ...`.

### Configuration

| Setting | Flag | Environment variable |
| --- | --- | --- |
| Function to invoke | `--env ENV` (invokes `<ENV>-denas-interface`) or `--function-name NAME` | `DENAS_ENV` or `DENAS_FUNCTION_NAME` |
| Ledger for commands inside one | `--ledger LEDGER` | `DENAS_LEDGER` |
| Creator recorded on what you write | `--creator WHO` | `DENAS_CREATOR` |
| AWS credentials and region | `--profile`, `--region` | the standard AWS chain (`AWS_PROFILE`, `~/.aws/config`, ...) |

Flags beat environment variables, and a function name beats an env.
Connection flags may go before or after the command.

Your credentials need `lambda:InvokeFunction` on the function. That is
enough for every command, and not enough to delete a Ledger, which only an
operator with access to the table can do. `aws login` sessions work.

## Output contract

Every command prints exactly one JSON document on stdout, denas-interface's
response envelope, minified onto one line:

```json
{"ok":true,"data":{"account_id":"0199f3a1-...","path":"Expenses:Groceries","balance":4500,"total":12500,...}}
{"ok":false,"error":{"type":"DDBAccountStatusError","message":"..."}}
```

`error.type` is the name of the exception that refused the request.
Failures on the CLI side use the same shape. `--pretty` indents it for
reading. The exit status says what kind of failure it was, and whether a
retry is safe:

| Exit | Meaning | `error.type` |
| --- | --- | --- |
| 0 | Success | |
| 1 | DENAS rejected the request. Fix it; retrying unchanged won't help. | other `DDB*` errors, `InvalidParams`, `UnknownOperation`, `InvalidRequest` |
| 2 | Nothing was sent: the command line or the AWS setup was wrong. For example, an invalid command line, a `--profile` that names no profile, no credentials or region, an expired SSO session, permission denied, or no such function. | `UsageError`, `SetupError` |
| 3 | No trustworthy answer: transport failure or server fault. A write may or may not have been applied, so read before retrying it. | `InvokeError`, `FunctionError`, `DDBInternalError`, `DDBCorruptedError` |
| 4 | Transient contention, already retried by DENAS. Nothing was applied; retry the same request. | `DDBTransactionConflictError` |

Reads are retried on transient errors; writes never are, because a write
that timed out may already have been applied. This matters most for
`txn add`: retrying one that exited 3 can record the Transaction twice, so
list that date first.

## Commands

Every command has `--help`, which lists its options and the rules it
enforces. [Usage](https://github.com/danieljnchen/denas-docs/blob/main/user_docs/usage.md)
in denas-docs explains each one, with a tour.

```
denas ledger create LEDGER_ID --name NAME --description TEXT
                              --currency CODE --decimals N
denas ledger get LEDGER_ID
denas ledger list
denas ledger update LEDGER_ID [--name NAME] [--description TEXT] [--if-version N]

denas account create PATH [--description TEXT]
denas account get ACCOUNT
denas account list [ACCOUNT] [--status STATUS]
denas account update ACCOUNT [--name NAME] [--description TEXT] [--if-version N]
denas account move ACCOUNT --parent ACCOUNT [--if-version N]
denas account close ACCOUNT [--if-version N]
denas account reopen ACCOUNT [--if-version N]
denas account delete ACCOUNT [--if-version N]

denas txn add [--date DATE] LINES [--cleared ACCOUNT]... [--payee TEXT]
              [--memo TEXT] [--tag TAG]... [--needs-review | --no-needs-review]
denas txn get TXN_ID [--history]
denas txn list [--from DATE] [--to DATE] [--needs-review] [--desc]
denas txn update TXN_ID [--date DATE] [LINES [--cleared ACCOUNT]...]
                 [--payee TEXT] [--memo TEXT] [--tag TAG]... [--no-tags]
                 [--needs-review | --no-needs-review] [--if-version N]
denas txn clear TXN_ID [--account ACCOUNT] [--undo] [--if-version N]
denas txn delete TXN_ID [--if-version N]

denas rule create --name NAME --rrule RRULE --start DATE [--end DATE | --count N]
                  LINES [--payee TEXT] [--memo TEXT] [--tag TAG]...
denas rule get RULE_ID
denas rule list [--status STATUS]
denas rule update RULE_ID --name NAME [--if-version N]
denas rule retry RULE_ID [--if-version N]
denas rule end RULE_ID [--if-version N]

denas dump [--since TIMESTAMP]

denas invoke OPERATION [--params JSON | --params-file PATH]
```

- **`LINES`** is one or more `--line ACCOUNT=AMOUNT`, optionally followed
  by `--balance ACCOUNT` for the line that makes it balance (DENAS works
  out its amount), or else `--lines-file PATH` (`-` for stdin) holding a
  JSON list of lines.
- **Accounts** are named by path, like `Expenses:Groceries:Costco`, in any
  case, or by id. Responses give both, down to each Transaction and Rule
  line, except a dump, which names Accounts by id. Transactions and Rules
  are named by id.
- **Recurring Rules** take only the repeat pattern in `--rrule`, e.g.
  `FREQ=MONTHLY;BYMONTHDAY=15`; end one with `--end DATE` (inclusive) or
  `--count N`, or leave it open.
- **Amounts** are whole numbers of the Ledger's smallest unit, so with two
  decimals `8000` is 80.00, in the Account's natural sign.
- **Lists** return `{"items": [...], "cursor": ...}`. Pass `--cursor` back
  for the next page, set the page size with `--limit` (1-100), or use
  `--all` for every page. `account list` is always one page. A
  `rule list --status` or `dump` page can hold fewer items than `--limit`,
  even none, and still return a cursor.
- **Long text** can come from a file with `--memo-file PATH` or
  `--description-file PATH`, or from stdin with `-`.
- **`--if-version N`** makes a write fail with `DDBVersionConflictError` if
  the item changed since you read version `N`. A write that keeps losing to
  other writes, even at a current version, exits 4
  (`DDBTransactionConflictError`): retry it unchanged.
- **`invoke`** sends any operation and params unchanged. Operations are
  named after denas-base's methods, e.g. `get_account`.

### Example

```bash
export DENAS_ENV=prod DENAS_LEDGER=home DENAS_CREATOR=alice

denas ledger create home --name "Home" --description "Household books" \
  --currency USD --decimals 2
denas account create Assets:Checking
denas account create Liabilities:Visa
denas account create Expenses:Groceries
denas txn add --date 2026-12-03 --payee Costco \
  --line Expenses:Groceries=8000 --balance Liabilities:Visa
denas txn list --needs-review
denas account list
```

## Development

```bash
uv sync
uv run ruff check .
uv run pytest
```

Tests run against a stubbed Lambda client; nothing reaches AWS.
`tests/test_contract.py` checks every subcommand against
`tests/contract/operations.yaml`, a verbatim copy of denas-interface's
operations; see [`tests/contract/README.md`](tests/contract/README.md) for
where it comes from and how to refresh it.

Releases publish to PyPI when a `vX.Y.Z` tag matching `pyproject.toml`'s
version is pushed.

## Repositories

| Repo | What it is |
| --- | --- |
| [denas-docs](https://github.com/danieljnchen/denas-docs) | User docs and architecture docs |
| [denas-services](https://github.com/danieljnchen/denas-services) | OpenTofu infrastructure and Lambda code you deploy |
| [denas-cli](https://github.com/danieljnchen/denas-cli) | This repo: the `denas` command line |
| [denas-base](https://github.com/danieljnchen/denas-base) | Python data layer and source of truth for the data model |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
