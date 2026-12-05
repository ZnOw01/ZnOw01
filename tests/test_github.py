"""Tests for profile_gen.github (HTTP retries, rate limits, GraphQL, tagline/tools)."""

from __future__ import annotations

import base64
import io
import json
import urllib.error
from email.message import Message
from typing import Any

import pytest
from profile_gen import github


class _FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self._buf = io.BytesIO(payload)

    def read(self, amt: int | None = None) -> bytes:
        return self._buf.read() if amt is None else self._buf.read(amt)

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _http_error(
    code: int,
    body: dict[str, Any] | str = "",
    *,
    headers: dict[str, str] | None = None,
    url: str = "https://api.github.com/graphql",
) -> urllib.error.HTTPError:
    raw = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body.encode("utf-8")
    hdrs = Message()
    for key, val in (headers or {}).items():
        hdrs[key] = val
    return urllib.error.HTTPError(url, code, f"HTTP {code}", hdrs, io.BytesIO(raw))


def test_token_precedence_and_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        github._token()

    monkeypatch.setenv("GH_TOKEN", "gh-tok")
    assert github._token() == "gh-tok"

    monkeypatch.setenv("GITHUB_TOKEN", "github-tok")
    assert github._token() == "github-tok"
    assert github._token("explicit-tok") == "explicit-tok"


def test_validate_https_accepts_https_and_rejects_other_schemes() -> None:
    github._validate_https("https://api.github.com/graphql")
    for bad in (
        "http://api.github.com/graphql",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://",
        "",
    ):
        with pytest.raises(ValueError):
            github._validate_https(bad)


def test_req_retries_on_429_5xx_and_rate_limited_403(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(github.time, "sleep", sleeps.append)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")

    responses: list[Any] = [
        _http_error(429, {"message": "too many requests"}, headers={"Retry-After": "3"}),
        _http_error(503, {"message": "service unavailable"}),
        _http_error(
            403,
            {"message": "API rate limit exceeded"},
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "9999999999"},
        ),
        _FakeResponse(b'{"ok": true}'),
    ]
    calls = 0

    def fake_urlopen(_req: object, timeout: float = 30.0) -> _FakeResponse:
        nonlocal calls
        del timeout
        nxt = responses[calls]
        calls += 1
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    monkeypatch.setattr(github.urllib.request, "urlopen", fake_urlopen)

    result = github._req("https://api.github.com/graphql", {"query": "q"}, max_attempts=4)
    assert result == {"ok": True}
    assert calls == 4
    assert sleeps[0] == 3.0
    assert sleeps[2] == github._MAX_RETRY_DELAY


