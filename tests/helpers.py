import unittest
from pathlib import Path

from wib import cli, edi

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
ITEMS = edi.read_items(ROOT / "data" / "items.csv")


def x12val():
    """Import x12val from WIB_REPOS, or skip the test when the sibling repo is not there."""
    repos = cli.repos_dir()
    if not (repos / "x12-edi-validator").is_dir():
        raise unittest.SkipTest(f"x12-edi-validator not found under {repos}")
    return cli.load_x12val(repos)


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")
