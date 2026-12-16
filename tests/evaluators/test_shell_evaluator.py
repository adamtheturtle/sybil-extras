"""Tests for the ShellCommandEvaluator."""

import contextlib
import io
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path, PosixPath, WindowsPath
from typing import ClassVar

import charset_normalizer
import click
import pytest
from beartype import beartype
from click.testing import CliRunner
from sybil import Sybil
from sybil.example import Example
from sybil.parsers.markdown import (
    CodeBlockParser as SybilMarkdownCodeBlockParser,
)
from sybil.parsers.rest import DocTestParser
from sybil.parsers.rest.codeblock import CodeBlockParser

from sybil_extras.evaluators._example_source import example_source
from sybil_extras.evaluators.shell_evaluator import ShellCommandEvaluator
from sybil_extras.evaluators.shell_evaluator.result_transformer import (
    ResultTransformer,
)
from sybil_extras.evaluators.shell_evaluator.source_preparer import (
    SourcePreparer,
)
from sybil_extras.languages import (
    DJOT,
    MARKDOWN,
    MARKDOWN_IT,
    MDX,
    MYST,
    MYST_PARSER,
    NORG,
    RESTRUCTUREDTEXT,
    MarkupLanguage,
)
from sybil_extras.parsers.markdown_it.codeblock import (
    CodeBlockParser as MarkdownItCodeBlockParser,
)
from tests._typing import failed_command, is_object_list


@beartype
def make_temp_file_path(*, example: Example) -> Path:
    """Create a temporary file path for an example code block."""
    return Path(example.path).parent / f"temp_{uuid.uuid4().hex[:8]}.py"


def test_shell_evaluator_cannot_pad_doctest_payload(*, tmp_path: Path) -> None:
    """Shell padding requires line offsets from the parser."""
    source_file = tmp_path / "example.rst"
    source = textwrap.dedent(
        text="""\
        >>> 2 + 2
        4
        """,
    )
    _ = source_file.write_text(data=source, encoding="utf-8")
    document = Sybil(parsers=[DocTestParser()]).parse(path=source_file)
    document.push_evaluator(
        evaluator=ShellCommandEvaluator(
            args=[sys.executable],
            temp_file_path_maker=make_temp_file_path,
            pad_file=True,
            write_to_file=False,
            use_pty=False,
        ),
    )
    (example,) = document.examples()

    with pytest.raises(
        expected_exception=TypeError,
        match="Padding shell input requires a parsed line offset",
    ):
        example.evaluate()

    assert tuple(tmp_path.iterdir()) == (source_file,)


