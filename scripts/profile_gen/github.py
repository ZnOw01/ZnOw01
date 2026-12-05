"""GitHub GraphQL/REST API client, retries, and repository metadata extraction."""

from __future__ import annotations

import base64
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from profile_gen.config import ProfileData, Repo

_RETRYABLE_STATUSES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
_MAX_RETRY_DELAY: float = 60.0
_DEFAULT_MAX_BYTES: int = 10 * 1024 * 1024

# File or directory name (at depth <= 2 of a repo, matched case-insensitively) -> tool label.
TOOL_MARKERS: dict[str, str] = {
    "Dockerfile": "Docker",
    "docker-compose.yml": "Docker",
    "docker-compose.yaml": "Docker",
    "compose.yml": "Docker",
    "compose.yaml": "Docker",
    "uv.lock": "uv",
    "pyproject.toml": "pyproject",
    "poetry.lock": "Poetry",
    "requirements.txt": "pip",
    "bun.lock": "Bun",
    "bun.lockb": "Bun",
    "package-lock.json": "npm",
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "Yarn",
    "tsconfig.json": "tsc",
    "CMakeLists.txt": "CMake",
    "meson.build": "Meson",
    "Makefile": "Make",
    "justfile": "just",
    "ninja.build": "Ninja",
    "build.ninja": "Ninja",
    "Cargo.toml": "Cargo",
    "go.mod": "Go modules",
    "build.gradle": "Gradle",
    "build.gradle.kts": "Gradle",
    "settings.gradle": "Gradle",
    "settings.gradle.kts": "Gradle",
    "flake.nix": "Nix",
    "flake.lock": "Nix",
    "vcpkg.json": "vcpkg",
    "astro.config.mjs": "Astro",
    "astro.config.ts": "Astro",
    "vite.config.ts": "Vite",
    "vite.config.js": "Vite",
    "vite.config.mjs": "Vite",
    "vitest.config.ts": "Vitest",
    "vitest.config.mts": "Vitest",
    "tailwind.config.js": "Tailwind",
    "tailwind.config.ts": "Tailwind",
    "tailwind.config.mjs": "Tailwind",
    "tailwind.config.cjs": "Tailwind",
    "components.json": "shadcn/ui",
    "conftest.py": "pytest",
    "pytest.ini": "pytest",
    ".github/workflows": "GitHub Actions",
    ".pre-commit-config.yaml": "pre-commit",
    "ruff.toml": "Ruff",
    "mypy.ini": "mypy",
    "pyrightconfig.json": "Pyright",
    "biome.json": "Biome",
    "biome.jsonc": "Biome",
    ".prettierrc": "Prettier",
    ".prettierrc.json": "Prettier",
    ".prettierrc.yml": "Prettier",
    ".prettierrc.yaml": "Prettier",
    "prettier.config.js": "Prettier",
    "prettier.config.mjs": "Prettier",
    "eslint.config.js": "ESLint",
    "eslint.config.mjs": "ESLint",
    "eslint.config.ts": "ESLint",
    "eslint.config.cjs": "ESLint",
    "Doxyfile": "Doxygen",
    ".clang-format": "clang-format",
}

_TOOL_MARKERS_LOWER: dict[str, str] = {k.lower(): v for k, v in TOOL_MARKERS.items()}

_GRAPHQL_QUERY = """query($login: String!, $cursor: String, $includeMeta: Boolean!) {
  user(login: $login) {
    name @include(if: $includeMeta)
    bio @include(if: $includeMeta)
    avatarUrl(size: 760) @include(if: $includeMeta)
    followers @include(if: $includeMeta) { totalCount }
    contributionsCollection @include(if: $includeMeta) {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            contributionCount
          }
        }
      }
    }
    repositories(
      first: 100
      after: $cursor
      privacy: PUBLIC
      ownerAffiliations: OWNER
      orderBy: {field: PUSHED_AT, direction: DESC}
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        name
        url
        description
        isFork
        isArchived
        stargazerCount
        pushedAt
        updatedAt
        createdAt
        parent { nameWithOwner }
        languages(first: 50, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node { name }
          }
        }
        rootTree: object(expression: "HEAD:") {
          ... on Tree {
            entries {
              name
              object {
                ... on Tree {
                  entries {
                    name
                  }
                }
              }
            }
          }
        }
        readmeMd: object(expression: "HEAD:README.md") {
          ... on Blob {
            text
          }
        }
        readmeLower: object(expression: "HEAD:readme.md") {
          ... on Blob {
            text
          }
        }
      }
    }
  }
}"""

