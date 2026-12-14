|project|
=========

Add ons for `Sybil <https://sybil.readthedocs.io>`_.

.. include:: install.rst

Evaluators
----------

MultiEvaluator
^^^^^^^^^^^^^^

.. code-block:: python

    """Use MultiEvaluator to run multiple evaluators on the same parser."""

    from typing import Protocol

    from sybil import Sybil
    from sybil.evaluators.python import PythonEvaluator
    from sybil.parsers.rest.codeblock import CodeBlockParser
    from sybil.typing import Evaluator

    from sybil_extras.evaluators.multi import MultiEvaluator


    class ParsedExample(Protocol):
        """Read the value produced by the parser."""

        @property
        def parsed(self) -> object:
            """Get the parsed value."""
            ...


    def _evaluator_1(example: ParsedExample) -> None:
        """Check that the example is long enough."""
        minimum_length = 50
        parsed = example.parsed
        assert isinstance(parsed, str)
        assert len(parsed) >= minimum_length


    evaluators: list[Evaluator] = [_evaluator_1, PythonEvaluator()]
    multi_evaluator = MultiEvaluator(evaluators=evaluators)
    parser = CodeBlockParser(language="python", evaluator=multi_evaluator)
    sybil = Sybil(parsers=[parser])

    pytest_collect_file = sybil.pytest()

ShellCommandEvaluator
^^^^^^^^^^^^^^^^^^^^^

Set ``timeout`` to a number of seconds to limit command execution and output streaming.
If the deadline expires, the evaluator stops the command and its descendants, removes the temporary example file, and raises ``subprocess.TimeoutExpired``.
Execution is unlimited by default.

.. code-block:: python

    """Use ShellCommandEvaluator to run shell commands against the code block."""

    import sys
    import uuid
    from pathlib import Path

    from sybil import Sybil
    from sybil.example import Example
    from sybil.parsers.rest.codeblock import CodeBlockParser

    from sybil_extras.evaluators.shell_evaluator import ShellCommandEvaluator


    def temp_file_path_maker(*, example: Example) -> Path:
        """Create a temporary file path for an example."""
        return Path(example.path).parent / f"temp_{uuid.uuid4().hex[:8]}.py"


    evaluator = ShellCommandEvaluator(
        args=[sys.executable, "-m", "mypy"],
        # The code block is written to a temporary file
        # created by the temp_file_path_maker callable.
        temp_file_path_maker=temp_file_path_maker,
        # Pad the temporary file with newlines so that the
        # line numbers in the error messages match the
        # line numbers in the source document.
        pad_file=True,
        # Don't write any changes back to the source document.
        # This option is useful when running a linter or formatter
        # which modifies the code.
        write_to_file=False,
        # Use a pseudo-terminal for running commands.
        # This can be useful e.g. to get color output, but can also break
        # in some environments.
        use_pty=True,
    )
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])

    pytest_collect_file = sybil.pytest()

BlockAccumulatorEvaluator
^^^^^^^^^^^^^^^^^^^^^^^^^

The ``BlockAccumulatorEvaluator`` accumulates parsed code block content in a list within the document's namespace.
This is useful for testing parsers that group multiple code blocks together.

.. code-block:: python

    """Use BlockAccumulatorEvaluator to accumulate code blocks."""

    from collections.abc import Mapping, Sized
    from pathlib import Path

    from sybil import Sybil
    from sybil.parsers.rest.codeblock import CodeBlockParser

    from sybil_extras.evaluators.block_accumulator import BlockAccumulatorEvaluator

    namespace_key = "blocks"
    evaluator = BlockAccumulatorEvaluator(namespace_key=namespace_key)
    parser = CodeBlockParser(language="python", evaluator=evaluator)
    sybil = Sybil(parsers=[parser])
    document = sybil.parse(path=Path("README.rst"))

    for example in document.examples():
        example.evaluate()

    namespace: Mapping[str, object] = document.namespace
    blocks = namespace[namespace_key]
    assert isinstance(blocks, Sized)
    assert len(blocks) > 0

NoOpEvaluator
^^^^^^^^^^^^^