@pytest.mark.parametrize(argnames="timeout", argvalues=(None, 5.0))
def test_pipe_output_error(
    *,
    rst_file: Path,
    timeout: float | None,
) -> None:
    """Report a failed write to captured stderr."""
    evaluator = ShellCommandEvaluator(
        args=[sys.executable, "-c", "import sys; print(1, file=sys.stderr)"],
        temp_file_path_maker=make_temp_file_path,
        pad_file=False,
        write_to_file=False,
        use_pty=False,
        timeout=timeout,
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    (example,) = Sybil(parsers=[parser]).parse(path=rst_file).examples()
    with (
        rst_file.open() as read_only,
        contextlib.redirect_stderr(new_target=read_only),
        pytest.raises(expected_exception=io.UnsupportedOperation),
    ):
        example.evaluate()
    assert list(rst_file.parent.iterdir()) == [rst_file]


def test_deleted_temp_file_does_not_erase_code(*, tmp_path: Path) -> None:
    """A deleted formatter result raises and leaves the source
    unchanged.
    """
    original_content = "```python\nimportant = True\n```\n"
    source_file = tmp_path / "example.md"
    _ = source_file.write_text(data=original_content, encoding="utf-8")
    evaluator = ShellCommandEvaluator(
        args=[
            sys.executable,
            "-c",
            "import pathlib, sys; pathlib.Path(sys.argv[1]).unlink()",
        ],
        temp_file_path_maker=make_temp_file_path,
        pad_file=False,
        write_to_file=True,
        use_pty=False,
    )
    parser = SybilMarkdownCodeBlockParser(
        language="python",
        evaluator=evaluator,
    )
    document = Sybil(parsers=[parser]).parse(path=source_file)
    (example,) = document.examples()

    with pytest.raises(expected_exception=FileNotFoundError):
        example.evaluate()

    assert source_file.read_text(encoding="utf-8") == original_content


def _interrupted_write(
    self: Path,
    data: str,
    encoding: str | None = None,  # noqa: NOD001 - Path.write_text signature
    errors: str | None = None,  # noqa: NOD001 - Path.write_text signature
    newline: str | None = None,  # noqa: NOD001 - Path.write_text signature
) -> int:
    """Interrupt after the temporary file has been created."""
    del newline
    _ = self.write_bytes(
        data=data.encode(
            encoding="utf-8" if encoding is None else encoding,
            errors="strict" if errors is None else errors,
        )
    )
    raise KeyboardInterrupt


class InterruptingPosixPath(PosixPath):
    """A POSIX path whose writes are interrupted after creating the
    file.
    """

    write_text = _interrupted_write


class InterruptingWindowsPath(WindowsPath):
    """A Windows path whose writes are interrupted after creating the file."""

    write_text = _interrupted_write


def test_interrupted_temp_file_write(*, rst_file: Path) -> None:
    """An interrupted write removes the partially created temporary
    file.
    """

    def temporary_path(*, example: Example) -> Path:
        """Return a path that interrupts the temporary file write."""
        path = make_temp_file_path(example=example)
        path_classes: dict[type[Path], type[Path]] = {
            WindowsPath: InterruptingWindowsPath,
            PosixPath: InterruptingPosixPath,
        }
        return path_classes[type(path)](path)

    evaluator = ShellCommandEvaluator(
        args=[sys.executable],
        temp_file_path_maker=temporary_path,
        pad_file=False,
        write_to_file=False,
        use_pty=False,
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    document = Sybil(parsers=[parser]).parse(path=rst_file)
    (example,) = document.examples()

    with pytest.raises(expected_exception=KeyboardInterrupt):
        example.evaluate()

    assert list(rst_file.parent.iterdir()) == [rst_file]


@pytest.mark.parametrize(argnames="timeout", argvalues=(None, 10.0))
def test_no_file_left_behind_on_interruption(
    *,
    rst_file: Path,
    tmp_path: Path,
    timeout: float | None,
) -> None:
    """No file is left behind if the process is interrupted."""
    sleep_python_script_content = textwrap.dedent(
        text="""\
        import time

        time.sleep(0.5)
        """,
    )

    sleep_python_script = tmp_path / "sleep_comand.py"
    _ = sleep_python_script.write_text(
        data=sleep_python_script_content,
        encoding="utf-8",
    )

    run_shell_command_evaluator_script_content = textwrap.dedent(
        text=f"""\
        import sys
        import uuid
        from pathlib import PosixPath, Path

        from sybil import Sybil
        from sybil.example import Example
        from sybil.parsers.rest.codeblock import CodeBlockParser

        from sybil_extras.evaluators.shell_evaluator import (
            ShellCommandEvaluator,
        )


        def make_temp_file_path(*, example: Example) -> Path:
            unique_id = uuid.uuid4().hex[:8]
            return Path(example.path).parent / f"temp_{{unique_id}}.py"


        evaluator = ShellCommandEvaluator(
            args=[sys.executable, "{sleep_python_script.as_posix()}"],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=True,
            use_pty=False,
            timeout={timeout!r},
        )

        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=Path("{rst_file.as_posix()}"))
        (example,) = document.examples()
        example.evaluate()
        """,
    )

    evaluator_script = tmp_path / "evaluator_script.py"
    _ = evaluator_script.write_text(
        data=run_shell_command_evaluator_script_content,
        encoding="utf-8",
    )

    # Sanity check the script by checking that it can run fine.
    run_script_args = [sys.executable, str(object=evaluator_script)]
    # Run this interpreter against the script created in tmp_path above.
    _completed_process = subprocess.run(  # noqa: S603
        args=run_script_args,
        check=True,
    )

    # Run the same test-owned script so its process can receive SIGINT.
    with subprocess.Popen(  # noqa: S603
        args=run_script_args,
    ) as evaluator_process:
        time.sleep(0.1)
        os.kill(evaluator_process.pid, signal.SIGINT)
        _exit_code = evaluator_process.wait()

    assert set(rst_file.parent.glob(pattern="**/*")) == {
        rst_file,
        evaluator_script,
        sleep_python_script,
    }


def test_custom_on_modify_receives_unpadded_content(*, tmp_path: Path) -> None:
    """The modification callback does not receive line-number padding."""
    source_file = tmp_path / "example.md"
    _ = source_file.write_text(
        data="heading\n\n```python\nx=1\n```\n",
        encoding="utf-8",
    )
    formatter = tmp_path / "formatter.py"
    _ = formatter.write_text(
        data=textwrap.dedent(
            text="""\
            import pathlib
            import sys

            path = pathlib.Path(sys.argv[1])
            path.write_text(path.read_text().replace("x=1", "x = 1"))
            """
        ),
        encoding="utf-8",
    )
    modified_contents: list[str] = []

    def on_modify(*, example: Example, modified_example_content: str) -> None:
        """Capture the modified example content."""
        del example
        modified_contents.append(modified_example_content)

    evaluator = ShellCommandEvaluator(
        args=[sys.executable, formatter],
        temp_file_path_maker=make_temp_file_path,
        pad_file=True,
        write_to_file=True,
        use_pty=False,
        on_modify=on_modify,
    )
    parser = SybilMarkdownCodeBlockParser(
        language="python",
        evaluator=evaluator,
    )
    document = Sybil(parsers=[parser]).parse(path=source_file)
    (example,) = document.examples()

    example.evaluate()

    assert modified_contents == ["x = 1\n"]
    reparsed_document = Sybil(parsers=[parser]).parse(path=source_file)
    (reparsed_example,) = reparsed_document.examples()
    assert example_source(example=reparsed_example) == modified_contents[0]


@pytest.mark.parametrize(
    argnames="parser_cls",
    argvalues=(MarkdownItCodeBlockParser, SybilMarkdownCodeBlockParser),
    ids=(
        f"{MarkdownItCodeBlockParser.__module__}.{MarkdownItCodeBlockParser.__name__}",
        f"{SybilMarkdownCodeBlockParser.__module__}.{SybilMarkdownCodeBlockParser.__name__}",
    ),
)
def test_markdown_code_block_line_number(
    *,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    parser_cls: type[MarkdownItCodeBlockParser]
    | type[SybilMarkdownCodeBlockParser],
) -> None:
    """Line numbers in error output match the source file for Markdown.

    When a Python syntax error occurs in a Markdown code block, the
    reported line number should match the line number in the original
    Markdown file.

    For example, in this file:
        Line 1: Example
        Line 2: (empty)
        Line 3: ```python
        Line 4: syntax error here
        Line 5: ```

    The error on line 4 should be reported as being on line 4, not line 5.
    This is because the padding in the temporary file must correctly
    account for the opening fence line (```python) in Markdown files.
    """
    # Create a Markdown file with a Python syntax error on line 4.
    # Line 1: Example
    # Line 2: (empty)
    # Line 3: ```python
    # Line 4: syntax error here
    # Line 5: ```
    content = textwrap.dedent(
        text="""\
        Example

        ```python
        syntax error here
        ```
        """
    )
    test_file = tmp_path / "test.md"
    _ = test_file.write_text(data=content, encoding="utf-8")

    evaluator = ShellCommandEvaluator(
        args=[sys.executable, "-m", "py_compile"],
        temp_file_path_maker=make_temp_file_path,
        pad_file=True,
        write_to_file=False,
        use_pty=False,
    )

    parser = parser_cls(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])
    document = sybil.parse(path=test_file)
    (example,) = document.examples()

    with pytest.raises(expected_exception=subprocess.CalledProcessError):
        example.evaluate()

    captured = capsys.readouterr()
    # The error should report line 4, not line 5.
    # The syntax error is on line 4 of the original file.
    assert "line 4" in captured.err, (
        f"stderr contains 'line 5' instead of 'line 4': {captured.err}"
    )


def test_custom_source_preparer(
    *,
    rst_file: Path,
    tmp_path: Path,
) -> None:
    """A custom SourcePreparer can transform content before the
    command.
    """
    captured_file = tmp_path / "captured.txt"

    @beartype
    class UpperSourcePreparer:
        """Return the source of the example in uppercase."""

        def __call__(self, *, example: Example) -> str:
            """Return source in uppercase."""
            return example_source(example=example).upper()

    assert isinstance(UpperSourcePreparer(), SourcePreparer)

    # $1 is the temp file (args are: sh -c script _ <temp_file>)
    sh_function = f'cp "$1" "{captured_file.as_posix()}"'

    evaluator = ShellCommandEvaluator(
        args=["sh", "-c", sh_function, "_"],
        temp_file_path_maker=make_temp_file_path,
        pad_file=False,
        write_to_file=False,
        use_pty=False,
        source_preparer=UpperSourcePreparer(),
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])

    document = sybil.parse(path=rst_file)
    (example,) = document.examples()
    example.evaluate()

    written = captured_file.read_text(encoding="utf-8")
    expected = "X = 2 + 2\nASSERT X == 4\n"
    assert written == expected


