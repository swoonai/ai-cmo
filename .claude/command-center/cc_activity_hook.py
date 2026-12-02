#!/usr/bin/env python3
"""Claude Code hook: tells the Command Center what this session is doing, for the agent rail on the ambient screen.

Wire it to SessionStart, UserPromptSubmit, PostToolUse, Stop and SessionEnd. It reads the hook's JSON on stdin and
sends one small report: started, given a prompt, used a tool, finished its turn, ended.

It must never get in the way of the session:
  - it prints nothing (on UserPromptSubmit anything printed would be added to the prompt) and always exits 0;
  - it gives up after 3 seconds;
  - tool reports are sent at most once every 30 seconds per session.
What leaves the machine: the session id (and a subagent's id, when the hook runs inside one), the folder name, the repository, the account label (when set), the tool's name, the first 160
characters of the prompt, and, when a turn ends, the last paragraph the agent wrote (up to 200 characters), so the
screen can show what it is waiting on. The server removes anything that looks like a credential. No tool input or output.
When no account label is set, the computer's name too (as tools/cswap-report.sh sends it), so the server can tell the
Mac that runs cswap from the server and from cloud sessions and show which cswap account the session is on (#145).
Standard library only. Settings come from the same place as cc_permission_hook.py.
"""
import hashlib, json, os, re, socket, subprocess, sys, tempfile, time, urllib.request

URL = os.environ.get("CC_URL", "http://127.0.0.1:8080")
TOKEN_FILE = os.environ.get("CC_INTAKE_TOKEN_FILE", "/etc/command-center/intake.token")
EVENTS = {"SessionStart": "start", "UserPromptSubmit": "prompt", "PostToolUse": "tool", "Stop": "stop", "SessionEnd": "end"}
TOOL_EVERY = 30
REPO_COPY = "--repo-copy" in sys.argv


def yields_to_machine_install(name):
    """A copy of this hook that lives in a repository (run with --repo-copy) steps aside when the same hook is already
    installed for this user, as on Natacha's Mac and the server worker: otherwise every request would be sent twice."""
    home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")   # a second account keeps its own folder
    try:
        with open(os.path.join(home, "settings.json")) as f: return name in f.read()
    except OSError:
        return False


def load_env_file(path=None):
    path = path or os.path.expanduser("~/.config/command-center/env")
    try:
        with open(path) as f: lines = f.read().splitlines()
    except OSError:
        return
    for line in lines:
        k, sep, v = line.strip().partition("=")
        if sep and k and not k.startswith("#"): os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def repo_of(cwd):
    if os.environ.get("CC_REPO"): return os.environ["CC_REPO"]                  # a repository's own copy is told its name
    try:
        url = subprocess.run(["git", "-C", cwd, "config", "--get", "remote.origin.url"], capture_output=True, text=True, timeout=2).stdout.strip()
    except Exception:
        return None
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", url)
    return m.group(1) if m else None


def too_soon(session, now=None, every=TOOL_EVERY, folder=None):
    """True when a tool report for this session went out less than `every` seconds ago. Marks now otherwise."""
    now = now or time.time()
    mark = os.path.join(folder or tempfile.gettempdir(), "cc-activity-" + hashlib.sha256(session.encode()).hexdigest()[:16])
    try:
        if now - os.path.getmtime(mark) < every: return True
    except OSError:
        pass
    try:
        with open(mark, "w"): pass
        os.utime(mark, (now, now))
    except OSError:
        pass
    return False


def last_said(payload, limit=200, tail=400_000):
    """The closing paragraph of the agent's last message this turn: usually its question or its next step."""
    text = payload.get("last_assistant_message")
    if not isinstance(text, str) or not text.strip():
        text = ""
        try:
            path = str(payload.get("transcript_path") or "")
            with open(path, "rb") as f:
                f.seek(0, 2); size = f.tell(); f.seek(max(0, size - tail))
                lines = f.read().decode("utf-8", "replace").splitlines()
            for line in reversed(lines):
                try: row = json.loads(line)
                except ValueError: continue                       # the first line of the tail may be cut in half
                if row.get("type") != "assistant": continue
                parts = (row.get("message") or {}).get("content") or []
                said = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"] if isinstance(parts, list) else [str(parts)]
                if any(x.strip() for x in said): text = "\n".join(said); break
        except Exception:
            return None
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paras: return None
    last = re.sub(r"^[#>*\-\s]+", "", paras[-1]).replace("**", "").replace("`", "")
    return (last[:limit - 1] + "…") if len(last) > limit else (last or None)


