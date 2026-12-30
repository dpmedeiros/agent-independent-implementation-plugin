"""Run a command as a person at a terminal does: its stdin and stdout are a pseudo-terminal, and stderr is a pipe."""

import os
import pty
import signal
import subprocess
import termios
import threading
import time


def without_echo(terminal):
    """Keep the typed answer out of what the command appears to print."""
    settings = termios.tcgetattr(terminal)
    settings[3] &= ~termios.ECHO
    termios.tcsetattr(terminal, termios.TCSANOW, settings)


def read_until_closed(master, output):
    while True:
        try:
            data = os.read(master, 65536)
        except OSError:  # Linux reports a closed terminal as an error, macOS as an empty read.
            return
        if not data:
            return
        output.append(data)


def run_on_terminal(command, env, cwd, typed="", stdout_is_terminal=True, timeout=60):
    """Run the command with `typed` waiting on its terminal. Return a CompletedProcess whose stdout has plain newlines.

    With `stdout_is_terminal` false only stdin is the terminal, as in `improve timer on | cat`."""
    master, slave = pty.openpty()
    without_echo(slave)
    os.write(master, typed.encode("utf-8"))
    output = []
    reader = threading.Thread(target=read_until_closed, args=(master, output), daemon=True)
    reader.start()
    process = subprocess.Popen(command, env=env, cwd=cwd, stdin=slave, stderr=subprocess.PIPE, text=True,
                               stdout=slave if stdout_is_terminal else subprocess.PIPE, start_new_session=True)
    os.close(slave)
    try:
        piped, stderr = process.communicate(timeout=timeout)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        reader.join(timeout=10)
        os.close(master)
    shown = b"".join(output).decode("utf-8").replace("\r\n", "\n")
    return subprocess.CompletedProcess(command, process.returncode, shown if stdout_is_terminal else piped, stderr)


def heed_ctrl_c():
    """Undo, in a new child, the ignored SIGINT that a background shell passes on."""
    signal.signal(signal.SIGINT, signal.SIG_DFL)


class WaitingCommand:
    """A command on a terminal that a test answers only once it has asked, so other things can happen in between."""

    def __init__(self, command, env, cwd):
        self.command, self.output = command, []
        self.master, slave = pty.openpty()
        without_echo(slave)
        self.reader = threading.Thread(target=read_until_closed, args=(self.master, self.output), daemon=True)
        self.reader.start()
        self.process = subprocess.Popen(command, env=env, cwd=cwd, stdin=slave, stdout=slave, stderr=subprocess.PIPE,
                                        text=True, start_new_session=True, preexec_fn=heed_ctrl_c)
        os.close(slave)

    def shown(self):
        return b"".join(self.output).decode("utf-8", "replace").replace("\r\n", "\n")

    def wait_for(self, text, timeout=20):
        """Tell whether the command showed the text in time."""
        end = time.monotonic() + timeout
        while text not in self.shown() and self.process.poll() is None and time.monotonic() < end:
            time.sleep(0.02)
        return text in self.shown()

    def type(self, typed):
        """Type this and let the command go on."""
        os.write(self.master, typed.encode("utf-8"))

    def answer(self, typed, timeout=60):
        """Type this and return the ended command as a CompletedProcess."""
        self.type(typed)
        return self.finish(timeout)

    def finish(self, timeout=60):
        """Wait until the command ends and return it as a CompletedProcess."""
        _, stderr = self.process.communicate(timeout=timeout)
        self.reader.join(timeout=10)
        return subprocess.CompletedProcess(self.command, self.process.returncode, self.shown(), stderr)

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.communicate()
        self.reader.join(timeout=10)
        os.close(self.master)
