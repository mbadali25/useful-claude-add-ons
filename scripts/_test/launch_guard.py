"""The only way bootstrap-port.py and installer-python-isolated.py start a program.

They run installers. One started with no usable python, as root, calls apt-get by name, so a
PATH that leads to the host's own would really install (CLDDEV-359). A Guard keeps a folder of
stand-ins for the package managers, builds every environment with it before the host's PATH, and
its launch() refuses an environment in which a folder of the host comes first. What a stand-in
was asked to do is recorded, and problems() makes that a failure.
"""
import ast
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

PACKAGE_MANAGERS = ("apt", "apt-get", "sudo", "doas", "dpkg", "dnf", "yum", "apk", "brew", "winget",
                    "choco", "scoop", "pip", "pip3")


class Unguarded(Exception):
    """A program was about to start with the host's package managers in reach."""


class Guard:
    """One temporary directory, for everything a suite writes, and the stand-ins in it."""

    def __init__(self, prefix):
        self.base = pathlib.Path(tempfile.mkdtemp(prefix=prefix)).resolve()
        self.folder, self.log = self.base / "guard", self.base / "package-managers"
        self.folder.mkdir()
        for name in PACKAGE_MANAGERS:
            self._program(name, f"echo \"{name} $* (in $PWD)\" >> '{self.log.as_posix()}'\nexit 1\n")
            if os.name == "nt":   # what PowerShell and a native program find
                (self.folder / f"{name}.cmd").write_text(
                    f'@echo {name} %* (in %CD%)>>"{self.log}"\n@exit /b 1\n', encoding="utf-8")
        if os.name != "nt":   # so that no launcher lacks a python because the host's PATH does
            self._program("python3", f'exec "{sys.executable}" "$@"\n')

    def _program(self, name, body):
        path = self.folder / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8", newline="\n")
        path.chmod(0o755)

    def path(self, *first):
        """`first`, which may only be folders of the suite, the stand-ins, then the host's PATH."""
        return os.pathsep.join([*map(str, first), str(self.folder), os.environ["PATH"]])

    def env(self, *first, **more):
        return dict(os.environ, PATH=self.path(*first), **more)

    def _refuse_host_folders(self, env, cwd):
        for entry in env["PATH"].split(os.pathsep):
            folder = pathlib.Path(cwd, entry).resolve()   # a relative one is found from cwd
            if folder == self.folder:
                return
            if self.base not in folder.parents:
                raise Unguarded(f"{entry or 'an empty entry'} is on PATH before the stand-ins")

    def launch(self, argv, env, cwd, **options):
        self._refuse_host_folders(env, cwd)
        if "input" not in options:
            options["stdin"] = subprocess.DEVNULL
        return subprocess.run(argv, env=env, cwd=cwd, check=False, capture_output=True,
                              **{"timeout": 300, **options})

    def reached(self):
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""

    def problems(self, suite):
        """(what should hold, whether it does, what was found), for the end of a suite."""
        tree = ast.parse(pathlib.Path(suite).read_text(encoding="utf-8"))
        direct = [node.lineno for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                  and "subprocess" in (getattr(node, "module", ""), *(name.name for name in node.names))]
        return [("no package manager was started", not self.reached(), self.reached()),
                ("programs are started through launch_guard only", not direct,
                 f"subprocess is imported on line {direct}")]

    def close(self):
        shutil.rmtree(self.base, ignore_errors=True)