The ``NoOpEvaluator`` is an evaluator which does nothing.
It is useful for testing and debugging parsers.

.. code-block:: python

    """Use NoOpEvaluator to do nothing."""

    from sybil import Sybil
    from sybil.parsers.rest.codeblock import CodeBlockParser

    from sybil_extras.evaluators.no_op import NoOpEvaluator

    parser = CodeBlockParser(language="python", evaluator=NoOpEvaluator())
    sybil = Sybil(parsers=[parser])

    pytest_collect_file = sybil.pytest()

CodeBlockWriterEvaluator
^^^^^^^^^^^^^^^^^^^^^^^^

The ``CodeBlockWriterEvaluator`` wraps another evaluator and writes any modifications back to the source document.
This is useful for building evaluators that transform code blocks, such as formatters or auto-fixers.

The wrapped evaluator should store the modified content in ``example.document.namespace[namespace_key]`` for it to be written back.

.. code-block:: python

    """Use CodeBlockWriterEvaluator to write modifications back to code blocks."""

    from typing import Protocol

    from sybil import Document, Sybil
    from sybil.parsers.rest.codeblock import CodeBlockParser

    from sybil_extras.evaluators.code_block_writer import CodeBlockWriterEvaluator


    class ParsedExample(Protocol):
        """Read the value produced by the parser."""

        @property
        def parsed(self) -> object:
            """Get the parsed value."""
            ...

        @property
        def document(self) -> Document:
            """Get the document containing the example."""
            ...


    def formatting_evaluator(example: ParsedExample) -> None:
        """Format the code and store the result for writing back."""
        parsed = example.parsed
        assert isinstance(parsed, str)
        formatted_code = parsed.upper()
        example.document.namespace["modified_content"] = formatted_code


    writer_evaluator = CodeBlockWriterEvaluator(
        evaluator=formatting_evaluator,
        # The key in example.document.namespace where modified content is stored.
        # Defaults to "modified_content".
        namespace_key="modified_content",
        # Optional encoding for writing files.
        encoding=None,
    )
    parser = CodeBlockParser(language="python", evaluator=writer_evaluator)
    sybil = Sybil(parsers=[parser])

    pytest_collect_file = sybil.pytest()

Parsers
-------

CustomDirectiveSkipParser
^^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: python

    """Use CustomDirectiveSkipParser to skip code blocks with a custom marker."""

    from sybil import Sybil
    from sybil.parsers.rest.codeblock import PythonCodeBlockParser

    # Similar parsers are available at
    # sybil_extras.parsers.markdown.custom_directive_skip,
    # sybil_extras.parsers.markdown_it.custom_directive_skip,
    # sybil_extras.parsers.mdx.custom_directive_skip,
    # sybil_extras.parsers.myst.custom_directive_skip,
    # sybil_extras.parsers.myst_parser.custom_directive_skip.
    from sybil_extras.parsers.rest.custom_directive_skip import (
        CustomDirectiveSkipParser,
    )

    skip_parser = CustomDirectiveSkipParser(directive="custom-marker-skip")
    code_block_parser = PythonCodeBlockParser()

    sybil = Sybil(parsers=[skip_parser, code_block_parser])

    pytest_collect_file = sybil.pytest()

This allows you to skip code blocks in the same way as described in the Sybil documentation for skipping examples in `reStructuredText <https://sybil.readthedocs.io/en/latest/rest.html#skipping-examples>`_, `Markdown <https://sybil.readthedocs.io/en/latest/rest.html#skipping-examples>`_, MDX, and `MyST <https://sybil.readthedocs.io/en/latest/myst.html#skipping-examples>`_ files, but with custom text, e.g. ``custom-marker-skip`` replacing the word ``skip``.

ThreadSafeSkipParser
^^^^^^^^^^^^^^^^^^^^

The ``ThreadSafeSkipParser`` is a thread-safe drop-in replacement for the standard skip parser.
Use it when examples from one document may be evaluated concurrently (e.g. dispatched across a thread pool).

