# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

from importlib.metadata import version

import pytest

from denas_cli.cli import main


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"denas {version('denas-cli')}"


def test_no_arguments():
    assert main([]) == 0
