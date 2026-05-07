from __future__ import annotations

import unittest
import uuid
from datetime import datetime
from pathlib import Path

from seal_reports_bulk import (
    BulkReportGenerator,
    MockSealReportClient,
    build_generation_queue,
    default_report_configs,
    render_filename,
    sanitize_filename,
)


def make_test_folder(name: str) -> Path:
    folder = Path.cwd() / ".test_tmp" / f"{name}_{uuid.uuid4().hex}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


class BulkGenerationQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report = default_report_configs()[0]
        self.date = datetime(2026, 5, 7)

    def test_one_selected_value_creates_one_queue_item(self) -> None:
        folder = make_test_folder("one_value")
        queue, errors = build_generation_queue(
            self.report,
            {"Customer": ["Customer A"], "StartDate": "2026-01-01", "EndDate": "2026-01-31"},
            "One file per selected value",
            "Customer",
            folder,
            "PDF",
            "{reportName}_{filterName}_{filterValue}_{date}",
            self.date,
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0].filters["Customer"], "Customer A")

    def test_three_selected_values_create_three_queue_items(self) -> None:
        folder = make_test_folder("three_values")
        queue, errors = build_generation_queue(
            self.report,
            {
                "Customer": ["Customer A", "Customer B", "Customer C"],
                "StartDate": "2026-01-01",
                "EndDate": "2026-01-31",
            },
            "One file per selected value",
            "Customer",
            folder,
            "PDF",
            "{reportName}_{filterName}_{filterValue}_{date}",
            self.date,
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(queue), 3)
        self.assertEqual([item.filters["Customer"] for item in queue], ["Customer A", "Customer B", "Customer C"])

    def test_combination_mode_creates_cartesian_product(self) -> None:
        folder = make_test_folder("combination")
        queue, errors = build_generation_queue(
            self.report,
            {
                "Customer": ["A", "B", "C"],
                "Region": ["North", "South"],
                "StartDate": "2026-01-01",
                "EndDate": "2026-01-31",
            },
            "One file per combination",
            "Customer",
            folder,
            "PDF",
            "{reportName}_{filterSummary}_{date}",
            self.date,
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(queue), 6)
        self.assertTrue(all("Customer" in item.filters and "Region" in item.filters for item in queue))

    def test_required_filters_cannot_be_empty(self) -> None:
        folder = make_test_folder("required")
        queue, errors = build_generation_queue(
            self.report,
            {"Customer": [], "StartDate": "", "EndDate": ""},
            "One file per selected value",
            "Customer",
            folder,
            "PDF",
            "{reportName}_{filterSummary}_{date}",
            self.date,
        )
        self.assertEqual(queue, [])
        self.assertTrue(any("Customer" in error for error in errors))

    def test_filename_sanitization_and_suffixes(self) -> None:
        unsafe = 'Report:Name/Customer*A?'
        self.assertEqual(sanitize_filename(unsafe), "Report_Name_Customer_A")
        filename = render_filename(
            "{reportName}_{filterName}_{filterValue}_{date}",
            "Report:Name",
            {"Customer": "A/B"},
            "PDF",
            self.date,
        )
        self.assertEqual(filename, "Report_Name_Customer_A_B_20260507.pdf")


class BulkFileGenerationTests(unittest.TestCase):
    def test_bulk_generation_creates_separate_files_and_calls(self) -> None:
        report = default_report_configs()[0]
        folder = make_test_folder("generate_three")
        queue, errors = build_generation_queue(
            report,
            {
                "Customer": ["Customer A", "Customer B", "Customer C"],
                "StartDate": "2026-01-01",
                "EndDate": "2026-01-31",
            },
            "One file per selected value",
            "Customer",
            folder,
            "PDF",
            "{reportName}_{filterName}_{filterValue}_{date}",
            datetime(2026, 5, 7),
        )
        self.assertEqual(errors, [])
        client = MockSealReportClient()
        generator = BulkReportGenerator(client, rate_limit_seconds=0)
        result = generator.generate(queue)

        self.assertEqual(len(client.generate_calls), 3)
        self.assertEqual([call["filters"]["Customer"] for call in client.generate_calls], ["Customer A", "Customer B", "Customer C"])
        self.assertTrue(all(Path(item.generated_file_path).exists() for item in result))
        self.assertTrue(all(Path(item.generated_file_path).stat().st_size > 0 for item in result))

    def test_combination_generation_makes_six_individual_calls(self) -> None:
        report = default_report_configs()[0]
        folder = make_test_folder("generate_combination")
        queue, errors = build_generation_queue(
            report,
            {
                "Customer": ["A", "B", "C"],
                "Region": ["North", "South"],
                "StartDate": "2026-01-01",
                "EndDate": "2026-01-31",
            },
            "One file per combination",
            "Customer",
            folder,
            "PDF",
            "{reportName}_{filterSummary}_{date}",
            datetime(2026, 5, 7),
        )
        self.assertEqual(errors, [])
        client = MockSealReportClient()
        generator = BulkReportGenerator(client, rate_limit_seconds=0)
        generator.generate(queue)

        self.assertEqual(len(client.generate_calls), 6)
        self.assertTrue(all(isinstance(call["filters"]["Customer"], str) for call in client.generate_calls))
        self.assertTrue(all(isinstance(call["filters"]["Region"], str) for call in client.generate_calls))


if __name__ == "__main__":
    unittest.main()
