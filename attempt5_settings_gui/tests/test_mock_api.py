from __future__ import annotations

import unittest

from seal_reports_bulk import MockSealReportClient


class MockSealReportApiTests(unittest.TestCase):
    def test_successful_connection_and_dynamic_reports(self) -> None:
        client = MockSealReportClient()
        self.assertTrue(client.test_connection())
        reports = client.get_reports()
        self.assertEqual(len(reports), 2)
        self.assertNotEqual(reports[0].parameters, reports[1].parameters)

    def test_failed_authentication(self) -> None:
        client = MockSealReportClient("failed_auth")
        self.assertFalse(client.authenticate())
        self.assertFalse(client.test_connection())

    def test_expired_session_handling(self) -> None:
        client = MockSealReportClient("expired_session")
        with self.assertRaises(RuntimeError):
            client.get_reports()

    def test_parameter_values_are_dynamic(self) -> None:
        client = MockSealReportClient()
        values = client.get_parameter_values("report-1", "Customer")
        self.assertEqual(values, ["Customer A", "Customer B", "Customer C"])

    def test_generate_report_returns_file_bytes(self) -> None:
        client = MockSealReportClient()
        content = client.generate_report("report-1", {"Customer": "Customer A"}, "PDF")
        self.assertGreater(len(content), 0)
        self.assertEqual(len(client.generate_calls), 1)

    def test_empty_report_response_mode(self) -> None:
        client = MockSealReportClient("empty_file")
        content = client.generate_report("report-1", {"Customer": "Customer A"}, "PDF")
        self.assertEqual(content, b"")

    def test_generation_failed_mode(self) -> None:
        client = MockSealReportClient("generation_failed")
        with self.assertRaises(RuntimeError):
            client.generate_report("report-1", {"Customer": "Customer A"}, "PDF")


if __name__ == "__main__":
    unittest.main()
