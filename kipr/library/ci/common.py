"""Shared helpers for the component-review CI scripts (stdlib only).

Everything read from the review artifact (manifest.json, review.json, file names) is
UNTRUSTED: it was produced by code from a pull request. These helpers validate and escape
it before it goes into markdown, URLs, git or the GitHub API.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MARKER = "<!-- component-review -->"
FINDING_MARKER_RE = re.compile(r"<!-- cr-finding:([0-9a-f]{16}) -->")
SLUG_RE = re.compile(r"^[A-Za-z0-9._-]{1,200}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REPO_RE = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
# repo-relative paths as they appear in the manifest (lib_fp/..., lib_sch/...)
REPO_PATH_RE = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$))[A-Za-z0-9 ._+,()@#=&'-][A-Za-z0-9 ._+,()@#=&'/-]{0,300}$")

VERDICT_RANK = {"pass": 0, "warn": 1, "fail": 2}
REENCODED = "re-encoded"     # manifest status: only re-saved by a newer KiCad, no content change
SEVERITY_RANK = {"info": 0, "warning": 1, "error": 2}


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


# --------------------------------------------------------------------------- validation

def parse_pr_number(value) -> int:
    """PR number from untrusted input: must be a positive int (not bool, not '12; rm')."""
    if isinstance(value, bool):
        raise ValueError("PR number must be an integer")
    if isinstance(value, int):
        n = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
        n = int(value.strip())
    else:
        raise ValueError(f"invalid PR number: {value!r}")
    if n <= 0:
        raise ValueError(f"invalid PR number: {value!r}")
    return n


def check_sha(value) -> str:
    if not isinstance(value, str) or not SHA_RE.fullmatch(value):
        raise ValueError(f"invalid commit sha: {value!r}")
    return value


def check_repo(value) -> str:
    if not isinstance(value, str) or not REPO_RE.fullmatch(value) or ".." in value:
        raise ValueError(f"invalid owner/repo: {value!r}")
    return value


def safe_slug(value) -> str | None:
    if isinstance(value, str) and SLUG_RE.fullmatch(value) and value not in (".", ".."):
        return value
    return None


def safe_repo_path(value) -> str | None:
    if isinstance(value, str) and REPO_PATH_RE.fullmatch(value):
        return value
    return None


def safe_site_file(site: Path, rel, slug: str | None = None) -> str | None:
    """A manifest-referenced file inside the site dir, e.g. items/<slug>/head.png.

    Returns the normalized relative path if it exists inside `site` (and, when `slug` is
    given, under items/<slug>/), else None.
    """
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel:
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") or not SLUG_RE.fullmatch(p) for p in parts):
        return None
    if slug is not None and (len(parts) < 3 or parts[0] != "items" or parts[1] != slug):
        return None
    p = site / rel
    try:
        if p.is_symlink() or not p.is_file():
            return None
        p.resolve().relative_to(site.resolve())
    except (OSError, ValueError):
        return None
    return rel


def safe_http_url(value) -> str | None:
    if not isinstance(value, str) or len(value) > 500:
        return None
    try:
        u = urllib.parse.urlsplit(value.strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.netloc:
        return None
    # percent-encode chars that would break markdown link syntax or HTML attributes
    return urllib.parse.quote(value.strip(), safe=":/?#[]@!$&'*+,;=%-._~").replace("(", "%28").replace(")", "%29")


# --------------------------------------------------------------------------- markdown escaping

# Every text of a pull request's files that goes into a comment, for the library review and the project review
# (kipr.project.ci), passes through code(), plain() or prose(). GitHub works in two steps: markdown, then links for
# mentions, issues, commits and math in the finished page, where a character reference is the character again.

# what markdown gives a meaning to: written as character references it stays a character. Python counts _ and é as letters (\w, \b),
# GitHub does not everywhere: no \b before a word it looks for, and [^\W_] for a letter or digit beside an _
_MARKUP = re.compile(r"[&<>\\`*~\[\]|#@]|(?<![^\W_])_|_(?![^\W_])|:(?=/)|(?<=mailto):|(?<=xmpp):", re.I)  # an _ within a word is only that
ZWSP = "&#8203;"  # a zero-width space: what stands on both sides of it is not read as one


def size(s: str) -> int:
    """The length of a text as GitHub may count it: two for an emoji and everything else beyond 16 bits."""
    return len(s) + sum(c > "\uffff" for c in s)


def cut(s: str, n: int) -> str:
    """The first characters of a text, at most `n` by size()."""
    return s[:n] if size(s[:n]) <= n else s[:n].encode("utf-16-le")[:2 * n].decode("utf-16-le", "ignore")


def truncate(s: str, n: int) -> str:
    return s if size(s) <= n else cut(s, max(0, n - 1)).rstrip() + "…"


_UNSEEN = frozenset("\u115f\u1160\u3164\uffa0")  # letters by their category, and nothing to see


def _visible(v) -> str:
    """A text without the characters that nobody sees: control characters, zero-width ones, and the marks that turn
    the direction of what follows them. Line breaks stay; half of a surrogate pair becomes U+FFFD."""
    s = str(v if v is not None else "")
    if s.isascii() and s.isprintable():
        return s
    return "".join("\ufffd" if "\ud800" <= c <= "\udfff" else c for c in s
                   if c.isspace() or c not in _UNSEEN and unicodedata.category(c) not in ("Cc", "Cf"))


def _one_line(v) -> str:
    return re.sub(r"\s+", " ", _visible(v)).strip()


def _characters(s: str) -> str:
    s = _MARKUP.sub(lambda m: f"&#{ord(m.group())};", s)
    s = re.sub(r"(?<=[\w.+-])&#64;", "&#64;" + ZWSP, s)  # GitHub makes a link of an e-mail address, also in <code>,
    return re.sub(r"(www)\.", r"\1&#46;", s, flags=re.I)  # and of a bare www.


def code(v, maxlen: int = 120) -> str:
    """A name or a text of the design as <code>: one line, no markup, no links, and GitHub looks for neither
    mentions nor issue numbers inside (a markdown code span would keep `<` and `|`)."""
    s = _characters(truncate(_one_line(v), maxlen))
    return f"<code>{s}</code>" if s else ""


def _words(s: str) -> str:
    # commit hashes first, while there are no character references with digits in them; digits alone are a date or a part number
    s = re.sub(r"(?<![0-9A-Za-z])(?=[0-9]*[a-f])[0-9a-f]{7,40}(?![0-9A-Za-z])", lambda m: "\0".join(re.findall(".{1,6}", m.group())), s, flags=re.I)
    s = re.sub(r":(?=(?:[\w+-]*[a-z][\w+-]*|[+-]1|100|1234):)", ":\0", s, flags=re.I)  # :tada:
    s = _characters(s).replace("$", "<span>$</span>").replace("&#64;" + ZWSP, "&#64;")
    s = s.replace("&#64;", "&#64;" + ZWSP).replace("&#35;", "&#35;" + ZWSP)
    s = re.sub(r"(GH-(?=\d)|CVE-(?=\d)|GHSA-(?=\w))", "\\1\0", s, flags=re.I)
    s = re.sub(r"/(issues?|pulls?|discussions)/(?=\d)", "/\\1/\0", s, flags=re.I)
    return s.replace("\0", ZWSP)


def _start(s: str) -> str:
    """A paragraph that does not begin a list or a line across the page, nor makes a heading of the line before it; in a list it
    is no box to tick ("[x] "), in a quote no coloured note ("[!NOTE]")."""
    s = re.sub(r"^&#91;(?=(?:\s?|x|!\w+)&#93;)", "&#91;" + ZWSP, s, flags=re.I)
    return re.sub(r"^(\d*)([-+=.)])(?=[-=]*(?:\s|$))", lambda m: f"{m[1]}&#{ord(m[2])};" if bool(m[1]) == (m[2] in ".)") else m[0], s)


def plain(v, maxlen: int = 200) -> str:
    """Untrusted words in the running text, on one line, safe in a table cell and in a link's text: as code(), with
    a zero-width space where GitHub would make a mention, an issue, a commit, an advisory or an emoji of them, and every $
    by itself (two make a formula)."""
    return _start(_words(truncate(_one_line(v), maxlen)))


def fitting(lines: list[str], room: int, more: str) -> list[str]:
    """The first lines that fit in `room` characters together; `more` ("- {n} more …") says how many are left out."""
    out, used = [], 0
    for i, line in enumerate(lines):
        used += size(line) + 1
        if used > room:
            return out + [more.format(n=len(lines) - i)]
        out.append(line)
    return out


# the markdown that kipr's own checks write into a finding: `code`, **bold** and the link to a KLC rule
_OURS = re.compile(r"`([^`]+)`|\*\*([^*`]+)\*\*|\[([A-Z]\d+\.\d+)\]\((https://klc\.kicad\.org/[A-Za-z0-9./_-]*)\)")


def prose(v, maxlen: int = 2000) -> str:
    """The message of a finding: our own markdown keeps its look, everything around and inside it is plain() or
    code(). One paragraph, its line breaks as <br>, so that no line can begin a heading, a list or a table."""
    s = truncate(_visible(v).strip(), maxlen)
    out = []
    for line in (_one_line(x) for x in s.splitlines()):
        done, at = "", 0
        for m in _OURS.finditer(line):
            span, bold, rule, url = m.groups()
            done += _words(line[at:m.start()]) + (code(span, maxlen) if span else f"<b>{_words(bold)}</b>" if bold else f"[{rule}]({url})")
            at = m.end()
        if done or line:
            out.append(done + _words(line[at:]))
    return _start("<br>".join(out))


# --------------------------------------------------------------------------- data loading

def load_json(path: Path, max_bytes: int = 20_000_000):
    try:
        if path.stat().st_size > max_bytes:
            log(f"warning: {path} too large, ignored")
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        # JSON can hold half of a surrogate pair, which can't be written or sent: "?" instead
        return json.loads(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as e:  # the last: lists in lists, thousands deep
        log(f"warning: cannot read {path}: {e}")
        return None


def _typed(d: dict, texts=(), dicts=()) -> dict:
    """`d` with a text, or nothing, in each of its `texts`, and a dict, or nothing, in each of its `dicts`: the files of a run
    for a pull request can hold anything there, and that must not cost the pull request its comment."""
    for k in texts:
        if d.get(k) is not None and not isinstance(d[k], str):
            d[k] = json.dumps(d[k], ensure_ascii=False)
    for k in dicts:
        if d.get(k) is not None and not isinstance(d[k], dict):
            d[k] = None
    return d


def load_site(site: Path):
    """(manifest, review) from a site dir; manifest items normalized to a list of dicts.

    Parts the render step found only re-encoded by a newer KiCad (status ``re-encoded``) are moved
    from ``items`` to ``reencoded_items``: they are not changes, so nothing counts, annotates or
    rates them. ``reencoded_files`` is normalized to a list of dicts."""
    manifest = load_json(site / "manifest.json")
    if not isinstance(manifest, dict):
        manifest = {"items": []}
    items = manifest.get("items")
    items = [_typed(i, ("id", "kind", "status", "library", "name", "path", "slug"), ("line_range", "renders", "reencode"))
             for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    for i in items:
        for side in ("base", "head"):
            if i.get("line_range") and not isinstance(i["line_range"].get(side), list):
                i["line_range"][side] = None
    manifest["items"] = [i for i in items if i.get("status") != REENCODED]
    manifest["reencoded_items"] = [i for i in items if i.get("status") == REENCODED]
    files = manifest.get("reencoded_files")
    manifest["reencoded_files"] = [f for f in files if isinstance(f, dict)] if isinstance(files, list) else []
    review = load_json(site / "review.json")
    if not isinstance(review, dict):
        review = None
    else:
        if not isinstance(review.get("items"), dict):
            review["items"] = {}
        rows = [r for r in review["items"].values() if isinstance(r, dict)]
        for r in rows:
            _typed(r, ("verdict",))
        for fs in [r.get("findings") for r in rows] + [review.get("pr_findings")]:
            for f in fs if isinstance(fs, list) else ():
                if isinstance(f, dict):
                    _typed(f, ("severity", "category", "message", "suggestion", "path"))
    return manifest, review


def reencoded_summary(manifest) -> str:
    """'3 symbols re-encoded by KiCad, no changes' (plain text; empty if there are none)."""
    kinds: dict[str, int] = {}
    for i in manifest.get("reencoded_items") or []:
        k = i.get("kind") if i.get("kind") in ("symbol", "footprint") else "part"
        kinds[k] = kinds.get(k, 0) + 1
    if not kinds:
        return ""
    what = " and ".join(f"{n} {k}{'s' if n != 1 else ''}" for k, n in sorted(kinds.items()))
    return f"{what} re-encoded by KiCad, no changes"


def reencode_explanation(item: dict) -> str:
    """The render step's one-line explanation for a re-encoded part (untrusted text: escape it)."""
    r = item.get("reencode")
    e = r.get("explanation") if isinstance(r, dict) else None
    return e if isinstance(e, str) else "re-saved by a newer KiCad; no content change"