def test_req_fails_fast_on_400_404_and_non_rate_limit_403(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setattr(github.time, "sleep", lambda _s: None)

    for code, msg in (
        (400, "Bad Request"),
        (404, "Not Found"),
        (403, "Resource not accessible by integration"),
    ):
        calls = 0

        def fake_urlopen(
            _req: object,
            timeout: float = 30.0,
            *,
            _code: int = code,
            _msg: str = msg,
        ) -> _FakeResponse:
            nonlocal calls
            del timeout
            calls += 1
            raise _http_error(_code, {"message": _msg})

        monkeypatch.setattr(github.urllib.request, "urlopen", fake_urlopen)
        with pytest.raises(github.GitHubAPIError) as exc_info:
            github._req("https://api.github.com/repos/a/b", max_attempts=3)
        assert exc_info.value.status == code
        assert calls == 1


def test_req_retries_network_errors_and_transient_graphql_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    sleeps: list[float] = []
    monkeypatch.setattr(github.time, "sleep", sleeps.append)

    # URLError + TimeoutError -> succeeds on attempt 3
    seq: list[Any] = [
        urllib.error.URLError("dns"),
        TimeoutError("timed out"),
        _FakeResponse(b'{"data": {"ok": 1}}'),
    ]
    idx = 0

    def fake_urlopen(_req: object, timeout: float = 30.0) -> _FakeResponse:
        nonlocal idx
        del timeout
        nxt = seq[idx]
        idx += 1
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    monkeypatch.setattr(github.urllib.request, "urlopen", fake_urlopen)
    assert github._req("https://api.github.com/graphql", max_attempts=3) == {"data": {"ok": 1}}
    assert len(sleeps) == 2

    # Exhausting network errors raises RuntimeError
    monkeypatch.setattr(
        github.urllib.request,
        "urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(TimeoutError("down")),
    )
    with pytest.raises(RuntimeError, match="GitHub request failed"):
        github._req("https://api.github.com/graphql", max_attempts=2)

    # Transient GraphQL error retries and succeeds
    gql_seq = [
        _FakeResponse(
            json.dumps({"errors": [{"type": "RATE_LIMITED", "message": "slow down"}]}).encode()
        ),
        _FakeResponse(json.dumps({"data": {"user": {"name": "ok"}}}).encode()),
    ]
    gql_idx = 0

    def fake_gql(_req: object, timeout: float = 30.0) -> _FakeResponse:
        nonlocal gql_idx
        del timeout
        resp = gql_seq[gql_idx]
        gql_idx += 1
        return resp

    monkeypatch.setattr(github.urllib.request, "urlopen", fake_gql)
    assert github._req("https://api.github.com/graphql", {"query": "q"}, max_attempts=3) == {
        "data": {"user": {"name": "ok"}}
    }
    assert gql_idx == 2


def test_download_bytes_enforces_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        github.urllib.request,
        "urlopen",
        lambda *_a, **_kw: _FakeResponse(b"0123456789"),
    )
    assert github.download_bytes("https://example.com/a.jpg", max_bytes=10) == b"0123456789"
    with pytest.raises(ValueError, match="exceeded"):
        github.download_bytes("https://example.com/a.jpg", max_bytes=5)


def test_extract_tools_case_insensitive_depth_and_new_markers() -> None:
    tree = {
        "entries": [
            {"name": "dockerfile", "object": {}},
            {"name": "BUILD.GRADLE.KTS", "object": {}},
            {"name": "justfile", "object": {}},
            {
                "name": ".github",
                "object": {
                    "entries": [
                        {"name": "WORKFLOWS"},
                        {"name": "ISSUE_TEMPLATE"},
                    ]
                },
            },
            {
                "name": "backend",
                "object": {
                    "entries": [
                        {"name": "pyproject.toml"},
                        {"name": "ruff.toml"},
                        {"name": "tsconfig.json"},
                    ]
                },
            },
            {"name": "README.md", "object": {}},
        ]
    }
    assert github.extract_tools(tree) == {
        "Docker",
        "Gradle",
        "just",
        "GitHub Actions",
        "pyproject",
        "Ruff",
        "tsc",
    }
    assert github.extract_tools(None) == set()


def test_extract_readme_tagline_preserves_snake_case_and_skips_noise() -> None:
    md = """<!--
    multi-line html comment
    should be ignored entirely
    -->
# Heading
==================
------------------
[![badge](https://img.shields.io/badge/x-y-blue)](https://example.com)
[ref-id]: https://example.com/ref
- bullet item ignored
* another bullet ignored
1. numbered list ignored

```python
print("inside code fence should be ignored")
```

~~~bash
echo "tilde fence ignored"
~~~

A **fast** `CLI` [tool](https://example.com/a_b) for <code>watermarks_removerFk</code>.<br/>
"""
    assert github.extract_readme_tagline(md) == "A fast CLI tool for watermarks_removerFk."


