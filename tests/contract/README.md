# denas-interface contract

`operations.yaml` is a verbatim copy of denas-interface's operation
allow-list, from
[denas-services](https://github.com/danieljnchen/denas-services) at:

```
src/denas-interface/src/denas_interface/operations.yaml @ 7f4dbbd (branch services-implementation)
```

Each entry names a `DENASBase` method, the JSON Schema of its keyword
arguments, and a marker saying how the result is shaped.

`tests/test_contract.py` checks the CLI against it: every operation is
reachable, from a subcommand or through `denas invoke`; every subcommand
sends params that pass the operation's JSON Schema, including each leg of a
command that sends more than one operation; and every property of every
schema is reachable from some flag, or, for the few with no flag, through
`denas invoke`.

When denas-interface's operations change, copy the new file here verbatim,
update the commit above, and make the CLI pass again:

```bash
git -C ../denas-services show <commit>:src/denas-interface/src/denas_interface/operations.yaml \
  > tests/contract/operations.yaml
uv run pytest tests/test_contract.py
```
