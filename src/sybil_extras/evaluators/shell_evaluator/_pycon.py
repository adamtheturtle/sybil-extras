"""Internal pycon conversion utilities.

This module handles conversion between pycon format (interactive Python
sessions with ``>>>`` and ``...`` prompts) and plain Python source code,
preserving output lines during round-trips.
"""

import ast
from dataclasses import dataclass

from beartype import beartype

from sybil_extras.evaluators.shell_evaluator.exceptions import (
    InvalidPyconError,
    PyconOutputMismatchError,
)


@beartype
def pycon_to_python(*, pycon_text: str) -> str:
    """Extract Python input lines from pycon content.

    Strip ``>>> `` and ``... `` prefixes from input lines.
    Discard output lines (lines that do not start with a prompt).

    Args:
        pycon_text: The content of a pycon code block, including ``>>>``
            and ``...`` prompt prefixes and any output lines.

    Returns:
        The extracted Python source code with prompts removed.

    Raises:
        InvalidPyconError: If lines appear before the first prompt.
    """
    lines: list[str] = []
    seen_prompt = False
    for line in pycon_text.splitlines(keepends=True):
        stripped = line.rstrip("\n\r")
        is_prompt_line = stripped in {">>>", "..."} or line.startswith(
            (">>> ", "... ")
        )
        if not seen_prompt:
            if is_prompt_line:
                seen_prompt = True
            else:
                msg = (
                    f"Invalid pycon: line {stripped!r} "
                    "appears before the first >>> prompt"
                )
                raise InvalidPyconError(msg)
        if stripped == ">>>":
            lines.append("\n")
        elif line.startswith(">>> "):
            lines.append(line[4:])
        elif stripped == "...":
            lines.append("\n")
        elif line.startswith("... "):
            lines.append(line[4:])
        # Output lines are discarded.
    return "".join(lines)


@beartype
@dataclass(frozen=True, kw_only=True)
class _PyconChunk:
    """A parsed pycon interaction chunk."""

    output_lines: list[str]
    python_text: str


@beartype
@dataclass(frozen=True, kw_only=True)
class _PyconTranscript:
    """A parsed pycon transcript."""

    chunks: list[_PyconChunk]

    @classmethod
    def from_text(cls, *, pycon_text: str) -> "_PyconTranscript":
        """Parse pycon content into transcript chunks.

        Each chunk represents one interactive statement and its output
        lines (as-is, no prompt).

        Args:
            pycon_text: The content of a pycon code block.

        Returns:
            A parsed transcript.
        """
        chunks: list[_PyconChunk] = []
        current_output: list[str] = []
        current_input: list[str] = []
        seen_prompt = False

        for line in pycon_text.splitlines(keepends=True):
            stripped = line.rstrip("\n\r")
            if stripped == ">>>" or line.startswith(">>> "):
                if seen_prompt:
                    chunks.append(
                        _PyconChunk(
                            output_lines=current_output,
                            python_text=pycon_to_python(
                                pycon_text="".join(current_input),
                            ),
                        )
                    )
                    current_output = []
                    current_input = []
                seen_prompt = True
                current_input.append(line)
            elif stripped == "..." or line.startswith("... "):
                current_input.append(line)
            else:
                current_output.append(line)

        chunks.append(
            _PyconChunk(
                output_lines=current_output,
                python_text=pycon_to_python(
                    pycon_text="".join(current_input),
                ),
            )
        )

        return cls(chunks=chunks)


@beartype
def _with_pycon_prompt(*, prompt: str, line: str) -> str:
    """Prefix a line with a pycon prompt, preserving bare prompts."""
    if line in {"", "\n", "\r\n"}:
        return prompt + line
    return f"{prompt} {line}"


