"""Run the separate workspace browser rehearsal with signed synthetic deposits."""

from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from conftest import prepare_deposits, prepare_witnesses


def main() -> None:
    if not Path("tests/check_workspace_market.py").is_file():
        raise SystemExit("Run from a combined checkout with the workspace browser tests.")
    scenario = import_module("check_workspace_market")
    with TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as fixtures:
        prepare_witnesses(fixtures)
        prepare_deposits(scenario.Market, fixtures)
        scenario.run(Path(tmp))


if __name__ == "__main__":
    main()
