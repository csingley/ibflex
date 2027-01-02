# coding: utf-8
""" Unit tests for ibflex.parser module """

import datetime
import unittest
from io import BytesIO
from unittest.mock import Mock, call, patch

import requests

from ibflex import Types, client, parser

RESPONSE_SUCCESS = (
    '<FlexStatementResponse timestamp="28 August, 2012 10:37 AM EDT">'
    '<Status>Success</Status>'
    '<ReferenceCode>1234567890</ReferenceCode>'
    '<Url>https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement</Url>'
    '</FlexStatementResponse>'
)


RESPONSE_FAIL = (
    '<FlexStatementResponse timestamp="28 August, 2012 10:37 AM EDT">'
    '<Status>Fail</Status>'
    '<ErrorCode>1012</ErrorCode>'
    '<ErrorMessage>Token has expired.</ErrorMessage>'
    '</FlexStatementResponse>'
)


RESPONSE_BUSY = (
    '<FlexStatementResponse timestamp="28 August, 2012 10:37 AM EDT">'
    '<Status>Warn</Status>'
    '<ErrorCode>1019</ErrorCode>'
    '<ErrorMessage>Statement generation in progress. Please try again shortly.</ErrorMessage>'
    '</FlexStatementResponse>'
)


FLEX_QUERY_RESPONSE = (
    '<FlexQueryResponse queryName="Test" type="AZ">'
    '<FlexStatements count="1">'
    '<FlexStatement accountId="U666777" fromDate="20070101" toDate="20071231" period="Foo" whenGenerated="20100505 12:30:45" />'
    '</FlexStatements>'
    '</FlexQueryResponse>'
)


def mock_response(*args, **kwargs) -> object:
    class MockResponse:
        def __init__(self, content: str):
            self._content = content

        @property
        def content(self) -> bytes:
            return bytes(self._content, encoding="utf8")

    params = kwargs["params"]
    token = params["t"]
    query = params["q"]

    if token == "DEADBEEF" and query == "0987654321":
        return MockResponse(RESPONSE_SUCCESS)
    elif token == "DEADBEEF" and query == "1234567890":
        return MockResponse(FLEX_QUERY_RESPONSE)

    return MockResponse(RESPONSE_FAIL)


@patch("requests.get", side_effect=requests.exceptions.Timeout)
class SubmitRequestTestCase(unittest.TestCase):
    def test_submit_request_retry(self, mock_requests_get):
        with self.assertRaises(requests.exceptions.Timeout):
            client.submit_request(
                url=client.REQUEST_URL,
                token="DEADBEEF",
                query="0987654321",
            )

        self.assertEqual(
            mock_requests_get.call_args_list,
            [
                call(
                    client.REQUEST_URL,
                    params={"v": "3", "t": "DEADBEEF", "q": "0987654321"},
                    headers={"user-agent": "Java"},
                    timeout=5,
                ),
                call(
                    client.REQUEST_URL,
                    params={"v": "3", "t": "DEADBEEF", "q": "0987654321"},
                    headers={"user-agent": "Java"},
                    timeout=10,
                ),
                call(
                    client.REQUEST_URL,
                    params={"v": "3", "t": "DEADBEEF", "q": "0987654321"},
                    headers={"user-agent": "Java"},
                    timeout=15,
                ),
            ],
        )


