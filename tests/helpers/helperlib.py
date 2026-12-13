"""Load the root helpers (files without .py) as modules and replace the function that runs commands with a
scripted fake. Nothing here runs virsh, ufw, samba, mount, apt or systemctl for real."""
import importlib.machinery, importlib.util, subprocess
from pathlib import Path
import pytest

BACKEND = Path(__file__).resolve().parents[2] / "backend"


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(BACKEND / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Runner:
    """Scripted replacement for run(): rules are (args prefix, reply) and the LAST matching rule wins.
    reply = (code, stdout, stderr), a string (stdout, code 0) or a function(args) -> one of those."""

    def __init__(self):
        self.rules, self.calls = [], []

    def on(self, prefix, reply):
        self.rules.append((list(prefix), reply))
        return self

    def __call__(self, args, *a, **kw):
        args = list(args)
        self.calls.append(args)
        reply = (0, "", "")
        for prefix, r in self.rules:
            if args[:len(prefix)] == prefix:
                reply = r
        if callable(reply):
            reply = reply(args)
        if isinstance(reply, str):
            reply = (0, reply, "")
        code, out, err = reply
        return subprocess.CompletedProcess(args, code, out, err)

    def find(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


@pytest.fixture
def runner():
    return Runner()
