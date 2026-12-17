#!/usr/bin/env python3
"""Self-check for scripts/claude-account: pool pick order, exhausted skip,
reset-time parsing, mirror links, unknown-name detection, resume args,
desktop copies and launchers.
Run: python3 test_claude_account.py"""
import datetime as dt
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
d = Path(tempfile.mkdtemp())
os.environ["AGENT_HOME"] = str(d / ".agent-home")
os.environ["AGENT_HOME_CONFIG"] = str(d / ".agent-home/config.json")
os.environ["CLAUDE_ACCOUNT_BASE"] = str(d / ".claude")
os.environ["CLAUDE_ACCOUNT_APP"] = str(d / "Claude.app")
os.environ["CLAUDE_ACCOUNT_SUPPORT"] = str(d / "support")
os.environ["CLAUDE_ACCOUNT_LAUNCHERS"] = str(d / "launchers")
spec = importlib.util.spec_from_loader("ca", importlib.machinery.SourceFileLoader("ca", str(REPO / "scripts" / "claude-account")))
ca = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ca)

(d / ".agent-home").mkdir()
(d / ".claude").mkdir()
for n in ("skills", "projects", "plugins"):
    (d / ".claude" / n).mkdir()
(d / ".claude" / "settings.json").write_text("{}")
(d / ".claude" / "scheduled-tasks").mkdir()
(d / ".claude" / "settings.json.bak").write_text("{}")
(d / ".claude" / "sessions").mkdir()
json.dump({"accounts": [
    {"name": "claude-personal", "provider": "anthropic-sub", "config_dir": str(d / ".claude"), "spill_to": ["work"]},
    {"name": "claude-work", "provider": "anthropic-sub", "config_dir": str(d / ".claude-work"), "spill_to": ["personal"]},
    {"name": "claude-work-2", "provider": "anthropic-sub", "config_dir": str(d / ".claude-work-2")},
    {"name": "openrouter", "provider": "openai-key"},
]}, open(d / ".agent-home/config.json", "w"))

# pools derive from the name suffix; a trailing number is not a pool
assert ca.pools() == ["personal", "work"], ca.pools()
assert [a["name"] for a in ca.accounts() if a["pool"] == "work"] == ["claude-work", "claude-work-2"]
assert ca.by_name("work-2")["dir"] == d / ".claude-work-2"

# pick: config order, whatever the headroom readings say; exhausted skipped
assert ca.pick("work")["name"] == "claude-work"
ca._write_json(ca.STATE / "feed/claude-work.json", {"rate_limits": {"seven_day": {"used_percentage": 80}}, "at": time.time()})
ca._write_json(ca.STATE / "feed/claude-work-2.json", {"rate_limits": {"seven_day": {"used_percentage": 20}}, "at": time.time()})
assert ca.pick("work")["name"] == "claude-work"
assert ca.pick("work", exclude=["claude-work"])["name"] == "claude-work-2"
ca._write_json(ca.STATE / "exhausted/claude-work.json", {"until": time.time() + 3600})
assert ca.pick("work")["name"] == "claude-work-2"
ca._write_json(ca.STATE / "exhausted/claude-work-2.json", {"until": time.time() + 3600})
assert ca.pick("work") is None
assert [c["pool"] for c in ca.candidates_for(ca.by_name("claude-work"))] == ["personal"]

# next_account: own pool first, then the spill pool, then nothing; earliest reset across all
assert ca.next_account("work")["name"] == "claude-personal"
ca._write_json(ca.STATE / "exhausted/claude-personal.json", {"until": time.time() + 7200})
assert ca.next_account("work") is None
assert ca.next_account("personal") is None
assert abs(ca.earliest_reset() - (time.time() + 3600)) < 5
note = {"session_id": "sid", "from": "claude-work", "pool": "work", "next": "claude-personal",
        "until": time.time() + 3600, "text": "You've hit your session limit · resets 7pm", "created": time.time()}
msg = ca.resume_message(note, ca.by_name("claude-personal"))
assert msg.startswith("[claude-account] This conversation moved from claude-work to claude-personal")
assert "resumeFromRunId" in msg and "Do not ask whether to continue." in msg
(ca.STATE / "exhausted/claude-personal.json").unlink()

