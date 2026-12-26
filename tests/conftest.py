"""What every test runs under: no test reaches another machine."""

import subprocess

import pytest

# The programs that reach one. bash, tar and git are run for real, on made-up files.
REACHES_OUT = ("adb", "ssh", "rsync")


@pytest.fixture(autouse=True)
def no_other_machine(monkeypatch):
    """A test that starts one of these for real fails, however the code starts it: a fake that
    stands in for `subprocess.run` alone once let a real rsync through."""
    def guarded(real):
        def call(command, *a, **k):
            if command and command[0] in REACHES_OUT:
                pytest.fail(f"ran {command}")
            return real(command, *a, **k)
        return call
    monkeypatch.setattr(subprocess, "run", guarded(subprocess.run))
    monkeypatch.setattr(subprocess, "Popen", guarded(subprocess.Popen))