The upstream ``sybil.evaluators.skip.Skipper`` mutates per-document state as examples are evaluated, so concurrent evaluation can race and produce non-deterministic skip decisions (see `simplistix/sybil#166 <https://github.com/simplistix/sybil/issues/166>`_).
``ThreadSafeSkipParser`` resolves each non-skip example to its governing skip directive at parse time by walking ``document.regions`` once under a per-document lock.
Conditional ``if`` reasons are evaluated lazily and cached per directive, so concurrent evaluators all see the same decision.

.. code-block:: python

    """Use ThreadSafeSkipParser for concurrent example evaluation."""

    from sybil import Sybil
    from sybil.parsers.rest.codeblock import PythonCodeBlockParser

    # Similar parsers are available at
    # sybil_extras.parsers.djot.thread_safe_skip,
    # sybil_extras.parsers.markdown.thread_safe_skip,
    # sybil_extras.parsers.markdown_it.thread_safe_skip,
    # sybil_extras.parsers.mdx.thread_safe_skip,
    # sybil_extras.parsers.myst.thread_safe_skip,
    # sybil_extras.parsers.myst_parser.thread_safe_skip,
    # sybil_extras.parsers.norg.thread_safe_skip.
    from sybil_extras.parsers.rest.thread_safe_skip import (
        ThreadSafeSkipParser,
    )

    skip_parser = ThreadSafeSkipParser(directive="skip")
    code_block_parser = PythonCodeBlockParser()

    sybil = Sybil(parsers=[skip_parser, code_block_parser])

    pytest_collect_file = sybil.pytest()

The directive syntax (``skip: start`` / ``skip: next`` / ``skip: end``, including conditional ``skip: next if(...)`` reasons) matches upstream Sybil exactly, so existing documents do not need to change.
Like ``CustomDirectiveSkipParser``, the directive name is configurable, so the parser can also be used as a thread-safe replacement for custom skip markers.

GroupedSourceParser
^^^^^^^^^^^^^^^^^^^

.. code-block:: python

    """Use GroupedSourceParser to group code blocks by a custom directive."""

    import sys
    from pathlib import Path
    from typing import Protocol

    from sybil import Sybil
    from sybil.parsers.rest.codeblock import PythonCodeBlockParser

    # Similar parsers are available at
    # sybil_extras.parsers.markdown.grouped_source,
    # sybil_extras.parsers.markdown_it.grouped_source,
    # sybil_extras.parsers.mdx.grouped_source,
    # sybil_extras.parsers.myst.grouped_source,
    # sybil_extras.parsers.myst_parser.grouped_source.
    from sybil_extras.parsers.rest.grouped_source import GroupedSourceParser


    class ParsedExample(Protocol):
        """Read the value produced by the parser."""

        @property
        def parsed(self) -> object:
            """Get the parsed value."""
            ...


    def evaluator(example: ParsedExample) -> None:
        """Evaluate the code block by printing it."""
        _ = sys.stdout.write(str(object=example.parsed))


    group_parser = GroupedSourceParser(
        directive="group",
        evaluator=evaluator,
        # Pad the groups with newlines so that the
        # line number differences between blocks in the output match the
        # line number differences in the source document.
        # This is useful for error messages that reference line numbers.
        # However, this is detrimental to commands that expect the file
        # to not have a bunch of newlines in it, such as formatters.
        pad_groups=True,
    )
    code_block_parser = PythonCodeBlockParser()

    sybil = Sybil(parsers=[code_block_parser, group_parser])

    document = sybil.parse(path=Path("docs/source/install.rst"))

    for item in document.examples():
        # One evaluate call will evaluate a code block with the contents of all
        # code blocks in the group.
        item.evaluate()

This makes Sybil act as though all of the code blocks within a group form one code block, to be evaluated with the ``evaluator`` given to ``GroupedSourceParser``.

Only code blocks parsed by another parser in the same Sybil instance will be grouped.

The ``GroupedSourceParser`` must be registered **after** any code block parsers in the ``Sybil(parsers=[...])`` list.
The parser counts the code blocks returned by ``document.examples()``.
That method includes examples only from completed parsers.

