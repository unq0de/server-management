#!/usr/bin/env python3
"""Stand-in for the root helpers (sm-admin, sm-fw, ...), systemctl and sudo during tests.

Every call is appended to $FAKE_DIR/calls.jsonl ({"prog", "args", "stdin"}).
The reply comes from $FAKE_DIR/responses.json: a list of rules
  {"prog": "sm-admin", "args": ["vms", "list"], "stdout": "...", "stderr": "", "code": 0, "sleep": 0}
"args" is a prefix match; the LAST matching rule wins (tests add rules on top of the defaults).
Without a matching rule a helper prints {} and exits 0. Nothing on the real system is touched.
"""
import json, os, sys, time

prog = os.path.basename(sys.argv[0])
args = sys.argv[1:]
fake = os.environ["FAKE_DIR"]
stdin = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()

with open(os.path.join(fake, "calls.jsonl"), "a") as f:
    f.write(json.dumps({"prog": prog, "args": args, "stdin": stdin}) + "\n")

try:
    with open(os.path.join(fake, "responses.json")) as f:
        rules = json.load(f)
except (OSError, ValueError):
    rules = []

rule = None
for r in rules:
    if r.get("prog") == prog and args[:len(r.get("args", []))] == r.get("args", []):
        rule = r
if rule is None:
    rule = {"stdout": "" if prog == "systemctl" else "{}"}

if rule.get("sleep"):
    time.sleep(rule["sleep"])
out = rule.get("stdout", "")
if not isinstance(out, str):
    out = json.dumps(out)
sys.stdout.write(out + ("\n" if out and not out.endswith("\n") else ""))
sys.stderr.write(rule.get("stderr", ""))
sys.exit(rule.get("code", 0))
