from __future__ import annotations

import itertools
import codecs
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Tuple

try:
    import requests
except ImportError:
    requests = None


LOGGER = logging.getLogger("seal_reports.bulk")
HISTORY_FILE = Path.home() / ".seal_reports_generation_history.json"
DEFAULT_OUTPUT_FOLDER = Path.home() / "SealReportOutput"
LARGE_QUEUE_WARNING_THRESHOLD = 50

FORMAT_EXTENSIONS = {
    "PDF": ".pdf",
    "Excel": ".xlsx",
    "CSV": ".csv",
    "HTML": ".html",
}


@dataclass
class ParameterMetadata:
    parameter_name: str
    display_name: str
    data_type: str = "text"
    control_type: str = "text"
    allowed_values: List[str] = field(default_factory=list)
    default_value: Any = ""
    required: bool = False
    supports_multiple_values: bool = False


@dataclass
class ReportConfig:
    id: str
    name: str
    report_path: str = ""
    output_formats: List[str] = field(default_factory=lambda: ["PDF", "Excel", "CSV", "HTML"])
    parameters: List[ParameterMetadata] = field(default_factory=list)
    default_output_format: str = "PDF"
    default_filename_pattern: str = "{reportName}_{filterSummary}_{date}"
    metadata_endpoint: str = ""
    values_endpoint_template: str = ""
    generation_endpoint: str = ""


@dataclass
class GenerationQueueItem:
    id: str
    report_id: str
    report_name: str
    filters: Dict[str, Any]
    output_format: str
    output_filename: str
    output_path: str
    status: str = "pending"
    error_message: str = ""
    generated_file_path: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    completed_at: str = ""


@dataclass
class GenerationHistoryRun:
    id: str
    created_at: str
    report_name: str
    requested_count: int
    succeeded_count: int
    failed_count: int
    output_folder: str
    status: str
    items: List[GenerationQueueItem] = field(default_factory=list)


class SealReportClientProtocol(Protocol):
    def authenticate(self) -> bool:
        ...

    def test_connection(self) -> bool:
        ...

    def get_reports(self) -> List[ReportConfig]:
        ...

    def get_report_parameters(self, report_id: str) -> List[ParameterMetadata]:
        ...

    def get_parameter_values(self, report_id: str, parameter_name: str) -> List[str]:
        ...

    def generate_report(self, report_id: str, filters: Dict[str, Any], output_format: str) -> bytes:
        ...


def parameter_has_selectable_values(parameter: ParameterMetadata) -> bool:
    control_type = parameter.control_type.lower()
    return parameter.supports_multiple_values or control_type in {
        "dropdown",
        "select",
        "multi-select",
        "multiselect",
        "checkbox_list",
        "checkbox-list",
        "list",
    }


def normalize_api_value(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("value") or value.get("id") or value.get("name") or value.get("displayName") or value)
    return str(value)


@dataclass
class DynamicLoadResult:
    reports: List[ReportConfig] = field(default_factory=list)
    parameters: List[ParameterMetadata] = field(default_factory=list)
    value_errors: Dict[str, str] = field(default_factory=dict)
    source: str = "real"


class DynamicReportLoader:
    def __init__(
        self,
        client: SealReportClientProtocol,
        fallback_reports: Optional[List[ReportConfig]] = None,
        allow_fallback: bool = False,
        source: str = "real",
    ) -> None:
        self.client = client
        self.fallback_reports = fallback_reports or []
        self.allow_fallback = allow_fallback
        self.source = source

    def connect_and_load_reports(self) -> DynamicLoadResult:
        LOGGER.info("dynamic_connect_start source=%s", self.source)
        if not self.client.test_connection():
            raise RuntimeError("Connection test failed.")
        reports = self.client.get_reports()
        if not reports and self.allow_fallback:
            LOGGER.warning("dynamic_reports_empty_using_fallback")
            return DynamicLoadResult(reports=list(self.fallback_reports), source="fallback")
        if not reports:
            raise RuntimeError("No reports were returned by the Seal API.")
        LOGGER.info("dynamic_connect_success source=%s reports=%s", self.source, len(reports))
        return DynamicLoadResult(reports=reports, source=self.source)

    def load_parameters_with_values(self, report: ReportConfig, refresh_values: bool = True) -> DynamicLoadResult:
        LOGGER.info("dynamic_parameters_start source=%s report=%s", self.source, report.id)
        try:
            parameters = self.client.get_report_parameters(report.id)
        except Exception:
            if not self.allow_fallback:
                raise
            LOGGER.exception("dynamic_parameters_failed_using_fallback report=%s", report.id)
            parameters = list(report.parameters)

        if not parameters and self.allow_fallback:
            parameters = list(report.parameters)
        if not parameters:
            raise RuntimeError("No parameters were returned for the selected report.")

        value_errors = self.load_values_for_parameters(report.id, parameters, refresh_values=refresh_values)
        LOGGER.info(
            "dynamic_parameters_success source=%s report=%s parameters=%s value_errors=%s",
            self.source,
            report.id,
            len(parameters),
            len(value_errors),
        )
        return DynamicLoadResult(parameters=parameters, value_errors=value_errors, source=self.source)

    def load_values_for_parameters(
        self,
        report_id: str,
        parameters: List[ParameterMetadata],
        refresh_values: bool = True,
    ) -> Dict[str, str]:
        errors: Dict[str, str] = {}
        for parameter in parameters:
            if not parameter_has_selectable_values(parameter):
                continue
            if parameter.allowed_values and not refresh_values:
                continue
            try:
                values = self.client.get_parameter_values(report_id, parameter.parameter_name)
                parameter.allowed_values = [normalize_api_value(value) for value in values]
            except Exception as exc:
                if not parameter.allowed_values:
                    parameter.allowed_values = []
                errors[parameter.parameter_name] = str(exc)
                LOGGER.warning(
                    "dynamic_parameter_values_failed report=%s parameter=%s error=%s",
                    report_id,
                    parameter.parameter_name,
                    exc,
                )
        return errors