# clear drops the mark; prefer reorders the pool in config.json
assert ca.clear("work-2") == 0
assert ca.pick("work")["name"] == "claude-work-2"
assert ca.clear("claude-work") == 0
assert ca.pick("work")["name"] == "claude-work"
assert ca.prefer("work-2") == 0
assert [a["name"] for a in ca.accounts() if a["pool"] == "work"] == ["claude-work-2", "claude-work"]
assert ca.pick("work")["name"] == "claude-work-2"
assert ca.prefer("work") == 0
assert [a["name"] for a in ca.accounts() if a["pool"] == "work"] == ["claude-work", "claude-work-2"]
assert ca.prefer("nobody") == 1

# reset parsing
now = dt.datetime(2026, 9, 13, 20, 0)  # a Sunday
t = ca.parse_reset("You've hit your session limit · resets 4:20am (America/Mexico_City)", now)
assert dt.datetime.fromtimestamp(t) == dt.datetime(2026, 9, 14, 4, 20), dt.datetime.fromtimestamp(t)
t = ca.parse_reset("You've hit your weekly limit · resets Mon 12:00am", now)
assert dt.datetime.fromtimestamp(t) == dt.datetime(2026, 9, 14, 0, 0)
t = ca.parse_reset("resets Sun 9pm", now)
assert dt.datetime.fromtimestamp(t) == dt.datetime(2026, 9, 13, 21, 0)
t = ca.parse_reset("You've hit your weekly limit · resets Sep 16 at 1pm (America/New_York)", now)
assert dt.datetime.fromtimestamp(t) == dt.datetime(2026, 9, 16, 13, 0)
t = ca.parse_reset("resets Jan 2 at 1pm", dt.datetime(2026, 12, 31, 10, 0))
assert dt.datetime.fromtimestamp(t) == dt.datetime(2027, 1, 2, 13, 0)
assert ca.parse_reset("no time here", now) is None

# mirror: shared items linked into every non-default dir; real files untouched
(d / ".claude-work").mkdir()
(d / ".claude-work" / "plugins").mkdir()  # a real folder must not be replaced
ca.mirror()
assert (d / ".claude-work/skills").resolve() == (d / ".claude/skills").resolve()
assert (d / ".claude-work-2/settings.json").resolve() == (d / ".claude/settings.json").resolve()
assert not (d / ".claude-work/plugins").is_symlink()
assert not (d / ".claude-work/sessions").exists()  # private item never linked

# unknown names: recipe rulings and private patterns
assert ca.unknown_names() == ["scheduled-tasks"], ca.unknown_names()
ca.rule("scheduled-tasks", share=True)
assert ca.unknown_names() == []
assert (d / ".claude-work/scheduled-tasks").is_symlink()

# resume args keep flags and values, drop prompt / rc / earlier resume
assert ca._resume_args(["rc"], "sid") == ["--resume", "sid", "--remote-control"]
assert ca._resume_args(["--permission-mode", "acceptEdits", "do the thing", "-c"], "sid") == \
    ["--resume", "sid", "--permission-mode", "acceptEdits"]
assert ca._resume_args(["--resume", "old", "--model", "opus"], "sid") == ["--resume", "sid", "--model", "opus"]
# the starting message goes first, ahead of --remote-control's optional name slot
assert ca._resume_args(["rc"], "sid", "moved") == ["moved", "--resume", "sid", "--remote-control"]
assert ca._resume_args(["--dangerously-skip-permissions"], "sid", "moved") == \
    ["moved", "--resume", "sid", "--dangerously-skip-permissions"]

# env: the default account launches with the variable unset, never set to its path
assert "CLAUDE_CONFIG_DIR" not in ca.env_for(ca.by_name("claude-personal"), {"CLAUDE_CONFIG_DIR": "x"})
assert ca.env_for(ca.by_name("claude-work"), {})["CLAUDE_CONFIG_DIR"] == str(d / ".claude-work")
assert ca.account_of_env({})["name"] == "claude-personal"
assert ca.account_of_env({"CLAUDE_CONFIG_DIR": str(d / ".claude-work-2")})["name"] == "claude-work-2"

# limit messages: "hit" and "reached" both count; the server's own throttling does not
assert ca.LIMIT_RE.search("You've reached your Fable limit. Run /usage-credits to continue")
assert not ca.LIMIT_RE.search("API Error: Server is temporarily limiting requests (not your usage limit)")

