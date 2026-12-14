"""Tests for the shell command stream helpers."""

import errno

import pytest

from sybil_extras.evaluators._subprocess_utils import read_chunk


def test_read_error() -> None:
    """Reading an invalid descriptor propagates the original error."""
    with pytest.raises(
        expected_exception=OSError,
        check=lambda error, /: error.errno == errno.EBADF,
    ):
        _ = read_chunk(stream_fileno=-1)