_SETEXT_OR_RULE_RE = re.compile(r"^[=\-*_\s]{3,}$")
_REF_LINK_DEF_RE = re.compile(r"^\[[^\]]+\]:\s*\S+")
_LIST_ITEM_RE = re.compile(r"^(?:[-*+]\s+|\d+\.\s+)")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]+\)")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_COMMENT_INLINE_RE = re.compile(r"<!--.*?-->")
_EDGE_UNDERSCORE_RE = re.compile(r"(?<!\w)_+|_+(?!\w)")


class GitHubAPIError(RuntimeError):
    def __init__(self, status: int, message: str, url: str) -> None:
        self.status = status
        self.url = url
        super().__init__(f"GitHub API {status} for {url}: {message}")


def _token(explicit: str | None = None) -> str:
    tok = explicit or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not tok:
        raise SystemExit("set GITHUB_TOKEN or GH_TOKEN")
    return tok


def _validate_https(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError(f"refusing non-HTTPS URL: {url}")


def _parse_http_error(err: urllib.error.HTTPError) -> str:
    raw = err.read().decode("utf-8", "replace")
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and parsed.get("message"):
            return str(parsed["message"])
    except ValueError:
        pass
    return raw or str(err.reason)


def _is_retryable_http(err: urllib.error.HTTPError, message: str) -> bool:
    if err.code in _RETRYABLE_STATUSES:
        return True
    if err.code == 403:
        headers = err.headers
        if headers is not None:
            if headers.get("Retry-After"):
                return True
            if headers.get("X-RateLimit-Remaining") == "0":
                return True
        if "rate limit" in message.lower():
            return True
    return False


def _retry_delay(attempt: int, headers: Any = None, max_delay: float = _MAX_RETRY_DELAY) -> float:
    if headers is not None:
        retry_after = headers.get("Retry-After")
        if retry_after:
            try:
                return min(max_delay, max(0.0, float(retry_after)))
            except ValueError:
                pass
        if headers.get("X-RateLimit-Remaining") == "0":
            reset = headers.get("X-RateLimit-Reset")
            if reset:
                try:
                    wait = float(reset) - time.time() + 1.0
                    return min(max_delay, max(0.0, wait))
                except ValueError:
                    pass
    base = float(1 << attempt)
    jitter = random.uniform(0.0, 0.5)
    return min(max_delay, base + jitter)


def _is_retryable_graphql_errors(errors: object) -> bool:
    if not isinstance(errors, list) or not errors:
        return False
    for entry in errors:
        if not isinstance(entry, Mapping):
            continue
        err_type = str(entry.get("type") or "").upper()
        msg = str(entry.get("message") or "").lower()
        if err_type == "RATE_LIMITED":
            return True
        if any(hint in msg for hint in ("rate limit", "something went wrong", "timeout")):
            return True
    return False


def _open_with_retries(
    url: str,
    *,
    payload: bytes | None,
    headers: dict[str, str],
    max_attempts: int = 3,
    timeout: float = 30.0,
    max_bytes: int | None = None,
) -> bytes:
    _validate_https(url)
    attempts = max(1, max_attempts)
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=payload, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if max_bytes is None:
                    data = resp.read()
                else:
                    data = resp.read(max_bytes + 1)
                    if len(data) > max_bytes:
                        raise ValueError(f"response from {url} exceeded {max_bytes} bytes")
                return bytes(data)
        except urllib.error.HTTPError as err:
            msg = _parse_http_error(err)
            if attempt < attempts - 1 and _is_retryable_http(err, msg):
                time.sleep(_retry_delay(attempt, err.headers))
                continue
            raise GitHubAPIError(err.code, msg, url) from err
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt < attempts - 1:
                time.sleep(_retry_delay(attempt))
                continue
            raise RuntimeError(f"GitHub request failed for {url}: {err}") from err
    raise RuntimeError(f"GitHub request exhausted retries for {url}")


def download_bytes(
    url: str,
    *,
    user_agent: str = "znow01-readme",
    max_attempts: int = 3,
    timeout: float = 30.0,
    max_bytes: int = _DEFAULT_MAX_BYTES,
) -> bytes:
    """Download raw bytes over HTTPS with retries and size guard."""
    return _open_with_retries(
        url,
        payload=None,
        headers={"User-Agent": user_agent},
        max_attempts=max_attempts,
        timeout=timeout,
        max_bytes=max_bytes,
    )


def _req(
    url: str,
    body: dict[str, Any] | None = None,
    *,
    token: str | None = None,
    user_agent: str = "znow01-readme",
    max_attempts: int = 3,
    timeout: float = 30.0,
) -> Any:
    _validate_https(url)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"Bearer {_token(token)}",
        "Accept": "application/vnd.github+json",
        "User-Agent": user_agent,
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"

    attempts = max(1, max_attempts)
    for attempt in range(attempts):
        raw = _open_with_retries(
            url,
            payload=payload,
            headers=headers,
            max_attempts=attempts - attempt,
            timeout=timeout,
        )
        parsed = json.loads(raw.decode("utf-8"))
        if (
            isinstance(parsed, dict)
            and attempt < attempts - 1
            and _is_retryable_graphql_errors(parsed.get("errors"))
        ):
            time.sleep(_retry_delay(attempt))
            continue
        return parsed
    raise RuntimeError(f"GitHub request exhausted retries for {url}")


def extract_tools(root_tree: Mapping[str, Any] | None) -> set[str]:
    """Identify tooling markers within depth <= 2 of a repository's HEAD tree."""
    if not root_tree:
        return set()
    found: set[str] = set()
    for entry in root_tree.get("entries") or ():
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("name") or "")
        if tool := _TOOL_MARKERS_LOWER.get(name.lower()):
            found.add(tool)
        sub_tree = entry.get("object")
        if not isinstance(sub_tree, Mapping):
            continue
        for child in sub_tree.get("entries") or ():
            if not isinstance(child, Mapping):
                continue
            cname = str(child.get("name") or "")
            for key in (f"{name}/{cname}".lower(), cname.lower()):
                if tool := _TOOL_MARKERS_LOWER.get(key):
                    found.add(tool)
    return found


