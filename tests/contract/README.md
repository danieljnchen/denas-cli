# denas-interface contract

`operations.yaml` lists the operations denas-interface accepts, in the
format of pl8-interface's allow-list: each entry names a `DENASBase` method
and the JSON Schema its params must satisfy, with markers saying how the
result is shaped. Operations map 1:1 onto denas-base's manager methods and
take their keyword arguments by the same names.

It is not yet a copy. denas-services had no operations file when this CLI
was written, so this one was written here, from:

```
denas-base  src/denas_base/  @ 74679b2 (main, 0.0.2)
denas-docs  architecture/cli/, user_docs/usage.md  @ 2d22d4f (main)
```

so the two sides can be cross-checked. The header of `operations.yaml`
lists what is deliberately absent, such as `delete_ledger`.

`tests/test_contract.py` checks the CLI against it: every operation is
reachable, from a subcommand or through `denas invoke`; every subcommand
sends params that pass the operation's JSON Schema, including each leg of a
command that sends more than one operation; and every property of every
schema is reachable from some flag.

Once denas-interface has its own `operations.yaml`, replace this file with a
verbatim copy, record the commit here, and make the CLI pass again:

```bash
git -C ../denas-services show <commit>:<path>/operations.yaml \
  > tests/contract/operations.yaml
uv run pytest tests/test_contract.py
```