# live usage check: the latest reset among limits at 100%, None when all have room
import contextlib
import urllib.request
_script, _urlopen = ca.SCRIPT, urllib.request.urlopen
(d / "bin").mkdir()
(d / "bin/claude-token.sh").write_text("#!/bin/sh\nprintf tok\n")
(d / "bin/claude-token.sh").chmod(0o755)
ca.SCRIPT = d / "bin/claude-account"
soon, later = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=h) for h in (2, 30))
usage = {"limits": [
    {"kind": "weekly_all", "percent": 40, "resets_at": later.isoformat()},
    {"kind": "weekly_scoped", "percent": 100, "resets_at": later.isoformat()},
    {"kind": "session", "percent": 100, "resets_at": soon.isoformat()},
    {"kind": "weekly_all", "percent": 100, "resets_at": "2020-01-01T00:00:00+00:00"},  # stale reading
]}
urllib.request.urlopen = lambda req, timeout: contextlib.nullcontext(io.BytesIO(json.dumps(usage).encode()))
assert ca.live_until(ca.by_name("claude-work")) == later.timestamp()
usage["limits"] = usage["limits"][3:]
assert ca.live_until(ca.by_name("claude-work")) is None
usage["limits"] = [{"kind": "weekly_all", "percent": 40, "resets_at": later.isoformat()}]
usage["limits"] = usage["limits"][:1]
assert ca.live_until(ca.by_name("claude-work")) is None
ca.SCRIPT, urllib.request.urlopen = _script, _urlopen

# pick: an unmarked account the live check finds used up is marked and skipped
_live = ca.live_until
ca.live_until = lambda a: time.time() + 600 if a["name"] == "claude-work" else None
assert ca.pick("work")["name"] == "claude-work-2"
assert ca._read_json(ca.STATE / "exhausted/claude-work.json")["text"].startswith("usage check:")
(ca.STATE / "exhausted/claude-work.json").unlink()
ca.live_until = _live

# status line: below 100% it clears only the marks it wrote, never a per-model limit
os.environ["CLAUDE_CONFIG_DIR"] = str(d / ".claude-work")
low = json.dumps({"rate_limits": {"five_hour": {"used_percentage": 10}, "seven_day": {"used_percentage": 20}}})
for text, kept in (("You've reached your Fable limit.", True), ("status line: window at 100%", False)):
    ca._write_json(ca.STATE / "exhausted/claude-work.json", {"until": time.time() + 600, "text": text})
    sys.stdin = io.StringIO(low)
    ca.feed([])
    assert (ca.STATE / "exhausted/claude-work.json").exists() == kept, text
sys.stdin = sys.__stdin__
(ca.STATE / "exhausted/claude-work.json").unlink(missing_ok=True)
del os.environ["CLAUDE_CONFIG_DIR"]
print("claude-account self-check ok")

# login: a new account gets pool, directory, mirror links and the email/plan recorded
stub = d / "claude-stub"
stub.write_text('#!/bin/bash\nif [ "$1 $2" = "auth status" ]; then echo \'{"loggedIn": true, "email": "third@example.com", "subscriptionType": "max"}\'; fi\nexit 0\n')
stub.chmod(0o755)
ca.CLAUDE_BIN = str(stub)
assert ca._next_name("work") == "claude-work-3"
assert ca._next_name("consulting") == "claude-consulting"
assert ca.login(None, "work") == 0
entry = next(e for e in json.load(open(d / ".agent-home/config.json"))["accounts"] if e["name"] == "claude-work-3")
assert entry["login"] == "third@example.com" and entry["plan"] == "max" and entry["pool"] == "work", entry
assert entry["spill_to"] == ["personal"]  # inherited from the pool's siblings
assert (d / ".claude-work-3/projects").resolve() == (d / ".claude/projects").resolve()
assert ca.login("claude-work-3", None) == 0  # re-sign an existing account
print("login self-check ok")

# limit-hit: the hook marks the account, writes the handoff note with the spill account
# when its own pool is out, and announces; the kill step is skipped for an unknown tty
import io
import subprocess
import sys
os.environ["CLAUDE_ACCOUNT_TTY"] = "ttysTEST"
os.environ.pop("CLAUDE_CODE_ENTRYPOINT", None)  # set when the suite runs inside a desktop app session
ca.notify = lambda text: None
for n in ("claude-personal", "claude-work", "claude-work-2", "claude-work-3"):
    (ca.STATE / f"exhausted/{n}.json").unlink(missing_ok=True)