def test_readme_tagline_handles_success_404_500_and_bad_base64(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    content = base64.b64encode(b"# Title\n\nHelpful utility for local workflows.\n").decode()
    monkeypatch.setattr(github, "_req", lambda *_a, **_kw: {"content": content})
    assert github.readme_tagline("ZnOw01", "Demo") == "Helpful utility for local workflows."
    assert capsys.readouterr().err == ""

    # 404 is silent
    def raise_404(*_a: object, **_kw: object) -> Any:
        raise github.GitHubAPIError(404, "Not Found", "https://api.github.com/repos/a/b/readme")

    monkeypatch.setattr(github, "_req", raise_404)
    assert github.readme_tagline("ZnOw01", "Missing") == ""
    assert capsys.readouterr().err == ""

    # Non-404 logs warning
    def raise_500(*_a: object, **_kw: object) -> Any:
        raise github.GitHubAPIError(500, "Boom", "https://api.github.com/repos/a/b/readme")

    monkeypatch.setattr(github, "_req", raise_500)
    assert github.readme_tagline("ZnOw01", "Broken") == ""
    assert "warning: readme fetch skipped" in capsys.readouterr().err

    # Invalid base64 logs parse warning
    monkeypatch.setattr(github, "_req", lambda *_a, **_kw: {"content": "!!!not-base64!!!"})
    assert github.readme_tagline("ZnOw01", "Corrupt") == ""
    assert "warning: readme parse skipped" in capsys.readouterr().err


def _gql_repo_node(
    name: str,
    *,
    description: str | None = "Desc",
    fork: bool = False,
    archived: bool = False,
    stars: int = 1,
    pushed_at: str | None = "2026-11-23T10:00:00Z",
    updated_at: str | None = "2026-11-22T10:00:00Z",
    created_at: str | None = "2026-11-01T10:00:00Z",
    parent: str | None = None,
    langs: list[tuple[str, int]] | None = None,
    tools: list[str] | None = None,
    readme_md: str | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "url": f"https://github.com/ZnOw01/{name}",
        "description": description,
        "isFork": fork,
        "isArchived": archived,
        "stargazerCount": stars,
        "pushedAt": pushed_at,
        "updatedAt": updated_at,
        "createdAt": created_at,
        "parent": {"nameWithOwner": parent} if parent else None,
        "languages": {
            "edges": [{"size": sz, "node": {"name": lname}} for lname, sz in (langs or [])]
        },
        "rootTree": {"entries": [{"name": t, "object": {}} for t in (tools or [])]},
        "readmeMd": {"text": readme_md} if readme_md is not None else None,
        "readmeLower": None,
    }


def test_fetch_profile_pagination_originals_aggregation_null_pushed_and_readme_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    rest_calls: list[str] = []

    page1 = {
        "data": {
            "user": {
                "name": "Pumpkin",
                "bio": "  Compilers  ",
                "avatarUrl": "https://avatars.githubusercontent.com/u/1?v=4",
                "followers": {"totalCount": 7},
                "contributionsCollection": {
                    "contributionCalendar": {
                        "totalContributions": 420,
                        "weeks": [
                            {"contributionDays": [{"contributionCount": i}]} for i in range(60)
                        ],
                    }
                },
                "repositories": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "cursor-1"},
                    "nodes": [
                        # Self-repo excluded (case-insensitive)
                        _gql_repo_node("znow01", langs=[("Markdown", 9999)]),
                        # Original with inline README and <2% language filtered out
                        _gql_repo_node(
                            "Alpha",
                            description="",
                            stars=5,
                            pushed_at="2026-11-24T12:00:00Z",
                            langs=[("Python", 9900), ("Shell", 100)],
                            tools=["uv.lock", "ruff.toml"],
                            readme_md="# Alpha\n\nInline readme tagline from blob.\n",
                        ),
                    ],
                },
            }
        }
    }
    page2 = {
        "data": {
            "user": {
                "repositories": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [
                        # Original with pushedAt=None -> falls back to updatedAt, REST readme
                        _gql_repo_node(
                            "Beta",
                            description="",
                            stars=2,
                            pushed_at=None,
                            updated_at="2026-11-20T09:00:00Z",
                            langs=[("C++", 5000)],
                            tools=["CMakeLists.txt"],
                            readme_md=None,
                        ),
                        # Fork whose langs/tools should NOT pollute originals-only stack
                        _gql_repo_node(
                            "UpstreamFork",
                            description="Forked project",
                            fork=True,
                            archived=True,
                            parent="org/upstream",
                            stars=3,
                            pushed_at="2026-11-25T12:00:00Z",
                            langs=[("Java", 50_000)],
                            tools=["Dockerfile"],
                        ),
                    ],
                }
            }
        }
    }

    def fake_req(url: str, body: dict[str, Any] | None = None, **_kw: Any) -> Any:
        if url.endswith("/graphql"):
            assert body is not None
            calls.append(body["variables"])
            return page1 if len(calls) == 1 else page2
        rest_calls.append(url)
        return {"content": base64.b64encode(b"Fallback REST readme tagline sentence.").decode()}

    monkeypatch.setattr(github, "_req", fake_req)

    data = github.fetch_profile("ZnOw01", token="tok")

    # Pagination sent includeMeta=True only on page 1
    assert calls == [
        {"login": "ZnOw01", "cursor": None, "includeMeta": True},
        {"login": "ZnOw01", "cursor": "cursor-1", "includeMeta": False},
    ]
    # Inline README avoided REST call for Alpha; Beta fell back to REST
    assert len(rest_calls) == 1
    assert rest_calls[0].endswith("/repos/ZnOw01/Beta/readme")

    assert data.login == "ZnOw01"
    assert data.name == "Pumpkin"
    assert data.bio == "Compilers"
    assert data.repo_count == 3
    assert data.original_count == 2
    assert data.stars == 10
    assert data.contributions == 420
    assert len(data.weeks) == 52
    assert data.weeks[-1] == 59

    # Originals first (newest push first), forks last
    assert [r.name for r in data.repos] == ["Alpha", "Beta", "UpstreamFork"]
    assert data.repos[0].description == "Inline readme tagline from blob."
    assert data.repos[0].langs == ("Python",)  # 1% Shell filtered out
    assert data.repos[1].description == "Fallback REST readme tagline sentence."
    assert data.repos[1].pushed_at == "2026-11-20T09:00:00Z"
    assert data.repos[2].fork is True
    assert data.repos[2].archived is True
    assert data.repos[2].parent == "org/upstream"

    # Originals-only aggregation excludes fork's Java and Docker
    assert [lang for lang, _, _ in data.langs] == ["Python", "C++"]
    assert dict(data.tools) == {"CMake": 1, "Ruff": 1, "uv": 1}