def test_custom_result_transformer(
    *,
    tmp_path: Path,
) -> None:
    """A custom ResultTransformer can rewrite content before write-
    back.
    """
    content = textwrap.dedent(
        text="""\
        Not in code block

        .. code-block:: python

           x = 1
        """
    )
    source_file = tmp_path / "source.rst"
    _ = source_file.write_text(data=content, encoding="utf-8")

    @beartype
    class SuffixResultTransformer:
        """Append a comment to the result."""

        def __call__(self, *, content: str, example: Example) -> str:
            """Append a comment."""
            del example
            return content.rstrip("\n") + "  # transformed\n"

    assert isinstance(SuffixResultTransformer(), ResultTransformer)

    evaluator = ShellCommandEvaluator(
        args=["true"],
        temp_file_path_maker=make_temp_file_path,
        pad_file=False,
        write_to_file=True,
        use_pty=False,
        result_transformer=SuffixResultTransformer(),
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])

    document = sybil.parse(path=source_file)
    (example,) = document.examples()
    example.evaluate()

    expected = textwrap.dedent(
        text="""\
        Not in code block

        .. code-block:: python

           x = 1  # transformed
        """
    )
    assert source_file.read_text(encoding="utf-8") == expected


def test_no_write_leaves_file_unchanged(
    *,
    rst_file: Path,
) -> None:
    """With write_to_file=False the source file is left untouched."""
    evaluator = ShellCommandEvaluator(
        args=["true"],
        temp_file_path_maker=make_temp_file_path,
        pad_file=False,
        write_to_file=False,
        use_pty=False,
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])
    document = sybil.parse(path=rst_file)
    (example,) = document.examples()
    # Should run without error and leave the file unchanged
    original = rst_file.read_text(encoding="utf-8")
    example.evaluate()
    assert rst_file.read_text(encoding="utf-8") == original


