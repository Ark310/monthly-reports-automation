from __future__ import annotations

import unittest

from seal_reports_bulk import SealReportRealClient


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text="", headers=None, content=b"") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.headers = headers or {}
        self.content = content or text.encode("utf-8")
        self.ok = 200 <= status_code < 300

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    def raise_for_status(self) -> None:
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self) -> None:
        self.request_calls = []
        self.post_calls = []

    def request(self, method, url, **kwargs):
        self.request_calls.append((method, url, kwargs))
        return FakeResponse(
            200,
            payload=ValueError("Expecting value"),
            text="\n<html>not json</html>",
            headers={"Content-Type": "text/html"},
        )

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        if url.endswith("SWIGetVersions"):
            return FakeResponse(404, payload={"error": "not found"}, text="not found")
        if url.endswith("/demo/SWIGetVersions"):
            return FakeResponse(200, payload={"version": "mock"}, text='{"version": "mock"}')
        if url.endswith("/SWILogin") and not url.endswith("/demo/SWILogin"):
            return FakeResponse(404, payload={"error": "not found"}, text="not found")
        if url.endswith("/demo/SWILogin"):
            return FakeResponse(200, payload={"sessionId": "abc"}, text='{"sessionId": "abc"}')
        if url.endswith("/SWISearch") and not url.endswith("/demo/SWISearch"):
            return FakeResponse(404, payload={"error": "not found"}, text="not found")
        if url.endswith("/demo/SWISearch"):
            return FakeResponse(
                200,
                payload={"files": [{"name": "Dynamic Report", "path": "\\Dynamic Report.srex", "isReport": True}]},
                text="{}",
            )
        raise AssertionError(f"Unexpected POST URL: {url}")


class GenerateFakeSession:
    def __init__(self) -> None:
        self.post_calls = []

    def request(self, method, url, **kwargs):
        return FakeResponse(
            200,
            payload=ValueError("Expecting value"),
            text="\n<html>not a report file</html>",
            headers={"Content-Type": "text/html"},
        )

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        if url.endswith("/demo/SWILogin"):
            return FakeResponse(200, payload={"sessionId": "abc"}, text='{"sessionId": "abc"}')
        if url.endswith("/demo/SWExecuteReportToResult"):
            data = kwargs["data"]
            if data["format"] != "PDF":
                raise AssertionError(f"Expected PDF format, got {data['format']}")
            if data["r0_name"] != "Customer":
                raise AssertionError("Expected restriction indexes to start at r0")
            return FakeResponse(
                200,
                payload=None,
                text="",
                headers={"Content-Type": "application/force-download"},
                content=b"%PDF-1.7\nfake pdf",
            )
        return FakeResponse(404, payload={"error": "not found"}, text="not found")


class RealClientFallbackTests(unittest.TestCase):
    def test_non_json_reports_endpoint_falls_back_to_swi_reports(self) -> None:
        client = SealReportRealClient(
            base_url="https://sealreport.org",
            headers={},
            auth=None,
            timeout_seconds=5,
            verify_ssl=False,
        )
        fake_session = FakeSession()
        client.session = fake_session

        reports = client.get_reports()

        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].name, "Dynamic Report")
        self.assertTrue(any(url.endswith("/demo/SWILogin") for url, _kwargs in fake_session.post_calls))
        self.assertTrue(any(url.endswith("/demo/SWISearch") for url, _kwargs in fake_session.post_calls))

    def test_non_json_error_message_includes_content_preview(self) -> None:
        client = SealReportRealClient(
            base_url="https://sealreport.org",
            headers={},
            auth=None,
            timeout_seconds=5,
            verify_ssl=False,
        )
        response = FakeResponse(
            200,
            payload=ValueError("Expecting value"),
            text="\n<html>login</html>",
            headers={"Content-Type": "text/html"},
        )

        with self.assertRaisesRegex(RuntimeError, "did not return JSON"):
            client._json_response(response, "/api/reports")

    def test_swi_generation_preserves_pdf_format_and_restriction_indexes(self) -> None:
        client = SealReportRealClient(
            base_url="https://sealreport.org",
            headers={},
            auth=None,
            timeout_seconds=5,
            verify_ssl=False,
        )
        fake_session = GenerateFakeSession()
        client.session = fake_session

        content = client.generate_report("\\Overview - Sales.srex", {"Customer": "ALFKI"}, "PDF")

        self.assertTrue(content.startswith(b"%PDF"))
        execute_calls = [call for call in fake_session.post_calls if call[0].endswith("SWExecuteReportToResult")]
        self.assertEqual(execute_calls[0][1]["data"]["format"], "PDF")
        self.assertEqual(execute_calls[0][1]["data"]["r0_value_1"], "ALFKI")


if __name__ == "__main__":
    unittest.main()
