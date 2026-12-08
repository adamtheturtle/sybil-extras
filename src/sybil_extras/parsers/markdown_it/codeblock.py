"""A code block parser for Markdown using the MarkdownIt library.

This parser uses a proper Markdown parsing library instead of regex.
"""

import re
from collections.abc import Iterable

from beartype import beartype
from markdown_it import MarkdownIt
from markdown_it.token import Token
from sybil import Document, Example, Lexeme, Region
from sybil.typing import Evaluator

from sybil_extras.parsers._line_offsets import line_offsets

# Pattern to extract just the language from the info string.
# The info string can contain extra metadata like title="example".
# We extract only the first word (anything that's not whitespace or backtick).
_LANGUAGE_PATTERN = re.compile(pattern=r"^(?P<language>[^\s`]+)")

# Pattern to match an ``invisible-code-block`` directive inside an HTML
# comment. Mirrors ``sybil.parsers.markdown.codeblock.CodeBlockParser``
# which registers ``DirectiveInHTMLCommentLexer`` with
# ``directive=r'(invisible-)?code(-block)?'`` and ``arguments='.+'``.
_INVISIBLE_CODE_BLOCK_PATTERN = re.compile(
    pattern=r"^[ \t]*<!--+\s*(?:;\s*)?(?:invisible-)?code(?:-block)?:?"
    r"[ \t]*(?P<language>\S+)[ \t]*"
    r"(?:\n|(?=--+>))",
)
_HTML_COMMENT_END_PATTERN = re.compile(pattern=r"--+>")


@beartype
class CodeBlockParser:
    """A parser for Markdown fenced code blocks using the MarkdownIt
    library.

    This parser uses a proper Markdown parsing library instead of regex
    to find and parse fenced code blocks.
    """

    def __init__(
        self,
        *,
        language: str | None = None,
        evaluator: Evaluator | None = None,
    ) -> None:
        """Initialize the parser.

        Args:
            language: The language that this parser should look for.
            evaluator: The evaluator to use for evaluating code blocks in the
                specified language.
        """
        self._language = language
        self._evaluator = evaluator

    def evaluate(self, example: Example, /) -> None:
        """Evaluate method used when no evaluator is provided.

        This matches the behavior of Sybil's AbstractCodeBlockParser.
        Override this method to provide custom evaluation logic.
        """
        raise NotImplementedError

    def __call__(self, document: Document, /) -> Iterable[Region]:
        """Parse the document and yield regions for each fenced code block."""
        md = MarkdownIt()
        # Disable the indented code block rule so that fenced code blocks
        # inside indented sections are still recognized as fences.
        # This matches Sybil's regex-based behavior which allows fenced
        # code blocks with a whitespace prefix.
        _ = md.disable(names="code")
        tokens = md.parse(src=document.text)
        offsets = line_offsets(text=document.text)

        for token in tokens:
            if token.type == "html_block":
                region = self._html_comment_region(
                    token=token,
                    document=document,
                    offsets=offsets,
                )
                if region is not None:
                    yield region
                continue
            if token.type != "fence":
                continue

            # MarkdownIt always provides map for fence tokens.
            assert token.map is not None  # noqa: S101

            # Extract just the language from the info string.
            # The info string can contain extra metadata
            # (e.g., "python title=...").
            info_match = _LANGUAGE_PATTERN.match(string=token.info)
            block_language = (
                info_match.group("language") if info_match is not None else ""
            )

            # Filter by language if specified
            if self._language is not None and block_language != self._language:
                continue

            start_line, end_line = token.map

            # Calculate character positions
            region_start = offsets[start_line]

            # end_line is exclusive in MarkdownIt, pointing to the line
            # after the closing fence. We want the region to end at the end
            # of the closing fence line, not including the trailing newline.
            # This matches Sybil's regex-based behavior.
            if end_line < len(offsets):
                # Get the start of the line after the block
                next_line_start = offsets[end_line]
                # The region end excludes the trailing newline after the
                # closing fence. This matches Sybil's regex-based behavior.
                region_end = next_line_start - 1
            else:
                region_end = len(document.text)

            # The source content is in token.content
            # We need to calculate the offset within the region where
            # the source starts. The region starts with the opening fence
            # line (e.g., "```python\n"), so the source starts after that.
            if start_line + 1 < len(offsets):
                opening_fence_end = offsets[start_line + 1]
            else:
                # Edge case: document ends without a newline after the fence
                opening_fence_end = len(document.text)
            opening_fence_line = document.text[region_start:opening_fence_end]
            source_offset = len(opening_fence_line)

            source = Lexeme(
                text=token.content,
                offset=source_offset,
                # line_offset is the number of newlines in the opening
                # delimiter minus 1. For Markdown fenced code blocks, the
                # opening line (e.g., "```python\n") has exactly one newline,
                # so line_offset is always 0.
                line_offset=0,
            )

            lexemes = {"language": block_language, "source": source}

            yield Region(
                start=region_start,
                end=region_end,
                parsed=source,
                evaluator=(
                    self._evaluator
                    if self._evaluator is not None
                    else self.evaluate
                ),
                lexemes=lexemes,
            )

    def _html_comment_region(
        self,
        *,
        token: Token,
        document: Document,
        offsets: list[int],
    ) -> Region | None:
        """Build a region for an ``invisible-code-block`` HTML comment.

        Returns ``None`` if the HTML comment is not an invisible code
        block, or if the language filter does not match.
        """
        # The built-in HTML block rule provides a map, but plugins can emit
        # tokens of the same type without one. See the proposed typed API:
        # https://github.com/executablebooks/markdown-it-py/pull/431
        assert token.map is not None  # noqa: S101
        content = token.content
        match = _INVISIBLE_CODE_BLOCK_PATTERN.match(string=content)
        if match is None:
            return None
        block_language = match.group("language")
        if self._language is not None and block_language != self._language:
            return None
        end_match = _HTML_COMMENT_END_PATTERN.search(
            string=content,
            pos=match.end(),
        )
        if end_match is None:
            return None

        start_line, end_line = token.map
        region_start = offsets[start_line]
        if end_line < len(offsets):
            region_end = offsets[end_line]
        else:
            region_end = len(document.text)

        source = Lexeme(
            text=content[match.end() : end_match.start()],
            offset=match.end(),
            line_offset=content[: match.end()].count("\n") - 1,
        )
        lexemes = {"language": block_language, "source": source}
        return Region(
            start=region_start,
            end=region_end,
            parsed=source,
            evaluator=(
                self._evaluator
                if self._evaluator is not None
                else self.evaluate
            ),
            lexemes=lexemes,
        )