@beartype
def _continuation_line_indices(*, tree: ast.Module) -> set[int]:
    """Return zero-based indices of continuation lines in multi-line
    statements.
    """
    continuation_lines: set[int] = set()
    for stmt in tree.body:
        start = stmt.lineno - 1
        if isinstance(
            stmt,
            (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
        ) and bool(stmt.decorator_list):
            start = stmt.decorator_list[0].lineno - 1
        end = stmt.end_lineno if stmt.end_lineno is not None else stmt.lineno
        for line_idx in range(start + 1, end):
            continuation_lines.add(line_idx)
    return continuation_lines


@beartype
def _python_lines_to_pycon_groups(
    *,
    python_lines: list[str],
    continuation_lines: set[int],
) -> list[list[str]]:
    """Build pycon prompt groups from Python lines."""
    groups: list[list[str]] = []
    for i, line in enumerate(iterable=python_lines):
        if i in continuation_lines:
            groups[-1].append(_with_pycon_prompt(prompt="...", line=line))
        elif (
            len(groups) > 0
            and line.strip("\r\n") == ""
            and groups[-1][-1].startswith("... ")
        ):
            # Preserve the trailing bare ``...`` prompt used to terminate a
            # block in interactive sessions.
            groups[-1].append(_with_pycon_prompt(prompt="...", line=line))
        else:
            groups.append([_with_pycon_prompt(prompt=">>>", line=line)])
    return groups


@beartype
def _is_separator_group(*, group: list[str]) -> bool:
    """Return True if the group contains only bare prompts (no code)."""
    return all(line.rstrip("\n\r") in {">>>", "..."} for line in group)


@beartype
def _ast_equivalent(*, first: str, second: str) -> bool:
    """Return True if two Python snippets are equivalent.

    Equivalence is determined by comparing the abstract syntax trees, so
    pure reformatting (such as ``1+1`` and ``1 + 1``) is treated as
    equivalent while meaning-changing rewrites (such as ``1 + 1`` and
    ``1 + 2``) are not.  If either snippet cannot be parsed, fall back to
    comparing the text exactly.
    """
    try:
        first_tree = ast.parse(source=first)
        second_tree = ast.parse(source=second)
    except SyntaxError:
        return first == second
    return ast.dump(node=first_tree) == ast.dump(node=second_tree)


@beartype
def _require_preservable_output(
    *,
    groups: list[list[str]],
    chunks: list[_PyconChunk],
) -> None:
    """Ensure each reformatted group can keep its chunk's recorded output.

    For a 1:1 group-to-chunk mapping, a group's output may only be
    preserved when the reformatted statement is still equivalent to the
    original.  When a chunk with recorded output maps to a group whose
    meaning changed, raise rather than reattach stale output.

    Args:
        groups: Reformatted source grouped by original statement.
        chunks: Original statements with their recorded output.

    Raises:
        PyconOutputMismatchError: If a reformatted statement changed the
            meaning of an original chunk that has recorded output.
    """
    for group, chunk in zip(groups, chunks, strict=True):
        if not bool(chunk.output_lines):
            continue
        reformatted = pycon_to_python(pycon_text="".join(group))
        if not _ast_equivalent(first=reformatted, second=chunk.python_text):
            msg = (
                "The command changed the meaning of a pycon statement "
                f"(from {chunk.python_text!r} to {reformatted!r}), so its "
                "recorded output can no longer be safely preserved. Update "
                "the pycon transcript manually to reflect the new output."
            )
            raise PyconOutputMismatchError(msg)


@beartype
def _render_pycon_from_python(
    *,
    python_text: str,
    original_transcript: _PyconTranscript,
) -> str:
    """Render Python source back to pycon using an original transcript."""
    original_chunks = original_transcript.chunks

    try:
        tree = ast.parse(source=python_text)
    except SyntaxError:
        # Fallback: prefix every line with >>>
        return "".join(
            _with_pycon_prompt(prompt=">>>", line=line)
            for line in python_text.splitlines(keepends=True)
        )

    python_lines = python_text.splitlines(keepends=True)

    # Build groups: each group is a ``>>>`` line followed by zero or more
    # ``...`` continuation lines.
    continuation_lines = _continuation_line_indices(tree=tree)
    groups = _python_lines_to_pycon_groups(
        python_lines=python_lines,
        continuation_lines=continuation_lines,
    )

    # Check if output can be preserved.  When the group count matches the
    # chunk count directly, use a simple 1:1 mapping.  Otherwise, ignore
    # separator groups (bare ``>>>`` blank lines added by formatters) and
    # check if the *substantive* groups match the original chunks.
    chunk_for_group: list[int | None]
    if len(groups) == len(original_chunks):
        # Direct 1:1 match - every group gets its chunk's output, but only
        # when the reformatted statement still means the same thing as the
        # original.  Otherwise the recorded output would be reattached to a
        # statement it no longer describes.
        _require_preservable_output(groups=groups, chunks=original_chunks)
        chunk_for_group = list(range(len(groups)))
    else:
        substantive = [
            i
            for i, g in enumerate(iterable=groups)
            if not _is_separator_group(group=g)
        ]
        chunk_for_group = [None for _ in groups]
        if len(substantive) == len(original_chunks):
            for c_idx, group_idx in enumerate(iterable=substantive):
                chunk_for_group[group_idx] = c_idx

    result: list[str] = []
    for i, group in enumerate(iterable=groups):
        result.extend(group)
        matched_chunk = chunk_for_group[i]
        if matched_chunk is not None:
            output_lines = original_chunks[matched_chunk].output_lines
            if output_lines != [] and not result[-1].endswith(("\n", "\r")):
                result.append("\n")
            result.extend(output_lines)

    return "".join(result)


@beartype
def python_to_pycon(*, python_text: str, original_pycon: str) -> str:
    """Convert formatted Python code back to pycon format.

    Adds ``>>> `` to the first line of each top-level statement and ``... ``
    to continuation lines.  Lines not belonging to any AST statement (such
    as comments or blank lines) also receive ``>>> ``.  Output lines from
    the original pycon content are preserved when the number of ``>>>``
    groups matches the number of original pycon chunks.

    Args:
        python_text: Formatted Python source code (no prompts).
        original_pycon: The original pycon content, used to extract output
            lines for preservation.

    Returns:
        The pycon-formatted version of ``python_text``.

    Raises:
        PyconOutputMismatchError: If a reformatted statement mapped 1:1 to
            an original chunk changed the statement's meaning, so its
            recorded output can no longer be safely preserved.
    """
    transcript = _PyconTranscript.from_text(pycon_text=original_pycon)
    return _render_pycon_from_python(
        python_text=python_text,
        original_transcript=transcript,
    )