ca._write_json(ca.STATE / "exhausted/claude-work-2.json", {"until": time.time() + 3600})
ca._write_json(ca.STATE / "exhausted/claude-work-3.json", {"until": time.time() + 3600})
payload = {"session_id": "s1", "cwd": "/tmp", "last_assistant_message": "You've hit your session limit · resets 11:59pm"}
os.environ["CLAUDE_CONFIG_DIR"] = str(d / ".claude-work")
sys.stdin = io.StringIO(json.dumps({**payload, "agent_id": "a1"}))
assert ca.limit_hit() == 0
assert not ca.exhausted_until("claude-work")  # a subagent's failure marks nothing
assert not ca.handoff_path("ttysTEST").exists()
sys.stdin = io.StringIO(json.dumps(payload))
assert ca.limit_hit() == 0
sys.stdin = sys.__stdin__
assert ca.exhausted_until("claude-work")
note = ca._read_json(ca.handoff_path("ttysTEST"))
assert note["from"] == "claude-work" and note["next"] == "claude-personal", note
assert "moved from claude-work to claude-personal" in ca.resume_message(note, ca.by_name("claude-personal"))
ca.handoff_path("ttysTEST").unlink()

# a desktop app conversation opens in the next account's copy through the resume link:
# no handoff note, no reply window; an id that is not a session id opens nothing
_desktop, _announce, opened, said = ca.desktop, ca.announce, [], []
ca.desktop = lambda target, url=None: opened.append((target, url)) or 0
ca.announce = said.append
os.environ["CLAUDE_CODE_ENTRYPOINT"] = "claude-desktop"
sid = "11111111-2222-4333-8444-555555555555"
for session_id in (sid, "s1; rm -rf"):
    sys.stdin = io.StringIO(json.dumps({**payload, "session_id": session_id}))
    assert ca.limit_hit() == 0
sys.stdin = sys.__stdin__
assert opened == [("claude-personal", f"claude://resume?session={sid}")], opened
assert "open in the claude-personal desktop app" in said[0] and "--resume s1" in said[1], said
assert not ca.handoff_path("ttysTEST").exists()
del os.environ["CLAUDE_CODE_ENTRYPOINT"]
ca.desktop, ca.announce = _desktop, _announce

# a text the Messages app refuses lands in the limit log
_guid, _osa = ca._chat_guid, ca._osascript
ca._chat_guid, ca._osascript = (lambda: "any;-;+15550100"), (lambda args, timeout: "Can't get chat id")
assert ca.imessage_send("hello") is False
assert json.loads((ca.STATE / "limit-hits.log").read_text().splitlines()[-1])["imessage_error"] == "Can't get chat id"
ca._chat_guid, ca._osascript = _guid, _osa
del os.environ["CLAUDE_CONFIG_DIR"]
print("limit-hit self-check ok")

# reply window: the announcement lists every account with headroom, default first; a reply
# picks by number or name; a single option or no reply keeps the default
(ca.STATE / "exhausted/claude-work-3.json").unlink()
os.environ["CLAUDE_CONFIG_DIR"] = str(d / ".claude-work")
sys.stdin = io.StringIO(json.dumps(payload))
assert ca.limit_hit() == 0
sys.stdin = sys.__stdin__
del os.environ["CLAUDE_CONFIG_DIR"]
note = ca._read_json(ca.handoff_path("ttysTEST"))
assert note["next"] == "claude-work-3" and note["choices"] == ["claude-work-3", "claude-personal"], note
ca.handoff_path("ttysTEST").unlink()
ca._write_json(ca.STATE / "exhausted/claude-work-3.json", {"until": time.time() + 3600})
assert ca.parse_choice("2", ["a", "b"]) == "b" and ca.parse_choice(" B ", ["a", "b"]) == "b"
assert ca.parse_choice("3", ["a", "b"]) is None and ca.parse_choice("thanks", ["a", "b"]) is None
blob = b"\x08NSString\x01\x94\x84\x01+\x81" + (300).to_bytes(2, "little") + b"x" * 300 + b"\x86"
assert ca._typedstream_text(blob) == "x" * 300 and ca._typedstream_text(b"NSString\x01+\x02hi") == "hi"
assert ca._typedstream_text(b"NSString\x01") == "" and ca._typedstream_text(b"NSString+") == ""
assert "Reply" not in ca.choice_prompt(["a"]) and "1 a (default), 2 b" in ca.choice_prompt(["a", "b"])
assert ca.await_choice({"choices": ["a"], "created": time.time()}) is None
ca.imessage_replies = lambda since: ["sure", "2"]
assert ca.await_choice({"choices": ["claude-personal", "claude-work-3"], "created": time.time()})["name"] == "claude-work-3"
ca.imessage_replies = lambda since: []
ca.CHOICE_WINDOW = 1
assert ca.await_choice({"choices": ["claude-personal", "claude-work-3"], "created": time.time()}) is None
print("reply-window self-check ok")