def default_report_configs() -> List[ReportConfig]:
    return [
        ReportConfig(
            id="report-1",
            name="Report 1",
            report_path="report-1",
            parameters=[
                ParameterMetadata(
                    "Customer",
                    "Customer",
                    "text",
                    "dropdown",
                    ["Customer A", "Customer B", "Customer C"],
                    required=True,
                    supports_multiple_values=True,
                ),
                ParameterMetadata("StartDate", "Start Date", "date", "date", required=True),
                ParameterMetadata("EndDate", "End Date", "date", "date", required=True),
                ParameterMetadata(
                    "Region",
                    "Region",
                    "text",
                    "dropdown",
                    ["North", "South"],
                    supports_multiple_values=True,
                ),
            ],
        ),
        ReportConfig(
            id="report-2",
            name="Report 2",
            report_path="report-2",
            parameters=[
                ParameterMetadata(
                    "Department",
                    "Department",
                    "text",
                    "dropdown",
                    ["Finance", "Operations", "Sales"],
                    required=True,
                    supports_multiple_values=True,
                ),
                ParameterMetadata(
                    "Status",
                    "Status",
                    "text",
                    "checkbox_list",
                    ["Active", "Inactive", "Pending"],
                    supports_multiple_values=True,
                ),
                ParameterMetadata("Year", "Year", "number", "number", default_value=str(datetime.now().year)),
                ParameterMetadata("IncludeDetails", "Include Details", "boolean", "boolean", default_value=True),
            ],
        ),
    ]


def setup_logging(log_file: Optional[Path] = None) -> None:
    handlers: List[logging.Handler] = [logging.StreamHandler()]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=handlers,
    )


