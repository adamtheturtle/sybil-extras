"""Setup for pytest."""

from collections.abc import Callable
from doctest import ELLIPSIS
from pathlib import Path

import pytest
from sybil import Sybil
from sybil.integration.pytest import pytest_integration as _pytest_integration
from sybil.parsers import markdown
from sybil.parsers import rest

sybil: Sybil = Sybil(
    parsers=[
        rest.ClearNamespaceParser(),
        rest.DocTestParser(optionflags=ELLIPSIS),
        rest.PythonCodeBlockParser(),
    ],
    patterns=["*.rst", "*.py"],
)

markdown_readme: Sybil = Sybil(
    parsers=[markdown.PythonCodeBlockParser()],
    patterns=["README.md"],
)

pytest_collect_file: Callable[[Path, pytest.Collector], pytest.File | None] = (
    _pytest_integration(sybil, markdown_readme)
)