def test_fetch_profile_falls_back_to_fork_langs_when_zero_originals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "data": {
            "user": {
                "name": None,
                "bio": None,
                "avatarUrl": "https://avatars.githubusercontent.com/u/1?v=4",
                "followers": {"totalCount": 0},
                "contributionsCollection": {
                    "contributionCalendar": {"totalContributions": 0, "weeks": []}
                },
                "repositories": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [
                        _gql_repo_node(
                            "OnlyFork",
                            fork=True,
                            pushed_at=None,
                            updated_at=None,
                            created_at="2026-10-01T00:00:00Z",
                            langs=[("Rust", 1000)],
                            tools=["Cargo.toml"],
                        )
                    ],
                },
            }
        }
    }
    monkeypatch.setattr(github, "_req", lambda *_a, **_kw: payload)
    data = github.fetch_profile("ZnOw01", token="tok")
    assert data.original_count == 0
    assert data.langs == (("Rust", 1, 1000),)
    assert data.tools == (("Cargo", 1),)
    assert data.repos[0].pushed_at == "2026-10-01T00:00:00Z"


def test_fetch_profile_raises_on_graphql_errors_or_missing_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(github, "_req", lambda *_a, **_kw: {"errors": [{"message": "forbidden"}]})
    with pytest.raises(RuntimeError, match="GraphQL error"):
        github.fetch_profile("ZnOw01", token="tok")

    monkeypatch.setattr(github, "_req", lambda *_a, **_kw: {"data": {"user": None}})
    with pytest.raises(RuntimeError, match="not found"):
        github.fetch_profile("ZnOw01", token="tok")
