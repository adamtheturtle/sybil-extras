"""Tests that require a pseudo-terminal."""

import contextlib
import io
import sys
from pathlib import Path

import pytest
from sybil import Sybil
from sybil.parsers.rest.codeblock import CodeBlockParser

from sybil_extras.evaluators.shell_evaluator import ShellCommandEvaluator
from tests.evaluators.test_shell_evaluator import (
    ShellEvaluatorCases,
    make_temp_file_path,
)

requires_pty: pytest.MarkDecorator = pytest.mark.skipif(
    condition=sys.platform == "win32", reason="No pseudo-terminals on Windows."
)


@requires_pty
class TestPseudoTerminal(ShellEvaluatorCases):
    """Run the shared cases with a pseudo-terminal."""

    use_pty = True


@requires_pty
def test_pty_output_error(*, rst_file: Path) -> None:
    """Report a failed write to captured stdout."""
    evaluator = ShellCommandEvaluator(
        args=[sys.executable, "-c", "import sys; print(1, file=sys.stdout)"],
        temp_file_path_maker=make_temp_file_path,
        pad_file=False,
        write_to_file=False,
        use_pty=True,
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    (example,) = Sybil(parsers=[parser]).parse(path=rst_file).examples()
    with (
        rst_file.open() as read_only,
        contextlib.redirect_stdout(new_target=read_only),
        pytest.raises(expected_exception=io.UnsupportedOperation),
    ):
        example.evaluate()
    assert list(rst_file.parent.iterdir()) == [rst_file]


@requires_pty
def test_failed_launch_closes_terminal(*, rst_file: Path) -> None:
    """A missing executable leaves both terminal descriptors available."""
    evaluator = ShellCommandEvaluator(
        args=[str(object=rst_file.with_name(name="missing"))],
        temp_file_path_maker=make_temp_file_path,
        pad_file=False,
        write_to_file=False,
        use_pty=True,
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    (example,) = Sybil(parsers=[parser]).parse(path=rst_file).examples()
    with rst_file.open() as first, rst_file.open() as second:
        available = {first.fileno(), second.fileno()}

    with pytest.raises(expected_exception=FileNotFoundError):
        example.evaluate()

    with rst_file.open() as first, rst_file.open() as second:
        assert {first.fileno(), second.fileno()} == available
