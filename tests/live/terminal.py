"""A program in a terminal of its own, which a live test types into and reads, on Windows, Linux and macOS."""

import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

ROWS, COLUMNS = 45, 130


class Terminal:
    """A program in a terminal of its own. text is all it has shown, without the codes for colors and places."""

    def __init__(self, command: Sequence[str], env: Mapping[str, str], cwd: Path) -> None:
        self._shown = b""
        self._start(command, env, cwd)
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    @property
    def text(self) -> str:
        shown = self._shown.decode("utf-8", "replace")
        return re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[\[(][0-9;?<>=]*[ -/]*[@-~]|\r", "", shown)

    def type(self, text: str) -> None:
        os.write(self._input, text.encode())

    def wait(self, pattern: str, seconds: float = 60, *, after: int = 0) -> None:
        """Wait until the program shows the pattern, in what comes after that many characters of text."""
        wait_for(lambda: re.search(pattern, self.text[after:]) is not None, seconds, f"{pattern!r} on the screen", self)

    def _read(self) -> None:
        while True:
            try:
                data = os.read(self._output, 65536)
            except OSError:
                return
            if not data:
                return
            self._shown += data
            if b"\x1b[6n" in data:  # where is the cursor?
                os.write(self._input, b"\x1b[1;1R")

    if sys.platform == "win32":

        def _start(self, command: Sequence[str], env: Mapping[str, str], cwd: Path) -> None:
            import ctypes
            import msvcrt
            from ctypes import wintypes

            class StartupInfo(ctypes.Structure):  # STARTUPINFOEXW
                _fields_ = [
                    ("size", wintypes.DWORD),
                    ("names", wintypes.LPWSTR * 3),
                    ("numbers", wintypes.DWORD * 7),
                    ("flags", wintypes.DWORD),
                    ("show", wintypes.WORD),
                    ("reserved_size", wintypes.WORD),
                    ("reserved", ctypes.c_void_p),
                    ("handles", wintypes.HANDLE * 3),
                    ("attributes", ctypes.c_void_p),
                ]

            class ProcessInfo(ctypes.Structure):  # PROCESS_INFORMATION
                _fields_ = [
                    ("process", wintypes.HANDLE),
                    ("thread", wintypes.HANDLE),
                    ("process_id", wintypes.DWORD),
                    ("thread_id", wintypes.DWORD),
                ]

            windows = self._windows = ctypes.WinDLL("kernel32", use_last_error=True)
            windows.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            windows.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            windows.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
            windows.ClosePseudoConsole.restype = None

            its_input, self._input = os.pipe()
            self._output, its_output = os.pipe()
            self._console = ctypes.c_void_p()
            handles = [wintypes.HANDLE(msvcrt.get_osfhandle(end)) for end in (its_input, its_output)]
            size = wintypes.DWORD(ROWS << 16 | COLUMNS)
            if windows.CreatePseudoConsole(size, *handles, wintypes.DWORD(0), ctypes.byref(self._console)):
                raise SystemExit("Windows can't make a terminal")
            os.close(its_input)
            os.close(its_output)

            needed = ctypes.c_size_t()
            windows.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(needed))
            attributes = ctypes.create_string_buffer(needed.value)
            windows.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(needed))
            in_console = ctypes.c_size_t(0x00020016)  # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
            pointer = ctypes.c_size_t(ctypes.sizeof(ctypes.c_void_p))
            windows.UpdateProcThreadAttribute(attributes, 0, in_console, self._console, pointer, None, None)
            start, self._process = StartupInfo(), ProcessInfo()
            start.size = ctypes.sizeof(start)
            start.flags = 0x100  # STARTF_USESTDHANDLES, with none: else it gets this program's, if those are redirected
            start.attributes = ctypes.cast(attributes, ctypes.c_void_p)
            block = ctypes.create_unicode_buffer("".join(f"{name}={value}\0" for name, value in env.items()) + "\0")
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            flags = 0x00080000 | 0x400  # EXTENDED_STARTUPINFO_PRESENT, CREATE_UNICODE_ENVIRONMENT
            if not windows.CreateProcessW(
                None, line, None, None, False, flags, block, str(cwd), ctypes.byref(start), ctypes.byref(self._process)
            ):
                raise ctypes.WinError(ctypes.get_last_error())

        def ended(self) -> bool:
            return bool(self._windows.WaitForSingleObject(self._process.process, 0) == 0)

        def close(self) -> None:
            """Stop the program, if it is still running."""
            if not self.ended():
                self._windows.TerminateProcess(self._process.process, 1)
            self._windows.ClosePseudoConsole(self._console)
            self._reader.join(5)

    else:

        def _start(self, command: Sequence[str], env: Mapping[str, str], cwd: Path) -> None:
            import fcntl
            import pty
            import struct
            import termios

            self._output, its_end = pty.openpty()
            self._input = self._output
            fcntl.ioctl(its_end, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLUMNS, 0, 0))
            # The terminal has to be the program's own before it starts
            own = (
                "import fcntl, os, sys, termios\n"
                "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
                "os.execvp(sys.argv[1], sys.argv[1:])"
            )
            self._process = subprocess.Popen(
                [sys.executable, "-c", own, *command],
                stdin=its_end,
                stdout=its_end,
                stderr=its_end,
                env={**env, "TERM": "xterm-256color"},
                cwd=cwd,
                start_new_session=True,
            )
            os.close(its_end)

        def ended(self) -> bool:
            return self._process.poll() is not None

        def close(self) -> None:
            """Stop the program, if it is still running."""
            if not self.ended():
                self._process.kill()
            self._process.wait()
            # Closing it while the other thread reads can hang on macOS
            self._reader.join(5)
            if not self._reader.is_alive():
                os.close(self._output)


def wait_for(what: Callable[[], bool], seconds: float, name: str, terminal: Terminal) -> None:
    end = time.monotonic() + seconds
    while not what():
        if time.monotonic() > end:
            raise SystemExit(
                f"waited {seconds:.0f} seconds for {name}. The end of the screen:\n{terminal.text[-1500:]}"
            )
        time.sleep(0.1)