A group is defined by a pair of comments, ``group: start`` and ``group: end``.
The ``group: end`` example is expanded to include the contents of the code blocks in the group.

A reStructuredText example:

.. code-block:: rst

   .. code-block:: python

      """Code block outside the group."""

      x = 1
      assert x == 1

   .. group: start

   .. code-block:: python

       """Define a function to use in the next code block."""

       import sys


       def hello() -> None:
           """Print a greeting."""
           _ = sys.stdout.write("Hello, world!")


       hello()

   .. code-block:: python

       """Run a function which is defined in the previous code block."""

       # We don't run ``hello()`` yet - ``doccmd`` does not support groups

   .. group: end

GroupAllParser
^^^^^^^^^^^^^^

.. code-block:: python

    """Use GroupAllParser to group all code blocks in a document."""

    import sys
    from pathlib import Path
    from typing import Protocol

    from sybil import Sybil
    from sybil.parsers.rest.codeblock import PythonCodeBlockParser

    # Similar parsers are available at
    # sybil_extras.parsers.markdown.group_all,
    # sybil_extras.parsers.markdown_it.group_all,
    # sybil_extras.parsers.mdx.group_all,
    # sybil_extras.parsers.myst.group_all,
    # sybil_extras.parsers.myst_parser.group_all.
    from sybil_extras.parsers.rest.group_all import GroupAllParser


    class ParsedExample(Protocol):
        """Read the value produced by the parser."""

        @property
        def parsed(self) -> object:
            """Get the parsed value."""
            ...


    def evaluator(example: ParsedExample) -> None:
        """Evaluate the code block by printing it."""
        _ = sys.stdout.write(str(object=example.parsed))


    group_all_parser = GroupAllParser(
        evaluator=evaluator,
        # Pad the groups with newlines so that the
        # line number differences between blocks in the output match the
        # line number differences in the source document.
        # This is useful for error messages that reference line numbers.
        # However, this is detrimental to commands that expect the file
        # to not have a bunch of newlines in it, such as formatters.
        pad_groups=True,
    )
    code_block_parser = PythonCodeBlockParser()

    sybil = Sybil(parsers=[code_block_parser, group_all_parser])

    document = sybil.parse(path=Path("docs/source/install.rst"))

    for item in document.examples():
        # One evaluate call will evaluate a code block with the contents of all
        # code blocks in the document.
        item.evaluate()

This makes Sybil act as though all of the code blocks in a document form one code block, to be evaluated with the ``evaluator`` given to ``GroupAllParser``.

Unlike ``GroupedSourceParser``, this parser does not require any special markup directives like ``group: start`` and ``group: end``.
All code blocks in the document are automatically grouped together.

Only code blocks parsed by another parser in the same Sybil instance will be grouped.

The ``GroupAllParser`` must be registered **after** any code block parsers in the ``Sybil(parsers=[...])`` list.
The parser counts the code blocks returned by ``document.examples()``.
That method includes examples only from completed parsers.

AttributeGroupedSourceParser
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The ``AttributeGroupedSourceParser`` groups MDX code blocks by their ``group`` attribute value, following Docusaurus conventions.
This is useful for MDX documentation where code blocks with the same group attribute should be combined and evaluated together.

.. code-block:: python

    """Use AttributeGroupedSourceParser to group MDX code blocks by attribute."""

    import sys
    from pathlib import Path
    from typing import Protocol

    from sybil import Sybil

    from sybil_extras.evaluators.no_op import NoOpEvaluator
    from sybil_extras.parsers.mdx.attribute_grouped_source import (
        AttributeGroupedSourceParser,
    )
    from sybil_extras.parsers.mdx.codeblock import CodeBlockParser


    class ParsedExample(Protocol):
        """Read the value produced by the parser."""

        @property
        def parsed(self) -> object:
            """Get the parsed value."""
            ...


    def evaluator(example: ParsedExample) -> None:
        """Evaluate the code block by printing it."""
        _ = sys.stdout.write(str(object=example.parsed))


    code_block_parser = CodeBlockParser(language="python")
    group_parser = AttributeGroupedSourceParser(
        code_block_parser=code_block_parser,
        evaluator=evaluator,
        # The attribute name to use for grouping (default: "group")
        attribute_name="group",
        # Pad the groups with newlines so that the
        # line number differences between blocks in the output match the
        # line number differences in the source document.
        # This is useful for error messages that reference line numbers.
        # However, this is detrimental to commands that expect the file
        # to not have a bunch of newlines in it, such as formatters.
        pad_groups=True,
        # The evaluator to use for code blocks that don't have the
        # grouping attribute.
        ungrouped_evaluator=NoOpEvaluator(),
    )

    sybil = Sybil(parsers=[group_parser])

    document = sybil.parse(path=Path("example.mdx"))

    for item in document.examples():
        # One evaluate call will evaluate a code block with the contents of all
        # code blocks in the same group.
        item.evaluate()