class HttpErrorTestCase(unittest.TestCase):
    """HTTP error responses are falsy, but must not be requested again forever."""

    def http_error(self, content: str) -> requests.Response:
        response = requests.Response()
        response.status_code = 503
        response._content = content.encode()
        return response

    def http_ok(self, content: str) -> requests.Response:
        response = self.http_error(content)
        response.status_code = 200
        return response

    def test_submit_request_returns_http_error(self):
        response = self.http_error("<html>Service Unavailable</html>")
        with patch("requests.get", side_effect=[response]) as mock_get:
            output = client.submit_request(
                url=client.REQUEST_URL,
                token="DEADBEEF",
                query="0987654321",
            )
        self.assertIs(output, response)
        mock_get.assert_called_once()

    def test_download_raises_bad_response(self):
        response = self.http_error("<html>Service Unavailable</html>")
        with patch("requests.get", side_effect=[response]):
            with self.assertRaises(client.BadResponseError) as cm:
                client.download(token="DEADBEEF", query_id="0987654321")
        self.assertIs(cm.exception.response, response)

    def test_download_reports_flex_error_code(self):
        response = self.http_error(RESPONSE_FAIL)
        with patch("requests.get", side_effect=[response]):
            with self.assertRaises(client.ResponseCodeError) as cm:
                client.download(token="DEADBEEF", query_id="0987654321")
        self.assertEqual(cm.exception.code, "1012")

    def test_download_polls_again_after_busy_http_error(self):
        responses = [
            self.http_ok(RESPONSE_SUCCESS),
            self.http_error(RESPONSE_BUSY),
            self.http_ok(FLEX_QUERY_RESPONSE),
        ]
        with patch("requests.get", side_effect=responses) as mock_get:
            with patch("time.sleep") as mock_sleep:
                output = client.download(
                    token="DEADBEEF", query_id="0987654321", max_tries=2
                )
        self.assertEqual(output, FLEX_QUERY_RESPONSE.encode())
        #  No delay before the first poll, 5 seconds before the second.
        self.assertEqual(mock_sleep.call_args_list, [call(0), call(5)])
        self.assertEqual(
            [c.args[0] for c in mock_get.call_args_list],
            [client.REQUEST_URL, client.STMT_URL, client.STMT_URL],
        )

    def test_download_stops_after_one_busy_poll(self):
        responses = [
            self.http_ok(RESPONSE_SUCCESS),
            self.http_error(RESPONSE_BUSY),
        ]
        with patch("requests.get", side_effect=responses) as mock_get:
            with patch("time.sleep") as mock_sleep:
                with self.assertRaises(client.StatementGenerationTimeout):
                    client.download("DEADBEEF", "0987654321", max_tries=1)
        self.assertEqual(mock_get.call_count, 2)  # Request and one poll
        mock_sleep.assert_called_once_with(0)

    def test_download_raises_bad_response_while_polling(self):
        response = self.http_error("<html>Service Unavailable</html>")
        responses = [self.http_ok(RESPONSE_SUCCESS), response]
        with patch("requests.get", side_effect=responses) as mock_get:
            with self.assertRaises(client.BadResponseError) as cm:
                client.download(token="DEADBEEF", query_id="0987654321")
        self.assertIs(cm.exception.response, response)
        #  One SendRequest, one poll.
        self.assertEqual(mock_get.call_count, 2)


@patch("requests.get", side_effect=mock_response)
class RequestStatementTestCase(unittest.TestCase):
    def test_request_statement(self, mock_requests_get):
        #  `url` arg defaults to client.REQUEST_URL
        output = client.request_statement(
            token="DEADBEEF",
            query_id="0987654321",
        )

        mock_requests_get.assert_called_once_with(
            client.REQUEST_URL,
            params={"v": "3", "t": "DEADBEEF", "q": "0987654321"},
            headers={"user-agent": "Java"},
            timeout=5,
        )

        self.assertIsInstance(output, client.StatementAccess)
        self.assertEqual(
            output.timestamp,
            datetime.datetime(2012, 8, 28, 10, 37, tzinfo=datetime.timezone(
                datetime.timedelta(hours=-4)))
        )
        self.assertEqual(output.ReferenceCode, "1234567890")
        self.assertEqual(output.Url, client.STMT_URL)


class ParseStmtResponseTestCase(unittest.TestCase):
    def test_lowercase_url_element(self):
        response = Mock()
        response.content = RESPONSE_SUCCESS.replace("Url>", "url>").encode()
        output = client.parse_stmt_response(response)
        self.assertIsInstance(output, client.StatementAccess)
        self.assertEqual(output.Url, client.STMT_URL)


