#!/usr/bin/env python3
"""CC-085 (#58): Claude Code permission requests become decisions in the Command Center.

Registered as a PermissionRequest hook. Claude Code runs it when it is about to ask for permission and
gives it the request as JSON on stdin (session_id, cwd, tool_name, tool_input, ...). This script:

  1. sends the request to the Command Center intake as a decision with Allow and Deny;
  2. keeps asking for the outcome until a person answers (that asking is also its heartbeat);
  3. prints the decision in the form Claude Code documents for this hook.

When the tool is AskUserQuestion, the agent is asking a multiple-choice question, not for permission. Each question
becomes its own card with the agent's options as buttons (plus a typed answer), and the answers go back to Claude Code
as the documented `answers` object, so the question is answered on the screen instead of in the terminal.

It never types into a terminal and never decides anything itself. If the Command Center cannot be
reached or refuses the event, it prints nothing and exits 0, so Claude Code's normal permission flow
applies exactly as if this hook were not installed. Standard library only.
"""
import hashlib, json, os, re, signal, subprocess, sys, time, urllib.error, urllib.parse, urllib.request, uuid

def load_env_file(path=None):
    """Off the server (a laptop), settings live in ~/.config/command-center/env as KEY=value lines, readable only by
    their owner. Values already in the environment win. On the server there is no such file and nothing changes."""
    path = path or os.path.expanduser("~/.config/command-center/env")
    try:
        with open(path) as f: lines = f.read().splitlines()
    except OSError:
        return
    for line in lines:
        k, sep, v = line.strip().partition("=")
        if sep and k and not k.startswith("#"): os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env_file()
URL = os.environ.get("CC_URL") or os.environ.get("CC_INTAKE_URL", "http://127.0.0.1:8080")
TOKEN_FILE = os.environ.get("CC_INTAKE_TOKEN_FILE", "/etc/command-center/intake.token")
POLL_SECONDS = float(os.environ.get("CC_HOOK_POLL_SECONDS", "5"))
MAX_WAIT = float(os.environ.get("CC_HOOK_MAX_WAIT_SECONDS", "0"))      # 0 keeps waiting; a number hands back to the normal prompt after that long
RISKY = re.compile(r"\brm\s+-[a-z]*r|\bgit\s+push\b|--force\b|\bsudo\b|\bdeploy|\bdrop\s+(table|database)\b|\btruncate\b|curl[^|]*\|\s*(ba)?sh|\bchmod\s+-R|\bmkfs\b|\bdd\s+if=", re.I)


REPO_COPY = "--repo-copy" in sys.argv
def yields_to_machine_install(name):
    """A copy of this hook that lives in a repository (run with --repo-copy) steps aside when the same hook is already
    installed for this user, as on Natacha's Mac and the server worker: otherwise every request would be sent twice."""
    home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")   # a second account keeps its own folder
    try:
        with open(os.path.join(home, "settings.json")) as f: return name in f.read()
    except OSError:
        return False


