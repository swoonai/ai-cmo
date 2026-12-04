#!/usr/bin/env python3
"""Ask Natacha a question on the Command Center ambient screen and wait for her answer.

For agents that run outside the Command Center server (cloud sessions). Standard library only.

    python3 cc_ask.py --title "Which headline goes forward?" \\
        --detail "Both say the same thing. One is plain, one has more personality." \\
        --option plain="Plain and direct" --option warm="Warm and playful:More personality, slightly longer" \\
        --recommend plain --reason "It tested better on the last page" --allow-text --repo swoonai/callswift

It prints one line of JSON and exits 0 when she answers:
    {"answered": true, "option": "warm", "text": null, "state": "answered"}
With no --option it is a plain yes or no, and "option" is "approve" or "reject".
It keeps waiting until she answers. Exit 2 means the Command Center could not be reached or refused the question;
then ask in your own chat instead. Never treat a missing answer as a yes.

Credentials. In a Claude Code cloud session, store them as a network secret on the cloud environment for the host
command.swoon.ai (headers Authorization: Bearer <cloud intake token>, CF-Access-Client-Id, CF-Access-Client-Secret).
The agent proxy then adds them to each request and this script, and the session, never see them: set nothing here.
Elsewhere, the same three values can come from the environment instead:
    CC_URL                     default https://command.swoon.ai
    CC_INTAKE_TOKEN, CC_ACCESS_CLIENT_ID, CC_ACCESS_CLIENT_SECRET
"""
import argparse, json, os, sys, time, urllib.error, urllib.parse, urllib.request, uuid


def load_env_file(path=None):
    """On a laptop the three values live in ~/.config/command-center/env (written by tools/setup-mac.sh).
    Values already in the environment win. In a cloud session there is no such file and the network secret does the work."""
    path = path or os.path.expanduser("~/.config/command-center/env")
    try:
        with open(path) as f: lines = f.read().splitlines()
    except OSError:
        return
    for line in lines:
        k, sep, v = line.strip().partition("=")
        if sep and k and not k.startswith("#"): os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class Http:
    def __init__(self):
        load_env_file()
        self.url = os.environ.get("CC_URL", "https://command.swoon.ai").rstrip("/")
        self.headers = {"Content-Type": "application/json", "User-Agent": "cc-ask"}
        if os.environ.get("CC_INTAKE_TOKEN"): self.headers["Authorization"] = "Bearer " + os.environ["CC_INTAKE_TOKEN"]
        if os.environ.get("CC_ACCESS_CLIENT_ID"):
            self.headers["CF-Access-Client-Id"] = os.environ["CC_ACCESS_CLIENT_ID"]
            self.headers["CF-Access-Client-Secret"] = os.environ.get("CC_ACCESS_CLIENT_SECRET", "")

    def _call(self, method, path, body=None):
        req = urllib.request.Request(self.url + path, method=method, headers=self.headers, data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=20) as r: return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            try: return e.code, json.load(e)
            except Exception: return e.code, {}

    def post(self, path, body): return self._call("POST", path, body)
    def get(self, path, params): return self._call("GET", path + "?" + urllib.parse.urlencode(params))


def build_event(a, nonce=None):
    options = []
    for raw in a.option or []:
        oid, _, rest = raw.partition("=")
        label, _, effect = rest.partition(":")
        if not oid.strip() or not label.strip(): raise SystemExit("--option must look like id=Label or id=Label:What it does")
        options.append({"id": oid.strip(), "label": label.strip(), **({"effect": effect.strip()} if effect.strip() else {})})
    ev = {"type": "human_decision_required", "key": f"ask:{(a.agent or 'agent').replace(' ', '-')[:40]}:{nonce or uuid.uuid4().hex[:16]}",
          "title": a.title, "agent": a.agent or os.environ.get("CC_AGENT_NAME") or "Cloud agent", "severity": a.severity,
          "recommendation": {"option": a.recommend, "reason": a.reason or ""}, "options": options, "allow_text": bool(a.allow_text)}
    for k in ("detail", "repo", "category"):
        if getattr(a, k): ev[k] = getattr(a, k)
    if not ev["recommendation"]["reason"]: del ev["recommendation"]["reason"]
    return ev


def ask(ev, http, poll_seconds=5, sleep=time.sleep, patience=6):
    """Posts the question and waits for the answer. Returns the result dict, or None when the Command Center cannot help."""
    status, body = http.post("/intake/events", ev)
    if status not in (200, 201) or not body.get("ok"):
        sys.stderr.write("Command Center refused the question: %s %s\n" % (status, body.get("error", "")))
        return None
    misses = 0
    while True:
        status, out = http.get("/intake/events", {"key": ev["key"]})
        if status != 200:
            misses += 1                                   # a blip must not lose the question; a long outage ends the wait
            if misses > patience: return None
        else:
            misses = 0
            if not out.get("open"):
                answered = out.get("state") in ("approved", "declined", "answered")
                if answered: http.post("/intake/events/ack", {"key": ev["key"]})
                option = out.get("option") or {"approved": "approve", "declined": "reject"}.get(out.get("state"))
                return {"answered": answered, "option": option if answered else None, "text": out.get("text"), "state": out.get("state")}
        sleep(poll_seconds)


def parser():
    p = argparse.ArgumentParser(description="Ask a question on the Command Center ambient screen and wait for the answer.")
    p.add_argument("--title", required=True, help="the question, one line")
    p.add_argument("--detail", help="what she needs to know to decide")
    p.add_argument("--option", action="append", help='id=Label or id=Label:What it does. Repeat for each choice. Omit for a plain yes or no.')
    p.add_argument("--recommend", required=True, help="the option id (or approve/reject) you recommend")
    p.add_argument("--reason", help="why you recommend it")
    p.add_argument("--allow-text", action="store_true", help="let her type a different answer")
    p.add_argument("--repo", help="owner/name the question is about")
    p.add_argument("--agent", help="who is asking, as she knows you")
    p.add_argument("--severity", default="medium", choices=["low", "medium", "high", "critical"])
    p.add_argument("--category", help="deploy, migration, payment, publication, credentials or permissions force a second confirmation")
    return p


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        result = ask(build_event(a), Http())
    except Exception as e:
        sys.stderr.write("Could not reach the Command Center: %s\n" % type(e).__name__); return 2
    if result is None: return 2
    print(json.dumps(result)); return 0


if __name__ == "__main__":
    sys.exit(main())
