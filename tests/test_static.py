import ast, glob, json, re, shutil, subprocess, sys
from pathlib import Path
import pytest
from conftest import BACKEND, ROOT
from app import i18n

NODE = shutil.which("node")


@pytest.mark.parametrize("script", ["install.sh", "restart.sh", "stop.sh", "installer/common.sh"])
def test_shell_syntax(script):
    p = subprocess.run(["bash", "-n", str(ROOT / script)], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed")
def test_shellcheck_install():
    p = subprocess.run(["shellcheck", "-S", "error", str(ROOT / "install.sh")], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout


@pytest.mark.skipif(not NODE, reason="node not installed")
@pytest.mark.parametrize("js", sorted(p.name for p in (ROOT / "frontend/js").glob("*.js")))
def test_js_syntax(js):
    p = subprocess.run([NODE, "--check", str(ROOT / "frontend/js" / js)], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


@pytest.mark.parametrize("helper", ["sm-admin", "sm-fw", "sm-share", "sm-drive", "sm-power", "sm-systemctl"])
def test_helpers_compile_and_run_isolated(helper):
    text = (BACKEND / helper).read_text()
    compile(text, helper, "exec")
    assert text.startswith("#!/usr/bin/python3 -I\n"), "root helpers must run in isolated mode (no PYTHONPATH, no user site)"


def test_every_helper_is_installed_and_allowed():
    install = (ROOT / "install.sh").read_text()
    sudoers = (BACKEND / "gen_sudoers.py").read_text()
    for h in ("sm-admin", "sm-fw", "sm-share", "sm-drive", "sm-power", "sm-systemctl"):
        assert f'install -m 0755 -o root -g root "$PROJECT/backend/{h}" /usr/local/sbin/{h}' in install, h
        assert f"/usr/local/sbin/{h}" in sudoers, h


def test_caddy_template():
    t = (ROOT / "Caddyfile.in").read_text()
    assert "server.local" not in t and t.count("@IP@") >= 3
    assert t.count("{") == t.count("}")
    rendered = t.replace("@IP@", "10.1.2.3")
    assert "default_sni 10.1.2.3" in rendered and "http://10.1.2.3 {" in rendered and "10.1.2.3 {" in rendered
    assert "/Caddyfile" in (ROOT / ".gitignore").read_text().split()


def test_install_ip_detection_command():
    p = subprocess.run(["bash", "-c", "ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \\([0-9.]*\\).*/\\1/p'"],
                       capture_output=True, text=True)
    if p.stdout.strip():
        assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", p.stdout.strip())


SAME_IN_EN = {"{c} CPU · {m} GB", "Details", "Hardware", "Firmware: {f}", "CD/DVD", "Snapshots", "Name (optional)", "Name", "RAM (GB)",
              "Firmware", "UEFI + TPM (Windows 11)", "{n}: {l}", "Port {p}", "{a} {w}?", "Live", "Status"}


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_frontend_texts_translated():
    p = subprocess.run([NODE, str(Path(__file__).parent / "frontend/i18n_check.js"), str(ROOT / "frontend")], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    d = json.loads(p.stdout)
    assert d["checked"] > 500
    missing = sorted({m["text"] for m in d["missing"]} - SAME_IN_EN)
    assert not missing, "German UI texts without English translation (add them to frontend/js/i18n.js):\n" + "\n".join(missing)


def _messages():
    """User-facing literals: error constructors and message/error/summary values in the backend and the root helpers.
    In f-strings every placeholder becomes "7" (fits both the digit and the text patterns in app/i18n.py)."""
    def lit(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(v.value if isinstance(v, ast.Constant) else "7" for v in node.values)
        return None
    out = []
    for f in sorted(glob.glob(str(BACKEND / "app/*.py")) + glob.glob(str(BACKEND / "sm-*"))):
        for n in ast.walk(ast.parse(Path(f).read_text())):
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in {"HTTPException", "AdminError", "FwError", "ShareError", "DriveError"}:
                args = [a for a in n.args if not (isinstance(a, ast.Constant) and isinstance(a.value, int))]
                if args and (s := lit(args[0])) is not None:
                    out.append((Path(f).name, n.lineno, s))
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if isinstance(k, ast.Constant) and k.value in ("message", "error", "summary") and (s := lit(v)) is not None:
                        out.append((Path(f).name, n.lineno, s))
    return out


TEMPLATES = {"7: erlaubt sind 7 bis 7"}


def test_backend_messages_translated():
    msgs = _messages()
    assert len(msgs) > 200
    missing = [f"{f}:{line}: {s}" for f, line, s in msgs
               if re.search(r"[A-Za-zÄÖÜäöü]", s) and s not in TEMPLATES and i18n.t(s, "en") == s]
    assert not missing, "Messages without English translation (add them to backend/app/i18n.py):\n" + "\n".join(missing)


def test_translation_tables_are_sane():
    assert all(isinstance(k, str) and isinstance(v, str) and v for k, v in i18n.EN.items())
    for rx, en in i18n.PATTERNS:
        assert rx.pattern.startswith("^") and rx.pattern.endswith("$"), rx.pattern
        groups = rx.groups
        for ref in re.findall(r"\\(\d)", en):
            assert int(ref) <= groups, (rx.pattern, en)
    assert i18n.t("Unbekannter Text", "en") == "Unbekannter Text"
    assert i18n.t("{n} Dateien", n=3) == "3 Dateien"


def test_range_messages_translated():
    fields = set(re.findall(r'int_in\(.*"([^"]+)"\)\s*$', (BACKEND / "sm-admin").read_text(), re.M))
    assert fields == {"CPU-Kerne", "Arbeitsspeicher (MB)", "Festplatte (GB)"}
    for what in fields:
        for msg in (f"{what}: erlaubt sind 1 bis 8", f"Ungültiger Wert für {what}"):
            assert i18n.t(msg, "en") != msg and not re.search(r"[äöü]|Kerne|Arbeitsspeicher|Festplatte", i18n.t(msg, "en")), msg
