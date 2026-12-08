"""A thread-safe custom directive skip parser using ``myst-parser``."""

import re
from collections.abc import Callable, Iterable

from beartype import beartype
from sybil import Document, Region
from sybil.parsers.abstract import AbstractSkipParser

from sybil_extras.evaluators.thread_safe_skip import ThreadSafeSkipper
from sybil_extras.parsers.myst_parser.lexers import (
    DirectiveInHTMLCommentLexer,
    DirectiveInPercentCommentLexer,
)


@beartype
class ThreadSafeSkipParser:
    """A thread-safe custom directive skip parser for MyST."""

    def __init__(self, *, directive: str) -> None:
        """Initialize the thread safe skip parser.

        Args:
            directive: The name of the directive to use for skipping.
        """
        lexers: list[Callable[[Document], Iterable[Region]]] = [
            DirectiveInPercentCommentLexer(
                directive=re.escape(pattern=directive),
            ),
            DirectiveInHTMLCommentLexer(
                directive=re.escape(pattern=directive),
            ),
        ]
        self._abstract_skip_parser = AbstractSkipParser(lexers=lexers)
        self._skipper = ThreadSafeSkipper(directive=directive)
        self._abstract_skip_parser.skipper = self._skipper
        self._abstract_skip_parser.directive = directive

    def __call__(self, document: Document, /) -> Iterable[Region]:
        """Yield skip regions and register the thread-safe skipper."""
        regions = list(self._abstract_skip_parser(document=document))
        if bool(regions):
            document.push_evaluator(evaluator=self._skipper)
        return regions

    def get_skipper(self) -> ThreadSafeSkipper:
        """Return the thread-safe skipper used by the parser."""
        return self._skipper