def test_windows_rejects_pseudo_terminal(*, rst_file: Path) -> None:
    """Requesting a pseudo-terminal on Windows fails before execution."""
    evaluator = ShellCommandEvaluator(
        args=[sys.executable],
        temp_file_path_maker=make_temp_file_path,
        pad_file=False,
        write_to_file=False,
        use_pty=True,
        system_name=lambda: "Windows",
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    document = Sybil(parsers=[parser]).parse(path=rst_file)
    (example,) = document.examples()

    with pytest.raises(
        expected_exception=ValueError,
        match=r"^Pseudo-terminal not supported on Windows\.$",
    ):
        example.evaluate()


@pytest.mark.parametrize(
    argnames="timeout",
    argvalues=(-1.0, float("inf"), float("nan")),
)
def test_invalid_timeout(*, timeout: float) -> None:
    """Reject negative and non-finite deadlines."""
    with pytest.raises(expected_exception=ValueError, match="Timeout must"):
        _ = ShellCommandEvaluator(
            args=[sys.executable],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=False,
            timeout=timeout,
        )


class ShellFileCases:
    """Check temporary files, padding and writes for each shell transport."""

    use_pty: ClassVar[bool]

    def test_file_is_passed(
        self,
        *,
        rst_file: Path,
        tmp_path: Path,
    ) -> None:
        """A file with the code block content is passed to the command.

        The file is created with a trailing newline.
        """
        sh_function = """
        cp "$2" "$1"
        """

        file_path = tmp_path / "file.txt"
        evaluator = ShellCommandEvaluator(
            args=["sh", "-c", sh_function, "_", file_path],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        expected_content = "x = 2 + 2\nassert x == 4\n"
        assert file_path.read_text(encoding="utf-8") == expected_content

    def test_file_path(
        self,
        *,
        rst_file: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """
        The given file path is random and absolute, in the same directory as
        the source file, and is different for each evaluation.
        """
        evaluator = ShellCommandEvaluator(
            args=["echo"],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        output = capsys.readouterr().out
        stripped_output = output.strip()
        assert bool(stripped_output)
        given_file_path = Path(stripped_output)
        assert given_file_path.parent == rst_file.parent
        assert given_file_path.is_absolute()
        assert not given_file_path.exists()
        assert given_file_path.name.startswith("temp_")
        example.evaluate()
        output = capsys.readouterr().out
        new_given_file_path = Path(output.strip())
        assert new_given_file_path != given_file_path

    def test_temp_file_path_maker(
        self,
        *,
        rst_file: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A custom filename generator is used when provided."""
        custom_filename = "my_custom_temp_file.py"

        def custom_generator(*, example: Example) -> Path:
            """Generate a custom temporary file path."""
            return Path(example.path).parent / custom_filename

        evaluator = ShellCommandEvaluator(
            args=["echo"],
            pad_file=False,
            write_to_file=False,
            temp_file_path_maker=custom_generator,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        output = capsys.readouterr().out
        stripped_output = output.strip()
        assert bool(stripped_output)
        given_file_path = Path(stripped_output)
        assert given_file_path.name == custom_filename

    def test_pad(
        self,
        *,
        rst_file: Path,
        tmp_path: Path,
    ) -> None:
        """If pad is True, the file content is padded.

        This test relies heavily on the exact formatting of the
        `rst_file` example.
        """
        sh_function = """
        cp "$2" "$1"
        """

        file_path = tmp_path / "file.txt"
        evaluator = ShellCommandEvaluator(
            args=["sh", "-c", sh_function, "_", file_path],
            temp_file_path_maker=make_temp_file_path,
            pad_file=True,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        given_file_content = file_path.read_text(encoding="utf-8")
        expected_content = textwrap.dedent(
            text="""\




            x = 2 + 2
            assert x == 4
            """,
        )
        assert given_file_content == expected_content

    @pytest.mark.parametrize(argnames="write_to_file", argvalues=(True, False))
    def test_write_to_file_new_content_trailing_newlines(
        self,
        *,
        tmp_path: Path,
        write_to_file: bool,
        markup_language: MarkupLanguage,
    ) -> None:
        """Changes are written to the original file iff `write_to_file` is
        True.

        If the content has trailing newlines, those are included in code
        block types that allow them.
        """
        markdown_content = textwrap.dedent(
            text="""\
            Not in code block

            ```python
            x = 2 + 2
            assert x == 4
            ```
            """
        )
        myst_content = textwrap.dedent(
            text="""\
            Not in code block

            ```{code} python
            x = 2 + 2
            assert x == 4
            ```
            """
        )
        norg_content = textwrap.dedent(
            text="""\
            Not in code block

            @code python
            x = 2 + 2
            assert x == 4
            @end
            """
        )
        rst_original_content = textwrap.dedent(
            text="""\
            Not in code block

            .. code-block:: python

               x = 2 + 2
               assert x == 4
            """
        )
        original_content = {
            RESTRUCTUREDTEXT: rst_original_content,
            MARKDOWN: markdown_content,
            MARKDOWN_IT: markdown_content,
            MDX: markdown_content,
            DJOT: markdown_content,
            NORG: norg_content,
            MYST: myst_content,
            MYST_PARSER: markdown_content,
        }[markup_language]
        source_file = tmp_path / "source_file.txt"
        _ = source_file.write_text(data=original_content, encoding="utf-8")
        file_with_new_content = tmp_path / "new_file.txt"
        # Add multiple newlines to show that they are not included in the file.
        # No code block in reSructuredText ends with multiple newlines.
        new_content = "foobar\n\n"
        _ = file_with_new_content.write_text(
            data=new_content, encoding="utf-8"
        )
        evaluator = ShellCommandEvaluator(
            args=["cp", file_with_new_content],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=write_to_file,
            use_pty=self.use_pty,
        )
        parser = markup_language.code_block_parser_cls(
            language="python",
            evaluator=evaluator,
        )
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=source_file)
        (example,) = document.examples()
        example.evaluate()
        source_file_content = source_file.read_text(encoding="utf-8")

        markdown_expected = textwrap.dedent(
            text="""\
            Not in code block

            ```python
            foobar

            ```
            """
        )
        myst_expected = textwrap.dedent(
            text="""\
            Not in code block

            ```{code} python
            foobar

            ```
            """
        )
        norg_expected = textwrap.dedent(
            text="""\
            Not in code block

            @code python
            foobar

            @end
            """
        )
        # There is no code block in reStructuredText that ends with multiple
        # newlines.
        rst_expected = textwrap.dedent(
            text="""\
            Not in code block

            .. code-block:: python

               foobar
            """
        )
        expected_content = {
            RESTRUCTUREDTEXT: rst_expected,
            MARKDOWN: markdown_expected,
            MARKDOWN_IT: markdown_expected,
            MDX: markdown_expected,
            DJOT: markdown_expected,
            NORG: norg_expected,
            MYST: myst_expected,
            MYST_PARSER: markdown_expected,
        }[markup_language]
        if write_to_file:
            assert source_file_content == expected_content
        else:
            assert source_file_content == original_content

    @pytest.mark.parametrize(argnames="write_to_file", argvalues=(True, False))
    def test_write_to_file_new_content_no_trailing_newlines(
        self,
        *,
        tmp_path: Path,
        write_to_file: bool,
        markup_language: MarkupLanguage,
    ) -> None:
        """Changes are written to the original file iff `write_to_file` is
        True.

        If the content has no trailing newlines, the new code block is still
        valid.
        """
        markdown_content = textwrap.dedent(
            text="""\
            Not in code block

            ```python
            x = 2 + 2
            assert x == 4
            ```
            """
        )
        myst_content = textwrap.dedent(
            text="""\
            Not in code block

            ```{code} python
            x = 2 + 2
            assert x == 4
            ```
            """
        )
        norg_content = textwrap.dedent(
            text="""\
            Not in code block

            @code python
            x = 2 + 2
            assert x == 4
            @end
            """
        )
        rst_original_content = textwrap.dedent(
            text="""\
            Not in code block

            .. code-block:: python

               x = 2 + 2
               assert x == 4
            """
        )
        original_content = {
            RESTRUCTUREDTEXT: rst_original_content,
            MARKDOWN: markdown_content,
            MARKDOWN_IT: markdown_content,
            MDX: markdown_content,
            DJOT: markdown_content,
            NORG: norg_content,
            MYST: myst_content,
            MYST_PARSER: markdown_content,
        }[markup_language]
        source_file = tmp_path / "source_file.txt"
        _ = source_file.write_text(data=original_content, encoding="utf-8")
        file_with_new_content = tmp_path / "new_file.txt"
        new_content = "foobar"
        _ = file_with_new_content.write_text(
            data=new_content, encoding="utf-8"
        )
        evaluator = ShellCommandEvaluator(
            args=["cp", file_with_new_content],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=write_to_file,
            use_pty=self.use_pty,
        )
        parser = markup_language.code_block_parser_cls(
            language="python",
            evaluator=evaluator,
        )
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=source_file)
        (example,) = document.examples()
        example.evaluate()
        source_file_content = source_file.read_text(encoding="utf-8")

        markdown_expected = textwrap.dedent(
            text="""\
            Not in code block

            ```python
            foobar
            ```
            """
        )
        myst_expected = textwrap.dedent(
            text="""\
            Not in code block

            ```{code} python
            foobar
            ```
            """
        )
        norg_expected = textwrap.dedent(
            text="""\
            Not in code block

            @code python
            foobar
            @end
            """
        )
        # There is no code block in reStructuredText that ends with multiple
        # newlines.
        rst_expected = textwrap.dedent(
            text="""\
            Not in code block

            .. code-block:: python

               foobar
            """
        )
        expected_content = {
            RESTRUCTUREDTEXT: rst_expected,
            MARKDOWN: markdown_expected,
            MARKDOWN_IT: markdown_expected,
            MDX: markdown_expected,
            DJOT: markdown_expected,
            NORG: norg_expected,
            MYST: myst_expected,
            MYST_PARSER: markdown_expected,
        }[markup_language]
        if write_to_file:
            assert source_file_content == expected_content
        else:
            assert source_file_content == original_content

    def test_pad_and_write(
        self,
        *,
        rst_file: Path,
    ) -> None:
        """
        Changes are written to the original file without the added
        padding.
        """
        original_content = rst_file.read_text(encoding="utf-8")
        _ = rst_file.write_text(data=original_content, encoding="utf-8")
        evaluator = ShellCommandEvaluator(
            args=["true"],
            temp_file_path_maker=make_temp_file_path,
            pad_file=True,
            write_to_file=True,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        rst_file_content = rst_file.read_text(encoding="utf-8")
        assert rst_file_content == original_content


class ShellEvaluatorCases(ShellFileCases):
    """Exercise the same shell behavior through pipes and pseudo-terminals."""

    @pytest.mark.parametrize(argnames="timeout", argvalues=(None, 5.0))
    def test_error(self, *, rst_file: Path, timeout: float | None) -> None:
        """
        A ``subprocess.CalledProcessError`` is raised if the command
        fails.
        """
        args = ["sh", "-c", "exit 1"]
        evaluator = ShellCommandEvaluator(
            args=args,
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
            timeout=timeout,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()

        with pytest.raises(
            expected_exception=subprocess.CalledProcessError
        ) as exc:
            example.evaluate()

        assert exc.value.returncode == 1
        # The last element is the path to the temporary file.
        command = failed_command(error=exc.value)
        assert is_object_list(command)
        assert command[:-1] == args

    def test_output_shown(
        self,
        *,
        rst_file: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Output is shown."""
        evaluator = ShellCommandEvaluator(
            args=[
                "sh",
                "-c",
                "echo 'Hello, Sybil!' && echo >&2 'Hello Stderr!'",
            ],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        outerr = capsys.readouterr()
        expected_output = "Hello, Sybil!\n"
        expected_stderr = "Hello Stderr!\n"
        if self.use_pty:
            expected_output = "Hello, Sybil!\r\nHello Stderr!\r\n"
            expected_stderr = ""

        assert outerr.out == expected_output
        assert outerr.err == expected_stderr

    def test_command_reading_stdin_receives_eof(
        self,
        *,
        rst_file: Path,
    ) -> None:
        """Commands reading standard input receive EOF instead of hanging."""
        evaluator = ShellCommandEvaluator(
            args=[sys.executable, "-c", "import sys; sys.stdin.read()"],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])
        document = sybil.parse(path=rst_file)
        (example,) = document.examples()

        example.evaluate()

    def test_rm(
        self,
        *,
        rst_file: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Output is shown."""
        evaluator = ShellCommandEvaluator(
            args=["rm"],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        outerr = capsys.readouterr()
        assert outerr.out == ""
        assert outerr.err == ""

    def test_pass_env(
        self,
        *,
        rst_file: Path,
        tmp_path: Path,
    ) -> None:
        """It is possible to pass environment variables to the command."""
        new_file = tmp_path / "new_file.txt"
        evaluator = ShellCommandEvaluator(
            args=[
                "sh",
                "-c",
                f"echo Hello, $ENV_KEY! > {new_file.as_posix()}; exit 0",
            ],
            temp_file_path_maker=make_temp_file_path,
            env={"ENV_KEY": "ENV_VALUE"},
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        new_file_content = new_file.read_text(encoding="utf-8")
        assert new_file_content == "Hello, ENV_VALUE!\n"

    def test_global_env(
        self,
        *,
        rst_file: Path,
        tmp_path: Path,
    ) -> None:
        """Global environment variables are sent to the command by default."""
        env_key = "ENV_KEY"
        os.environ[env_key] = "ENV_VALUE"
        new_file = tmp_path / "new_file.txt"
        evaluator = ShellCommandEvaluator(
            args=[
                "sh",
                "-c",
                f"echo Hello, ${env_key}! > {new_file.as_posix()}; exit 0",
            ],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        del os.environ[env_key]
        new_file_content = new_file.read_text(encoding="utf-8")
        assert new_file_content == "Hello, ENV_VALUE!\n"

    @pytest.mark.parametrize(argnames="timeout", argvalues=(None, 5.0))
    def test_non_utf8_output(
        self,
        *,
        rst_file: Path,
        capsysbinary: pytest.CaptureFixture[bytes],
        timeout: float | None,
    ) -> None:
        """Non-UTF-8 bytes reach the expected streams without a newline."""
        evaluator = ShellCommandEvaluator(
            args=[
                sys.executable,
                "-c",
                r"import os; os.write(1, b'\xff'); os.write(2, b'\xfe')",
            ],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
            timeout=timeout,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        output = capsysbinary.readouterr()
        assert output.out == (b"\xff\xfe" if self.use_pty else b"\xff")
        assert output.err == (b"" if self.use_pty else b"\xfe")

    @pytest.mark.parametrize(
        argnames="source_newline", argvalues=("\n", "\r\n")
    )
    def test_newline_system(
        self,
        *,
        rst_file: Path,
        tmp_path: Path,
        source_newline: str,
    ) -> None:
        """The system line endings are used by default."""
        rst_file_contents = rst_file.read_text(encoding="utf-8")
        _ = rst_file.write_text(data=rst_file_contents, newline=source_newline)
        sh_function = """
        cp "$2" "$1"
        """

        file_path = tmp_path / "file.txt"
        evaluator = ShellCommandEvaluator(
            args=["sh", "-c", sh_function, "_", file_path],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        content_bytes = file_path.read_bytes()
        includes_crlf = b"\r\n" in content_bytes
        default_is_crlf = os.linesep == "\r\n"
        assert includes_crlf == default_is_crlf

    @pytest.mark.parametrize(
        argnames="source_newline", argvalues=("\n", "\r\n")
    )
    @pytest.mark.parametrize(
        argnames=("given_newline", "expect_crlf"),
        argvalues=(
            ("\n", False),
            ("\r\n", True),
        ),
    )
    def test_newline_given(
        self,
        *,
        rst_file: Path,
        tmp_path: Path,
        source_newline: str,
        given_newline: str,
        expect_crlf: bool,
    ) -> None:
        """The given line ending option is used."""
        rst_file_contents = rst_file.read_text(encoding="utf-8")
        _ = rst_file.write_text(data=rst_file_contents, newline=source_newline)
        sh_function = """
        cp "$2" "$1"
        """

        file_path = tmp_path / "file.txt"
        evaluator = ShellCommandEvaluator(
            args=["sh", "-c", sh_function, "_", file_path],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            newline=given_newline,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()
        content_bytes = file_path.read_bytes()
        includes_crlf = b"\r\n" in content_bytes
        includes_lf = b"\n" in content_bytes
        assert includes_crlf == expect_crlf
        assert includes_lf

    def test_bad_command_error(
        self,
        *,
        rst_file: Path,
    ) -> None:
        """
        A ``subprocess.CalledProcessError`` is raised if the command is
        invalid.
        """
        args = ["sh", "--unknownoption"]
        evaluator = ShellCommandEvaluator(
            args=args,
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=False,
            use_pty=self.use_pty,
        )
        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()

        with pytest.raises(
            expected_exception=subprocess.CalledProcessError
        ) as exc:
            example.evaluate()

        expected_returncode = 2
        assert exc.value.returncode == expected_returncode
        # The last element is the path to the temporary file.
        command = failed_command(error=exc.value)
        assert is_object_list(command)
        assert command[:-1] == args

    def test_click_runner(
        self,
        *,
        rst_file: Path,
    ) -> None:
        """The click runner can pick up the command output."""

        @click.command()
        def _main() -> None:
            """Click command to run a shell command."""
            evaluator = ShellCommandEvaluator(
                args=[
                    "sh",
                    "-c",
                    "echo 'Hello, Sybil!' && echo >&2 'Hello Stderr!'",
                ],
                temp_file_path_maker=make_temp_file_path,
                pad_file=False,
                write_to_file=False,
                use_pty=self.use_pty,
            )
            parser = CodeBlockParser(language="python", evaluator=evaluator)
            sybil = Sybil(parsers=[parser])

            document = sybil.parse(path=rst_file)
            (example,) = document.examples()
            example.evaluate()

        runner = CliRunner()
        result = runner.invoke(cli=_main)
        assert result.exit_code == 0, (result.stdout, result.stderr)
        expected_output = "Hello, Sybil!\n"
        expected_stderr = "Hello Stderr!\n"
        if self.use_pty:
            expected_output = "Hello, Sybil!\nHello Stderr!\n"
            expected_stderr = ""

        assert result.stdout == expected_output
        assert result.stderr == expected_stderr

    @pytest.mark.parametrize(
        argnames="encoding",
        argvalues=("utf_8", "utf_16"),
    )
    def test_encoding(
        self,
        *,
        tmp_path: Path,
        rst_file: Path,
        encoding: str,
    ) -> None:
        """The given encoding is used."""
        sh_function = """
        cp "$2" "$1"
        """

        file_path = tmp_path / "file.txt"
        content = textwrap.dedent(
            text="""\
            Not in code block

            .. code-block:: python

               😀
            """
        )
        _ = rst_file.write_text(data=content, encoding=encoding)
        evaluator = ShellCommandEvaluator(
            args=["sh", "-c", sh_function, "_", file_path],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=True,
            use_pty=self.use_pty,
            encoding=encoding,
        )

        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser], encoding=encoding)

        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()

        normalizer_guesses = charset_normalizer.from_bytes(
            sequences=file_path.read_bytes(),
        )
        best_guess = normalizer_guesses.best()
        assert best_guess is not None
        assert best_guess.encoding == encoding

    def test_custom_on_modify_no_modification(
        self,
        *,
        rst_file: Path,
    ) -> None:
        """
        The custom `on_modify` function is not called when there is a
        modification.
        """

        def on_modify(
            *, example: Example, modified_example_content: str
        ) -> None:
            """Raise an error if this function is called."""
            del example
            del modified_example_content
            msg = "This should not be called."
            raise ValueError(msg)

        evaluator = ShellCommandEvaluator(
            args=["true"],
            temp_file_path_maker=make_temp_file_path,
            pad_file=True,
            write_to_file=True,
            use_pty=self.use_pty,
            on_modify=on_modify,
        )

        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])
        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        # The file is unchanged, so on_modify should never run.
        example.evaluate()

        # Call the function directly to ensure it raises an error, and for
        # coverage.
        with pytest.raises(
            expected_exception=ValueError,
            match=r"This should not be called\.",
        ):
            on_modify(example=example, modified_example_content="")

    def test_custom_on_modify_with_modification(
        self,
        *,
        rst_file: Path,
        tmp_path: Path,
    ) -> None:
        """
        The custom `on_modify` function is called when there is a
        modification.
        """

        def on_modify(
            *, example: Example, modified_example_content: str
        ) -> None:
            """Check that the given content is as expected."""
            assert modified_example_content == "foobar"
            assert example.path == str(object=rst_file)

        file_with_new_content = tmp_path / "new_file.txt"
        new_content = "foobar"
        _ = file_with_new_content.write_text(
            data=new_content, encoding="utf-8"
        )
        evaluator = ShellCommandEvaluator(
            args=["cp", file_with_new_content],
            temp_file_path_maker=make_temp_file_path,
            pad_file=False,
            write_to_file=True,
            use_pty=self.use_pty,
            on_modify=on_modify,
        )

        parser = CodeBlockParser(language="python", evaluator=evaluator)
        sybil = Sybil(parsers=[parser])
        document = sybil.parse(path=rst_file)
        (example,) = document.examples()
        example.evaluate()

    @pytest.mark.parametrize(
        argnames="scenario",
        argvalues=("sleeping", "child", "orphaned", "closed_streams"),
    )
    def test_timeout_cleans_up(
        self,
        *,
        rst_file: Path,
        scenario: str,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """A deadline covers both the process and inherited output streams."""
        timeout = 2
        original = rst_file.read_bytes()
        script = rst_file.with_suffix(suffix=".py")
        _ = script.write_text(
            data=textwrap.dedent(
                text="""\
                import os
                import socket
                import subprocess
                import sys
                import time
                from pathlib import Path

                scenario, port, temp_file = sys.argv[1:]
                Path(temp_file).write_text("changed", encoding="utf-8")
                if scenario in ("child", "orphaned"):
                    subprocess.Popen([
                        sys.executable, __file__, "worker", port, temp_file,
                    ])
                    if scenario == "orphaned":
                        sys.exit(0)
                else:
                    # Keep the connection open until this process is stopped.
                    address = ("127.0.0.1", int(port))
                    connection = socket.create_connection(address)
                    print("started", flush=True)
                    if scenario == "closed_streams":
                        os.close(1)
                        os.close(2)
                time.sleep(15)
                """,
            ),
            encoding="utf-8",
        )
        with socket.create_server(address=("127.0.0.1", 0)) as listener:
            listener.settimeout(timeout)
            port: object = listener.getsockname()[1]
            args = [
                sys.executable,
                str(object=script),
                scenario,
                str(object=port),
            ]
            evaluator = ShellCommandEvaluator(
                args=args,
                temp_file_path_maker=make_temp_file_path,
                pad_file=False,
                write_to_file=True,
                use_pty=self.use_pty,
                timeout=timeout,
            )
            parser = CodeBlockParser(language="python", evaluator=evaluator)
            document = Sybil(parsers=[parser]).parse(path=rst_file)
            (example,) = document.examples()

            with pytest.raises(
                expected_exception=subprocess.TimeoutExpired
            ) as error:
                example.evaluate()

            # EOF proves the sleeping process stopped despite closed streams.
            with listener.accept()[0] as connection:
                connection.settimeout(timeout)
                # Windows can report a reset when the worker is killed.
                with contextlib.suppress(ConnectionResetError):
                    assert connection.recv(1) == b""

        command = failed_command(error=error.value)
        assert is_object_list(command)
        assert command[:-1] == args
        assert error.value.timeout == timeout
        assert capsys.readouterr().out.strip() == "started"
        assert set(rst_file.parent.iterdir()) == {rst_file, script}
        assert rst_file.read_bytes() == original


class TestPipes(ShellEvaluatorCases):
    """Run the shared cases using pipes."""

    use_pty = False
