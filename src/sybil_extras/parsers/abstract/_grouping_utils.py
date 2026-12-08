"""Shared utilities for grouping parsers."""

import enum
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from beartype import beartype
from sybil import Document, Example, Region
from sybil.region import Lexeme
from sybil.typing import Evaluator

from sybil_extras.evaluators._example_source import Parsed, parsed_value


@beartype
@dataclass(frozen=True, kw_only=True)
class CollectedExample:
    """An example snapshot that does not retain its document."""

    line: int
    column: int
    region: Region

    @classmethod
    def from_example(cls, *, example: Example) -> "CollectedExample":
        """Create a document-free snapshot of an example."""
        return cls(
            line=example.line,
            column=example.column,
            region=example.region,
        )

    def restore(self, *, document: Document) -> Example:
        """Restore the example for a live document."""
        return Example(
            document=document,
            line=self.line,
            column=self.column,
            region=self.region,
            namespace=document.namespace,
        )


@beartype
def region_start(example: Example | CollectedExample, /) -> int:
    """Get the start position of an example's region.

    Args:
        example: The example to get the start position of.

    Returns:
        The start position of the example's region in the document.
    """
    return example.region.start


class _CountSkipState(enum.Enum):
    """Structural skip state for the grouped example count."""

    INCLUDE = enum.auto()
    NEXT = enum.auto()
    RANGE = enum.auto()


_AFTER_SKIP_NEXT = {
    _CountSkipState.INCLUDE: _CountSkipState.NEXT,
    _CountSkipState.NEXT: _CountSkipState.NEXT,
    _CountSkipState.RANGE: _CountSkipState.RANGE,
}


# Add @beartype once CrossHair can check contracts on wrapped functions.
# Verify that CrossHair catches a "next" marker interrupting an active range.
# https://github.com/pschanely/CrossHair/issues/626
def _after_skip_marker(
    *, state: _CountSkipState, marker: str
) -> _CountSkipState:
    """Apply a structural skip marker during grouped counting.

    post[]:
        marker != "start" or _ is _CountSkipState.RANGE
        marker != "end" or _ is _CountSkipState.INCLUDE
        marker != "next" or _ is not _CountSkipState.INCLUDE
        marker != "next" or (_.name == "RANGE") == (state.name == "RANGE")
    """
    if marker == "next":
        return _AFTER_SKIP_NEXT[state]
    if marker == "start":
        return _CountSkipState.RANGE
    return _CountSkipState.INCLUDE


@beartype
def count_expected_code_blocks(*, examples: Iterable[Example]) -> int:
    """Count the expected number of code blocks, accounting for skip
    markers.

    Skip directives (like 'skip: next' or 'skip: start/end') only affect
    examples that come AFTER them, so we must process in position order.

    Skip markers have parsed values like ('next', None) or ('start', None).

    Only examples with a 'source' lexeme are counted, as these are the only
    examples that will be collected by the GroupAllParser.

    Args:
        examples: The examples to count.

    Returns:
        The number of code blocks expected to be collected.
    """
    examples_sorted = sorted(examples, key=region_start)

    state = _CountSkipState.INCLUDE
    included_count = 0

    for ex in examples_sorted:
        parsed = parsed_value(example=ex)
        # Skip markers have parsed values like ('next', None).
        match parsed:
            case (str() as marker, object()) if marker in {
                "next",
                "start",
                "end",
            }:
                state = _after_skip_marker(state=state, marker=marker)
            case _:
                if has_source(example=ex) and state is _CountSkipState.INCLUDE:
                    included_count += 1
                if state is _CountSkipState.NEXT:
                    state = _CountSkipState.INCLUDE

    return included_count


@beartype
def _get_text(*, example: Parsed[str]) -> str:
    """Get text from a parsed value, which may be a Lexeme or a string.

    Args:
        example: An example parsed as a string or Lexeme.

    Returns:
        The text content.
    """
    parsed = example.parsed
    if isinstance(parsed, Lexeme):
        return parsed.text
    return parsed


@beartype
def _combine_examples_text(
    *,
    examples: Sequence[Example],
    pad_groups: bool,
) -> Lexeme:
    """Combine text from multiple examples.

    Pad the examples with newlines to ensure that line numbers in
    error messages match the line numbers in the source.

    Args:
        examples: The examples to combine.
        pad_groups: Whether to pad groups with empty lines.
            This is useful for error messages that reference line numbers.
            However, this is detrimental to commands that expect the file
            to not have a bunch of newlines in it, such as formatters.

    Returns:
        The combined text.
    """
    first_parsed = parsed_value(example=examples[0])
    match first_parsed:
        case Lexeme():
            result_text = first_parsed.text
            result_offset = first_parsed.offset
            result_line_offset = first_parsed.line_offset
        case _:
            result_text = str(object=first_parsed)
            result_offset = examples[0].region.start
            result_line_offset = 0

    for example in examples[1:]:
        existing_lines = len(result_text.splitlines())
        if pad_groups:
            padding_lines = example.line - examples[0].line - existing_lines
        else:
            padding_lines = 1

        padding = "\n" * padding_lines
        result_text = result_text + padding + _get_text(example=example)

    return Lexeme(
        text=result_text,
        offset=result_offset,
        line_offset=result_line_offset,
    )


@beartype
def has_source(*, example: Example) -> bool:
    """Check if an example has a source lexeme.

    Args:
        example: The example to check.

    Returns:
        True if the example has a source lexeme.
    """
    return "source" in example.region.lexemes


@beartype
def create_combined_region(
    *,
    examples: Sequence[Example],
    evaluator: Evaluator,
    pad_groups: bool,
) -> Region:
    """Create a combined region from multiple examples.

    Args:
        examples: The examples to combine.
        evaluator: The evaluator to use for the combined region.
        pad_groups: Whether to pad groups with empty lines.

    Returns:
        The combined region.
    """
    return Region(
        start=examples[0].region.start,
        end=examples[-1].region.end,
        parsed=_combine_examples_text(
            examples=examples,
            pad_groups=pad_groups,
        ),
        evaluator=evaluator,
        lexemes=examples[0].region.lexemes,
    )


@beartype
def create_combined_example(
    *,
    examples: Sequence[Example],
    region: Region,
) -> Example:
    """Create a combined example from multiple examples.

    Args:
        examples: The examples that were combined.
        region: The combined region.

    Returns:
        The combined example.
    """
    return Example(
        document=examples[0].document,
        line=examples[0].line,
        column=examples[0].column,
        region=region,
        namespace=examples[0].namespace,
    )