def extract_readme_tagline(markdown: str) -> str:
    """Return the first plain prose line (>12 chars) from a README markdown string."""
    in_fence = False
    in_comment = False
    for line in markdown.splitlines():
        s = line.strip()
        if in_comment:
            if "-->" in s:
                in_comment = False
            continue
        if s.startswith("<!--"):
            if "-->" not in s:
                in_comment = True
            continue
        if s.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence or not s:
            continue
        if s.startswith(("#", "<", "!", "|", ">")):
            continue
        if _SETEXT_OR_RULE_RE.match(s) or _REF_LINK_DEF_RE.match(s) or _LIST_ITEM_RE.match(s):
            continue

        # Strip inline HTML comments, images, and unwrap links BEFORE emphasis cleanup
        # so snake_case identifiers and link URLs are handled cleanly.
        s = _HTML_COMMENT_INLINE_RE.sub("", s)
        s = _MD_IMAGE_RE.sub("", s)
        s = _MD_LINK_RE.sub(r"\1", s)
        s = _HTML_TAG_RE.sub("", s)
        s = s.replace("`", "").replace("*", "")
        s = _EDGE_UNDERSCORE_RE.sub("", s)
        s = re.sub(r"\s+", " ", s).strip()
        if len(s) > 12:
            return s
    return ""


def readme_tagline(user: str, name: str, *, token: str | None = None) -> str:
    """First plain sentence of a repo README via REST, used only when absent inline."""
    quoted_user = urllib.parse.quote(user, safe="")
    quoted_repo = urllib.parse.quote(name, safe="")
    try:
        raw = _req(
            f"https://api.github.com/repos/{quoted_user}/{quoted_repo}/readme",
            token=token,
            user_agent=f"{user}-readme",
        )
        if not isinstance(raw, Mapping) or not raw.get("content"):
            return ""
        text = base64.b64decode(raw["content"]).decode("utf-8", "replace")
    except GitHubAPIError as err:
        if err.status != 404:
            print(f"warning: readme fetch skipped for {name}: {err}", file=sys.stderr)
        return ""
    except (RuntimeError, KeyError, ValueError) as err:
        print(f"warning: readme parse skipped for {name}: {err}", file=sys.stderr)
        return ""
    return extract_readme_tagline(text)


def _ts(iso: str) -> float:
    if not iso:
        return 0.0
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _inline_readme_text(node: Mapping[str, Any]) -> str | None:
    for key in ("readmeMd", "readmeLower"):
        blob = node.get(key)
        if isinstance(blob, Mapping):
            text = blob.get("text")
            if isinstance(text, str):
                return text
    return None