def reencoded_file_notes(manifest) -> list[str]:
    """Library-level notes, e.g. 'X.kicad_sym was re-saved by a newer KiCad (…)' (untrusted text)."""
    return [f["note"] for f in manifest.get("reencoded_files") or []
            if isinstance(f, dict) and isinstance(f.get("note"), str)]


def item_review(review, item_id) -> dict:
    if not review or not isinstance(item_id, str):
        return {}
    r = review["items"].get(item_id)
    return r if isinstance(r, dict) else {}


def generator_of(review) -> str:
    """What produced review.json: `generator`, or `model` in files written before it existed."""
    for k in ("generator", "model"):
        v = review.get(k) if review else None
        if isinstance(v, str) and v.strip():
            return v
    return ""


def findings_of(ir: dict) -> list[dict]:
    fs = ir.get("findings")
    out = [f for f in fs if isinstance(f, dict)] if isinstance(fs, list) else []
    return sorted(out, key=lambda f: -SEVERITY_RANK.get(f.get("severity"), -1))


def klc_not_checked(ir: dict) -> bool:
    """True when the official KLC checker ran but could not check this item (review.json `klc`)."""
    k = ir.get("klc") if isinstance(ir, dict) else None
    return isinstance(k, dict) and k.get("status") == "error"


KLC_NOT_CHECKED = "KLC not checked"


