"""Internal utilities for running shell commands and handling output.

These helpers are shared across evaluators within this package and are not
part of the public API.
"""

import errno
import os
import subprocess
import sys
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from typing import IO

from beartype import beartype
from unopt import unwrap


@beartype
def _process_stream(
    *,
    stream_fileno: int,
    output: IO[bytes] | BytesIO,
) -> None:
    """Write from an input stream to an output stream."""
    while True:
        chunk = None
        try:
            chunk = os.read(stream_fileno, 1024)
            if chunk == b"":
                return
            _ = output.write(chunk)
            output.flush()
        except OSError as error:
            # Linux reports terminal EOF as an I/O error. After a read,
            # the error came from writing or flushing and must propagate.
            if (
                chunk is None
                and error.errno == errno.EIO
                and os.isatty(stream_fileno)
            ):
                return
            raise


@beartype
def run_command(
    *,
    command: list[str | Path],
    env: Mapping[str, str] | None,
    use_pty: bool,
) -> subprocess.CompletedProcess[bytes]:
    """Run a command, optionally inside a pseudo-terminal to preserve
    color.

    Args:
        command: The command and arguments to execute.
        env: Optional environment variable mapping.  If ``None``, the
            current process environment is inherited.
        use_pty: When ``True`` the command is run inside a pseudo-terminal
            so that tools that emit ANSI color codes do so correctly.
            Not supported on Windows.

    Returns:
        A ``CompletedProcess`` object.  ``stdout`` and ``stderr`` are
        ``None`` because output is streamed directly to the parent
        process's file descriptors.

    Raises:
        BaseException: Propagate output failures after stopping the command.
    """
    if use_pty:
        stdout_master_fd: int = -1
        slave_fd: int = -1
        # ``os.openpty`` is unavailable on Windows. The platform check also
        # lets static type checkers narrow to platforms where it exists.
        if sys.platform != "win32":  # pragma: no branch
            stdout_master_fd, slave_fd = os.openpty()

        # Close the parent's slave as soon as the child inherits it so
        # the master can reach end of file when the child exits.
        with (
            os.fdopen(fd=stdout_master_fd, mode="rb") as master,
            os.fdopen(fd=slave_fd, mode="wb") as slave,
            # The caller supplies and must trust the executable and arguments.
            subprocess.Popen(  # noqa: S603
                args=command,
                stdout=slave,
                stderr=slave,
                stdin=subprocess.DEVNULL,
                env=env,
                close_fds=True,
            ) as process,
        ):
            slave.close()

            _process_stream(
                stream_fileno=master.fileno(),
                output=sys.stdout.buffer,
            )

    else:
        # We use ``subprocess.PIPE`` + threads rather than passing
        # ``stdout=sys.stdout.buffer`` directly to ``Popen``.
        #
        # ``Popen`` accepts a file-like object for ``stdout``/``stderr``
        # only if it exposes a real OS file descriptor via ``fileno()``.
        # When test frameworks such as pytest replace ``sys.stdout`` with
        # a ``StringIO``-based capture object, ``sys.stdout.buffer.fileno()``
        # raises ``io.UnsupportedOperation``.
        #
        # By routing data through ``subprocess.PIPE`` we always get genuine
        # OS-level pipe file descriptors.  The background threads then read
        # from those descriptors and write into ``sys.stdout.buffer`` /
        # ``sys.stderr.buffer``, which may be the real terminal or a
        # test-framework capture object — either way the write is safe.
        # This preserves live streaming: output is forwarded chunk-by-chunk
        # rather than being buffered until the process exits.
        # The caller supplies the executable and arguments and must trust
        # both, including any shell they explicitly choose. This function
        # runs the command without adding a shell.
        with subprocess.Popen(  # noqa: S603
            args=command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            env=env,
        ) as process:
            stdout_pipe = unwrap(obj=process.stdout)
            stderr_pipe = unwrap(obj=process.stderr)

            with ThreadPoolExecutor(max_workers=2) as readers:
                stdout_reader = readers.submit(
                    _process_stream,
                    stream_fileno=stdout_pipe.fileno(),
                    output=sys.stdout.buffer,
                )
                stderr_reader = readers.submit(
                    _process_stream,
                    stream_fileno=stderr_pipe.fileno(),
                    output=sys.stderr.buffer,
                )
                try:
                    for reader in as_completed(
                        fs=[stdout_reader, stderr_reader]
                    ):
                        reader.result()
                except BaseException:
                    # Stop the writer before joining the other reader.
                    process.kill()
                    raise

    return_code = process.wait()

    return subprocess.CompletedProcess(
        args=command,
        returncode=return_code,
        stdout=None,
        stderr=None,
    )


@beartype
def _count_leading_newlines(*, s: str) -> int:
    """Count the number of leading newline characters in a string.

    Args:
        s: The input string.

    Returns:
        The number of leading newlines.
    """
    count = 0
    non_newline_found = False
    for char in s:
        if char == "\n" and not non_newline_found:
            count += 1
        else:
            non_newline_found = True
    return count


@beartype
def lstrip_newlines(*, input_string: str, number_of_newlines: int) -> str:
    """Remove a specified number of leading newlines from a string.

    Args:
        input_string: The input string to process.
        number_of_newlines: The number of leading newlines to remove.
            If the string has fewer leading newlines, all are removed.

    Returns:
        The string with at most ``number_of_newlines`` leading newlines
        removed.
    """
    num_leading = _count_leading_newlines(s=input_string)
    lines_to_remove = min(num_leading, number_of_newlines)
    return input_string[lines_to_remove:]
