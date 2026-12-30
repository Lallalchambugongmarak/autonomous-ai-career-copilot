from unittest.mock import MagicMock, patch

import requests

from research.source_retriever import retrieve_source


def make_response(
    status_code=200,
    content_type="text/html; charset=utf-8",
    chunks=None,
    headers=None,
):
    response = MagicMock()
    response.status_code = status_code
    response.headers = {
        "Content-Type": content_type,
        **(headers or {}),
    }
    response.iter_content.return_value = (
        chunks if chunks is not None else [b"<html><title>Example</title>"
                                           b"<body>Hello research</body></html>"]
    )
    response.__enter__.return_value = response
    return response


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_successful_html_retrieval(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]
    session = mock_session_class.return_value
    session.get.return_value = make_response()

    result = retrieve_source("https://example.com")

    assert result.retrieval_status == "retrieved"
    assert result.title == "Example"
    assert "Hello research" in result.content
    assert result.final_url == "https://example.com"
    assert result.independently_verified is False


@patch("research.source_retriever.requests.Session")
def test_rejects_non_http_scheme(mock_session_class):
    result = retrieve_source("file:///etc/passwd")

    assert result.retrieval_status == "blocked_url"
    assert result.independently_verified is False
    mock_session_class.assert_not_called()


@patch("research.source_retriever.requests.Session")
def test_rejects_localhost(mock_session_class):
    result = retrieve_source("http://localhost/admin")

    assert result.retrieval_status == "blocked_url"
    mock_session_class.assert_not_called()


@patch("research.source_retriever.requests.Session")
def test_rejects_private_ip(mock_session_class):
    result = retrieve_source("http://127.0.0.1/admin")

    assert result.retrieval_status == "blocked_url"
    mock_session_class.assert_not_called()


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_rejects_dns_resolving_to_private_ip(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("10.0.0.5", 443))
    ]

    result = retrieve_source("https://internal.example")

    assert result.retrieval_status == "blocked_url"
    mock_session_class.return_value.get.assert_not_called()


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_rejects_unsupported_content_type(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]
    mock_session_class.return_value.get.return_value = make_response(
        content_type="application/pdf"
    )

    result = retrieve_source("https://example.com/document.pdf")

    assert result.retrieval_status == "unsupported_content_type"
    assert result.content == ""


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_handles_http_error(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]
    mock_session_class.return_value.get.return_value = make_response(
        status_code=503
    )

    result = retrieve_source("https://example.com")

    assert result.retrieval_status == "http_error"
    assert "503" in result.error


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_enforces_response_size_limit(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]
    mock_session_class.return_value.get.return_value = make_response(
        chunks=[b"x" * 100]
    )

    result = retrieve_source("https://example.com", max_bytes=50)

    assert result.retrieval_status == "response_too_large"
    assert result.content == ""


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_follows_validated_redirect(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]
    session = mock_session_class.return_value
    redirect = make_response(status_code=302, headers={
        "Location": "https://example.com/final"
    })
    final = make_response()
    session.get.side_effect = [redirect, final]

    result = retrieve_source("https://example.com/start")

    assert result.retrieval_status == "retrieved"
    assert result.final_url == "https://example.com/final"
    assert session.get.call_count == 2


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_handles_network_timeout(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]
    mock_session_class.return_value.get.side_effect = requests.Timeout()

    result = retrieve_source("https://example.com")

    assert result.retrieval_status == "timeout"
    assert result.independently_verified is False


def test_empty_url_is_rejected():
    result = retrieve_source("")

    assert result.retrieval_status == "invalid_input"
    assert result.independently_verified is False
@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_blocks_redirect_to_localhost(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]

    session = mock_session_class.return_value
    session.get.return_value = make_response(
        status_code=302,
        headers={"Location": "http://localhost/admin"},
    )

    result = retrieve_source("https://example.com/start")

    assert result.retrieval_status == "blocked_url"
    assert session.get.call_count == 1


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_blocks_redirect_to_private_ip(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]

    session = mock_session_class.return_value
    session.get.return_value = make_response(
        status_code=302,
        headers={"Location": "http://192.168.1.10/admin"},
    )

    result = retrieve_source("https://example.com/start")

    assert result.retrieval_status == "blocked_url"
    assert session.get.call_count == 1


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_enforces_redirect_limit(mock_session_class, mock_dns):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]

    session = mock_session_class.return_value
    session.get.return_value = make_response(
        status_code=302,
        headers={"Location": "https://example.com/next"},
    )

    result = retrieve_source(
        "https://example.com/start",
        max_redirects=1,
    )

    assert result.retrieval_status == "redirect_limit"
    assert session.get.call_count == 2


@patch("research.source_retriever.requests.Session")
def test_rejects_url_with_credentials(mock_session_class):
    result = retrieve_source("https://user:password@example.com/")

    assert result.retrieval_status == "blocked_url"
    mock_session_class.assert_not_called()


def test_rejects_zero_response_size_limit():
    result = retrieve_source("https://example.com", max_bytes=0)
    assert result.retrieval_status == "invalid_input"


def test_rejects_negative_response_size_limit():
    result = retrieve_source("https://example.com", max_bytes=-1)
    assert result.retrieval_status == "invalid_input"


def test_rejects_non_integer_response_size_limit():
    result = retrieve_source("https://example.com", max_bytes=10.5)
    assert result.retrieval_status == "invalid_input"


def test_rejects_boolean_response_size_limit():
    result = retrieve_source("https://example.com", max_bytes=True)
    assert result.retrieval_status == "invalid_input"


def test_rejects_negative_redirect_limit():
    result = retrieve_source("https://example.com", max_redirects=-1)
    assert result.retrieval_status == "invalid_input"


def test_rejects_non_integer_redirect_limit():
    result = retrieve_source("https://example.com", max_redirects=1.5)
    assert result.retrieval_status == "invalid_input"


def test_rejects_boolean_redirect_limit():
    result = retrieve_source("https://example.com", max_redirects=True)
    assert result.retrieval_status == "invalid_input"


def test_rejects_zero_timeout():
    result = retrieve_source("https://example.com", timeout=(0, 15))
    assert result.retrieval_status == "invalid_input"


def test_rejects_malformed_timeout():
    result = retrieve_source("https://example.com", timeout=(5,))
    assert result.retrieval_status == "invalid_input"


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_rejects_mixed_public_and_private_dns_results(
    mock_session_class, mock_dns
):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443)),
        (None, None, None, None, ("10.0.0.5", 443)),
    ]

    result = retrieve_source("https://mixed.example")

    assert result.retrieval_status == "blocked_url"
    mock_session_class.assert_not_called()


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_session_disables_environment_inheritance(
    mock_session_class, mock_dns
):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]
    mock_session_class.return_value.get.return_value = make_response()

    result = retrieve_source("https://example.com")

    assert result.retrieval_status == "retrieved"
    assert mock_session_class.return_value.trust_env is False


@patch("research.source_retriever.socket.getaddrinfo")
@patch("research.source_retriever.requests.Session")
def test_session_keeps_tls_verification_enabled(
    mock_session_class, mock_dns
):
    mock_dns.return_value = [
        (None, None, None, None, ("93.184.216.34", 443))
    ]
    mock_session_class.return_value.get.return_value = make_response()

    result = retrieve_source("https://example.com")

    assert result.retrieval_status == "retrieved"
    assert mock_session_class.return_value.verify is True