class CheckStatementResponseTestCase(unittest.TestCase):
    def _response(self, content: bytes) -> requests.Response:
        response = requests.Response()
        response.status_code = 200
        response._content = content
        return response

    def test_accepts_xml_declaration_and_bom(self):
        for prefix in (
            b"",
            b'<?xml version="1.0" encoding="UTF-8"?>\n',
            b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\n',
        ):
            with self.subTest(prefix=prefix):
                resp = self._response(prefix + FLEX_QUERY_RESPONSE.encode())
                self.assertIs(client.check_statement_response(resp), True)

    def test_accepts_empty_self_closing_root(self):
        resp = self._response(b"<FlexQueryResponse/>")
        self.assertIs(client.check_statement_response(resp), True)

    def test_error_message_mentioning_flex_query_response_raises(self):
        body = RESPONSE_FAIL.replace(
            "Token has expired.", "Could not build FlexQueryResponse."
        )
        with self.assertRaises(client.ResponseCodeError) as cm:
            client.check_statement_response(self._response(body.encode()))
        self.assertEqual(cm.exception.code, "1012")

    def test_non_xml_mentioning_flex_query_response_raises_bad_response(self):
        for body in (
            b"<html>502: FlexQueryResponse failed</html>",
            b"<FlexQueryResponseError/>",
        ):
            with self.subTest(body=body):
                with self.assertRaises(client.BadResponseError):
                    client.check_statement_response(self._response(body))


@patch("requests.get", side_effect=mock_response)
class DownloadTestCase(unittest.TestCase):
    def test_request_statement(self, mock_requests_get: Mock):
        output = client.download(
            token="DEADBEEF",
            query_id="0987654321",
        )
        self.assertIsInstance(output, bytes)

        self.assertEqual(
            mock_requests_get.call_args_list,
            [
                call(
                    client.REQUEST_URL,
                    params={"v": "3", "t": "DEADBEEF", "q": "0987654321"},
                    headers={"user-agent": "Java"},
                    timeout=5,
                ),
                call(
                    client.STMT_URL,
                    params={"v": "3", "t": "DEADBEEF", "q": "1234567890"},
                    headers={"user-agent": "Java"},
                    timeout=5,
                ),
            ],
        )

        response = parser.parse(BytesIO(output))
        self.assertIsInstance(response, Types.FlexQueryResponse)


@patch("requests.get", side_effect=mock_response)
class DateRangeOverrideTestCase(unittest.TestCase):
    def test_period_override_sent_on_send_request_only(self, mock_requests_get):
        #  `period` is forwarded to SendRequest as `p`, but the GetStatement
        #  poll must NOT carry it.
        output = client.download(
            token="DEADBEEF",
            query_id="0987654321",
            period=90,
        )
        self.assertIsInstance(output, bytes)

        self.assertEqual(
            mock_requests_get.call_args_list,
            [
                call(
                    client.REQUEST_URL,
                    params={
                        "v": "3", "t": "DEADBEEF", "q": "0987654321", "p": "90",
                    },
                    headers={"user-agent": "Java"},
                    timeout=5,
                ),
                call(
                    client.STMT_URL,
                    params={"v": "3", "t": "DEADBEEF", "q": "1234567890"},
                    headers={"user-agent": "Java"},
                    timeout=5,
                ),
            ],
        )

    def test_from_to_date_override(self, mock_requests_get):
        client.request_statement(
            token="DEADBEEF",
            query_id="0987654321",
            fd="20260101",
            td="20260331",
        )

        mock_requests_get.assert_called_once_with(
            client.REQUEST_URL,
            params={
                "v": "3", "t": "DEADBEEF", "q": "0987654321",
                "fd": "20260101", "td": "20260331",
            },
            headers={"user-agent": "Java"},
            timeout=5,
        )

    def test_period_and_dates_are_mutually_exclusive(self, mock_requests_get):
        with self.assertRaises(ValueError):
            client.download(
                token="DEADBEEF",
                query_id="0987654321",
                period=90,
                fd="20260101",
                td="20260131",
            )
        mock_requests_get.assert_not_called()

    def test_fd_and_td_must_be_given_together(self, mock_requests_get):
        for kwargs in ({"fd": "20260101"}, {"td": "20260131"}):
            with self.assertRaises(ValueError):
                client.download(
                    token="DEADBEEF", query_id="0987654321", **kwargs
                )
        mock_requests_get.assert_not_called()

    def test_no_override_leaves_params_unchanged(self, mock_requests_get):
        client.request_statement(token="DEADBEEF", query_id="0987654321")

        mock_requests_get.assert_called_once_with(
            client.REQUEST_URL,
            params={"v": "3", "t": "DEADBEEF", "q": "0987654321"},
            headers={"user-agent": "Java"},
            timeout=5,
        )


if __name__ == '__main__':
    unittest.main(verbosity=3)