class Http:
    """The two calls the hook makes. Tests swap this for one that talks to the app directly."""
    def __init__(self, url=URL, token_file=TOKEN_FILE):
        self.url = url.rstrip("/")
        self.token = os.environ.get("CC_INTAKE_TOKEN", "").strip()
        self.headers = {"Content-Type": "application/json", "User-Agent": "cc-permission-hook"}
        if not self.token and REPO_COPY:
            # A cloud session: the environment's network secret adds the credentials to each request, so there are none here.
            if not (os.environ.get("CC_URL") or os.environ.get("CC_INTAKE_URL")): self.url = "https://command.swoon.ai"
        else:
            if not self.token:
                with open(token_file) as f: self.token = f.read().strip()
            self.headers["Authorization"] = "Bearer " + self.token
        if os.environ.get("CC_ACCESS_CLIENT_ID"):       # from outside the server, Cloudflare wants its service token too
            self.headers["CF-Access-Client-Id"] = os.environ["CC_ACCESS_CLIENT_ID"]
            self.headers["CF-Access-Client-Secret"] = os.environ.get("CC_ACCESS_CLIENT_SECRET", "")

    def _call(self, method, path, body=None):
        req = urllib.request.Request(self.url + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as r: return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            try: return e.code, json.load(e)
            except Exception: return e.code, {}

    def post(self, path, body): return self._call("POST", path, body)
    def get(self, path, params): return self._call("GET", path + "?" + urllib.parse.urlencode(params))


def repo_of(cwd):
    if os.environ.get("CC_REPO"): return os.environ["CC_REPO"]                  # a repository's own copy is told its name
    try:
        url = subprocess.run(["git", "-C", cwd, "config", "--get", "remote.origin.url"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return None
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", url)
    return m.group(1) if m else None


def summary(tool, inp):
    if tool == "Bash": return str(inp.get("command", ""))
    for k in ("file_path", "path", "url", "pattern", "query"):
        if inp.get(k): return str(inp[k])
    return ""


def build_event(payload, nonce=None):
    """One decision per permission request. The key is new every time, so an answer can never be reused for a later request."""
    tool = str(payload.get("tool_name") or "a tool")
    inp = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    cwd = str(payload.get("cwd") or "")
    what = " ".join(summary(tool, inp).split())
    title = f"Allow {tool}: {what}" if what else f"Allow {tool}"
    session = str(payload.get("session_id") or "unknown")
    digest = hashlib.sha256((tool + json.dumps(inp, sort_keys=True, default=str)).encode()).hexdigest()[:12]
    risky = tool == "Bash" and bool(RISKY.search(str(inp.get("command", ""))))
    ev = {
        "type": "human_decision_required",
        "key": f"claude-code:{re.sub(r'[^A-Za-z0-9._-]', '-', session)[:60]}:{digest}:{nonce or uuid.uuid4().hex[:12]}",
        "title": (title[:296] + "…") if len(title) > 297 else title + "?",
        "detail": ("Claude Code is asking permission in " + (cwd or "an unknown folder") + ".\n\n" + json.dumps(inp, indent=1, default=str))[:3900],
        "agent": os.environ.get("CC_AGENT_NAME") or ("Claude Code · " + (os.path.basename(cwd.rstrip("/")) or "session")),
        "session_id": session[:200],
        "category": "claude-code-permission",
        "severity": "high" if risky else "medium",
        "recommendation": {"option": "Read it first", "reason": "This hook cannot judge the request. Check what it will do before answering."},
        "options": [{"id": "approve", "label": "Allow", "effect": "Claude Code runs this one tool call."},
                    {"id": "reject", "label": "Deny", "effect": "The tool call is refused and Claude Code is told so."}],
        "allow_text": True,      # a typed answer denies the call and tells Claude what to do instead
    }
    repo = repo_of(cwd) if cwd else None
    if repo: ev["repo"] = repo
    return ev


def question_events(payload, nonce=None):
    """AskUserQuestion: one card per question, the agent's own options as the buttons. Returns [(event, question, {id: label})]."""
    inp = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    cwd = str(payload.get("cwd") or "")
    session = str(payload.get("session_id") or "unknown")
    repo = repo_of(cwd) if cwd else None
    nonce = nonce or uuid.uuid4().hex[:12]
    out = []
    questions = [q for q in inp.get("questions") or [] if isinstance(q, dict) and str(q.get("question") or "").strip()]
    for i, q in enumerate(questions):
        text = " ".join(str(q["question"]).split())
        options, labels, rec = [], {}, None
        for j, o in enumerate([o for o in q.get("options") or [] if isinstance(o, dict) and str(o.get("label") or "").strip()][:8]):
            label, effect = str(o["label"]).strip(), str(o.get("description") or "").strip()
            if rec is None and re.search(r"\(recommended\)", label + " " + effect, re.I): rec = label
            label = re.sub(r"\s*\(recommended\)\s*", " ", label, flags=re.I).strip() or label
            effect = re.sub(r"\s*\(recommended\)\s*", " ", effect, flags=re.I).strip()
            if rec is not None and rec == str(o["label"]).strip(): rec = label
            oid = "o%d" % (j + 1); labels[oid] = str(o["label"]).strip()       # Claude Code gets the label exactly as it wrote it
            options.append({"id": oid, "label": label[:200], **({"effect": effect[:500]} if effect else {})})
        if rec not in [o["label"] for o in options]: rec = None
        detail = "Claude Code is asking you a question in " + (cwd or "an unknown folder") + "."
        if len(questions) > 1: detail += " Question %d of %d." % (i + 1, len(questions))
        if q.get("multiSelect"): detail += " More than one can apply: pick one, or type the ones you want separated by commas."
        ev = {"type": "human_decision_required",
              "key": f"claude-code:{re.sub(r'[^A-Za-z0-9._-]', '-', session)[:60]}:ask:{nonce}:{i + 1}",
              "title": (text[:296] + "…") if len(text) > 297 else text,
              "detail": detail,
              "agent": os.environ.get("CC_AGENT_NAME") or ("Claude Code · " + (os.path.basename(cwd.rstrip("/")) or "session")),
              "session_id": session[:200], "category": "claude-code-question", "severity": "medium",
              "recommendation": {"option": rec, "reason": "The agent recommends this one."} if rec else {"option": "Your call", "reason": "The agent did not recommend an option."},
              "options": options, "allow_text": True}
        if repo: ev["repo"] = repo
        out.append((ev, str(q["question"]), labels))
    return out


class Withdrawn(BaseException):
    """Claude Code stopped this hook: the request was answered in its own window, or the session ended."""


def stop_on_signals():
    def stop(signum, frame): raise Withdrawn()
    for name in ("SIGTERM", "SIGINT", "SIGHUP", "SIGPIPE"):
        if hasattr(signal, name):
            try: signal.signal(getattr(signal, name), stop)
            except (ValueError, OSError): pass


def wait_for(ev, http, poll_seconds, sleep, max_wait):
    """Sends one card and waits for it to close. Returns the outcome, or None when the Command Center cannot help or time ran out."""
    status, body = http.post("/intake/events", ev)
    if status not in (200, 201) or not body.get("ok"): return None
    started = time.monotonic()
    try:
        while True:                                                             # keep waiting; each ask is the heartbeat
            status, out = http.get("/intake/events", {"key": ev["key"]})
            if status != 200: return None
            if max_wait and out.get("open") and time.monotonic() - started > max_wait:
                http.post("/intake/events/cancel", {"key": ev["key"]})          # hand back to the normal prompt, and clear the card
                return None
            if not out.get("open"): return out
            sleep(poll_seconds)
    except Withdrawn:
        try: http.post("/intake/events/cancel", {"key": ev["key"]})             # answered elsewhere: take the card off the screen now
        except BaseException: pass
        raise


def run_question(payload, http, poll_seconds, sleep, max_wait):
    """Asks each question on the screen. Every one must be answered, or nothing is said and the terminal asks as usual."""
    cards = question_events(payload)
    if not cards: return None
    answers, done = {}, []
    for ev, question, labels in cards:
        out = wait_for(ev, http, poll_seconds, sleep, max_wait)
        text = ((out or {}).get("text") or "").strip()
        answer = text or labels.get((out or {}).get("option") or "")
        if not out or out.get("state") not in ("approved", "answered", "resolved") or not answer:
            return None
        answers[question] = answer; done.append(ev["key"])
    for key in done: http.post("/intake/events/ack", {"key": key})
    updated = dict(payload["tool_input"], answers=answers)                      # the original questions, plus the answers
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow", "updatedInput": updated}}}


def decision_output(outcome):
    """The documented PermissionRequest output for an answer, or None when there is nothing to tell Claude Code."""
    state, text = outcome.get("state"), (outcome.get("text") or "").strip()
    if state == "approved": d = {"behavior": "allow"}
    elif state == "declined": d = {"behavior": "deny", "message": "Denied in the Command Center."}
    elif state == "answered" and text: d = {"behavior": "deny", "message": "Not approved. Instead: " + text}
    else: return None             # expired, canceled or unknown: say nothing, the normal flow applies
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": d}}


def run(payload, http, poll_seconds=POLL_SECONDS, sleep=time.sleep, max_wait=MAX_WAIT):
    if payload.get("hook_event_name") != "PermissionRequest": return None     # Stop and the rest are never requests for approval
    if payload.get("tool_name") == "AskUserQuestion": return run_question(payload, http, poll_seconds, sleep, max_wait)
    ev = build_event(payload)
    out = wait_for(ev, http, poll_seconds, sleep, max_wait)
    if not out: return None
    result = decision_output(out)
    if result: http.post("/intake/events/ack", {"key": ev["key"]})              # the answer has been handed to Claude Code
    return result


def main():
    try:
        if REPO_COPY and yields_to_machine_install("cc_permission_hook.py"): return 0
        payload = json.load(sys.stdin)
        stop_on_signals()
        result = run(payload, Http())
    except Withdrawn:
        return 0
    except Exception:
        result = None                                                           # any failure: stay out of the way
    if result: print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