def account_label(env=None):
    """Which Claude account this session runs on, when this Mac uses more than one (tools/claude-accounts.sh).
    CC_ACCOUNT names it; otherwise a second account's own settings folder does (~/.claude-swoon reads "swoon").
    The default folder with no name set gives nothing, so a single-account machine reports exactly as before."""
    env = os.environ if env is None else env
    name = (env.get("CC_ACCOUNT") or "").strip()
    if not name and env.get("CLAUDE_CONFIG_DIR"):
        base = os.path.basename(env["CLAUDE_CONFIG_DIR"].rstrip("/")).lstrip(".")
        name = re.sub(r"^claude[-_]?", "", base) or base
    return re.sub(r"[^\w .@-]", "", name)[:40] or None


def computer_name(platform=None):
    """This computer's name, found the way tools/cswap-report.sh finds it (`scutil --get ComputerName`, else the host
    name), so the two match on the Mac. None when neither can be read."""
    if (platform or sys.platform) == "darwin":
        try:
            name = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=0.5).stdout.strip()
            if name: return name[:80]
        except Exception:
            pass
    try:
        return socket.gethostname().strip()[:80] or None
    except Exception:
        return None


def with_host(report, name=None):
    """The report, plus `host` when it names no account: an explicit label already says which account it is."""
    if report and not report.get("account"):
        host = (name or computer_name)()
        if host: report["host"] = host
    return report


def build(payload, cwd_repo=repo_of):
    event = EVENTS.get(payload.get("hook_event_name"))
    session = str(payload.get("session_id") or "")
    if not event or not session: return None
    cwd = str(payload.get("cwd") or "")
    out = {"event": event, "session_id": session[:200],
           "agent": os.environ.get("CC_AGENT_NAME") or ("Claude Code · " + (os.path.basename(cwd.rstrip("/")) or "session"))}
    account = account_label()
    if account: out["account"] = account
    if event in ("start", "prompt") and cwd:
        repo = cwd_repo(cwd)
        if repo: out["repo"] = repo
    if event == "prompt":
        text = " ".join(str(payload.get("prompt") or "").split())
        if text: out["task"] = text[:160]
    if event == "tool" and payload.get("tool_name"): out["detail"] = str(payload["tool_name"])[:60]
    if event == "stop":
        said = last_said(payload)
        if said: out["said"] = said
    # A hook fired inside a subagent names it (Claude Code's `agent_id`), so the office files it under this session
    # rather than as a worker of its own (#130). The rail ignores the field.
    if isinstance(payload.get("agent_id"), str) and payload["agent_id"].strip(): out["agent_id"] = payload["agent_id"].strip()[:200]
    return out


def send(report, url=None, timeout=3):
    load_env_file()
    token = os.environ.get("CC_INTAKE_TOKEN", "").strip()
    headers = {"Content-Type": "application/json", "User-Agent": "cc-activity-hook"}
    cloud = not token and REPO_COPY          # a cloud session: the environment's network secret adds the credentials
    if not cloud:
        if not token:
            with open(TOKEN_FILE) as f: token = f.read().strip()
        headers["Authorization"] = "Bearer " + token
    if os.environ.get("CC_ACCESS_CLIENT_ID"):
        headers["CF-Access-Client-Id"] = os.environ["CC_ACCESS_CLIENT_ID"]
        headers["CF-Access-Client-Secret"] = os.environ.get("CC_ACCESS_CLIENT_SECRET", "")
    base = (url or os.environ.get("CC_URL") or ("https://command.swoon.ai" if cloud else URL)).rstrip("/")
    req = urllib.request.Request(base + "/intake/activity", method="POST", data=json.dumps(report).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout): pass


def main():
    try:
        if REPO_COPY and yields_to_machine_install("cc_activity_hook.py"): return 0
        payload = json.load(sys.stdin)
        report = build(payload)
        if report and not (report["event"] == "tool" and too_soon(report["session_id"])):
            send(with_host(report))
    except BaseException:
        pass                                                     # a report that cannot be sent is simply not sent
    return 0


if __name__ == "__main__":
    sys.exit(main())