# run loop: the stub Claude hits the limit on its first launch; the loop relaunches the same
# session on the spill account with the starting message first, then exits when no note follows
for n in ("claude-personal", "claude-work"):
    (ca.STATE / f"exhausted/{n}.json").unlink(missing_ok=True)
log = d / "launches.log"
(d / "payload.json").write_text(json.dumps(payload))
stub.write_text(
    "#!/bin/bash\n"
    f'echo "${{CLAUDE_CONFIG_DIR:-unset}}|$*" >> "{log}"\n'
    f'if [ "$(wc -l < "{log}" | tr -d " ")" = 1 ]; then\n'
    f"  \"{REPO / 'scripts' / 'claude-account'}\" limit-hit < \"{d / 'payload.json'}\"\n"
    "fi\nexit 0\n")
ca.my_tty = lambda: "ttysTEST"
sys.stdin = io.StringIO("")
assert ca.run("work", ["--permission-mode", "acceptEdits"]) == 0
sys.stdin = sys.__stdin__
def launches():
    return [l for l in log.read_text().splitlines() if l.startswith(("unset|", f"{d / '.claude-work'}|"))]
assert launches()[0] == f"{d / '.claude-work'}|--permission-mode acceptEdits", launches()
assert launches()[1].startswith("unset|[claude-account] This conversation moved from claude-work to claude-personal"), launches()
assert log.read_text().rstrip().endswith("--resume s1 --permission-mode acceptEdits"), log.read_text()
assert len(launches()) == 2, launches()

# two accounts have headroom: without a reply the loop takes the default after the window;
# a reply naming the other account relaunches there instead
for reply, moved_to in (([], "claude-work-3"), (["2"], "claude-personal")):
    log.unlink()
    for n in ("claude-personal", "claude-work", "claude-work-3"):
        (ca.STATE / f"exhausted/{n}.json").unlink(missing_ok=True)
    ca.imessage_replies = lambda since, reply=reply: reply
    sys.stdin = io.StringIO("")
    assert ca.run("work", []) == 0
    sys.stdin = sys.__stdin__
    assert f"This conversation moved from claude-work to {moved_to}" in log.read_text(), log.read_text()
ca.imessage_replies = lambda since: []
ca._write_json(ca.STATE / "exhausted/claude-work-3.json", {"until": time.time() + 3600})
print("reply-window run-loop self-check ok")

# every account out: the loop sleeps until the earliest reset, then relaunches
log.unlink()
(ca.STATE / "exhausted/claude-work.json").unlink()
_sleep = time.sleep
time.sleep = lambda s: _sleep(min(s, 4))  # the loop's 60 s floor would only slow the check
ca._write_json(ca.STATE / "exhausted/claude-personal.json", {"until": time.time() + 3})
ca._write_json(ca.STATE / "exhausted/claude-work-2.json", {"until": time.time() + 3600})
ca._write_json(ca.STATE / "exhausted/claude-work-3.json", {"until": time.time() + 3600})
t0 = time.time()
sys.stdin = io.StringIO("")
assert ca.run("work", []) == 0
sys.stdin = sys.__stdin__
assert launches()[0].startswith(str(d / ".claude-work") + "|") and launches()[1].startswith("unset|[claude-account]"), launches()
assert time.time() - t0 >= 3, "should have waited for the personal reset"
print("run-loop self-check ok")

# auth: runs directly on the caller's directory even when the pool would pick another
auth_stub = d / "claude-auth-stub"
auth_stub.write_text('#!/bin/bash\necho "${CLAUDE_CONFIG_DIR:-unset}|$*"\n')
auth_stub.chmod(0o755)
for n in ("claude-personal", "claude-work"):
    (ca.STATE / f"exhausted/{n}.json").unlink(missing_ok=True)
r = subprocess.run([str(REPO / "scripts" / "claude-account"), "run", "auto", "--", "auth", "login"],
                   env={**os.environ, "CLAUDE_ACCOUNT_BIN": str(auth_stub), "CLAUDE_CONFIG_DIR": str(d / ".claude-work-2")},
                   capture_output=True, text=True, check=True)
