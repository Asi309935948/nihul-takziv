"""Approval channel: a GitHub Issue per proposal. The owner answers "כן" or
"לא" in a comment (works from the GitHub phone app), and the execute
workflow acts on it. Without GITHUB_TOKEN (a local run) nothing is sent:
the issue text is only printed."""
import json
import os
import urllib.error
import urllib.request

LABEL = "invest-proposal"


def _api(method, path, body=None):
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    req = urllib.request.Request(
        "https://api.github.com/repos/%s%s" % (repo, path),
        data=json.dumps(body).encode() if body is not None else None, method=method,
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                 "User-Agent": "invest-bot"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read()
            return json.loads(txt) if txt else {}
    except urllib.error.HTTPError as e:
        if e.code == 422 and path == "/labels":  # label already exists
            return {}
        raise


def enabled():
    return bool(os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPOSITORY"))


def open_proposal_issue(title, body):
    if not enabled():
        print("[local run: no issue opened]\n" + title + "\n" + body)
        return None
    _api("POST", "/labels", {"name": LABEL, "color": "f5b942",
                             "description": "הצעת מסחר שמחכה לאישור"})
    for old in _api("GET", "/issues?state=open&labels=%s&per_page=50" % LABEL) or []:
        comment(old["number"], "⌛ ההצעה הזו הוחלפה בהצעה חדשה ולא תבוצע.")
        close(old["number"])
    issue = _api("POST", "/issues", {"title": title, "body": body, "labels": [LABEL]})
    return issue["number"]


def comment(number, text):
    if number is None or not enabled():
        print("[comment] " + text)
        return
    _api("POST", "/issues/%d/comments" % number, {"body": text})


def close(number):
    if number is None or not enabled():
        return
    _api("PATCH", "/issues/%d" % number, {"state": "closed"})
