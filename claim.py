"""Reads where a GitHub owner wants to be paid, from a file only they can write.

The file is equal-footing.txt in the owner's public repository named .github, on its default branch. It holds one line:
`pay-to: ` and a link or address, or `decline`. The same file works for every anchor, so there is no code to copy."""
import json
import re
import urllib.error
import urllib.request

FILE = "equal-footing.txt"
API = "https://api.github.com"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A renamed account or a repository that was handed over redirects to someone else, so never follow."""

    def redirect_request(self, *args):
        return None


def fetch(path, kind="application/vnd.github+json"):
    """The bytes at this GitHub API path, or None if there is nothing there."""
    ask = urllib.request.Request(API + path, headers={"Accept": kind, "User-Agent": "equal-footing"})
    try:
        with urllib.request.build_opener(NoRedirect).open(ask, timeout=20) as r:
            return r.read(100_000)
    except urllib.error.HTTPError as e:
        if e.code in (404, 409):  # 409: the repository is empty
            return None
        if e.code in (301, 302, 307, 308):
            raise ValueError("GitHub says this account or repository has moved, so it proves nothing") from None
        raise ValueError(f"GitHub answered {e.code}; try again later") from None


def read(text):
    """The payment link or address, or None for decline."""
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    if lines == ["decline"]:
        return None
    m = re.fullmatch(r"pay-to: ([!-~](?:[ -~]{0,198}[!-~])?)", lines[0]) if len(lines) == 1 else None
    if not m:
        raise ValueError(f"{FILE} must hold one line, either `pay-to: ` and a link or address, or `decline`")
    return m.group(1)


def look_up(owner, get=fetch):
    """{pay_to, where, created}: what the owner's file says, a link to that exact version, and the account's first day."""
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", owner):
        raise ValueError(f"{owner} is not a GitHub account")
    account = get(f"/users/{owner}")
    if account is None:
        raise ValueError(f"there is no GitHub account called {owner}")
    account = json.loads(account)
    if account["login"].lower() != owner.lower():
        raise ValueError("GitHub answered for a different account")
    commits = json.loads(get(f"/repos/{owner}/.github/commits?path={FILE}&per_page=1") or b"[]")
    body = commits and get(f"/repos/{owner}/.github/contents/{FILE}?ref={commits[0]['sha']}",
                           "application/vnd.github.raw+json")
    if not body:
        raise ValueError(f"{owner} has not posted {FILE} in their public .github repository")
    return {"pay_to": read(body.decode("utf-8", "replace")), "created": account["created_at"][:10],
            "where": f"https://github.com/{owner}/.github/blob/{commits[0]['sha']}/{FILE}"}