assert r.stdout.strip() == f"{d / '.claude-work-2'}|auth login", r.stdout
print("auth pass-through self-check ok")

# desktop: the default account runs the installed app; every other account runs
# a badged clone on its own data directory with the update policy in place
import plistlib

def write_app(version):
    (d / "Claude.app/Contents").mkdir(parents=True, exist_ok=True)
    with open(d / "Claude.app/Contents/Info.plist", "wb") as fh:
        plistlib.dump({"CFBundleVersion": version, "CFBundleIdentifier": "com.example.claude"}, fh)

write_app("1")
personal, work, work2 = (ca.by_name(n) for n in ("claude-personal", "claude-work", "claude-work-2"))
assert [ca.desktop_badge(a) for a in (work, work2)] == ["W", "W2"]
assert ca.desktop_badge({"name": "claude-personal-2", "pool": "personal"}) == "2"
assert ca.desktop_data_dir(personal) == d / "support/Claude"
assert ca.desktop_data_dir(work2) == d / "support/Claude-Work-2"

week = {"kind": "weekly_all", "group": "weekly", "percent": 61, "resets_at": "2030-01-01T14:00:00+00:00", "scope": None}
fable = {"kind": "weekly_scoped", "group": "weekly", "percent": 100, "resets_at": "2030-01-01T14:00:00+00:00",
         "scope": {"model": {"id": None, "display_name": "Fable"}, "surface": None}}
reset = ca._fmt_until(dt.datetime.fromisoformat("2030-01-01T14:00:00+00:00").timestamp())
assert ca.limit_note(work, [week, fable]) == \
    f"claude-work: Fable limit reached, resets {reset}. Other models have 39% of the week left."
assert ca.limit_note(work, [dict(week, percent=100), fable]) == \
    f"claude-work: weekly limit reached, resets {reset}; Fable limit reached, resets {reset}."
assert ca.limit_note(work, [week]) is None and ca.limit_note(work, None) is None

# a pool with every account at a limit opens the one whose other models still answer
_pick, _limits = ca.pick, ca.usage_limits
ca.pick = lambda pool, exclude=(): None
ca.usage_limits = lambda a: [dict(week, percent=100)] if a["name"] == "claude-work" else [week, fable]
assert ca.desktop_account("work")["name"] == "claude-work-2"
ca.usage_limits = lambda a: [dict(week, percent=100)]
assert ca.desktop_account("work")["name"] == "claude-work"
ca.pick = lambda pool, exclude=(): next(a for a in ca.accounts() if a["pool"] == pool)
ca.usage_limits = lambda a: [week]