def verdict_of(ir: dict) -> str | None:
    v = ir.get("verdict")
    return v if v in VERDICT_RANK else None


def finding_line_no(f: dict, item: dict | None = None) -> tuple[int, bool]:
    """(line, exact) for linking/annotating a finding. Findings without a usable line (e.g.
    from the KLC checker) point at the item's first line in the file, or line 1, never 0."""
    line = f.get("line")
    if isinstance(line, int) and not isinstance(line, bool) and line > 0:
        return line, True
    lr = (item or {}).get("line_range")
    if isinstance(lr, dict):
        rng = lr.get("base" if (item or {}).get("status") == "deleted" else "head")
        if isinstance(rng, list) and rng and isinstance(rng[0], int) and not isinstance(rng[0], bool) and rng[0] > 0:
            return rng[0], False
    return 1, False


def overall_verdict(manifest, review) -> str | None:
    if not review:
        return None
    vs = [verdict_of(item_review(review, i.get("id"))) for i in manifest["items"]]
    vs = [v for v in vs if v]
    if not vs:
        return None
    return max(vs, key=VERDICT_RANK.__getitem__)


# --------------------------------------------------------------------------- GitHub API

class GitHub:
    """Minimal REST client. `read_only=True` refuses anything but GET (used by --dry-run)."""

    def __init__(self, token: str | None, api_url: str | None = None, read_only: bool = False):
        self.token = token
        self.api = (api_url or os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")
        self.read_only = read_only

    @classmethod
    def from_env(cls, read_only: bool = False) -> "GitHub":
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            try:  # local convenience: reuse the gh CLI login
                token = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True,
                                       timeout=20).stdout.strip() or None
            except (OSError, subprocess.SubprocessError):
                token = None
        return cls(token, read_only=read_only)

    def request(self, method: str, path: str, body=None, accept: str = "application/vnd.github+json"):
        if self.read_only and method != "GET":
            raise RuntimeError(f"read-only client refused {method} {path}")
        url = path if path.startswith("https://") else self.api + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "kicad-libs-component-review")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                link = resp.headers.get("Link", "")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:500]
            raise RuntimeError(f"GitHub API {method} {path} -> {e.code}: {detail}") from None
        return (json.loads(raw) if raw else None), link

    def get(self, path: str):
        return self.request("GET", path)[0]

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        """POST a GraphQL query; returns `data`, raises RuntimeError on HTTP or GraphQL errors."""
        # api.github.com -> api.github.com/graphql; GHES <host>/api/v3 -> <host>/api/graphql
        url = (self.api[: -len("/v3")] if self.api.endswith("/api/v3") else self.api) + "/graphql"
        data, _ = self.request("POST", url, {"query": query, "variables": variables or {}})
        if not isinstance(data, dict) or data.get("errors"):
            errs = data.get("errors") if isinstance(data, dict) else data
            raise RuntimeError(f"GitHub GraphQL error: {json.dumps(errs)[:500]}")
        return data.get("data") or {}

    def paginate(self, path: str, limit_pages: int = 30) -> list:
        sep = "&" if "?" in path else "?"
        url = f"{path}{sep}per_page=100"
        out: list = []
        for _ in range(limit_pages):
            data, link = self.request("GET", url)
            out.extend(data or [])
            m = re.search(r'<([^>]+)>;\s*rel="next"', link or "")
            if not m:
                break
            url = m.group(1)
        return out


def write_outputs(**kv) -> None:
    """Write step outputs to $GITHUB_OUTPUT (values are validated scalars, no newlines)."""
    target = os.environ.get("GITHUB_OUTPUT")
    lines = []
    for k, v in kv.items():
        v = "" if v is None else str(v)
        if "\n" in v:
            raise ValueError(f"output {k} contains a newline")
        lines.append(f"{k}={v}")
    if target:
        with open(target, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    else:
        log("outputs: " + " ".join(lines))