def fetch_profile(user: str, token: str | None = None, max_pages: int = 10) -> ProfileData:
    """Fetch profile stats, contribution calendar, and public repositories from GitHub."""
    cursor: str | None = None
    user_meta: dict[str, Any] | None = None
    raw_nodes: list[dict[str, Any]] = []
    pages = max(1, max_pages)

    for _ in range(pages):
        gql = _req(
            "https://api.github.com/graphql",
            {
                "query": _GRAPHQL_QUERY,
                "variables": {
                    "login": user,
                    "cursor": cursor,
                    "includeMeta": user_meta is None,
                },
            },
            token=token,
            user_agent=f"{user}-readme",
        )
        if errors := gql.get("errors"):
            raise RuntimeError(f"GitHub GraphQL error: {errors}")
        user_obj = (gql.get("data") or {}).get("user")
        if user_obj is None:
            raise RuntimeError(f"GitHub user {user!r} not found")
        if user_meta is None:
            user_meta = user_obj
        repo_conn = user_obj["repositories"]
        raw_nodes.extend(
            n for n in repo_conn["nodes"] if n and str(n["name"]).lower() != user.lower()
        )
        page_info = repo_conn["pageInfo"]
        if not page_info["hasNextPage"]:
            break
        cursor = page_info["endCursor"]

    if user_meta is None:
        raise RuntimeError(f"GitHub user {user!r} returned no metadata")

    cal = user_meta["contributionsCollection"]["contributionCalendar"]
    weeks = tuple(
        sum(int(day["contributionCount"]) for day in week["contributionDays"])
        for week in cal["weeks"]
    )

    orig_lang_repos: dict[str, int] = {}
    orig_lang_bytes: dict[str, int] = {}
    orig_tool_counts: dict[str, int] = {}
    all_lang_repos: dict[str, int] = {}
    all_lang_bytes: dict[str, int] = {}
    all_tool_counts: dict[str, int] = {}
    repos: list[Repo] = []

    for node in raw_nodes:
        is_fork = bool(node.get("isFork"))
        edges = (node.get("languages") or {}).get("edges") or []
        total_bytes = sum(int(edge["size"]) for edge in edges) or 1
        sorted_edges = sorted(
            edges, key=lambda edge: (-int(edge["size"]), str(edge["node"]["name"]).lower())
        )
        # A language counts for a repo when it is at least 2% of its code.
        repo_langs = tuple(
            str(edge["node"]["name"])
            for edge in sorted_edges
            if int(edge["size"]) / total_bytes >= 0.02
        )
        for edge in sorted_edges:
            size = int(edge["size"])
            if size / total_bytes < 0.02:
                continue
            lname = str(edge["node"]["name"])
            all_lang_repos[lname] = all_lang_repos.get(lname, 0) + 1
            all_lang_bytes[lname] = all_lang_bytes.get(lname, 0) + size
            if not is_fork:
                orig_lang_repos[lname] = orig_lang_repos.get(lname, 0) + 1
                orig_lang_bytes[lname] = orig_lang_bytes.get(lname, 0) + size

        repo_tools = tuple(sorted(extract_tools(node.get("rootTree")), key=str.lower))
        for tool in repo_tools:
            all_tool_counts[tool] = all_tool_counts.get(tool, 0) + 1
            if not is_fork:
                orig_tool_counts[tool] = orig_tool_counts.get(tool, 0) + 1

        name = str(node["name"])
        desc = str(node.get("description") or "").strip()
        if not desc:
            inline_md = _inline_readme_text(node)
            if inline_md is not None:
                desc = extract_readme_tagline(inline_md)
            else:
                desc = readme_tagline(user, name, token=token)

        pushed_at = str(
            node.get("pushedAt") or node.get("updatedAt") or node.get("createdAt") or ""
        )
        quoted_name = urllib.parse.quote(name, safe="")
        repo_url = str(node.get("url") or f"https://github.com/{user}/{quoted_name}")
        parent_obj = node.get("parent")
        parent_name = (
            str(parent_obj["nameWithOwner"])
            if isinstance(parent_obj, Mapping) and parent_obj.get("nameWithOwner")
            else None
        )

        repos.append(
            Repo(
                name=name,
                url=repo_url,
                description=desc,
                stars=int(node.get("stargazerCount") or 0),
                pushed_at=pushed_at,
                langs=repo_langs,
                fork=is_fork,
                parent=parent_name,
                archived=bool(node.get("isArchived", False)),
            )
        )

    lang_repos = orig_lang_repos or all_lang_repos
    lang_bytes = orig_lang_bytes if orig_lang_repos else all_lang_bytes
    tool_counts = orig_tool_counts or all_tool_counts

    langs_sorted = tuple(
        (k, lang_repos[k], lang_bytes[k])
        for k in sorted(lang_repos, key=lambda k: (-lang_repos[k], -lang_bytes[k], k.lower()))
    )
    tools_sorted = tuple(sorted(tool_counts.items(), key=lambda kv: (-kv[1], kv[0].lower())))
    repos_sorted = tuple(sorted(repos, key=lambda r: (r.fork, -_ts(r.pushed_at), r.name.lower())))
    original_count = sum(1 for r in repos_sorted if not r.fork)

    return ProfileData(
        login=user,
        name=str(user_meta.get("name") or user),
        bio=str(user_meta.get("bio") or "").strip(),
        avatar_url=str(user_meta["avatarUrl"]),
        followers=int(user_meta["followers"]["totalCount"]),
        repo_count=len(repos_sorted),
        original_count=original_count,
        stars=sum(r.stars for r in repos_sorted),
        contributions=int(cal["totalContributions"]),
        weeks=weeks[-52:],
        langs=langs_sorted,
        tools=tools_sorted,
        repos=repos_sorted,
    )