if sys.platform == "darwin":
    calls, icons, running = [], [], [False]
    ca._set_icon = lambda badge, target: icons.append((badge, Path(target).name))
    ca._app_running = lambda app: running[0]
    _run = subprocess.run
    def fake_run(cmd, **kw):
        if cmd[0] == "cp":
            return _run(cmd, **kw)
        calls.append((cmd, kw.get("env")))
        return subprocess.CompletedProcess(cmd, 0, "", "")
    ca.subprocess.run = fake_run
    os.environ["CLAUDE_CODE_SESSION_ID"] = "leak"
    try:
        clone = d / "support/claude-account-desktop/apps/Claude W.app"
        data = d / "support/Claude-Work"
        assert ca.desktop("work") == 0
        cmd, env = next(c for c in calls if c[0][0] == "open")
        assert cmd == ["open", "-a", str(clone), "--env", f"CLAUDE_CONFIG_DIR={d / '.claude-work'}",
                       "--args", f"--user-data-dir={data}"], cmd
        assert not [k for k in env if k.startswith(("CLAUDE", "ANTHROPIC"))], env
        assert ca._bundle(clone)["CFBundleVersion"] == "1" and icons == [("W", "Claude W.refreshing")], icons
        policy = d / "support/Claude-Work-3p/configLibrary"
        meta = json.load(open(policy / "_meta.json"))
        assert json.load(open(policy / f"{meta['appliedId']}.json")) == {"disableAutoUpdates": True}
        ca.block_updates(data)
        assert json.load(open(policy / "_meta.json")) == meta, "an existing configuration is left alone"

        # a clone behind the installed app is rebuilt, but never while it runs
        write_app("2")
        running[0] = True
        assert ca.desktop("work") == 0 and ca._bundle(clone)["CFBundleVersion"] == "1"
        running[0] = False
        assert ca.desktop("work") == 0 and ca._bundle(clone)["CFBundleVersion"] == "2" and len(icons) == 2

        calls.clear()
        assert ca.desktop("personal") == 0
        assert [c[0] for c in calls if c[0][0] == "open"] == [["open", "-a", str(d / "Claude.app")]], calls

        # a link goes before --args, which hands everything after it to the app
        calls.clear()
        assert ca.desktop("claude-work", url="claude://resume?session=x") == 0
        assert next(c[0] for c in calls if c[0][0] == "open")[3:] == [
            "--env", f"CLAUDE_CONFIG_DIR={d / '.claude-work'}", "claude://resume?session=x",
            "--args", f"--user-data-dir={data}"], calls
        assert ca.desktop("nowhere") == 1

        # the data directory last signed in as another account
        (d / ".claude-work/.claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "work"}}))
        (data / "config.json").parent.mkdir(parents=True, exist_ok=True)
        (data / "config.json").write_text(json.dumps({"lastKnownAccountUuid": "personal"}))
        assert ca.desktop_login_mismatch(work)
        (data / "config.json").write_text(json.dumps({"lastKnownAccountUuid": "work"}))
        assert not ca.desktop_login_mismatch(work)

        # launchers: one regular app per pool; an app of another origin is kept in backups
        old = d / "launchers/Claude Work.app/Contents"
        old.mkdir(parents=True)
        with open(old / "Info.plist", "wb") as fh:
            plistlib.dump({"CFBundleIdentifier": "com.example.old", "LSUIElement": True}, fh)
        icons.clear()
        ca.install_launchers()
        ca.install_launchers()
        info = ca._bundle(d / "launchers/Claude Work.app")
        assert info["CFBundleIdentifier"] == "com.agent-home.claude-desktop.work" and "LSUIElement" not in info, info
        exe = d / "launchers/Claude Work.app/Contents/MacOS/launcher"
        assert os.access(exe, os.X_OK) and exe.read_text().rstrip().endswith('claude-account" desktop work')
        kept = [p for p in (d / ".agent-home/backups").iterdir() if p.name.startswith("Claude Work.app.")]
        assert len(kept) == 1 and ca._bundle(kept[0])["CFBundleIdentifier"] == "com.example.old", kept
        assert ("", "Claude Personal.app") in icons and ("W", "Claude Work.app") in icons, icons
    finally:
        ca.subprocess.run = _run
        del os.environ["CLAUDE_CODE_SESSION_ID"]
ca.pick, ca.usage_limits = _pick, _limits
print("desktop self-check ok")

# teleport: the launch goes to the account that holds the cloud session, found by a
# hook-free `--teleport` in an empty directory; the relaunch after a limit resumes the
# local copy instead of teleporting again
assert ca.teleport_id(["--teleport", "session_x", "--model", "opus"]) == "session_x"
assert ca.teleport_id(["--teleport=cse_y"]) == "cse_y"
assert ca.teleport_id(["--teleport"]) is None and ca.teleport_id(["-c"]) is None
assert ca._resume_args(["--teleport", "session_x", "--model", "opus"], "sid") == ["--resume", "sid", "--model", "opus"]
assert ca._resume_args(["--teleport=session_x"], "sid") == ["--resume", "sid"]
fake = d / "fake-claude"
fake.write_text(
    "#!/bin/sh\n"
    '[ "$(ls -A)" ] && { echo "probe ran outside an empty dir" >&2; exit 2; }\n'
    'case "$*" in *disableAllHooks*) ;; *) echo "hooks on" >&2; exit 2;; esac\n'
    f'[ "$CLAUDE_CONFIG_DIR" = "{d / ".claude-work-2"}" ] && '
    '{ echo "Error: Input must be provided" >&2; exit 1; }\n'
    'echo "Session not found: $3" >&2; exit 1\n')
fake.chmod(0o755)
_bin, ca.CLAUDE_BIN = ca.CLAUDE_BIN, str(fake)
try:
    assert ca.session_owner("session_x", "personal")["name"] == "claude-work-2"
    fake.write_text('#!/bin/sh\necho "Session not found: $4" >&2; exit 1\n')
    assert ca.session_owner("session_x", "work") is None
finally:
    ca.CLAUDE_BIN = _bin
print("teleport self-check ok")