This makes Sybil act as though all code blocks with the same ``group`` attribute value form one code block, to be evaluated with the ``evaluator`` given to ``AttributeGroupedSourceParser``.

An MDX example:

.. code-block:: markdown

   ```python group="example1"
   from pprint import pp
   ```

   Some text in between.

   ```python group="example1"
   pp({"hello": "world"})
   ```

   ```python group="example2"
   x = 1
   ```

In this example, the first two code blocks will be combined and evaluated as one block, while the third block (with ``group="example2"``) will be evaluated separately.

Code blocks with the ``group`` attribute (or custom attribute name) will be grouped.
Code blocks without the attribute are evaluated with the ``ungrouped_evaluator``.

SphinxJinja2Parser
^^^^^^^^^^^^^^^^^^

Use the ``SphinxJinja2Parser`` to parse `sphinx-jinja2 <https://sphinx-jinja2.readthedocs.io/en/latest/>`_ templates in Sphinx documentation.

This extracts the source, arguments and options from ``.. jinja::`` directive blocks in reStructuredText documents or ``\`\`\`{jinja}`` blocks in MyST documents.

.. code-block:: python

    """Use SphinxJinja2Parser to extract Jinja templates."""

    from pathlib import Path
    from typing import Protocol

    from sybil import Sybil

    # Similar parsers are available at
    # sybil_extras.parsers.myst.sphinx_jinja2 and
    # sybil_extras.parsers.myst_parser.sphinx_jinja2.
    # There are no Markdown or MDX parsers as Sphinx is not used with them
    # without MyST.
    from sybil_extras.parsers.rest.sphinx_jinja2 import SphinxJinja2Parser


    class ParsedExample(Protocol):
        """Read the value produced by the parser."""

        @property
        def parsed(self) -> object:
            """Get the parsed value."""
            ...


    def _evaluator(example: ParsedExample) -> None:
        """Check that the example is long enough."""
        minimum_length = 50
        parsed = example.parsed
        assert isinstance(parsed, str)
        assert len(parsed) >= minimum_length


    parser = SphinxJinja2Parser(evaluator=_evaluator)
    sybil = Sybil(parsers=[parser])
    document = sybil.parse(path=Path("docs/source/install.rst"))
    for item in document.examples():
        item.evaluate()

Djot code block parser
^^^^^^^^^^^^^^^^^^^^^^

The djot ``CodeBlockParser`` correctly handles code blocks that are implicitly closed when their parent container ends, following the `djot specification <https://github.com/jgm/djot/blob/main/doc/syntax.md#user-content-code-block>`_.

For example, a code block inside a blockquote without a closing fence:

.. code-block:: text

   > ```python
   > code in a
   > block quote

   Paragraph.

.. code-block:: python

    """Use the djot CodeBlockParser for djot documents."""

    from sybil import Sybil

    from sybil_extras.evaluators.no_op import NoOpEvaluator
    from sybil_extras.parsers.djot.codeblock import CodeBlockParser

    parser = CodeBlockParser(language="python", evaluator=NoOpEvaluator())
    sybil = Sybil(parsers=[parser])

    pytest_collect_file = sybil.pytest()

Djot directive lexer
^^^^^^^^^^^^^^^^^^^^

Use ``DirectiveInDjotCommentLexer`` to extract directive information from djot comments such as ``{% group: start %}``.
This pairs well with ``sybil.testing.check_lexer`` for concise lexer tests.

.. code-block:: python

    """Lex djot directives and test them with check_lexer."""

    from sybil.testing import check_lexer

    from sybil_extras.parsers.djot.lexers import DirectiveInDjotCommentLexer

    lexer = DirectiveInDjotCommentLexer(directive="group", arguments=r".+")

    check_lexer(
        lexer=lexer,
        source_text="Before\n{% group: start %}\nAfter\n",
        expected_text="{% group: start %}",
        expected_lexemes={"directive": "group", "arguments": "start"},
    )

MarkdownIt code block parser
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The ``markdown_it`` module provides Markdown parsers that use the `markdown-it-py <https://markdown-it-py.readthedocs.io/>`_ library instead of regex.
This provides more accurate parsing of Markdown documents, particularly for edge cases like fenced code blocks inside indented sections.

.. code-block:: python

    """Use the markdown_it CodeBlockParser for Markdown documents."""

    from sybil import Sybil

    from sybil_extras.evaluators.no_op import NoOpEvaluator
    from sybil_extras.parsers.markdown_it.codeblock import CodeBlockParser

    parser = CodeBlockParser(language="python", evaluator=NoOpEvaluator())
    sybil = Sybil(parsers=[parser])

    pytest_collect_file = sybil.pytest()

The module also provides ``CustomDirectiveSkipParser``, ``GroupedSourceParser``, ``GroupAllParser``, and ``DirectiveInHTMLCommentLexer`` that use the MarkdownIt library for parsing HTML comments containing directives.

MystParser code block parser
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The ``myst_parser`` module provides MyST parsers that use the `myst-parser <https://myst-parser.readthedocs.io/>`_ library instead of regex.
This provides more accurate parsing of MyST documents, including support for percent-style comment directives (``% skip: next``) in addition to HTML comment directives.

.. code-block:: python

    """Use the myst_parser CodeBlockParser for MyST documents."""

    from sybil import Sybil

    from sybil_extras.evaluators.no_op import NoOpEvaluator
    from sybil_extras.parsers.myst_parser.codeblock import CodeBlockParser

    parser = CodeBlockParser(language="python", evaluator=NoOpEvaluator())
    sybil = Sybil(parsers=[parser])

    pytest_collect_file = sybil.pytest()

The module also provides ``CustomDirectiveSkipParser``, ``GroupedSourceParser``, ``GroupAllParser``, ``SphinxJinja2Parser``, ``DirectiveInHTMLCommentLexer``, and ``DirectiveInPercentCommentLexer`` that use the myst-parser library.

Markup Languages
----------------

The ``languages`` module provides a ``MarkupLanguage`` dataclass and predefined instances for working with different markup formats.
This is useful for building tools that need to work consistently across multiple markup languages.

.. code-block:: python

    """Use MarkupLanguage to work with different markup formats."""

    from pathlib import Path

    from sybil import Sybil

    from sybil_extras.evaluators.no_op import NoOpEvaluator
    from sybil_extras.languages import (
        DJOT,
        MARKDOWN,
        MDX,
        MYST,
        MYST_PARSER,
        NORG,
        RESTRUCTUREDTEXT,
    )

    assert MYST.name == "MyST"
    assert MYST_PARSER.name == "MystParser"
    assert MARKDOWN.name == "Markdown"
    assert MDX.name == "MDX"
    assert DJOT.name == "Djot"
    assert NORG.name == "Norg"
    assert RESTRUCTUREDTEXT.name == "reStructuredText"

    code_parser = RESTRUCTUREDTEXT.code_block_parser_cls(
        language="python",
        evaluator=NoOpEvaluator(),
    )

    sybil = Sybil(parsers=[code_parser])
    document = sybil.parse(path=Path("README.rst"))

    for example in document.examples():
        example.evaluate()

Reference
---------

.. toctree::
   :maxdepth: 3

   install
   karva
   contributing
   release-process
   unreleased
   changelog
