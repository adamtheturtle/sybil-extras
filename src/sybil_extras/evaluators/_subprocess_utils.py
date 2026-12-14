"""Internal utilities for running shell commands and handling output.

These helpers are shared across evaluators within this package and are not
part of the public API.
"""

import contextlib
import errno
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from io import BytesIO
from pathlib import Path
from typing import IO

from beartype import beartype
from unopt import unwrap

from sybil_extras.evaluators import _windows_subprocess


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
def _stream_output(
    *,
    process: subprocess.Popen[bytes],
    master: int | None,
    workers: ThreadPoolExecutor,
    timeout: float | None,
) -> int:
    """Share one deadline between output draining and process exit."""
    if master is not None:
        streams = {master: sys.stdout.buffer}
    else:
        streams = {
            unwrap(obj=process.stdout).fileno(): sys.stdout.buffer,
            unwrap(obj=process.stderr).fileno(): sys.stderr.buffer,
        }

    futures = [
        workers.submit(
            _process_stream,
            stream_fileno=fd,
            output=output,
        )
        for fd, output in streams.items()
    ]

    def wait_for_exit() -> None:
        """Wait alongside the readers even if both streams close early."""
        _ = process.wait()

    futures.append(workers.submit(wait_for_exit))
    done, pending = wait(
        fs=futures, timeout=timeout, return_when=FIRST_EXCEPTION
    )
    for future in done:
        future.result()
    if bool(pending) and timeout is not None:
        raise subprocess.TimeoutExpired(cmd=process.args, timeout=timeout)
    return process.wait()


@beartype
def _stop_command(
    *, process: subprocess.Popen[bytes], limited: bool, job: int | None
) -> None:
    """Stop writers even if the direct child has already exited."""
    if sys.platform != "win32":  # pragma: no branch
        if limited:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
    elif job is not None:  # pragma: no cover
        _windows_subprocess.terminate_job(job=job)
    process.kill()


@beartype
def run_command(
    *,
    command: list[str | Path],
    env: Mapping[str, str] | None,
    open_pty: Callable[[], tuple[int, int]] | None,
    timeout: float | None,
) -> subprocess.CompletedProcess[bytes]:
    """Stream a command's output, optionally through a pseudo-terminal.

    Args:
        command: The command and arguments to execute.
        env: Environment variables, or None to inherit the environment.
        open_pty: Open a pseudo-terminal, or use pipes if None.
        timeout: Seconds for execution and output, or None for no limit.

    Returns:
        The completed process with output already forwarded.

    Raises:
        TimeoutExpired: If the command or its output exceeds the deadline.
        BaseException: Other failures are propagated after cleanup.
    """
    with contextlib.ExitStack() as cleanup:
        job = None
        flags = 0
        slave = None
        master = None
        destination = subprocess.PIPE
        if open_pty is not None:
            master, destination = open_pty()
            _ = cleanup.callback(os.close, fd=master)
            slave = cleanup.enter_context(
                cm=os.fdopen(fd=destination, mode="wb")
            )
        elif (
            sys.platform == "win32" and timeout is not None
        ):  # pragma: no cover
            job = cleanup.enter_context(cm=_windows_subprocess.job_object())
            flags = _windows_subprocess.CREATE_SUSPENDED

        # The caller supplies and must trust the executable and arguments.
        with (
            subprocess.Popen(  # noqa: S603
                args=command,
                stdout=destination,
                stderr=destination,
                stdin=subprocess.DEVNULL,
                env=env,
                start_new_session=timeout is not None
                and sys.platform != "win32",
                creationflags=flags,
            ) as process,
            ThreadPoolExecutor(max_workers=3) as workers,
        ):
            if slave is not None:
                slave.close()
            try:
                if (
                    sys.platform == "win32" and job is not None
                ):  # pragma: no cover
                    _windows_subprocess.start_in_job(job=job, pid=process.pid)
                return_code = _stream_output(
                    process=process,
                    master=master,
                    workers=workers,
                    timeout=timeout,
                )
            except BaseException:
                # Stop writers before joining readers. Descendants may still
                # hold output open after the direct child has exited.
                _stop_command(
                    process=process, limited=timeout is not None, job=job
                )
                raise

    return subprocess.CompletedProcess(args=command, returncode=return_code)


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
