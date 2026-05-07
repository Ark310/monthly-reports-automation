from __future__ import annotations

import unittest
import uuid
from datetime import datetime
from pathlib import Path

from seal_reports_api_settings_gui import control_kind_for_parameter
from seal_reports_bulk import (
    DynamicReportLoader,
    MockSealReportClient,
    ParameterMetadata,
    ReportConfig,
    build_generation_queue,
)


class TrackingClient(MockSealReportClient):
    def __init__(self) -> None:
        super().__init__()
        self.test_connection_called = False
        self.get_reports_called = False
        self.get_parameters_called_with = []
        self.get_values_called_with = []

    def test_connection(self) -> bool:
        self.test_connection_called = True
        return super().test_connection()

    def get_reports(self):
        self.get_reports_called = True
        return super().get_reports()

    def get_report_parameters(self, report_id: str):
        self.get_parameters_called_with.append(report_id)
        return super().get_report_parameters(report_id)

    def get_parameter_values(self, report_id: str, parameter_name: str):
        self.get_values_called_with.append((report_id, parameter_name))
        return super().get_parameter_values(report_id, parameter_name)


class ValuesFailClient(MockSealReportClient):
    def get_parameter_values(self, report_id: str, parameter_name: str):
        raise RuntimeError(f"values failed for {parameter_name}")


class EmptyReportsClient(MockSealReportClient):
    def get_reports(self):
        self._require_authenticated()
        return []


class DynamicLoadingTests(unittest.TestCase):
    def test_connect_calls_shared_connection_logic_and_loads_reports(self) -> None:
        client = TrackingClient()
        loader = DynamicReportLoader(client, source="mock")
        result = loader.connect_and_load_reports()

        self.assertTrue(client.test_connection_called)
        self.assertTrue(client.get_reports_called)
        self.assertEqual(result.source, "mock")
        self.assertEqual(len(result.reports), 2)

    def test_selected_report_loads_parameters_and_dynamic_values(self) -> None:
        client = TrackingClient()
        loader = DynamicReportLoader(client, source="mock")
        report = loader.connect_and_load_reports().reports[0]
        result = loader.load_parameters_with_values(report)

        self.assertIn(report.id, client.get_parameters_called_with)
        self.assertIn((report.id, "Customer"), client.get_values_called_with)
        customer = next(parameter for parameter in result.parameters if parameter.parameter_name == "Customer")
        self.assertEqual(customer.allowed_values, ["Customer A", "Customer B", "Customer C"])

    def test_value_loading_errors_are_returned_without_crashing(self) -> None:
        client = ValuesFailClient()
        loader = DynamicReportLoader(client, source="mock")
        report = loader.connect_and_load_reports().reports[0]
        result = loader.load_parameters_with_values(report)

        self.assertIn("Customer", result.value_errors)
        customer = next(parameter for parameter in result.parameters if parameter.parameter_name == "Customer")
        self.assertEqual(customer.allowed_values, ["Customer A", "Customer B", "Customer C"])

    def test_empty_report_list_is_error_without_fallback(self) -> None:
        client = EmptyReportsClient()
        loader = DynamicReportLoader(client, source="real", allow_fallback=False)

        with self.assertRaises(RuntimeError):
            loader.connect_and_load_reports()

    def test_empty_report_list_can_use_clearly_marked_fallback(self) -> None:
        fallback = [ReportConfig(id="fallback", name="Fallback Report")]
        client = EmptyReportsClient()
        loader = DynamicReportLoader(client, fallback_reports=fallback, allow_fallback=True, source="mock")
        result = loader.connect_and_load_reports()

        self.assertEqual(result.source, "fallback")
        self.assertEqual(result.reports[0].id, "fallback")

    def test_control_kind_is_metadata_driven(self) -> None:
        self.assertEqual(
            control_kind_for_parameter(
                ParameterMetadata("Customer", "Customer", control_type="dropdown", allowed_values=["A"])
            ),
            "select",
        )
        self.assertEqual(
            control_kind_for_parameter(
                ParameterMetadata("Status", "Status", control_type="checkbox_list", supports_multiple_values=True)
            ),
            "multi",
        )
        self.assertEqual(control_kind_for_parameter(ParameterMetadata("Year", "Year", data_type="number")), "number")
        self.assertEqual(control_kind_for_parameter(ParameterMetadata("RunDate", "Run Date", data_type="date")), "date")
        self.assertEqual(
            control_kind_for_parameter(ParameterMetadata("Include", "Include", data_type="boolean")),
            "bool",
        )

    def test_queue_uses_dynamically_loaded_values(self) -> None:
        client = MockSealReportClient()
        loader = DynamicReportLoader(client, source="mock")
        report = loader.connect_and_load_reports().reports[0]
        report.parameters = loader.load_parameters_with_values(report).parameters
        customer = next(parameter for parameter in report.parameters if parameter.parameter_name == "Customer")

        folder = Path.cwd() / ".test_tmp" / f"dynamic_{uuid.uuid4().hex}"
        folder.mkdir(parents=True, exist_ok=True)
        queue, errors = build_generation_queue(
            report,
            {
                "Customer": customer.allowed_values[:2],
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
        self.assertEqual(len(queue), 2)
        self.assertEqual([item.filters["Customer"] for item in queue], ["Customer A", "Customer B"])


if __name__ == "__main__":
    unittest.main()