def sanitize_filename(value: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._ ")
    return cleaned or "report"


def format_filter_summary(filters: Dict[str, Any]) -> str:
    parts: List[str] = []
    for name, value in filters.items():
        if value in ("", None, []):
            continue
        if isinstance(value, list):
            value_text = "-".join(str(item) for item in value)
        else:
            value_text = str(value)
        parts.append(f"{name}_{value_text}")
    return sanitize_filename("_".join(parts) or "all")


def output_extension(output_format: str) -> str:
    return FORMAT_EXTENSIONS.get(output_format, f".{sanitize_filename(output_format).lower()}")


def render_filename(
    pattern: str,
    report_name: str,
    filters: Dict[str, Any],
    output_format: str,
    generation_date: Optional[datetime] = None,
) -> str:
    generation_date = generation_date or datetime.now()
    primary_name = next(iter(filters), "filter")
    primary_value = filters.get(primary_name, "all")
    filename = pattern.format(
        reportName=report_name,
        filterName=primary_name,
        filterValue=primary_value,
        filterSummary=format_filter_summary(filters),
        date=generation_date.strftime("%Y%m%d"),
        datetime=generation_date.strftime("%Y%m%d_%H%M%S"),
    )
    filename = sanitize_filename(filename)
    extension = output_extension(output_format)
    if not filename.lower().endswith(extension.lower()):
        filename += extension
    return filename


def unique_path(folder: Path, filename: str, reserved: Optional[set[str]] = None) -> Path:
    reserved = reserved if reserved is not None else set()
    candidate = folder / filename
    stem = candidate.stem
    suffix = candidate.suffix
    counter = 1
    while candidate.exists() or str(candidate).lower() in reserved:
        candidate = folder / f"{stem}_{counter}{suffix}"
        counter += 1
    reserved.add(str(candidate).lower())
    return candidate


def normalize_selected_values(value: Any) -> List[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [item for item in value if item not in ("", None)]
    return [value]


def validate_generation_request(
    report: ReportConfig,
    selections: Dict[str, Any],
    mode: str,
    primary_parameter: str,
    output_folder: Path,
    output_format: str,
    filename_pattern: str,
) -> List[str]:
    errors: List[str] = []
    if not report.id:
        errors.append("Report is not configured.")
    if not output_folder.exists() or not output_folder.is_dir():
        errors.append("Output folder must exist.")
    if output_format not in report.output_formats:
        errors.append("Output format is not supported for this report.")
    if not filename_pattern:
        errors.append("Filename pattern is required.")
    for parameter in report.parameters:
        values = normalize_selected_values(selections.get(parameter.parameter_name))
        if parameter.required and not values:
            errors.append(f"{parameter.display_name} is required.")
    if mode == "One file per selected value" and not normalize_selected_values(selections.get(primary_parameter)):
        errors.append("Select at least one value for the primary bulk parameter.")
    if mode == "One file per combination":
        selectable_values = [
            normalize_selected_values(selections.get(parameter.parameter_name))
            for parameter in report.parameters
            if parameter.supports_multiple_values
        ]
        if not any(selectable_values):
            errors.append("Select at least one bulk value before building a combination queue.")
    return errors


def build_generation_queue(
    report: ReportConfig,
    selections: Dict[str, Any],
    mode: str,
    primary_parameter: str,
    output_folder: Path,
    output_format: str,
    filename_pattern: str,
    generation_date: Optional[datetime] = None,
) -> Tuple[List[GenerationQueueItem], List[str]]:
    errors = validate_generation_request(
        report,
        selections,
        mode,
        primary_parameter,
        output_folder,
        output_format,
        filename_pattern,
    )
    if errors:
        return [], errors

    scalar_filters: Dict[str, Any] = {}
    bulk_parameters: List[str] = []
    bulk_value_lists: List[List[Any]] = []

    if mode == "One file per selected value":
        for parameter in report.parameters:
            values = normalize_selected_values(selections.get(parameter.parameter_name))
            if parameter.parameter_name == primary_parameter:
                bulk_parameters.append(parameter.parameter_name)
                bulk_value_lists.append(values)
            elif len(values) == 1:
                scalar_filters[parameter.parameter_name] = values[0]
            elif len(values) > 1:
                return [], [
                    f"{parameter.display_name} has multiple values. Use combination mode or choose one value."
                ]
    else:
        for parameter in report.parameters:
            values = normalize_selected_values(selections.get(parameter.parameter_name))
            if parameter.supports_multiple_values and values:
                bulk_parameters.append(parameter.parameter_name)
                bulk_value_lists.append(values)
            elif len(values) == 1:
                scalar_filters[parameter.parameter_name] = values[0]
            elif len(values) > 1:
                bulk_parameters.append(parameter.parameter_name)
                bulk_value_lists.append(values)

    queue: List[GenerationQueueItem] = []
    reserved_paths: set[str] = set()
    for combination in itertools.product(*bulk_value_lists):
        filters: Dict[str, Any] = {}
        for parameter_name, value in zip(bulk_parameters, combination):
            filters[parameter_name] = value
        filters.update(scalar_filters)

        filename = render_filename(
            filename_pattern,
            report.name,
            filters,
            output_format,
            generation_date=generation_date,
        )
        output_path = unique_path(output_folder, filename, reserved_paths)
        queue.append(
            GenerationQueueItem(
                id=str(uuid.uuid4()),
                report_id=report.id,
                report_name=report.name,
                filters=filters,
                output_format=output_format,
                output_filename=output_path.name,
                output_path=str(output_path),
            )
        )

    if not queue:
        return [], ["Queue is empty. Select at least one bulk value."]

    LOGGER.info("bulk_queue_built report=%s count=%s", report.name, len(queue))
    return queue, []


class MockSealReportClient:
    def __init__(self, mode: str = "success") -> None:
        self.mode = mode
        self.authenticated = False
        self.generate_calls: List[Dict[str, Any]] = []
        self.reports = default_report_configs()

    def authenticate(self) -> bool:
        LOGGER.info("mock_authenticate mode=%s", self.mode)
        if self.mode == "failed_auth":
            self.authenticated = False
            return False
        self.authenticated = True
        return True

    def test_connection(self) -> bool:
        LOGGER.info("mock_test_connection mode=%s", self.mode)
        if self.mode in {"failed_auth", "connection_failed"}:
            return False
        return self.authenticate()

    def _require_authenticated(self) -> None:
        if self.mode == "expired_session":
            self.authenticated = False
            raise RuntimeError("Mock session expired.")
        if not self.authenticated and not self.authenticate():
            raise RuntimeError("Mock authentication failed.")

    def get_reports(self) -> List[ReportConfig]:
        self._require_authenticated()
        LOGGER.info("mock_get_reports count=%s", len(self.reports))
        return self.reports

    def get_report_parameters(self, report_id: str) -> List[ParameterMetadata]:
        self._require_authenticated()
        for report in self.reports:
            if report.id == report_id:
                LOGGER.info("mock_get_report_parameters report_id=%s count=%s", report_id, len(report.parameters))
                return report.parameters
        raise RuntimeError(f"Report not found: {report_id}")

    def get_parameter_values(self, report_id: str, parameter_name: str) -> List[str]:
        self._require_authenticated()
        for parameter in self.get_report_parameters(report_id):
            if parameter.parameter_name == parameter_name:
                LOGGER.info(
                    "mock_get_parameter_values report_id=%s parameter=%s count=%s",
                    report_id,
                    parameter_name,
                    len(parameter.allowed_values),
                )
                return list(parameter.allowed_values)
        raise RuntimeError(f"Parameter not found: {parameter_name}")

    def generate_report(self, report_id: str, filters: Dict[str, Any], output_format: str) -> bytes:
        self._require_authenticated()
        self.generate_calls.append(
            {"report_id": report_id, "filters": dict(filters), "output_format": output_format}
        )
        LOGGER.info("mock_generate_report report_id=%s format=%s filters=%s", report_id, output_format, filters)
        if self.mode == "generation_failed":
            raise RuntimeError("Mock report generation failed.")
        if self.mode == "empty_file":
            return b""
        payload = {
            "report_id": report_id,
            "filters": filters,
            "output_format": output_format,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
        return json.dumps(payload, indent=2).encode("utf-8")


class SealReportRealClient:
    """Small real API adapter. Endpoint templates may need adjustment for the local Seal Reports API."""

    def __init__(
        self,
        base_url: str,
        headers: Dict[str, str],
        auth: Optional[Tuple[str, str]],
        timeout_seconds: int,
        verify_ssl: bool,
    ) -> None:
        if requests is None:
            raise RuntimeError("The requests package is required for real API calls.")
        self.base_url = base_url.rstrip("/")
        self.headers = headers
        self.auth = auth
        self.timeout_seconds = timeout_seconds
        self.verify_ssl = verify_ssl
        self.session = requests.Session()
        self.session_id: Optional[str] = None

    def _url(self, endpoint: str) -> str:
        if endpoint.startswith(("http://", "https://")):
            return endpoint
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        return f"{self.base_url}{endpoint}"

    def _request(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        LOGGER.info("real_api_request method=%s endpoint=%s", method, endpoint)
        response = self.session.request(
            method,
            self._url(endpoint),
            headers=self.headers,
            auth=self.auth,
            timeout=self.timeout_seconds,
            verify=self.verify_ssl,
            **kwargs,
        )
        if response.status_code in {401, 403}:
            raise RuntimeError("Seal Reports authentication failed or session expired.")
        response.raise_for_status()
        return response

    def _response_preview(self, response: Any, limit: int = 500) -> str:
        text = getattr(response, "text", "") or ""
        text = text.replace("\r", "\\r").replace("\n", "\\n")
        return text[:limit]

    def _looks_like_html_response(self, response: Any) -> bool:
        content_type = (response.headers.get("Content-Type", "") or "").lower()
        if "html" in content_type:
            return True
        content = getattr(response, "content", b"") or b""
        return content.lstrip(codecs.BOM_UTF8).lstrip().lower().startswith((b"<!doctype html", b"<html"))

    def _json_response(self, response: Any, endpoint: str) -> Any:
        try:
            return response.json()
        except ValueError as exc:
            content_type = response.headers.get("Content-Type", "unknown")
            preview = self._response_preview(response)
            web_ui_hint = ""
            if self._looks_like_html_response(response):
                web_ui_hint = (
                    " This looks like the Seal web UI, not a JSON API response. "
                    "Use the Seal Web Interface base URL, for example https://sealreport.org/demo "
                    "for the public sample server, or confirm that this server exposes the SWI endpoints."
                )
            raise RuntimeError(
                f"{endpoint} did not return JSON. "
                f"Status: {response.status_code}. Content-Type: {content_type}. "
                f"Response preview: {preview}{web_ui_hint}"
            ) from exc

    def _swi_endpoint_candidates(self, action: str) -> List[str]:
        action_path = action if action.startswith("/") else f"/{action}"
        candidates = [action_path]
        if not self.base_url.lower().rstrip("/").endswith("/demo"):
            candidates.append(f"/demo{action_path}")
        return candidates

    def _swi_output_format(self, output_format: str) -> str:
        normalized = (output_format or "").strip().lower()
        return {
            "pdf": "PDF",
            "excel": "Excel",
            "xlsx": "Excel",
            "csv": "csv",
            "html": "html",
            "print": "print",
            "text": "text",
            "xml": "XML",
            "json": "Json",
        }.get(normalized, output_format)

    def _validate_generated_response(self, response: Any, output_format: str, endpoint: str) -> bytes:
        content = getattr(response, "content", b"") or b""
        if not content:
            raise RuntimeError(f"{endpoint} returned an empty report response.")

        normalized = (output_format or "").strip().lower()
        html_is_expected = normalized in {"html", "print"}
        if self._looks_like_html_response(response) and not html_is_expected:
            content_type = response.headers.get("Content-Type", "unknown")
            preview = self._response_preview(response)
            raise RuntimeError(
                f"{endpoint} returned HTML instead of a {output_format} file. "
                f"Content-Type: {content_type}. Response preview: {preview}"
            )
        return content

    def _post_swi(self, action: str, data: Optional[Dict[str, Any]] = None) -> Any:
        errors: List[str] = []
        for endpoint in self._swi_endpoint_candidates(action):
            try:
                LOGGER.info("real_swi_request action=%s endpoint=%s", action, endpoint)
                response = self.session.post(
                    self._url(endpoint),
                    data=data or {},
                    headers={"Accept": "application/json"},
                    auth=self.auth,
                    timeout=self.timeout_seconds,
                    verify=self.verify_ssl,
                )
                if response.status_code in {404, 405}:
                    errors.append(f"{endpoint}: HTTP {response.status_code}")
                    continue
                if response.status_code in {401, 403}:
                    raise RuntimeError("Seal Reports authentication failed or session expired.")
                response.raise_for_status()
                payload = self._json_response(response, endpoint)
                if isinstance(payload, dict) and payload.get("error"):
                    raise RuntimeError(str(payload.get("error")))
                return payload
            except Exception as exc:
                errors.append(f"{endpoint}: {exc}")
        raise RuntimeError(f"Seal Web Interface request failed for {action}. Tried: {' | '.join(errors)}")

    def _token_from_headers(self) -> str:
        for value in self.headers.values():
            if not isinstance(value, str):
                continue
            lowered = value.lower()
            if lowered.startswith("bearer "):
                return value.split(" ", 1)[1].strip()
            if lowered.startswith("token "):
                return value.split(" ", 1)[1].strip()
            if lowered.startswith("apikey "):
                return value.split(" ", 1)[1].strip()
        return ""

    def _ensure_swi_session(self) -> str:
        if self.session_id:
            return self.session_id

        payload: Dict[str, Any] = {}
        if self.auth:
            payload["user"] = self.auth[0]
            payload["password"] = self.auth[1]
        token = self._token_from_headers()
        if token:
            payload["token"] = token

        data = self._post_swi("SWILogin", payload)
        session_id = ""
        if isinstance(data, dict):
            session_id = str(data.get("sessionId") or data.get("sessionID") or data.get("session") or "")
        if not session_id:
            raise RuntimeError(f"SWILogin did not return a sessionId. Response: {data}")
        self.session_id = session_id
        LOGGER.info("real_swi_login_success")
        return session_id

    def authenticate(self) -> bool:
        return self.test_connection()

    def test_connection(self) -> bool:
        errors: List[str] = []
        try:
            response = self._request("GET", "/api/reports")
            self._json_response(response, "/api/reports")
            return bool(response.ok)
        except Exception as exc:
            errors.append(f"/api/reports: {exc}")

        try:
            versions = self._post_swi("SWIGetVersions")
            LOGGER.info("real_swi_versions=%s", versions)
            return True
        except Exception as exc:
            errors.append(f"SWIGetVersions: {exc}")

        raise RuntimeError("Seal Reports connection test failed. " + " | ".join(errors))

    def get_reports(self) -> List[ReportConfig]:
        errors: List[str] = []
        try:
            response = self._request("GET", "/api/reports")
            data = self._json_response(response, "/api/reports")
            reports = self._parse_report_list(data)
            if reports:
                LOGGER.info("real_get_reports_rest count=%s", len(reports))
                return reports
            errors.append("/api/reports returned JSON but no reports were found.")
        except Exception as exc:
            errors.append(f"/api/reports: {exc}")

        try:
            reports = self._get_reports_from_swi()
            if reports:
                LOGGER.info("real_get_reports_swi count=%s", len(reports))
                return reports
            errors.append("Seal Web Interface search returned no reports.")
        except Exception as exc:
            errors.append(f"Seal Web Interface: {exc}")

        raise RuntimeError("Could not load reports from Seal. " + " | ".join(errors))

    def _parse_report_list(self, data: Any) -> List[ReportConfig]:
        if isinstance(data, dict):
            reports_data = (
                data.get("reports")
                or data.get("items")
                or data.get("files")
                or data.get("reportDefinitions")
                or []
            )
        else:
            reports_data = data

        reports: List[ReportConfig] = []
        if not isinstance(reports_data, list):
            return reports
        for item in reports_data:
            if not isinstance(item, dict):
                continue
            report_id = str(item.get("id") or item.get("reportId") or item.get("path") or item.get("fullPath") or item.get("name"))
            name = str(item.get("name") or item.get("displayName") or item.get("fileName") or report_id)
            report_path = str(item.get("path") or item.get("fullPath") or item.get("reportPath") or report_id)
            reports.append(ReportConfig(id=report_id, name=name, report_path=report_path))
        return reports

    def _get_reports_from_swi(self) -> List[ReportConfig]:
        session_id = self._ensure_swi_session()
        search_payloads = [
            {"sessionId": session_id, "path": "\\", "pattern": ""},
            {"sessionId": session_id, "path": "\\", "pattern": ".srex"},
            {"sessionId": session_id, "path": "\\", "pattern": ".srx"},
        ]
        for payload in search_payloads:
            try:
                data = self._post_swi("SWISearch", payload)
                reports = self._parse_swi_reports(data)
                if reports:
                    return reports
            except Exception:
                LOGGER.exception("real_swi_search_failed payload=%s", payload)

        root_data = self._post_swi("SWIGetRootFolders", {"sessionId": session_id})
        return self._reports_from_folder_tree(root_data, session_id)

    def _parse_swi_reports(self, data: Any) -> List[ReportConfig]:
        candidate_items: List[Any] = []
        if isinstance(data, list):
            candidate_items = data
        elif isinstance(data, dict):
            for key in ("files", "items", "reports", "results"):
                if isinstance(data.get(key), list):
                    candidate_items.extend(data[key])
            if not candidate_items:
                candidate_items = [data]

        reports: List[ReportConfig] = []
        for item in candidate_items:
            if not isinstance(item, dict):
                continue
            is_report = bool(item.get("isReport") or item.get("isreport") or item.get("report"))
            path = str(item.get("path") or item.get("fullPath") or item.get("filePath") or item.get("name") or "")
            name = str(item.get("name") or item.get("displayName") or item.get("fileName") or Path(path).name or path)
            extension = Path(path).suffix.lower()
            if not is_report and extension not in {".srex", ".srx"}:
                continue
            report_id = path or name
            reports.append(ReportConfig(id=report_id, name=name, report_path=path or report_id))
        return reports

    def _reports_from_folder_tree(self, data: Any, session_id: str) -> List[ReportConfig]:
        reports: List[ReportConfig] = []
        folders = self._extract_folders(data)
        for folder in folders:
            folder_path = str(folder.get("path") or folder.get("fullPath") or folder.get("name") or "")
            if not folder_path:
                continue
            try:
                detail = self._post_swi("SWIGetFolderDetail", {"sessionId": session_id, "path": folder_path})
                reports.extend(self._parse_swi_reports(detail))
                reports.extend(self._reports_from_folder_tree(detail, session_id))
            except Exception:
                LOGGER.exception("real_swi_folder_detail_failed path=%s", folder_path)
        return reports

    def _extract_folders(self, data: Any) -> List[Dict[str, Any]]:
        folders: List[Dict[str, Any]] = []
        if isinstance(data, dict):
            for key in ("folders", "children", "items"):
                value = data.get(key)
                if isinstance(value, list):
                    folders.extend([item for item in value if isinstance(item, dict)])
            if data.get("isFolder") or data.get("folder"):
                folders.append(data)
        elif isinstance(data, list):
            folders.extend([item for item in data if isinstance(item, dict)])
        return folders

    def get_report_parameters(self, report_id: str) -> List[ParameterMetadata]:
        # Adjust this endpoint if your Seal Reports server exposes metadata elsewhere.
        errors: List[str] = []
        try:
            response = self._request("GET", f"/api/reports/{report_id}/parameters")
            data = self._json_response(response, f"/api/reports/{report_id}/parameters")
            parameters_data = data if isinstance(data, list) else data.get("parameters", [])
            parameters = self._parse_parameter_metadata(parameters_data)
            LOGGER.info("real_get_report_parameters_rest report_id=%s count=%s", report_id, len(parameters))
            return parameters
        except Exception as exc:
            errors.append(str(exc))

        try:
            session_id = self._ensure_swi_session()
            detail = self._post_swi("SWIGetReportDetail", {"sessionId": session_id, "path": report_id})
            parameters_data = detail.get("parameters", []) if isinstance(detail, dict) else []
            parameters = self._parse_parameter_metadata(parameters_data)
            LOGGER.info("real_get_report_parameters_swi report_id=%s count=%s", report_id, len(parameters))
            return parameters
        except Exception as exc:
            errors.append(str(exc))

        raise RuntimeError(
            f"Could not load parameter metadata for report {report_id}. "
            f"Seal may not expose parameter metadata at the tried endpoints. Details: {' | '.join(errors)}"
        )

    def _parse_parameter_metadata(self, parameters_data: Any) -> List[ParameterMetadata]:
        parameters: List[ParameterMetadata] = []
        if not isinstance(parameters_data, list):
            return parameters
        for item in parameters_data:
            if not isinstance(item, dict):
                continue
            parameters.append(
                ParameterMetadata(
                    parameter_name=str(item.get("parameterName") or item.get("name")),
                    display_name=str(item.get("displayName") or item.get("name")),
                    data_type=str(item.get("dataType") or "text"),
                    control_type=str(item.get("controlType") or item.get("editor") or "text"),
                    allowed_values=[
                        normalize_api_value(value)
                        for value in (
                            item.get("allowedValues")
                            or item.get("values")
                            or item.get("enumValues")
                            or []
                        )
                    ],
                    default_value=item.get("defaultValue", ""),
                    required=bool(item.get("required", False)),
                    supports_multiple_values=bool(
                        item.get("supportsMultipleValues") or item.get("multiSelect") or item.get("multiple") or False
                    ),
                )
            )
        return parameters

    def get_parameter_values(self, report_id: str, parameter_name: str) -> List[str]:
        # Adjust this endpoint if parameter values are returned with the metadata response.
        response = self._request("GET", f"/api/reports/{report_id}/parameters/{parameter_name}/values")
        data = self._json_response(response, f"/api/reports/{report_id}/parameters/{parameter_name}/values")
        values = data if isinstance(data, list) else data.get("values", [])
        LOGGER.info(
            "real_get_parameter_values report_id=%s parameter=%s count=%s",
            report_id,
            parameter_name,
            len(values),
        )
        return [normalize_api_value(value) for value in values]

    def generate_report(self, report_id: str, filters: Dict[str, Any], output_format: str) -> bytes:
        # Adjust this endpoint/payload if your Seal Reports API uses a different generation contract.
        payload = {
            "reportId": report_id,
            "filters": filters,
            "format": output_format,
        }
        try:
            response = self._request("POST", f"/api/reports/{report_id}/generate", json=payload)
            content = self._validate_generated_response(
                response,
                output_format,
                f"/api/reports/{report_id}/generate",
            )
            LOGGER.info("real_generate_report_rest report_id=%s format=%s bytes=%s", report_id, output_format, len(content))
            return content
        except Exception as exc:
            LOGGER.info("real_generate_report_rest_unavailable report_id=%s error=%s", report_id, exc)

        session_id = self._ensure_swi_session()
        swi_payload: Dict[str, Any] = {
            "sessionId": session_id,
            "path": report_id,
            "format": self._swi_output_format(output_format),
            "use_default_restrictions": "true",
        }
        for index, (name, value) in enumerate(filters.items(), start=0):
            prefix = f"r{index}_"
            swi_payload[f"{prefix}name"] = name
            swi_payload[f"{prefix}operator"] = "Equal"
            if isinstance(value, list):
                swi_payload[f"{prefix}enum_values"] = ",".join(str(item) for item in value)
            else:
                swi_payload[f"{prefix}value_1"] = str(value)
        errors: List[str] = []
        for endpoint in self._swi_endpoint_candidates("SWExecuteReportToResult"):
            try:
                response = self.session.post(
                    self._url(endpoint),
                    data=swi_payload,
                    auth=self.auth,
                    timeout=self.timeout_seconds,
                    verify=self.verify_ssl,
                )
                if response.status_code in {404, 405}:
                    errors.append(f"{endpoint}: HTTP {response.status_code}")
                    continue
                response.raise_for_status()
                content = self._validate_generated_response(response, output_format, endpoint)
                LOGGER.info(
                    "real_generate_report_swi report_id=%s format=%s endpoint=%s bytes=%s",
                    report_id,
                    output_format,
                    endpoint,
                    len(content),
                )
                return content
            except Exception as exc:
                errors.append(f"{endpoint}: {exc}")
        raise RuntimeError("Seal Web Interface report generation failed. " + " | ".join(errors))


ProgressCallback = Callable[[GenerationQueueItem], None]


class BulkReportGenerator:
    def __init__(
        self,
        client: SealReportClientProtocol,
        rate_limit_seconds: float = 0.25,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        self.client = client
        self.rate_limit_seconds = rate_limit_seconds
        self.cancel_event = cancel_event or threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def generate(
        self,
        queue: List[GenerationQueueItem],
        progress_callback: Optional[ProgressCallback] = None,
    ) -> List[GenerationQueueItem]:
        self.client.authenticate()
        for item in queue:
            if self.cancel_event.is_set():
                item.status = "cancelled"
                item.completed_at = datetime.now().isoformat(timespec="seconds")
                if progress_callback:
                    progress_callback(item)
                continue

            item.status = "running"
            if progress_callback:
                progress_callback(item)

            try:
                LOGGER.info("generation_start item_id=%s report=%s", item.id, item.report_name)
                content = self.client.generate_report(item.report_id, item.filters, item.output_format)
                if not content:
                    raise RuntimeError("API returned an empty file response.")

                output_path = Path(item.output_path)
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_bytes(content)

                expected_extension = output_extension(item.output_format)
                if output_path.suffix.lower() != expected_extension.lower():
                    raise RuntimeError(
                        f"Saved extension {output_path.suffix} does not match {expected_extension}."
                    )
                if not output_path.exists():
                    raise RuntimeError("Generated file was not written to disk.")
                if output_path.stat().st_size <= 0:
                    raise RuntimeError("Generated file is empty after saving.")

                item.status = "success"
                item.generated_file_path = str(output_path)
                item.error_message = ""
                LOGGER.info("generation_success item_id=%s path=%s", item.id, output_path)
            except Exception as exc:
                item.status = "failed"
                item.error_message = str(exc)
                LOGGER.exception("generation_failed item_id=%s", item.id)
            finally:
                item.completed_at = datetime.now().isoformat(timespec="seconds")
                if progress_callback:
                    progress_callback(item)
                time.sleep(self.rate_limit_seconds)
        return queue


class HistoryStore:
    def __init__(self, path: Path = HISTORY_FILE) -> None:
        self.path = path

    def load(self) -> List[GenerationHistoryRun]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            runs: List[GenerationHistoryRun] = []
            for run in data:
                items = [GenerationQueueItem(**item) for item in run.get("items", [])]
                run_data = {key: value for key, value in run.items() if key != "items"}
                runs.append(GenerationHistoryRun(**run_data, items=items))
            return runs
        except Exception:
            LOGGER.exception("history_load_failed path=%s", self.path)
            return []

    def append(self, run: GenerationHistoryRun) -> None:
        runs = self.load()
        runs.insert(0, run)
        self.path.write_text(
            json.dumps([self._run_to_dict(item) for item in runs[:100]], indent=2),
            encoding="utf-8",
        )
        LOGGER.info("history_saved path=%s run_id=%s", self.path, run.id)

    @staticmethod
    def _run_to_dict(run: GenerationHistoryRun) -> Dict[str, Any]:
        data = asdict(run)
        data["items"] = [asdict(item) for item in run.items]
        return data


def make_history_run(queue: List[GenerationQueueItem], output_folder: str) -> GenerationHistoryRun:
    succeeded = sum(1 for item in queue if item.status == "success")
    failed = sum(1 for item in queue if item.status == "failed")
    cancelled = sum(1 for item in queue if item.status == "cancelled")
    status = "success" if failed == 0 and cancelled == 0 else "partial" if succeeded else "failed"
    return GenerationHistoryRun(
        id=str(uuid.uuid4()),
        created_at=datetime.now().isoformat(timespec="seconds"),
        report_name=queue[0].report_name if queue else "Unknown",
        requested_count=len(queue),
        succeeded_count=succeeded,
        failed_count=failed + cancelled,
        output_folder=output_folder,
        status=status,
        items=queue,
    )
