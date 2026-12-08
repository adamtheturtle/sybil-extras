"""Tests for the BlockAccumulatorEvaluator."""

import textwrap
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sybil import Example, Sybil
from sybil.parsers.rest.codeblock import CodeBlockParser, PythonCodeBlockParser
from typing_extensions import override

from sybil_extras.evaluators.block_accumulator import BlockAccumulatorEvaluator


class _ConcurrencyTrackingNamespace(dict[str, object]):
    """A namespace that records the peak overlap of concurrent reads."""

    def __init__(self) -> None:
        """Initialize the namespace."""
        super().__init__()
        self._active = 0
        self.max_concurrent = 0
        self._lock = threading.Lock()

    # ``dict.get`` accepts an optional second argument. Taking it as
    # ``*default`` keeps the override compatible without giving this
    # signature a default.
    @override
    def get(self, key: object, /, *default: object) -> object:
        """Get a value while recording how many reads overlap."""
        with self._lock:
            self._active += 1
            self.max_concurrent = max(self.max_concurrent, self._active)
        try:
            time.sleep(0.05)
            # ``key`` is typed ``object`` to match ``dict.get`` across type
            # checkers; the namespace is only ever queried with string keys.
            assert isinstance(key, str)
            return super().get(key, *default)
        finally:
            with self._lock:
                self._active -= 1


def test_concurrent_evaluation_retains_all_blocks(*, tmp_path: Path) -> None:
    """Concurrent evaluations serialize namespace updates."""
    content = textwrap.dedent(
        text="""\
        .. code-block:: python

           first

        .. code-block:: python

           second
    """
    )
    test_document = tmp_path / "test.rst"
    _ = test_document.write_text(data=content, encoding="utf-8")
    evaluator = BlockAccumulatorEvaluator(namespace_key="blocks")
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    document = Sybil(parsers=[parser]).parse(path=test_document)
    namespace = _ConcurrencyTrackingNamespace()
    document.namespace = namespace
    examples = list(document.examples())
    start = threading.Barrier(parties=2)

    def evaluate(example: Example, /) -> None:
        """Evaluate an example after both workers are ready."""
        _ = start.wait()
        example.evaluate()

    with ThreadPoolExecutor(max_workers=2) as executor:
        _ = list(executor.map(evaluate, examples))

    assert namespace.max_concurrent == 1
    blocks_object: object = document.namespace["blocks"]
    assert blocks_object in (
        ["first\n", "second"],
        ["second", "first\n"],
    )


def test_document_code_conflicts_with_accumulated_blocks(
    *,
    tmp_path: Path,
) -> None:
    """An earlier code block can claim the same namespace key."""
    source_file = tmp_path / "example.rst"
    source = textwrap.dedent(
        text="""\
        .. code-block:: python

           blocks = 42

        .. code-block:: text

           first
        """,
    )
    _ = source_file.write_text(data=source, encoding="utf-8")
    document = Sybil(
        parsers=[
            PythonCodeBlockParser(),
            CodeBlockParser(
                language="text",
                evaluator=BlockAccumulatorEvaluator(namespace_key="blocks"),
            ),
        ],
    ).parse(path=source_file)
    setup, example = document.examples()
    setup.evaluate()
    value_from_setup: object = document.namespace["blocks"]

    with pytest.raises(
        expected_exception=TypeError,
        match="Accumulated blocks must be iterable",
    ):
        example.evaluate()

    assert document.namespace["blocks"] == value_from_setup


def test_accumulates_blocks(*, tmp_path: Path) -> None:
    """The evaluator accumulates parsed code blocks in the namespace."""
    content = textwrap.dedent(
        text="""\
        .. code-block:: python

           x = 1

        .. code-block:: python

           y = 2

        .. code-block:: python

           z = 3
    """
    )
    test_document = tmp_path / "test.rst"
    _ = test_document.write_text(data=content, encoding="utf-8")

    evaluator = BlockAccumulatorEvaluator(namespace_key="blocks")
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])
    document = sybil.parse(path=test_document)

    for example in document.examples():
        example.evaluate()

    assert document.namespace["blocks"] == ["x = 1\n", "y = 2\n", "z = 3"]


def test_custom_namespace_key(*, tmp_path: Path) -> None:
    """The evaluator can use a custom namespace key."""
    content = textwrap.dedent(
        text="""\
        .. code-block:: python

           x = 1

        .. code-block:: python

           y = 2
    """
    )
    test_document = tmp_path / "test.rst"
    _ = test_document.write_text(data=content, encoding="utf-8")

    evaluator = BlockAccumulatorEvaluator(namespace_key="custom_key")
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])
    document = sybil.parse(path=test_document)

    for example in document.examples():
        example.evaluate()

    assert document.namespace == {"custom_key": ["x = 1\n", "y = 2"]}


def test_single_block(*, tmp_path: Path) -> None:
    """The evaluator handles a single code block."""
    content = textwrap.dedent(
        text="""\
        .. code-block:: python

           x = 1
    """
    )
    test_document = tmp_path / "test.rst"
    _ = test_document.write_text(data=content, encoding="utf-8")

    evaluator = BlockAccumulatorEvaluator(namespace_key="blocks")
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])
    document = sybil.parse(path=test_document)

    for example in document.examples():
        example.evaluate()

    assert document.namespace["blocks"] == ["x = 1"]


def test_preserves_content(*, tmp_path: Path) -> None:
    """The evaluator preserves the exact content of code blocks."""
    content = textwrap.dedent(
        text="""\
        .. code-block:: python

           # Comment with special chars: !@#$%^&*()
           x = "string with 'quotes'"
           y = '''triple
           quoted
           string'''
    """
    )
    test_document = tmp_path / "test.rst"
    _ = test_document.write_text(data=content, encoding="utf-8")

    evaluator = BlockAccumulatorEvaluator(namespace_key="blocks")
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])
    document = sybil.parse(path=test_document)

    for example in document.examples():
        example.evaluate()

    expected_content = textwrap.dedent(
        text="""\
        # Comment with special chars: !@#$%^&*()
        x = "string with 'quotes'"
        y = '''triple
        quoted
        string'''"""
    )
    assert document.namespace["blocks"] == [expected_content]
