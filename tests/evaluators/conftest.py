"""Shared evaluator fixtures."""

import textwrap
from pathlib import Path

import pytest


@pytest.fixture(name="rst_file")
def fixture_rst_file(*, tmp_path: Path) -> Path:
    """Fixture to create a temporary RST file with code blocks."""
    # Relied upon features:
    #
    # * Includes exactly one code block
    # * Contents of the code block match those in tests
    # * The code block is the last element in the file
    # * There is text outside the code block
    content = textwrap.dedent(
        text="""\
        Not in code block

        .. code-block:: python

           x = 2 + 2
           assert x == 4
        """
    )
    test_document = tmp_path / "test_document.example.rst"
    _ = test_document.write_text(data=content, encoding="utf-8")
    return test_document
