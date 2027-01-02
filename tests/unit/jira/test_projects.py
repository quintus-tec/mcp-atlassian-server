"""Tests for the Jira ProjectsMixin."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Lock
from typing import Any
from unittest.mock import MagicMock, call, patch
from urllib.parse import urlsplit

import pytest
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.exceptions import ReadTimeoutError
from urllib3.response import HTTPResponse
from urllib3.util.retry import Retry

from mcp_atlassian.jira import JiraFetcher
from mcp_atlassian.jira.config import JiraConfig
from mcp_atlassian.jira.projects import ProjectCreationError, ProjectsMixin
from mcp_atlassian.models.jira.issue import JiraIssue
from mcp_atlassian.models.jira.search import JiraSearchResult
from mcp_atlassian.utils import http
from mcp_atlassian.utils.oauth import BYOAccessTokenOAuthConfig

_PROJECT_GATEWAY = "https://api.atlassian.com/ex/jira/selected-cloud/rest/api/3"
_PROJECT_LEAD = {
    "accountId": "712020:lead-id",
    "active": True,
    "displayName": "Project Lead",
}
_PROJECT_PAYLOAD = {
    "name": "Example Project",
    "key": "EX",
    "leadAccountId": _PROJECT_LEAD["accountId"],
    "projectTypeKey": "business",
    "projectTemplateKey": (
        "com.atlassian.jira-core-project-templates:"
        "jira-core-simplified-project-management"
    ),
}


@pytest.fixture
def project_http_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]]:
    """Keep real Requests authentication, adapter and redirect behavior."""
    monkeypatch.setenv("ATLASSIAN_RETRY_TOTAL", "3")
    monkeypatch.setenv("ATLASSIAN_RETRY_INCLUDE_WRITES", "true")
    requests: list[tuple[str, str]] = []
    replies: dict[str, Any] = {
        "serverInfo": {"baseUrl": "https://example.atlassian.net"},
        "user": _PROJECT_LEAD,
        "project": lambda: (201, {"key": "EX"}),
        "redirect_location": "https://api.atlassian.com/redirect",
    }

    def send(
        pool: HTTPSConnectionPool,
        method: str,
        url: str,
        *,
        headers: Any,
        body: bytes | None,
        retries: Retry,
        **kwargs: Any,
    ) -> HTTPResponse:
        assert pool.host == "api.atlassian.com"
        assert headers["Authorization"] == "Bearer fixture-token"
        full_url = f"https://{pool.host}{url}"
        requests.append((method, full_url))
        resource = urlsplit(url).path.rsplit("/", 1)[-1]
        if method == "POST":
            assert full_url == f"{_PROJECT_GATEWAY}/project"
            assert body and json.loads(body) == _PROJECT_PAYLOAD
            assert retries.total == 0
            if "localized_duplicate" in replies:
                english = (
                    headers.get("Accept-Language") == "en-US"
                    and headers.get("X-Force-Accept-Language") == "true"
                )
                status, payload = (
                    400,
                    {
                        "errors": {
                            "projectKey": (
                                "Project key already exists."
                                if english
                                else "A chave do projeto já existe."
                            )
                        }
                    },
                )
            else:
                status, payload = replies["project"]()
        else:
            assert full_url.startswith(f"{_PROJECT_GATEWAY}/")
            assert retries.total == 3
            if resource == "user":
                assert urlsplit(url).query == "accountId=712020%3Alead-id"
            payload = replies[resource]
            if callable(payload):
                payload = payload()
            status = replies.get(f"{resource}_status", 200)

        return HTTPResponse(
            status=status,
            body=BytesIO(json.dumps(payload).encode()),
            headers={"Location": replies["redirect_location"]} if status == 307 else {},
            preload_content=False,
        )

    monkeypatch.setattr(HTTPSConnectionPool, "urlopen", send)
    config = JiraConfig(
        url="https://unselected.atlassian.net",
        auth_type="oauth",
        oauth_config=BYOAccessTokenOAuthConfig(
            access_token="fixture-token", cloud_id="selected-cloud"
        ),
    )
    return JiraFetcher(config), requests, replies


def test_project_creation_summary_uses_selected_site_and_active_lead(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
) -> None:
    fetcher, calls, _ = project_http_boundary
    summary = fetcher.project_creation_summary(
        " Example Project ", "EX", _PROJECT_LEAD["accountId"]
    )

    assert "https://example.atlassian.net" in summary
    assert "Example Project" in summary
    assert "EX" in summary
    assert "Project Lead" in summary
    assert "project management" in summary.lower()
    assert calls == [
        ("GET", f"{_PROJECT_GATEWAY}/serverInfo"),
        ("GET", f"{_PROJECT_GATEWAY}/user?accountId=712020%3Alead-id"),
    ]


def test_project_creation_summary_displays_markdown_punctuation_literally(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
) -> None:
    fetcher, _, replies = project_http_boundary
    replies["user"] = {**_PROJECT_LEAD, "displayName": "<Lead> & Team"}

    summary = fetcher.project_creation_summary(
        "[Launch] **review**", "EX", _PROJECT_LEAD["accountId"]
    )

    assert r"- Project name: \[Launch\] \*\*review\*\*" in summary.splitlines()
    assert r"- Project lead: \<Lead\> \& Team" in summary.splitlines()


def test_create_project_posts_confirmed_payload_once(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
) -> None:
    fetcher, calls, _ = project_http_boundary
    assert fetcher.create_project(
        " Example Project ", "EX", _PROJECT_LEAD["accountId"]
    ) == {
        "success": True,
        "key": "EX",
        "url": "https://example.atlassian.net/browse/EX",
    }
    assert calls == [
        ("GET", f"{_PROJECT_GATEWAY}/serverInfo"),
        ("GET", f"{_PROJECT_GATEWAY}/user?accountId=712020%3Alead-id"),
        ("POST", f"{_PROJECT_GATEWAY}/project"),
    ]


@pytest.mark.parametrize(
    ("name", "key", "lead", "lead_response", "site"),
    [
        (" ", "EX", _PROJECT_LEAD["accountId"], _PROJECT_LEAD, None),
        ("Example Project", "EX_1", _PROJECT_LEAD["accountId"], _PROJECT_LEAD, None),
        ("Example Project", "EX", " ", _PROJECT_LEAD, None),
        ("Example Project", "EX", "https://example.net/lead", _PROJECT_LEAD, None),
        ("Example Project", "EX", _PROJECT_LEAD["accountId"], {}, None),
        (
            "Example Project",
            "EX",
            _PROJECT_LEAD["accountId"],
            {**_PROJECT_LEAD, "active": False},
            None,
        ),
        (
            "Example Project",
            "EX",
            _PROJECT_LEAD["accountId"],
            {**_PROJECT_LEAD, "accountId": "other"},
            None,
        ),
        (
            "Example Project",
            "EX",
            _PROJECT_LEAD["accountId"],
            _PROJECT_LEAD,
            "https://example.atlassian.net.evil.example",
        ),
        (
            "Example Project",
            "EX",
            _PROJECT_LEAD["accountId"],
            _PROJECT_LEAD,
            "http://example.atlassian.net",
        ),
        (
            "Example Project",
            "EX",
            _PROJECT_LEAD["accountId"],
            _PROJECT_LEAD,
            "https://user@example.atlassian.net",
        ),
    ],
)
def test_create_project_validates_before_post(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
    name: str,
    key: str,
    lead: str,
    lead_response: dict[str, Any],
    site: str | None,
) -> None:
    fetcher, calls, replies = project_http_boundary
    replies["user"] = lead_response
    if site:
        replies["serverInfo"] = {"baseUrl": site}

    result = fetcher.create_project(name, key, lead)
    assert result["success"] is False
    assert all(method == "GET" for method, _ in calls)


@pytest.mark.parametrize(
    ("status", "payload", "category"),
    [
        (
            400,
            {"errors": {"projectKey": "Project with this project key already exists"}},
            "conflict",
        ),
        (
            400,
            {"errors": {"projectName": "A project with that name already exists"}},
            "conflict",
        ),
        (401, {"message": "fixture-private-value"}, "unauthorized"),
        (
            401,
            {"message": "Unauthorized; scope does not match fixture-private-value"},
            "unauthorized",
        ),
        (403, {"errorMessages": ["fixture-private-value"]}, "unauthorized"),
        (429, {"errorMessages": ["fixture-private-value"]}, "rate_limited"),
        (201, {}, "outcome_unknown"),
        (201, {"key": "OTHER"}, "outcome_unknown"),
        (307, {}, "outcome_unknown"),
        (503, {}, "outcome_unknown"),
        (None, {}, "outcome_unknown"),
    ],
)
def test_create_project_replay_and_failures_are_safe(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
    status: int | None,
    payload: object,
    category: str,
) -> None:
    fetcher, calls, replies = project_http_boundary

    def reply() -> tuple[int, object]:
        if status is None:
            raise ReadTimeoutError(None, "/project", "fixture-private-value")
        return status, payload

    replies["project"] = reply
    result = fetcher.create_project("Example Project", "EX", _PROJECT_LEAD["accountId"])

    assert result["success"] is False
    assert result["error"] == category
    assert "fixture-private-value" not in str(result)
    assert calls.count(("POST", f"{_PROJECT_GATEWAY}/project")) == 1
    assert len(calls) == 3
    if category == "outcome_unknown":
        assert "same key and name" in str(result["message"])
    if status == 401:
        assert ("reconnect" in str(result["message"]).lower()) == (
            "scope" not in str(payload)
        )


def test_create_project_preserves_confirmed_values_on_concurrent_calls(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
) -> None:
    fetcher, calls, replies = project_http_boundary
    lock = Lock()
    created = False

    def reply() -> tuple[int, object]:
        nonlocal created
        with lock:
            if created:
                return 400, {"errors": {"projectKey": "Project key is already in use"}}
            created = True
            return 201, {"key": "EX"}

    replies["project"] = reply
    with ThreadPoolExecutor(2) as executor:
        running = [
            executor.submit(
                fetcher.create_project,
                "Example Project",
                "EX",
                _PROJECT_LEAD["accountId"],
            )
            for _ in range(2)
        ]
        results = [call.result(timeout=5) for call in running]
    assert [result["error"] for result in results if not result["success"]] == [
        "conflict"
    ]
    assert sum(result["success"] is True for result in results) == 1
    assert calls.count(("POST", f"{_PROJECT_GATEWAY}/project")) == 2


def test_create_project_classifies_duplicate_with_non_english_jira_user(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
) -> None:
    fetcher, calls, replies = project_http_boundary
    fetcher.jira._session.headers["Accept-Language"] = "pt-BR"
    replies["localized_duplicate"] = True

    result = fetcher.create_project("Example Project", "EX", _PROJECT_LEAD["accountId"])

    assert result["error"] == "conflict"
    assert calls.count(("POST", f"{_PROJECT_GATEWAY}/project")) == 1
    assert fetcher.jira._session.headers["Accept-Language"] == "pt-BR"
    assert "X-Force-Accept-Language" not in fetcher.jira._session.headers


def test_create_project_sanitizes_blocked_redirect_without_replaying(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    fetcher, calls, replies = project_http_boundary
    replies["redirect_location"] = (
        r"https://fixture.invalid\@other.invalid/?private=fixture-secret"
    )
    replies["project"] = lambda: (307, {})

    result = fetcher.create_project("Example Project", "EX", _PROJECT_LEAD["accountId"])

    assert result["error"] == "outcome_unknown"
    assert "same key and name" in str(result["message"])
    assert "fixture-secret" not in str(result)
    assert "fixture-secret" not in caplog.text
    assert calls.count(("POST", f"{_PROJECT_GATEWAY}/project")) == 1
    assert len(calls) == 3


def test_project_creation_summary_sanitizes_blocked_validation_redirect(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    fetcher, calls, replies = project_http_boundary
    replies["redirect_location"] = (
        r"https://fixture.invalid\@other.invalid/?private=fixture-secret"
    )
    replies["serverInfo_status"] = 307

    with pytest.raises(ProjectCreationError, match="No project was submitted") as exc:
        fetcher.project_creation_summary(
            "Example Project", "EX", _PROJECT_LEAD["accountId"]
        )

    assert "fixture-secret" not in str(exc.value)
    assert "fixture-secret" not in caplog.text
    assert calls == [("GET", f"{_PROJECT_GATEWAY}/serverInfo")]


def test_create_project_sanitizes_proxy_setup_failure_before_sending(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fetcher, calls, _ = project_http_boundary
    fetcher.config.proxy_wpad_enable = True
    fetcher.config.proxy_wpad_url = (
        "https://proxy.invalid/wpad.dat?token=fixture-secret"
    )
    caplog.set_level(logging.INFO)

    def unavailable_pac(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("Could not load fixture PAC")

    monkeypatch.setattr("mcp_atlassian.utils.proxy._load_pac_file", unavailable_pac)

    result = fetcher.create_project("Example Project", "EX", _PROJECT_LEAD["accountId"])

    assert result["error"] == "outcome_unknown"
    assert "fixture-secret" not in str(result)
    assert "fixture-secret" not in caplog.text
    assert len(calls) == 2
    assert all(method == "GET" for method, _ in calls)


@pytest.mark.parametrize("before_preview", [True, False])
def test_project_circuit_breaker_refusal_is_reported_without_sending(
    project_http_boundary: tuple[JiraFetcher, list[tuple[str, str]], dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    before_preview: bool,
) -> None:
    fetcher, calls, replies = project_http_boundary
    breaker = http._CircuitBreaker(threshold=1, cooldown=30)
    monkeypatch.setattr(http, "_circuit_breaker", breaker)
    monkeypatch.setenv("ATLASSIAN_CIRCUIT_BREAKER_THRESHOLD", "1")
    http.configure_circuit_breaker(fetcher.jira._session)

    if before_preview:
        breaker.on_response(503, probe=False)
        with pytest.raises(
            ProjectCreationError, match="No project was submitted"
        ) as exc:
            fetcher.project_creation_summary(
                "Example Project", "EX", _PROJECT_LEAD["accountId"]
            )
        assert exc.value.category == "rate_limited"
        assert not calls
    else:

        def active_lead() -> dict[str, Any]:
            breaker.on_response(503, probe=False)
            return _PROJECT_LEAD

        replies["user"] = active_lead
        result = fetcher.create_project(
            "Example Project", "EX", _PROJECT_LEAD["accountId"]
        )
        assert result["error"] == "rate_limited"
        assert "No project was submitted" in str(result["message"])
        assert len(calls) == 2
        assert all(method == "GET" for method, _ in calls)


@pytest.fixture
def mock_config():
    """Fixture to create a mock JiraConfig instance."""
    config = MagicMock(spec=JiraConfig)
    config.url = "https://test.atlassian.net"
    config.username = "test@example.com"
    config.api_token = "test-token"
    config.auth_type = "pat"
    config.is_cloud = False
    return config


@pytest.fixture
def projects_mixin(jira_fetcher: JiraFetcher) -> ProjectsMixin:
    """Fixture to create a ProjectsMixin instance for testing."""
    mixin = jira_fetcher
    return mixin


@pytest.fixture
def mock_projects():
    """Fixture to return mock project data."""
    return [
        {
            "id": "10000",
            "key": "PROJ1",
            "name": "Project One",
            "lead": {"name": "user1", "displayName": "User One"},
        },
        {
            "id": "10001",
            "key": "PROJ2",
            "name": "Project Two",
            "lead": {"name": "user2", "displayName": "User Two"},
        },
    ]


@pytest.fixture
def mock_components():
    """Fixture to return mock project components."""
    return [
        {"id": "10000", "name": "Component One"},
        {"id": "10001", "name": "Component Two"},
    ]


@pytest.fixture
def mock_versions():
    """Fixture to return mock project versions."""
    return [
        {"id": "10000", "name": "1.0", "released": True},
        {"id": "10001", "name": "2.0", "released": False},
    ]


@pytest.fixture
def mock_roles():
    """Fixture to return mock project roles."""
    return {
        "Administrator": {"id": "10000", "name": "Administrator"},
        "Developer": {"id": "10001", "name": "Developer"},
    }


@pytest.fixture
def mock_role_members():
    """Fixture to return mock project role members."""
    return {
        "actors": [
            {"id": "user1", "name": "user1", "displayName": "User One"},
            {"id": "user2", "name": "user2", "displayName": "User Two"},
        ]
    }


@pytest.fixture
def mock_issue_types():
    """Fixture to return mock issue types."""
    return [
        {"id": "10000", "name": "Bug", "description": "A bug"},
        {"id": "10001", "name": "Task", "description": "A task"},
    ]


def test_get_all_projects(projects_mixin: ProjectsMixin):
    """Test get_all_projects returns simplified project dictionaries."""
    raw_projects = [
        {
            "id": "10000",
            "key": "PROJ1",
            "name": "Project One",
            "expand": "description,lead",
            "projectCategory": {"name": "Engineering"},
            "lead": {
                "self": "https://test.atlassian.net/rest/api/2/user?accountId=abc",
                "name": "user1",
                "displayName": "User One",
            },
        }
    ]
    expected_projects = [
        {
            "key": "PROJ1",
            "name": "Project One",
            "category": "Engineering",
            "lead": {
                "account_id": None,
                "display_name": "User One",
                "name": "user1",
                "email": None,
                "avatar_url": None,
            },
        }
    ]
    projects_mixin.jira.projects.return_value = raw_projects

    result = projects_mixin.get_all_projects()
    assert result == expected_projects
    projects_mixin.jira.projects.assert_called_once_with(
        included_archived=False, expand="description"
    )

    projects_mixin.jira.projects.reset_mock()

    result = projects_mixin.get_all_projects(include_archived=True)
    assert result == expected_projects
    projects_mixin.jira.projects.assert_called_once_with(
        included_archived=True, expand="description"
    )


def test_get_all_projects_exception(projects_mixin: ProjectsMixin):
    """Test get_all_projects method with exception."""
    projects_mixin.jira.projects.side_effect = Exception("API error")

    result = projects_mixin.get_all_projects()
    assert result == []
    projects_mixin.jira.projects.assert_called_once()


def test_get_all_projects_non_list_response(projects_mixin: ProjectsMixin):
    """Test get_all_projects method with non-list response."""
    projects_mixin.jira.projects.return_value = "not a list"

    result = projects_mixin.get_all_projects()
    assert result == []
    projects_mixin.jira.projects.assert_called_once()


def test_get_project(projects_mixin: ProjectsMixin, mock_projects: list[dict]):
    """Test get_project method."""
    project = mock_projects[0]
    projects_mixin.jira.project.return_value = project

    result = projects_mixin.get_project("PROJ1")
    assert result == project
    projects_mixin.jira.project.assert_called_once_with("PROJ1")


def test_get_project_exception(projects_mixin: ProjectsMixin):
    """Test get_project method with exception."""
    projects_mixin.jira.project.side_effect = Exception("API error")

    result = projects_mixin.get_project("PROJ1")
    assert result is None
    projects_mixin.jira.project.assert_called_once()


def test_get_project_issues(projects_mixin: ProjectsMixin):
    """Test get_project_issues method."""
    # Setup mock response
    # Mock the method that is actually called: search_issues
    # It should return a JiraSearchResult object
    mock_search_result = JiraSearchResult(
        issues=[], total=0, start_at=0, max_results=50
    )
    projects_mixin.search_issues = MagicMock(return_value=mock_search_result)

    # Call the method
    result = projects_mixin.get_project_issues("TEST")

    # Verify search_issues was called, not jira.jql
    projects_mixin.search_issues.assert_called_once_with(
        'project = "TEST"',
        start=0,
        limit=50,
    )
    assert isinstance(result, JiraSearchResult)
    assert len(result.issues) == 0


def test_get_project_issues_with_start(projects_mixin: ProjectsMixin) -> None:
    """Test getting project issues with a start index."""
    # Mock search_issues to return a result reflecting pagination
    mock_issue = JiraIssue(key="PROJ-2", summary="Issue 2", id="10002")
    mock_search_result = JiraSearchResult(
        issues=[mock_issue],
        total=1,
        start_at=3,
        max_results=5,
    )
    projects_mixin.search_issues = MagicMock(return_value=mock_search_result)

    project_key = "PROJ"
    start_index = 3

    # Call the method
    result = projects_mixin.get_project_issues(project_key, start=start_index, limit=5)

    assert len(result.issues) == 1
    # Note: Assertions on start_at, max_results, total should be based on the
    # JiraSearchResult object returned by the mocked search_issues
    assert result.start_at == 3  # Comes from the mocked JiraSearchResult
    assert result.max_results == 5  # Comes from the mocked JiraSearchResult
    assert result.total == 1  # Comes from the mocked JiraSearchResult

    # Verify search_issues was called with the correct arguments
    projects_mixin.search_issues.assert_called_once_with(
        f'project = "{project_key}"',
        start=start_index,
        limit=5,
    )


def test_project_exists(projects_mixin: ProjectsMixin, mock_projects: list[dict]):
    """Test project_exists method."""
    # Test with existing project
    project = mock_projects[0]
    projects_mixin.jira.project.return_value = project

    result = projects_mixin.project_exists("PROJ1")
    assert result is True
    projects_mixin.jira.project.assert_called_once_with("PROJ1")

    # Test with non-existing project
    projects_mixin.jira.project.reset_mock()
    projects_mixin.jira.project.return_value = None

    result = projects_mixin.project_exists("NONEXISTENT")
    assert result is False
    projects_mixin.jira.project.assert_called_once()


def test_project_exists_exception(projects_mixin: ProjectsMixin):
    """Test project_exists method with exception."""
    projects_mixin.jira.project.side_effect = Exception("API error")

    result = projects_mixin.project_exists("PROJ1")
    assert result is False
    projects_mixin.jira.project.assert_called_once()


def test_get_project_components(
    projects_mixin: ProjectsMixin, mock_components: list[dict]
):
    """Test get_project_components method."""
    projects_mixin.jira.get_project_components.return_value = mock_components

    result = projects_mixin.get_project_components("PROJ1")
    assert result == mock_components
    projects_mixin.jira.get_project_components.assert_called_once_with(key="PROJ1")


def test_get_project_components_exception(projects_mixin: ProjectsMixin):
    """Test get_project_components method with exception."""
    projects_mixin.jira.get_project_components.side_effect = Exception("API error")

    result = projects_mixin.get_project_components("PROJ1")
    assert result == []
    projects_mixin.jira.get_project_components.assert_called_once()


def test_get_project_components_non_list_response(projects_mixin: ProjectsMixin):
    """Test get_project_components method with non-list response."""
    projects_mixin.jira.get_project_components.return_value = "not a list"

    result = projects_mixin.get_project_components("PROJ1")
    assert result == []
    projects_mixin.jira.get_project_components.assert_called_once()


def test_get_project_versions(projects_mixin: ProjectsMixin, mock_versions: list[dict]):
    """Test get_project_versions method."""
    projects_mixin.jira.get_project_versions.return_value = mock_versions
    # Simplified dicts should include id, name, released and archived
    expected = [
        {
            "id": v["id"],
            "name": v["name"],
            "released": v.get("released", False),
            "archived": v.get("archived", False),
        }
        for v in mock_versions
    ]
    result = projects_mixin.get_project_versions("PROJ1")
    assert result == expected
    projects_mixin.jira.get_project_versions.assert_called_once_with(key="PROJ1")


def test_get_project_versions_exception(projects_mixin: ProjectsMixin):
    """Test get_project_versions method with exception."""
    projects_mixin.jira.get_project_versions.side_effect = Exception("API error")
    result = projects_mixin.get_project_versions("PROJ1")
    assert result == []
    projects_mixin.jira.get_project_versions.assert_called_once_with(key="PROJ1")


def test_get_project_versions_non_list_response(projects_mixin: ProjectsMixin):
    """Test get_project_versions method with non-list response."""
    projects_mixin.jira.get_project_versions.return_value = "not a list"
    result = projects_mixin.get_project_versions("PROJ1")
    assert result == []
    projects_mixin.jira.get_project_versions.assert_called_once_with(key="PROJ1")


def test_get_project_roles(
    projects_mixin: ProjectsMixin, mock_roles: dict[str, dict[str, str]]
):
    """Test get_project_roles method."""
    projects_mixin.jira.get_project_roles.return_value = mock_roles

    result = projects_mixin.get_project_roles("PROJ1")
    assert result == mock_roles
    projects_mixin.jira.get_project_roles.assert_called_once_with(project_key="PROJ1")


def test_get_project_roles_exception(projects_mixin: ProjectsMixin):
    """Test get_project_roles method with exception."""
    projects_mixin.jira.get_project_roles.side_effect = Exception("API error")

    result = projects_mixin.get_project_roles("PROJ1")
    assert result == {}
    projects_mixin.jira.get_project_roles.assert_called_once()


def test_get_project_roles_non_dict_response(projects_mixin: ProjectsMixin):
    """Test get_project_roles method with non-dict response."""
    projects_mixin.jira.get_project_roles.return_value = "not a dict"

    result = projects_mixin.get_project_roles("PROJ1")
    assert result == {}
    projects_mixin.jira.get_project_roles.assert_called_once()


def test_get_project_role_members(
    projects_mixin: ProjectsMixin, mock_role_members: dict[str, list[dict[str, str]]]
):
    """Test get_project_role_members method."""
    projects_mixin.jira.get_project_actors_for_role_project.return_value = (
        mock_role_members
    )

    result = projects_mixin.get_project_role_members("PROJ1", "10001")
    assert result == mock_role_members["actors"]
    projects_mixin.jira.get_project_actors_for_role_project.assert_called_once_with(
        project_key="PROJ1", role_id="10001"
    )


def test_get_project_role_members_exception(projects_mixin: ProjectsMixin):
    """Test get_project_role_members method with exception."""
    projects_mixin.jira.get_project_actors_for_role_project.side_effect = Exception(
        "API error"
    )

    result = projects_mixin.get_project_role_members("PROJ1", "10001")
    assert result == []
    projects_mixin.jira.get_project_actors_for_role_project.assert_called_once()


def test_get_project_role_members_invalid_response(projects_mixin: ProjectsMixin):
    """Test get_project_role_members method with invalid response."""
    # Response without actors
    projects_mixin.jira.get_project_actors_for_role_project.return_value = {}

    result = projects_mixin.get_project_role_members("PROJ1", "10001")
    assert result == []
    projects_mixin.jira.get_project_actors_for_role_project.assert_called_once()

    # Non-dict response
    projects_mixin.jira.get_project_actors_for_role_project.reset_mock()
    projects_mixin.jira.get_project_actors_for_role_project.return_value = "not a dict"

    result = projects_mixin.get_project_role_members("PROJ1", "10001")
    assert result == []


def test_get_project_permission_scheme(projects_mixin: ProjectsMixin):
    """Test get_project_permission_scheme method."""
    scheme = {"id": "10000", "name": "Default Permission Scheme"}
    projects_mixin.jira.get_project_permission_scheme.return_value = scheme

    result = projects_mixin.get_project_permission_scheme("PROJ1")
    assert result == scheme
    projects_mixin.jira.get_project_permission_scheme.assert_called_once_with(
        project_id_or_key="PROJ1"
    )


def test_get_project_permission_scheme_exception(projects_mixin: ProjectsMixin):
    """Test get_project_permission_scheme method with exception."""
    projects_mixin.jira.get_project_permission_scheme.side_effect = Exception(
        "API error"
    )

    result = projects_mixin.get_project_permission_scheme("PROJ1")
    assert result is None
    projects_mixin.jira.get_project_permission_scheme.assert_called_once()


def test_get_project_notification_scheme(projects_mixin: ProjectsMixin):
    """Test get_project_notification_scheme method."""
    scheme = {"id": "10000", "name": "Default Notification Scheme"}
    projects_mixin.jira.get_project_notification_scheme.return_value = scheme

    result = projects_mixin.get_project_notification_scheme("PROJ1")
    assert result == scheme
    projects_mixin.jira.get_project_notification_scheme.assert_called_once_with(
        project_id_or_key="PROJ1"
    )


def test_get_project_notification_scheme_exception(projects_mixin: ProjectsMixin):
    """Test get_project_notification_scheme method with exception."""
    projects_mixin.jira.get_project_notification_scheme.side_effect = Exception(
        "API error"
    )

    result = projects_mixin.get_project_notification_scheme("PROJ1")
    assert result is None
    projects_mixin.jira.get_project_notification_scheme.assert_called_once()


def test_get_project_issue_types(
    projects_mixin: ProjectsMixin, mock_issue_types: list[dict]
):
    """Test get_project_issue_types with new paginated values format."""
    createmeta = {
        "maxResults": 50,
        "startAt": 0,
        "total": len(mock_issue_types),
        "isLast": True,
        "values": mock_issue_types,
    }
    projects_mixin.jira.issue_createmeta_issuetypes.return_value = createmeta

    result = projects_mixin.get_project_issue_types("PROJ1")
    assert result == mock_issue_types
    projects_mixin.jira.issue_createmeta_issuetypes.assert_called_once_with(
        project="PROJ1", start=0, limit=50
    )


def test_get_project_issue_types_issue_types_format(
    projects_mixin: ProjectsMixin, mock_issue_types: list[dict]
):
    """Test get_project_issue_types with Cloud issueTypes format."""
    createmeta = {
        "maxResults": 50,
        "startAt": 0,
        "total": len(mock_issue_types),
        "issueTypes": mock_issue_types,
    }
    projects_mixin.jira.issue_createmeta_issuetypes.return_value = createmeta

    result = projects_mixin.get_project_issue_types("PROJ1")
    assert result == mock_issue_types
    projects_mixin.jira.issue_createmeta_issuetypes.assert_called_once_with(
        project="PROJ1", start=0, limit=50
    )


def test_get_project_issue_types_old_format(
    projects_mixin: ProjectsMixin, mock_issue_types: list[dict]
):
    """Test get_project_issue_types falls back to old projects format."""
    createmeta = {
        "projects": [
            {"key": "PROJ1", "name": "Project One", "issuetypes": mock_issue_types}
        ]
    }
    projects_mixin.jira.issue_createmeta_issuetypes.return_value = createmeta

    result = projects_mixin.get_project_issue_types("PROJ1")
    assert result == mock_issue_types


def test_get_project_issue_types_empty_response(projects_mixin: ProjectsMixin):
    """Test get_project_issue_types method with empty response."""
    # Empty values list
    projects_mixin.jira.issue_createmeta_issuetypes.return_value = {
        "values": [],
        "total": 0,
    }

    result = projects_mixin.get_project_issue_types("PROJ1")
    assert result == []
    projects_mixin.jira.issue_createmeta_issuetypes.assert_called_once()

    # Empty old format fallback
    projects_mixin.jira.issue_createmeta_issuetypes.reset_mock()
    projects_mixin.jira.issue_createmeta_issuetypes.return_value = {"projects": []}

    result = projects_mixin.get_project_issue_types("PROJ1")
    assert result == []


def test_get_project_issue_types_exception(projects_mixin: ProjectsMixin):
    """Test get_project_issue_types method with exception."""
    projects_mixin.jira.issue_createmeta_issuetypes.side_effect = Exception("API error")

    result = projects_mixin.get_project_issue_types("PROJ1")
    assert result == []
    projects_mixin.jira.issue_createmeta_issuetypes.assert_called_once()


def test_get_project_issue_types_paginates(projects_mixin: ProjectsMixin):
    """Test get_project_issue_types collects every response page."""
    projects_mixin.jira.issue_createmeta_issuetypes.side_effect = [
        {
            "startAt": 0,
            "total": 3,
            "values": [
                {"id": "10000", "name": "Bug"},
                {"id": "10001", "name": "Task"},
            ],
        },
        {
            "startAt": 2,
            "total": 3,
            "values": [{"id": "10002", "name": "Story"}],
        },
    ]

    result = projects_mixin.get_project_issue_types("PROJ1")

    assert [item["id"] for item in result] == ["10000", "10001", "10002"]
    projects_mixin.jira.issue_createmeta_issuetypes.assert_has_calls(
        [
            call(project="PROJ1", start=0, limit=50),
            call(project="PROJ1", start=2, limit=50),
        ]
    )


def test_get_create_fields_paginates(projects_mixin: ProjectsMixin):
    """Test get_create_fields preserves metadata from every response page."""
    projects_mixin.jira.issue_createmeta_fieldtypes.side_effect = [
        {
            "startAt": 0,
            "total": 2,
            "values": [
                {
                    "fieldId": "summary",
                    "name": "Summary",
                    "required": True,
                    "schema": {"type": "string"},
                }
            ],
        },
        {
            "startAt": 1,
            "total": 2,
            "values": [
                {
                    "fieldId": "customfield_10010",
                    "name": "Severity",
                    "required": False,
                    "allowedValues": [{"id": "1", "value": "High"}],
                    "schema": {"type": "option"},
                }
            ],
        },
    ]

    result = projects_mixin.get_create_fields("PROJ1", "10000")

    assert [field["fieldId"] for field in result] == [
        "summary",
        "customfield_10010",
    ]
    assert result[1]["allowedValues"] == [{"id": "1", "value": "High"}]
    projects_mixin.jira.issue_createmeta_fieldtypes.assert_has_calls(
        [
            call(
                project="PROJ1",
                issue_type_id="10000",
                start=0,
                limit=50,
            ),
            call(
                project="PROJ1",
                issue_type_id="10000",
                start=1,
                limit=50,
            ),
        ]
    )


def test_get_create_fields_supports_legacy_mapping(projects_mixin: ProjectsMixin):
    """Test get_create_fields converts legacy field mappings to a list."""
    projects_mixin.jira.issue_createmeta_fieldtypes.return_value = {
        "fields": {
            "summary": {
                "name": "Summary",
                "required": True,
                "schema": {"type": "string"},
            }
        }
    }

    result = projects_mixin.get_create_fields("PROJ1", "10000")

    assert result == [
        {
            "fieldId": "summary",
            "name": "Summary",
            "required": True,
            "schema": {"type": "string"},
        }
    ]


def test_get_create_fields_exception(projects_mixin: ProjectsMixin):
    """Test get_create_fields returns an empty list on API errors."""
    projects_mixin.jira.issue_createmeta_fieldtypes.side_effect = Exception("API error")

    result = projects_mixin.get_create_fields("PROJ1", "10000")

    assert result == []


def test_get_project_fields_merges_issue_type_fields(projects_mixin: ProjectsMixin):
    """Test get_project_fields deduplicates fields across issue types."""
    projects_mixin.get_project_issue_types = MagicMock(  # type: ignore[method-assign]
        return_value=[
            {"id": "10000", "name": "Bug"},
            {"id": "10001", "name": "Task"},
        ]
    )
    projects_mixin.jira.issue_createmeta_fieldtypes.side_effect = [
        {
            "startAt": 0,
            "total": 3,
            "values": [
                {
                    "fieldId": "summary",
                    "name": "Summary",
                    "required": True,
                    "schema": {"type": "string"},
                },
                {
                    "fieldId": "customfield_10010",
                    "name": "Customer",
                    "required": False,
                    "schema": {"type": "user", "custom": "com.atlassian.user"},
                },
            ],
        },
        {
            "startAt": 2,
            "total": 3,
            "values": [
                {
                    "fieldId": "priority",
                    "name": "Priority",
                    "required": False,
                    "schema": {"type": "priority"},
                }
            ],
        },
        {
            "startAt": 0,
            "total": 1,
            "values": [
                {
                    "fieldId": "summary",
                    "name": "Summary",
                    "required": False,
                    "schema": {"type": "string"},
                }
            ],
        },
    ]

    result = projects_mixin.get_project_fields("PROJ1")

    assert result == [
        {
            "field_id": "summary",
            "name": "Summary",
            "required": True,
            "schema_type": "string",
            "custom": False,
            "issue_types": ["Bug", "Task"],
        },
        {
            "field_id": "customfield_10010",
            "name": "Customer",
            "required": False,
            "schema_type": "user",
            "custom": True,
            "issue_types": ["Bug"],
        },
        {
            "field_id": "priority",
            "name": "Priority",
            "required": False,
            "schema_type": "priority",
            "custom": False,
            "issue_types": ["Bug"],
        },
    ]
    projects_mixin.jira.issue_createmeta_fieldtypes.assert_has_calls(
        [
            call(project="PROJ1", issue_type_id="10000", start=0, limit=50),
            call(project="PROJ1", issue_type_id="10000", start=2, limit=50),
            call(project="PROJ1", issue_type_id="10001", start=0, limit=50),
        ]
    )


@pytest.mark.parametrize("entries_key", ["values", "fields"])
def test_get_project_fields_uses_required_from_any_issue_type(
    projects_mixin: ProjectsMixin, entries_key: str
):
    """Merged fields are required if any issue type requires them; Server/DC
    pages list fields under ``values``, Cloud under ``fields``."""
    projects_mixin.get_project_issue_types = MagicMock(  # type: ignore[method-assign]
        return_value=[
            {"id": "10000", "name": "Bug"},
            {"id": "10001", "name": "Task"},
        ]
    )
    projects_mixin.jira.issue_createmeta_fieldtypes.side_effect = [
        {
            "startAt": 0,
            "total": 1,
            entries_key: [
                {
                    "fieldId": "customfield_10010",
                    "name": "Customer",
                    "required": False,
                    "schema": {"type": "user"},
                }
            ],
        },
        {
            "startAt": 0,
            "total": 1,
            entries_key: [
                {
                    "fieldId": "customfield_10010",
                    "name": "Customer",
                    "required": True,
                    "schema": {"type": "user"},
                }
            ],
        },
    ]

    result = projects_mixin.get_project_fields("PROJ1")

    assert result[0]["required"] is True
    assert result[0]["issue_types"] == ["Bug", "Task"]


def test_get_project_fields_exception(projects_mixin: ProjectsMixin):
    """Test get_project_fields returns empty list on API errors."""
    projects_mixin.get_project_issue_types = MagicMock(  # type: ignore[method-assign]
        return_value=[{"id": "10000", "name": "Bug"}]
    )
    projects_mixin.jira.issue_createmeta_fieldtypes.side_effect = Exception("API error")

    result = projects_mixin.get_project_fields("PROJ1")

    assert result == []


def test_get_project_issues_count(projects_mixin: ProjectsMixin):
    """Test get_project_issues_count method."""
    jql_result = {"total": 42}
    projects_mixin.jira.jql.return_value = jql_result

    result = projects_mixin.get_project_issues_count("PROJ1")
    assert result == 42
    projects_mixin.jira.jql.assert_called_once_with(
        jql='project = "PROJ1"', fields="key", limit=1
    )


def test_get_project_issues_count__project_with_reserved_keyword(
    projects_mixin: ProjectsMixin,
):
    """Test get_project_issues_count method."""
    jql_result = {"total": 42}
    projects_mixin.jira.jql.return_value = jql_result

    result = projects_mixin.get_project_issues_count("AND")
    assert result == 42
    projects_mixin.jira.jql.assert_called_once_with(
        jql='project = "AND"', fields="key", limit=1
    )


def test_get_project_issues_count_invalid_response(projects_mixin: ProjectsMixin):
    """Test get_project_issues_count method with invalid response."""
    # No total field
    projects_mixin.jira.jql.return_value = {}

    result = projects_mixin.get_project_issues_count("PROJ1")
    assert result == 0
    projects_mixin.jira.jql.assert_called_once()

    # Non-dict response
    projects_mixin.jira.jql.reset_mock()
    projects_mixin.jira.jql.return_value = "not a dict"

    result = projects_mixin.get_project_issues_count("PROJ1")
    assert result == 0
    projects_mixin.jira.jql.assert_called_once()


def test_get_project_issues_count_exception(projects_mixin: ProjectsMixin):
    """Test get_project_issues_count method with exception."""
    projects_mixin.jira.jql.side_effect = Exception("API error")

    result = projects_mixin.get_project_issues_count("PROJ1")
    assert result == 0
    projects_mixin.jira.jql.assert_called_once()


def test_get_project_issues_with_search_mixin(projects_mixin: ProjectsMixin):
    """Test get_project_issues method with search_issues available."""
    # Mock the search_issues method
    mock_search_result = [MagicMock(), MagicMock()]
    projects_mixin.search_issues = MagicMock(return_value=mock_search_result)

    result = projects_mixin.get_project_issues("PROJ1", start=10, limit=20)
    assert result == mock_search_result
    projects_mixin.search_issues.assert_called_once_with(
        'project = "PROJ1"', start=10, limit=20
    )
    projects_mixin.jira.jql.assert_not_called()


def test_get_project_issues_invalid_response(projects_mixin: ProjectsMixin):
    """Test get_project_issues method with invalid response."""

    # Mock search_issues to simulate an empty result scenario
    mock_search_result = JiraSearchResult(
        issues=[], total=0, start_at=0, max_results=50
    )
    projects_mixin.search_issues = MagicMock(return_value=mock_search_result)

    result = projects_mixin.get_project_issues("PROJ1")
    assert result.issues == []
    projects_mixin.search_issues.assert_called_once()

    # Reset mock and test with non-JiraSearchResult response (this would be handled by the except block)
    projects_mixin.search_issues.reset_mock()
    projects_mixin.search_issues = MagicMock(
        side_effect=TypeError("Not a JiraSearchResult")
    )

    result = projects_mixin.get_project_issues("PROJ1")
    assert result.issues == []
    projects_mixin.search_issues.assert_called_once()


def test_get_project_issues_exception(projects_mixin: ProjectsMixin):
    """Test get_project_issues method with exception."""

    # Mock search_issues to raise an exception, simulating an API error during the search
    projects_mixin.search_issues = MagicMock(side_effect=Exception("API error"))

    result = projects_mixin.get_project_issues("PROJ1")
    assert result.issues == []
    # Verify that search_issues was called, even though it raised an exception
    # The except block in get_project_issues catches it and returns an empty result
    projects_mixin.search_issues.assert_called_once()


def test_get_project_keys(
    projects_mixin: ProjectsMixin, mock_projects: list[dict[str, Any]]
):
    """Test get_project_keys method."""
    # Mock the get_all_projects method
    with patch.object(projects_mixin, "get_all_projects", return_value=mock_projects):
        result = projects_mixin.get_project_keys()
        assert result == ["PROJ1", "PROJ2"]
        projects_mixin.get_all_projects.assert_called_once()


def test_get_project_keys_exception(projects_mixin: ProjectsMixin):
    """Test get_project_keys method with exception."""
    # Mock the get_all_projects method to raise an exception
    with patch.object(
        projects_mixin, "get_all_projects", side_effect=Exception("Error")
    ):
        result = projects_mixin.get_project_keys()
        assert result == []
        projects_mixin.get_all_projects.assert_called_once()


def test_get_project_leads(
    projects_mixin: ProjectsMixin, mock_projects: list[dict[str, Any]]
):
    """Test get_project_leads method."""
    # Mock the get_all_projects method
    with patch.object(projects_mixin, "get_all_projects", return_value=mock_projects):
        result = projects_mixin.get_project_leads()
        assert result == {"PROJ1": "user1", "PROJ2": "user2"}
        projects_mixin.get_all_projects.assert_called_once()


def test_get_project_leads_with_different_lead_formats(
    projects_mixin: ProjectsMixin, mock_projects: list[dict[str, Any]]
):
    """Test get_project_leads method with different lead formats."""
    mixed_projects = [
        # Project with lead as dictionary with name
        {"key": "PROJ1", "lead": {"name": "user1", "displayName": "User One"}},
        # Project with lead as dictionary with displayName but no name
        {"key": "PROJ2", "lead": {"displayName": "User Two"}},
        # Project with lead as string
        {"key": "PROJ3", "lead": "user3"},
        # Project without lead
        {"key": "PROJ4"},
    ]

    # Mock the get_all_projects method
    with patch.object(projects_mixin, "get_all_projects", return_value=mixed_projects):
        result = projects_mixin.get_project_leads()
        assert result == {"PROJ1": "user1", "PROJ2": "User Two", "PROJ3": "user3"}
        projects_mixin.get_all_projects.assert_called_once()


def test_get_project_leads_exception(projects_mixin: ProjectsMixin):
    """Test get_project_leads method with exception."""
    # Mock the get_all_projects method to raise an exception
    with patch.object(
        projects_mixin, "get_all_projects", side_effect=Exception("Error")
    ):
        result = projects_mixin.get_project_leads()
        assert result == {}
        projects_mixin.get_all_projects.assert_called_once()


def test_get_user_accessible_projects(
    projects_mixin: ProjectsMixin, mock_projects: list[dict[str, Any]]
):
    """Test get_user_accessible_projects method."""
    # Mock the get_all_projects method
    with patch.object(projects_mixin, "get_all_projects", return_value=mock_projects):
        # Set up the browse permission responses
        browse_users_responses = [
            [{"name": "test_user"}],  # User has access to PROJ1
            [],  # User doesn't have access to PROJ2
        ]
        projects_mixin.jira.get_users_with_browse_permission_to_a_project.side_effect = browse_users_responses

        result = projects_mixin.get_user_accessible_projects("test_user")

        # Only PROJ1 should be in the result
        assert len(result) == 1
        assert result[0]["key"] == "PROJ1"

        # Check that get_users_with_browse_permission_to_a_project was called for both projects
        assert (
            projects_mixin.jira.get_users_with_browse_permission_to_a_project.call_count
            == 2
        )
        projects_mixin.jira.get_users_with_browse_permission_to_a_project.assert_has_calls(
            [
                call(username="test_user", project_key="PROJ1", limit=1),
                call(username="test_user", project_key="PROJ2", limit=1),
            ]
        )


def test_get_user_accessible_projects_with_permissions_exception(
    projects_mixin: ProjectsMixin, mock_projects: list[dict[str, Any]]
):
    """Test get_user_accessible_projects method with exception in permissions check."""
    # Mock the get_all_projects method
    with patch.object(projects_mixin, "get_all_projects", return_value=mock_projects):
        # First call succeeds, second call raises exception
        projects_mixin.jira.get_users_with_browse_permission_to_a_project.side_effect = [
            [{"name": "test_user"}],  # User has access to PROJ1
            Exception("Permission error"),  # Error checking PROJ2
        ]

        result = projects_mixin.get_user_accessible_projects("test_user")

        # Only PROJ1 should be in the result (PROJ2 was skipped due to error)
        assert len(result) == 1
        assert result[0]["key"] == "PROJ1"


def test_get_user_accessible_projects_exception(projects_mixin: ProjectsMixin):
    """Test get_user_accessible_projects method with main exception."""
    # Mock the get_all_projects method to raise an exception
    with patch.object(
        projects_mixin, "get_all_projects", side_effect=Exception("Error")
    ):
        result = projects_mixin.get_user_accessible_projects("test_user")
        assert result == []
        projects_mixin.get_all_projects.assert_called_once()
        projects_mixin.jira.get_users_with_browse_permission_to_a_project.assert_not_called()


def test_create_project_version_minimal(projects_mixin: ProjectsMixin) -> None:
    """Test create_project_version with only required fields."""
    mock_response = {"id": "201", "name": "v4.0"}
    with patch.object(
        projects_mixin, "create_version", return_value=mock_response
    ) as mock_create_version:
        result = projects_mixin.create_project_version(project_key="PROJ2", name="v4.0")
        assert result == mock_response
        mock_create_version.assert_called_once_with(
            project="PROJ2",
            name="v4.0",
            start_date=None,
            release_date=None,
            description=None,
        )


def test_create_project_version_all_fields(projects_mixin: ProjectsMixin) -> None:
    """Test create_project_version with all fields."""
    mock_response = {
        "id": "202",
        "name": "v5.0",
        "description": "Release 5.0",
        "startDate": "2025-08-01",
        "releaseDate": "2025-08-15",
    }
    with patch.object(
        projects_mixin, "create_version", return_value=mock_response
    ) as mock_create_version:
        result = projects_mixin.create_project_version(
            project_key="PROJ3",
            name="v5.0",
            start_date="2025-08-01",
            release_date="2025-08-15",
            description="Release 5.0",
        )
        assert result == mock_response
        mock_create_version.assert_called_once_with(
            project="PROJ3",
            name="v5.0",
            start_date="2025-08-01",
            release_date="2025-08-15",
            description="Release 5.0",
        )


def test_create_project_version_error(projects_mixin: ProjectsMixin) -> None:
    """Test create_project_version propagates errors."""
    with patch.object(
        projects_mixin, "create_version", side_effect=Exception("API failure")
    ):
        with pytest.raises(Exception):
            projects_mixin.create_project_version("PROJ4", "v6.0")


def test_search_projects(projects_mixin: ProjectsMixin, mock_projects: list[dict]):
    """Test search_projects returns matching projects from the picker endpoint."""
    projects_mixin.config.projects_filter = None
    projects_mixin.config.is_cloud = False
    projects_mixin.jira.get.return_value = {"projects": mock_projects}

    result = projects_mixin.search_projects("PROJ")
    assert result == mock_projects
    projects_mixin.jira.get.assert_called_once_with(
        "rest/api/2/projects/picker",
        params={"query": "PROJ", "maxResults": 20},
    )


def test_search_projects_cloud(
    projects_mixin: ProjectsMixin, mock_projects: list[dict]
):
    """Test search_projects uses Cloud project search when configured for Cloud."""
    projects_mixin.config.projects_filter = None
    projects_mixin.config.is_cloud = True
    projects_mixin.jira.get.return_value = {"values": mock_projects}

    result = projects_mixin.search_projects("PROJ")
    assert result == mock_projects
    projects_mixin.jira.get.assert_called_once_with(
        "rest/api/3/project/search",
        params={"query": "PROJ", "maxResults": 20},
    )


def test_search_projects_with_max_results(projects_mixin: ProjectsMixin):
    """Test search_projects passes max_results to the API."""
    projects_mixin.config.projects_filter = None
    projects_mixin.config.is_cloud = False
    projects_mixin.jira.get.return_value = {"projects": []}

    projects_mixin.search_projects("test", max_results=5)
    projects_mixin.jira.get.assert_called_once_with(
        "rest/api/2/projects/picker",
        params={"query": "test", "maxResults": 5},
    )


def test_search_projects_with_current_project_ids(
    projects_mixin: ProjectsMixin, mock_projects: list[dict]
):
    """Test search_projects passes currentProjectIds to the API."""
    projects_mixin.config.projects_filter = None
    projects_mixin.config.is_cloud = False
    projects_mixin.jira.get.return_value = {"projects": mock_projects}

    projects_mixin.search_projects("PROJ", current_project_ids=["10000", "10001"])
    projects_mixin.jira.get.assert_called_once_with(
        "rest/api/2/projects/picker",
        params={
            "query": "PROJ",
            "maxResults": 20,
            "currentProjectIds": "10000,10001",
        },
    )


def test_search_projects_cloud_with_current_project_ids(
    projects_mixin: ProjectsMixin, mock_projects: list[dict]
):
    """Test Cloud search_projects filters current_project_ids client-side."""
    projects_mixin.config.projects_filter = None
    projects_mixin.config.is_cloud = True
    projects_mixin.jira.get.return_value = {"values": mock_projects}

    result = projects_mixin.search_projects("PROJ", current_project_ids=["10000"])

    assert result == [mock_projects[1]]
    projects_mixin.jira.get.assert_called_once_with(
        "rest/api/3/project/search",
        params={"query": "PROJ", "maxResults": 20},
    )


def test_search_projects_with_projects_filter(
    projects_mixin: ProjectsMixin, mock_projects: list[dict]
):
    """Test search_projects respects JIRA_PROJECTS_FILTER config."""
    projects_mixin.config.is_cloud = False
    projects_mixin.jira.get.return_value = {"projects": mock_projects}
    projects_mixin.config.projects_filter = "PROJ1"

    result = projects_mixin.search_projects("PROJ")
    assert len(result) == 1
    assert result[0]["key"] == "PROJ1"


def test_search_projects_empty_results(projects_mixin: ProjectsMixin):
    """Test search_projects with no matching projects."""
    projects_mixin.config.projects_filter = None
    projects_mixin.config.is_cloud = False
    projects_mixin.jira.get.return_value = {"projects": []}

    result = projects_mixin.search_projects("nonexistent")
    assert result == []


def test_search_projects_exception(projects_mixin: ProjectsMixin):
    """Test search_projects returns empty list on API error."""
    projects_mixin.jira.get.side_effect = Exception("API error")

    result = projects_mixin.search_projects("PROJ")
    assert result == []


def test_search_projects_non_dict_response(projects_mixin: ProjectsMixin):
    """Test search_projects handles non-dict response gracefully."""
    projects_mixin.config.projects_filter = None
    projects_mixin.jira.get.return_value = "not a dict"

    result = projects_mixin.search_projects("PROJ")
    assert result == []


def test_update_project_version_single_field(projects_mixin: ProjectsMixin) -> None:
    """Test update_project_version forwards a single field change."""
    mock_response = {"id": "301", "name": "v4.0", "archived": False}
    with patch.object(
        projects_mixin, "update_version", return_value=mock_response
    ) as mock_update_version:
        result = projects_mixin.update_project_version(version_id="301", archived=False)
        assert result == mock_response
        mock_update_version.assert_called_once_with(
            version_id="301",
            name=None,
            description=None,
            start_date=None,
            release_date=None,
            archived=False,
            released=None,
        )


def test_update_project_version_all_fields(projects_mixin: ProjectsMixin) -> None:
    """Test update_project_version forwards every field when provided."""
    mock_response = {
        "id": "302",
        "name": "v5.1",
        "description": "Patched",
        "startDate": "2025-09-01",
        "releaseDate": "2025-09-15",
        "archived": True,
        "released": True,
    }
    with patch.object(
        projects_mixin, "update_version", return_value=mock_response
    ) as mock_update_version:
        result = projects_mixin.update_project_version(
            version_id="302",
            name="v5.1",
            description="Patched",
            start_date="2025-09-01",
            release_date="2025-09-15",
            archived=True,
            released=True,
        )
        assert result == mock_response
        mock_update_version.assert_called_once_with(
            version_id="302",
            name="v5.1",
            description="Patched",
            start_date="2025-09-01",
            release_date="2025-09-15",
            archived=True,
            released=True,
        )


def test_update_project_version_error(projects_mixin: ProjectsMixin) -> None:
    """Test update_project_version propagates errors from the client."""
    with patch.object(
        projects_mixin, "update_version", side_effect=Exception("API failure")
    ):
        with pytest.raises(Exception):
            projects_mixin.update_project_version("303", archived=True)


def test_get_project_issues_failure_does_not_report_a_total(
    projects_mixin: ProjectsMixin,
) -> None:
    """A failed search has no count, so it must not publish a zero."""
    projects_mixin.search_issues = MagicMock(side_effect=Exception("boom"))

    result = projects_mixin.get_project_issues("TEST")

    assert result.to_simplified_dict()["total_disponivel"] is False
