"""
Seal Reports API Settings GUI

A single-file Tkinter desktop app for configuring and testing Seal Reports API connection settings.

Features:
- Settings section for API URL, authentication, timeout, and SSL verification
- Secure local storage for API key, username, and password on Windows using DPAPI
- Multiple API test presets plus a custom method, endpoint, and JSON body tester
- Save button with confirmation message
- API request preview and response preview panels
- Uses requests if installed; otherwise shows a helpful error

Run:
    python seal_reports_api_settings_gui.py

Optional dependency for testing API calls:
    pip install requests
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from seal_reports_bulk import (
    BulkReportGenerator,
    DEFAULT_OUTPUT_FOLDER,
    HISTORY_FILE,
    LARGE_QUEUE_WARNING_THRESHOLD,
    DynamicReportLoader,
    GenerationQueueItem,
    HistoryStore,
    MockSealReportClient,
    ParameterMetadata,
    ReportConfig,
    SealReportRealClient,
    build_generation_queue,
    default_report_configs,
    make_history_run,
    parameter_has_selectable_values,
    setup_logging,
)

try:
    import requests
except ImportError:  # The app can still open; only API testing requires requests.
    requests = None


APP_NAME = "Seal Reports API Settings"
SETTINGS_FILE = Path.home() / ".seal_reports_api_settings.json"
LOG_FILE = Path.home() / ".seal_reports_api_gui.log"

AUTH_MODE_API_KEY = "API Key / Token Header"
AUTH_MODE_BASIC = "Basic Username / Password"
AUTH_MODE_NONE = "No Authentication"
AUTH_MODES = (AUTH_MODE_API_KEY, AUTH_MODE_BASIC, AUTH_MODE_NONE)

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
BULK_GENERATION_MODES = ("One file per selected value", "One file per combination")
MOCK_MODES = (
    "success",
    "failed_auth",
    "connection_failed",
    "generation_failed",
    "empty_file",
    "expired_session",
)

PRESET_API_TESTS = (
    {
        "label": "Configured endpoint",
        "method": None,
        "endpoint": None,
        "body": None,
        "description": "Uses the method, endpoint, and body selected in the custom test controls.",
    },
    {
        "label": "Reports list",
        "method": "GET",
        "endpoint": "/api/reports",
        "body": None,
        "description": "Checks whether the common reports listing endpoint responds.",
    },
    {
        "label": "Version",
        "method": "GET",
        "endpoint": "/api/version",
        "body": None,
        "description": "Checks whether a version endpoint is available.",
    },
    {
        "label": "Swagger JSON",
        "method": "GET",
        "endpoint": "/swagger/v1/swagger.json",
        "body": None,
        "description": "Checks whether Swagger/OpenAPI metadata is available.",
    },
    {
        "label": "API root",
        "method": "GET",
        "endpoint": "/",
        "body": None,
        "description": "Checks whether the base service responds at the root URL.",
    },
)


@dataclass
class ApiSettings:
    base_url: str = "http://localhost:5000"
    api_key: str = ""
    username: str = ""
    password: str = ""
    auth_mode: str = AUTH_MODE_API_KEY
    timeout_seconds: int = 15
    verify_ssl: bool = True
    test_endpoint: str = "/api/reports"
    test_method: str = "GET"
    request_body: str = ""
    auth_header_name: str = "Authorization"
    auth_scheme: str = "Bearer"
    mock_mode_enabled: bool = False
    mock_mode: str = "success"


class DataProtectionError(Exception):
    """Raised when a secret cannot be securely protected or restored."""


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.c_void_p),
    ]


def _require_windows_dpapi() -> None:
    if os.name != "nt":
        raise DataProtectionError("Secure credential storage requires Windows DPAPI on this script.")


def _protect_secret(value: str) -> Dict[str, str]:
    _require_windows_dpapi()
    if not value:
        return {"scheme": "dpapi", "value": ""}

    raw = value.encode("utf-8")
    input_buffer = ctypes.create_string_buffer(raw)
    input_blob = _DataBlob(len(raw), ctypes.cast(input_buffer, ctypes.c_void_p))
    output_blob = _DataBlob()

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    if not crypt32.CryptProtectData(
        ctypes.byref(input_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(output_blob),
    ):
        raise DataProtectionError("Windows could not encrypt the secret.")

    try:
        encrypted = ctypes.string_at(output_blob.pbData, output_blob.cbData)
        return {"scheme": "dpapi", "value": base64.b64encode(encrypted).decode("ascii")}
    finally:
        kernel32.LocalFree(output_blob.pbData)


def _unprotect_secret(secret_record: Any) -> str:
    if not secret_record:
        return ""

    if not isinstance(secret_record, dict) or secret_record.get("scheme") != "dpapi":
        raise DataProtectionError("Saved secret is not in the expected encrypted format.")

    encrypted_text = secret_record.get("value", "")
    if not encrypted_text:
        return ""

    _require_windows_dpapi()
    encrypted = base64.b64decode(encrypted_text.encode("ascii"))
    input_buffer = ctypes.create_string_buffer(encrypted)
    input_blob = _DataBlob(len(encrypted), ctypes.cast(input_buffer, ctypes.c_void_p))
    output_blob = _DataBlob()

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    if not crypt32.CryptUnprotectData(
        ctypes.byref(input_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(output_blob),
    ):
        raise DataProtectionError("Windows could not decrypt the saved secret.")

    try:
        decrypted = ctypes.string_at(output_blob.pbData, output_blob.cbData)
        return decrypted.decode("utf-8")
    finally:
        kernel32.LocalFree(output_blob.pbData)


class CheckboxDropdown(ttk.Frame):
    def __init__(self, parent: tk.Widget, values: Optional[List[str]] = None) -> None:
        super().__init__(parent)
        self.values = values or []
        self.vars: Dict[str, tk.BooleanVar] = {}
        self.search_var = tk.StringVar()
        self.button_text = tk.StringVar(value="None selected")
        self.popup: Optional[tk.Toplevel] = None

        self.button = ttk.Button(self, textvariable=self.button_text, command=self._open_popup)
        self.button.pack(fill=tk.X)
        self.set_values(self.values)

    def set_values(self, values: List[str]) -> None:
        previous = self.get_selected()
        self.values = [str(value) for value in values]
        self.vars = {
            value: tk.BooleanVar(value=value in previous)
            for value in self.values
        }
        self._update_button_text()

    def get_selected(self) -> List[str]:
        return [value for value, variable in self.vars.items() if variable.get()]

    def set_selected(self, selected: List[str]) -> None:
        selected_set = set(selected)
        for value, variable in self.vars.items():
            variable.set(value in selected_set)
        self._update_button_text()

    def clear(self) -> None:
        for variable in self.vars.values():
            variable.set(False)
        self._update_button_text()

    def _open_popup(self) -> None:
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.lift()
            return

        self.popup = tk.Toplevel(self)
        self.popup.title("Select Values")
        self.popup.geometry("360x420")
        self.popup.transient(self.winfo_toplevel())

        controls = ttk.Frame(self.popup, padding=8)
        controls.pack(fill=tk.X)
        ttk.Entry(controls, textvariable=self.search_var).pack(fill=tk.X)
        self.search_var.trace_add("write", lambda *_args: self._rebuild_options())

        actions = ttk.Frame(self.popup, padding=(8, 0, 8, 8))
        actions.pack(fill=tk.X)
        ttk.Button(actions, text="Select All", command=self._select_all_visible).pack(side=tk.LEFT)
        ttk.Button(actions, text="Deselect All", command=self._deselect_all).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(actions, text="Clear", command=self.clear).pack(side=tk.LEFT, padx=(8, 0))

        body = ttk.Frame(self.popup, padding=(8, 0, 8, 8))
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        self.option_canvas = tk.Canvas(body, borderwidth=0, highlightthickness=0)
        self.option_canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.option_canvas.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.option_canvas.configure(yscrollcommand=scrollbar.set)
        self.option_frame = ttk.Frame(self.option_canvas)
        self.option_window = self.option_canvas.create_window((0, 0), window=self.option_frame, anchor=tk.NW)
        self.option_frame.bind(
            "<Configure>",
            lambda _event: self.option_canvas.configure(scrollregion=self.option_canvas.bbox("all")),
        )
        self.option_canvas.bind(
            "<Configure>",
            lambda event: self.option_canvas.itemconfigure(self.option_window, width=event.width),
        )

        ttk.Button(self.popup, text="Done", command=self._close_popup).pack(fill=tk.X, padx=8, pady=(0, 8))
        self._rebuild_options()

    def _visible_values(self) -> List[str]:
        query = self.search_var.get().strip().lower()
        if not query:
            return self.values
        return [value for value in self.values if query in value.lower()]

    def _rebuild_options(self) -> None:
        if not hasattr(self, "option_frame"):
            return
        for child in self.option_frame.winfo_children():
            child.destroy()
        for value in self._visible_values():
            ttk.Checkbutton(
                self.option_frame,
                text=value,
                variable=self.vars[value],
                command=self._update_button_text,
            ).pack(anchor=tk.W, fill=tk.X, pady=1)
        self._update_button_text()

    def _select_all_visible(self) -> None:
        for value in self._visible_values():
            self.vars[value].set(True)
        self._update_button_text()

    def _deselect_all(self) -> None:
        for variable in self.vars.values():
            variable.set(False)
        self._update_button_text()

    def _close_popup(self) -> None:
        self._update_button_text()
        if self.popup is not None:
            self.popup.destroy()
            self.popup = None

    def _update_button_text(self) -> None:
        selected_count = len(self.get_selected())
        if selected_count == 0:
            self.button_text.set("None selected")
        elif selected_count == 1:
            self.button_text.set(self.get_selected()[0])
        else:
            self.button_text.set(f"{selected_count} selected")


def normalize_ui_default(value: Any) -> List[str]:
    if value in ("", None):
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    return [str(value)]


def control_kind_for_parameter(parameter: ParameterMetadata) -> str:
    control_type = parameter.control_type.lower()
    data_type = parameter.data_type.lower()
    if parameter.supports_multiple_values or control_type in {"multi-select", "multiselect", "checkbox_list", "checkbox-list"}:
        return "multi"
    if parameter_has_selectable_values(parameter):
        return "select"
    if data_type in {"boolean", "bool"} or control_type in {"boolean", "checkbox", "toggle"}:
        return "bool"
    if data_type in {"number", "int", "integer", "decimal", "float"} or control_type == "number":
        return "number"
    if data_type in {"date", "datetime"} or control_type in {"date", "datetime"}:
        return "date"
    return "text"


class SealReportApiSettingsApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_NAME)
        self.geometry("980x860")
        self.minsize(860, 760)

        self.status_var = tk.StringVar(value="Ready")

        self.base_url_var = tk.StringVar()
        self.api_key_var = tk.StringVar()
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.auth_mode_var = tk.StringVar()
        self.timeout_var = tk.StringVar()
        self.verify_ssl_var = tk.BooleanVar()
        self.test_endpoint_var = tk.StringVar()
        self.test_method_var = tk.StringVar()
        self.auth_header_name_var = tk.StringVar()
        self.auth_scheme_var = tk.StringVar()
        self.mock_mode_enabled_var = tk.BooleanVar()
        self.mock_mode_var = tk.StringVar(value="success")
        self.selected_test_var = tk.StringVar(value=PRESET_API_TESTS[0]["label"])
        self.is_testing = False
        self.is_generating = False
        self.action_buttons: list[ttk.Button] = []
        self.bulk_action_buttons: list[ttk.Button] = []
        self.report_configs = default_report_configs()
        self.report_states: Dict[str, Dict[str, Any]] = {}
        self.current_queues: Dict[str, List[GenerationQueueItem]] = {}
        self.cancel_generation_event = threading.Event()
        self.history_store = HistoryStore()

        self._configure_style()
        self._build_ui()
        self._load_settings_into_form()

    def _configure_style(self) -> None:
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure("Title.TLabel", font=("Segoe UI", 18, "bold"))
        style.configure("Section.TLabelframe.Label", font=("Segoe UI", 11, "bold"))
        style.configure("Primary.TButton", font=("Segoe UI", 10, "bold"))
        style.configure("Status.TLabel", font=("Segoe UI", 9))

    def _build_ui(self) -> None:
        main = ttk.Frame(self, padding=18)
        main.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(main)
        header.pack(fill=tk.X)

        ttk.Label(header, text="Seal Reports API Settings", style="Title.TLabel").pack(anchor=tk.W)
        ttk.Label(
            header,
            text="Configure the API connection, save encrypted credentials, then run targeted API tests.",
        ).pack(anchor=tk.W, pady=(4, 14))

        primary_actions = ttk.Frame(main)
        primary_actions.pack(fill=tk.X, pady=(0, 14))
        primary_actions.columnconfigure(0, weight=1)
        primary_actions.columnconfigure(1, weight=1)

        self.top_custom_send_button = ttk.Button(
            primary_actions,
            text="Send Custom API Request",
            style="Primary.TButton",
            command=self._send_custom_api_request,
        )
        self.top_custom_send_button.grid(row=0, column=0, sticky=tk.EW, padx=(0, 8))
        self.action_buttons.append(self.top_custom_send_button)

        self.top_selected_test_button = ttk.Button(
            primary_actions,
            text="Run Selected Test",
            command=self._test_api_connection,
        )
        self.top_selected_test_button.grid(row=0, column=1, sticky=tk.EW, padx=(8, 0))
        self.action_buttons.append(self.top_selected_test_button)

        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        settings_page = ttk.Frame(self.notebook, padding=0)
        self.notebook.add(settings_page, text="Settings / Connection Test")

        content = ttk.Frame(settings_page)
        content.pack(fill=tk.BOTH, expand=True)
        content.columnconfigure(0, weight=2)
        content.columnconfigure(1, weight=1)
        content.rowconfigure(0, weight=1)

        settings_frame = ttk.LabelFrame(
            content,
            text="Connection and Custom Request",
            style="Section.TLabelframe",
            padding=14,
        )
        settings_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        settings_frame.columnconfigure(1, weight=1)
        settings_frame.rowconfigure(11, weight=1)

        self._add_labeled_entry(settings_frame, "Base API URL", self.base_url_var, row=0)
        self._add_labeled_combo(settings_frame, "Auth Mode", self.auth_mode_var, AUTH_MODES, row=1)
        self._add_labeled_entry(settings_frame, "API Key / Token", self.api_key_var, row=2, show="*")
        self._add_labeled_entry(settings_frame, "Username", self.username_var, row=3)
        self._add_labeled_entry(settings_frame, "Password", self.password_var, row=4, show="*")
        self._add_labeled_entry(settings_frame, "Timeout Seconds", self.timeout_var, row=5)
        self._add_labeled_combo(settings_frame, "HTTP Method", self.test_method_var, HTTP_METHODS, row=6)
        self._add_labeled_entry(settings_frame, "Custom Test Endpoint", self.test_endpoint_var, row=7)
        self._add_labeled_entry(settings_frame, "Auth Header Name", self.auth_header_name_var, row=8)
        self._add_labeled_entry(settings_frame, "Auth Scheme", self.auth_scheme_var, row=9)

        mock_check = ttk.Checkbutton(
            settings_frame,
            text="Use mock Seal Reports API mode",
            variable=self.mock_mode_enabled_var,
            command=self._refresh_preview,
        )
        mock_check.grid(row=10, column=1, sticky=tk.W, pady=(6, 2))
        self._add_labeled_combo(settings_frame, "Mock Scenario", self.mock_mode_var, MOCK_MODES, row=11)

        verify_check = ttk.Checkbutton(
            settings_frame,
            text="Verify SSL certificates",
            variable=self.verify_ssl_var,
            command=self._refresh_preview,
        )
        verify_check.grid(row=12, column=1, sticky=tk.W, pady=(6, 10))

        ttk.Label(settings_frame, text="Custom Request Body").grid(row=13, column=0, sticky=tk.NW, pady=6, padx=(0, 12))
        self.request_body_text = tk.Text(settings_frame, height=7, wrap=tk.WORD, borderwidth=1, relief=tk.SOLID)
        self.request_body_text.grid(row=13, column=1, sticky="nsew", pady=6)
        self.request_body_text.bind("<KeyRelease>", lambda _event: self._refresh_preview())

        request_actions = ttk.Frame(settings_frame)
        request_actions.grid(row=14, column=1, sticky=tk.EW, pady=(6, 8))
        request_actions.columnconfigure(0, weight=1)
        self.custom_send_button = ttk.Button(
            request_actions,
            text="Send Custom API Request",
            style="Primary.TButton",
            command=self._send_custom_api_request,
        )
        self.custom_send_button.grid(row=0, column=0, sticky=tk.EW)
        self.action_buttons.append(self.custom_send_button)
        ttk.Button(request_actions, text="Clear Payload", command=self._clear_request_body).grid(
            row=0,
            column=1,
            padx=(8, 0),
        )

        help_text = (
            "Credential storage: API key, username, and password are encrypted with Windows DPAPI for this user.\n"
            "Examples: /api/reports, /api/version, /swagger/v1/swagger.json, or a full https:// URL.\n"
            "Payloads are sent as JSON for POST, PUT, PATCH, and DELETE custom requests.\n"
            "Use blank Auth Scheme if your API expects the raw key in the configured header."
        )
        ttk.Label(settings_frame, text=help_text, justify=tk.LEFT).grid(
            row=15, column=0, columnspan=2, sticky=tk.W, pady=(8, 12)
        )

        buttons = ttk.Frame(settings_frame)
        buttons.grid(row=16, column=0, columnspan=2, sticky=tk.EW, pady=(8, 0))
        buttons.columnconfigure(0, weight=1)

        ttk.Button(buttons, text="Load Settings", command=self._load_settings_into_form).grid(
            row=0, column=1, padx=(0, 8)
        )
        ttk.Button(buttons, text="Save Settings", style="Primary.TButton", command=self._save_settings).grid(
            row=0, column=2
        )

        preview_frame = ttk.LabelFrame(content, text="Request and Response", style="Section.TLabelframe", padding=14)
        preview_frame.grid(row=0, column=1, sticky="nsew")
        preview_frame.columnconfigure(0, weight=1)
        preview_frame.rowconfigure(3, weight=1)
        preview_frame.rowconfigure(4, weight=1)

        ttk.Label(preview_frame, text="Selected API Request", font=("Segoe UI", 11, "bold")).grid(
            row=0, column=0, sticky=tk.W
        )

        ttk.Button(preview_frame, text="Refresh Preview", command=self._refresh_preview).grid(
            row=1, column=0, sticky=tk.EW, pady=(8, 8)
        )

        preview_text_frame = ttk.Frame(preview_frame)
        preview_text_frame.grid(row=3, column=0, sticky="nsew")
        preview_text_frame.columnconfigure(0, weight=1)
        preview_text_frame.rowconfigure(0, weight=1)

        self.preview_text = tk.Text(preview_text_frame, height=10, wrap=tk.WORD, borderwidth=1, relief=tk.SOLID)
        self.preview_text.grid(row=0, column=0, sticky="nsew")
        preview_scrollbar = ttk.Scrollbar(preview_text_frame, orient=tk.VERTICAL, command=self.preview_text.yview)
        preview_scrollbar.grid(row=0, column=1, sticky="ns")
        self.preview_text.configure(yscrollcommand=preview_scrollbar.set)
        self.preview_text.configure(state=tk.DISABLED)

        response_frame = ttk.LabelFrame(preview_frame, text="Response Received From API", padding=10)
        response_frame.grid(row=4, column=0, sticky="nsew", pady=(12, 0))
        response_frame.columnconfigure(0, weight=1)
        response_frame.rowconfigure(0, weight=1)

        self.result_text = tk.Text(response_frame, height=10, wrap=tk.WORD, borderwidth=1, relief=tk.SOLID)
        self.result_text.grid(row=0, column=0, sticky="nsew")
        response_scrollbar = ttk.Scrollbar(response_frame, orient=tk.VERTICAL, command=self.result_text.yview)
        response_scrollbar.grid(row=0, column=1, sticky="ns")
        self.result_text.configure(yscrollcommand=response_scrollbar.set)
        self._set_result_text("No response received yet. Send a request to see the API response here.")

        test_frame = ttk.LabelFrame(settings_page, text="API Test Options", style="Section.TLabelframe", padding=14)
        test_frame.pack(fill=tk.BOTH, expand=False, pady=(14, 0))
        test_frame.columnconfigure(1, weight=1)
        test_frame.rowconfigure(2, weight=1)

        ttk.Label(test_frame, text="Test Type").grid(row=0, column=0, sticky=tk.W, padx=(0, 12))
        test_combo = ttk.Combobox(
            test_frame,
            textvariable=self.selected_test_var,
            values=[test["label"] for test in PRESET_API_TESTS],
            state="readonly",
        )
        test_combo.grid(row=0, column=1, sticky=tk.EW)
        test_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_preview())

        self.selected_test_button = ttk.Button(
            test_frame,
            text="Send API Request / Run Test",
            style="Primary.TButton",
            command=self._test_api_connection,
        )
        self.selected_test_button.grid(row=0, column=2, sticky=tk.E, padx=(12, 0))
        self.action_buttons.append(self.selected_test_button)

        quick_buttons = ttk.Frame(test_frame)
        quick_buttons.grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=(10, 0))
        for index, test in enumerate(PRESET_API_TESTS[1:]):
            quick_button = ttk.Button(
                quick_buttons,
                text=f"Test {test['label']}",
                command=lambda label=test["label"]: self._run_quick_test(label),
            )
            quick_button.grid(row=0, column=index, padx=(0, 8))
            self.action_buttons.append(quick_button)

        ttk.Button(quick_buttons, text="Clear Results", command=self._clear_results).grid(
            row=0,
            column=len(PRESET_API_TESTS) - 1,
            padx=(4, 0),
        )

        sent_request_frame = ttk.LabelFrame(test_frame, text="Last Sent Request", padding=10)
        sent_request_frame.grid(row=2, column=0, columnspan=3, sticky="nsew", pady=(10, 0))
        sent_request_frame.columnconfigure(0, weight=1)
        sent_request_frame.rowconfigure(0, weight=1)

        self.sent_request_text = tk.Text(sent_request_frame, height=5, wrap=tk.WORD, borderwidth=1, relief=tk.SOLID)
        self.sent_request_text.grid(row=0, column=0, sticky="nsew")
        sent_request_scrollbar = ttk.Scrollbar(
            sent_request_frame,
            orient=tk.VERTICAL,
            command=self.sent_request_text.yview,
        )
        sent_request_scrollbar.grid(row=0, column=1, sticky="ns")
        self.sent_request_text.configure(yscrollcommand=sent_request_scrollbar.set)
        self._set_sent_request_text("No API request has been sent yet.")

        self._build_report_tab(self.notebook, "report-1", self.report_configs[0])
        self._build_report_tab(self.notebook, "report-2", self.report_configs[1])
        self._build_history_tab(self.notebook)

        status_bar = ttk.Frame(main)
        status_bar.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(status_bar, textvariable=self.status_var, style="Status.TLabel").pack(anchor=tk.W)
        self.bind("<Control-Return>", lambda _event: self._send_custom_api_request())

    def _add_labeled_entry(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.StringVar,
        row: int,
        show: Optional[str] = None,
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=6, padx=(0, 12))
        entry = ttk.Entry(parent, textvariable=variable, show=show)
        entry.grid(row=row, column=1, sticky=tk.EW, pady=6)
        entry.bind("<KeyRelease>", lambda _event: self._refresh_preview())

    def _add_labeled_combo(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.StringVar,
        values: Tuple[str, ...],
        row: int,
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=6, padx=(0, 12))
        combo = ttk.Combobox(parent, textvariable=variable, values=values, state="readonly")
        combo.grid(row=row, column=1, sticky=tk.EW, pady=6)
        combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_preview())

    def _build_report_tab(self, notebook: ttk.Notebook, report_key: str, config: ReportConfig) -> None:
        DEFAULT_OUTPUT_FOLDER.mkdir(parents=True, exist_ok=True)

        page = ttk.Frame(notebook, padding=14)
        notebook.add(page, text=f"{config.name} Bulk Generator")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(5, weight=1)

        state: Dict[str, Any] = {
            "report": config,
            "fallback_report": config,
            "parameter_controls": {},
            "parameters": [] if report_key == "report-1" else list(config.parameters),
            "available_reports": [],
            "report_option_map": {},
            "client": None,
            "loader": None,
            "source": "not connected",
            "queue": [],
            "is_rendered": False,
        }
        self.report_states[report_key] = state

        config_frame = ttk.LabelFrame(page, text="Report Configuration", padding=10)
        config_frame.grid(row=0, column=0, sticky="ew")
        config_frame.columnconfigure(1, weight=1)
        config_frame.columnconfigure(3, weight=1)

        state["name_var"] = tk.StringVar(value=config.name)
        state["id_var"] = tk.StringVar(value=config.id)
        state["dynamic_report_var"] = tk.StringVar()
        state["source_var"] = tk.StringVar(value="Source: not connected")
        ttk.Label(config_frame, text="Display Name").grid(row=0, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Entry(config_frame, textvariable=state["name_var"]).grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(config_frame, text="Report ID / Path").grid(row=0, column=2, sticky=tk.W, padx=(12, 8), pady=4)
        ttk.Entry(config_frame, textvariable=state["id_var"]).grid(row=0, column=3, sticky="ew", pady=4)

        if report_key == "report-1":
            ttk.Label(config_frame, text="Dynamic Report").grid(row=1, column=0, sticky=tk.W, padx=(0, 8), pady=4)
            state["dynamic_report_combo"] = ttk.Combobox(
                config_frame,
                textvariable=state["dynamic_report_var"],
                values=[],
                state="readonly",
            )
            state["dynamic_report_combo"].grid(row=1, column=1, columnspan=3, sticky="ew", pady=4)
            state["dynamic_report_combo"].bind(
                "<<ComboboxSelected>>",
                lambda _event, key=report_key: self._on_dynamic_report_selected(key),
            )

            connect_actions = ttk.Frame(config_frame)
            connect_actions.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(4, 0))
            for column, (label, command) in enumerate(
                [
                    ("Connect / Load Reports", lambda key=report_key: self._connect_report_tab(key)),
                    ("Reload Reports", lambda key=report_key: self._connect_report_tab(key)),
                    ("Load Selected Parameters", lambda key=report_key: self._load_report_parameters(key)),
                    ("Reload All Values", lambda key=report_key: self._reload_all_parameter_values(key)),
                ]
            ):
                button = ttk.Button(connect_actions, text=label, command=command)
                button.grid(row=0, column=column, sticky=tk.W, padx=(0, 8))
                self.bulk_action_buttons.append(button)
            ttk.Label(connect_actions, textvariable=state["source_var"], style="Status.TLabel").grid(
                row=1,
                column=0,
                columnspan=4,
                sticky=tk.W,
                pady=(6, 0),
            )

        output_frame = ttk.LabelFrame(page, text="Output Settings", padding=10)
        output_frame.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        output_frame.columnconfigure(1, weight=1)
        output_frame.columnconfigure(3, weight=1)

        state["output_folder_var"] = tk.StringVar(value=str(DEFAULT_OUTPUT_FOLDER))
        state["output_format_var"] = tk.StringVar(value=config.default_output_format)
        state["filename_pattern_var"] = tk.StringVar(value=config.default_filename_pattern)
        state["mode_var"] = tk.StringVar(value=BULK_GENERATION_MODES[0])
        state["primary_parameter_var"] = tk.StringVar()

        ttk.Label(output_frame, text="Output Folder").grid(row=0, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Entry(output_frame, textvariable=state["output_folder_var"]).grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Button(output_frame, text="Browse", command=lambda: self._browse_output_folder(report_key)).grid(
            row=0,
            column=2,
            sticky=tk.W,
            padx=(8, 8),
            pady=4,
        )
        ttk.Label(output_frame, text="Format").grid(row=0, column=3, sticky=tk.W, padx=(12, 8), pady=4)
        ttk.Combobox(
            output_frame,
            textvariable=state["output_format_var"],
            values=config.output_formats,
            state="readonly",
            width=12,
        ).grid(row=0, column=4, sticky=tk.W, pady=4)

        ttk.Label(output_frame, text="Filename Pattern").grid(row=1, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Entry(output_frame, textvariable=state["filename_pattern_var"]).grid(
            row=1,
            column=1,
            columnspan=2,
            sticky="ew",
            pady=4,
        )
        ttk.Label(output_frame, text="Mode").grid(row=1, column=3, sticky=tk.W, padx=(12, 8), pady=4)
        ttk.Combobox(
            output_frame,
            textvariable=state["mode_var"],
            values=BULK_GENERATION_MODES,
            state="readonly",
            width=24,
        ).grid(row=1, column=4, sticky=tk.W, pady=4)

        ttk.Label(output_frame, text="Primary Bulk Parameter").grid(
            row=2,
            column=0,
            sticky=tk.W,
            padx=(0, 8),
            pady=4,
        )
        state["primary_combo"] = ttk.Combobox(
            output_frame,
            textvariable=state["primary_parameter_var"],
            values=[],
            state="readonly",
        )
        state["primary_combo"].grid(row=2, column=1, sticky="ew", pady=4)

        parameter_frame = ttk.LabelFrame(page, text="Dynamic Report Parameters", padding=10)
        parameter_frame.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        parameter_frame.columnconfigure(1, weight=1)
        state["parameter_frame"] = parameter_frame

        actions = ttk.Frame(page)
        actions.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        actions.columnconfigure(4, weight=1)
        for column, (label, command) in enumerate(
            [
                ("Load Parameters", lambda key=report_key: self._load_report_parameters(key)),
                ("Preview Queue", lambda key=report_key: self._preview_generation_queue(key)),
                ("Start Generation", lambda key=report_key: self._start_generation(key)),
                ("Cancel", self._cancel_generation),
                ("Retry Failed", lambda key=report_key: self._retry_failed_generation(key)),
            ]
        ):
            button = ttk.Button(actions, text=label, command=command)
            button.grid(row=0, column=column, sticky=tk.W, padx=(0, 8))
            if label in {"Start Generation", "Cancel", "Retry Failed"}:
                self.bulk_action_buttons.append(button)

        state["status_var"] = tk.StringVar(value="Load parameters, select values, then preview the queue.")
        ttk.Label(actions, textvariable=state["status_var"], style="Status.TLabel").grid(
            row=1,
            column=0,
            columnspan=5,
            sticky=tk.W,
            pady=(8, 0),
        )

        queue_row = 4
        if report_key == "report-1":
            diagnostic_frame = ttk.LabelFrame(page, text="Report 1 Dynamic Loading Diagnostics", padding=10)
            diagnostic_frame.grid(row=4, column=0, sticky="ew", pady=(10, 0))
            diagnostic_frame.columnconfigure(6, weight=1)
            for column, (label, action) in enumerate(
                [
                    ("Test Connection", "connection"),
                    ("Test Load Reports", "reports"),
                    ("Test Selected Parameters", "parameters"),
                    ("Test Parameter Values", "values"),
                    ("Test Build Queue", "queue"),
                    ("Test One File", "one_file"),
                ]
            ):
                ttk.Button(
                    diagnostic_frame,
                    text=label,
                    command=lambda action=action: self._run_report1_diagnostic(action),
                ).grid(row=0, column=column, sticky=tk.W, padx=(0, 8), pady=(0, 8))

            state["diagnostic_text"] = tk.Text(
                diagnostic_frame,
                height=4,
                wrap=tk.WORD,
                borderwidth=1,
                relief=tk.SOLID,
            )
            state["diagnostic_text"].grid(row=1, column=0, columnspan=7, sticky="ew")
            self._set_report_diagnostic(report_key, "Diagnostics will appear here.")
            queue_row = 5

        queue_frame = ttk.LabelFrame(page, text="Generation Queue Preview / Progress", padding=10)
        queue_frame.grid(row=queue_row, column=0, sticky="nsew", pady=(10, 0))
        queue_frame.columnconfigure(0, weight=1)
        queue_frame.rowconfigure(0, weight=1)

        columns = ("status", "file", "filters", "path", "error")
        tree = ttk.Treeview(queue_frame, columns=columns, show="headings", height=9)
        for column, heading, width in [
            ("status", "Status", 90),
            ("file", "Output File", 180),
            ("filters", "Filters", 260),
            ("path", "Saved Path", 240),
            ("error", "Error", 220),
        ]:
            tree.heading(column, text=heading)
            tree.column(column, width=width, anchor=tk.W)
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(queue_frame, orient=tk.VERTICAL, command=tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scrollbar.set)
        state["queue_tree"] = tree

        self._render_parameter_controls(report_key, state["parameters"])

    def _build_history_tab(self, notebook: ttk.Notebook) -> None:
        page = ttk.Frame(notebook, padding=14)
        notebook.add(page, text="Generation History")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        page.rowconfigure(2, weight=1)

        header = ttk.Frame(page)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text=f"History file: {HISTORY_FILE}", style="Status.TLabel").pack(side=tk.LEFT)
        ttk.Button(header, text="Refresh History", command=self._refresh_history).pack(side=tk.RIGHT)

        columns = ("created_at", "report", "requested", "succeeded", "failed", "status", "folder")
        self.history_tree = ttk.Treeview(page, columns=columns, show="headings", height=10)
        for column, heading, width in [
            ("created_at", "Date/Time", 150),
            ("report", "Report", 160),
            ("requested", "Requested", 80),
            ("succeeded", "Succeeded", 80),
            ("failed", "Failed", 80),
            ("status", "Status", 90),
            ("folder", "Output Folder", 360),
        ]:
            self.history_tree.heading(column, text=heading)
            self.history_tree.column(column, width=width, anchor=tk.W)
        self.history_tree.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        self.history_tree.bind("<<TreeviewSelect>>", lambda _event: self._show_history_details())

        detail_frame = ttk.LabelFrame(page, text="History Details / Failed Errors", padding=10)
        detail_frame.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        detail_frame.columnconfigure(0, weight=1)
        detail_frame.rowconfigure(0, weight=1)
        self.history_detail_text = tk.Text(detail_frame, height=8, wrap=tk.WORD, borderwidth=1, relief=tk.SOLID)
        self.history_detail_text.grid(row=0, column=0, sticky="nsew")
        detail_scrollbar = ttk.Scrollbar(detail_frame, orient=tk.VERTICAL, command=self.history_detail_text.yview)
        detail_scrollbar.grid(row=0, column=1, sticky="ns")
        self.history_detail_text.configure(yscrollcommand=detail_scrollbar.set)
        self.history_runs = []
        self._refresh_history()

    def _browse_output_folder(self, report_key: str) -> None:
        state = self.report_states[report_key]
        folder = filedialog.askdirectory(initialdir=state["output_folder_var"].get() or str(DEFAULT_OUTPUT_FOLDER))
        if folder:
            state["output_folder_var"].set(folder)

    def _report_option_label(self, report: ReportConfig, source: str) -> str:
        source_label = "Mock" if source == "mock" else "Fallback" if source == "fallback" else "Seal"
        return f"[{source_label}] {report.name} ({report.id})"

    def _make_dynamic_loader(self):
        settings, error = self._collect_settings_from_form()
        if error:
            raise RuntimeError(error)
        assert settings is not None
        client = self._build_bulk_client()
        source = "mock" if settings.mock_mode_enabled else "real"
        return DynamicReportLoader(
            client=client,
            fallback_reports=default_report_configs(),
            allow_fallback=settings.mock_mode_enabled,
            source=source,
        )

    def _connect_report_tab(self, report_key: str) -> None:
        state = self.report_states[report_key]
        state["status_var"].set("Connecting to Seal and loading reports...")
        state["source_var"].set("Source: connecting...")
        self._set_report_diagnostic(report_key, "Connecting and loading report list...")
        try:
            loader = self._make_dynamic_loader()
        except Exception as exc:
            self._finish_report_connect(report_key, None, [], "error", str(exc))
            return

        thread = threading.Thread(target=self._connect_report_tab_worker, args=(report_key, loader), daemon=True)
        thread.start()

    def _connect_report_tab_worker(self, report_key: str, loader: DynamicReportLoader) -> None:
        try:
            result = loader.connect_and_load_reports()
            self.after(0, lambda: self._finish_report_connect(report_key, loader, result.reports, result.source, None))
        except Exception as exc:
            error_text = str(exc)
            self.after(0, lambda error_text=error_text: self._finish_report_connect(report_key, None, [], "error", error_text))

    def _finish_report_connect(
        self,
        report_key: str,
        loader: Optional[DynamicReportLoader],
        reports: List[ReportConfig],
        source: str,
        error: Optional[str],
    ) -> None:
        state = self.report_states[report_key]
        if error:
            state["status_var"].set(f"Connect failed: {error}")
            state["source_var"].set("Source: not connected")
            self._set_report_diagnostic(report_key, f"FAILED: Connect/load reports\n{error}")
            return

        state["loader"] = loader
        state["client"] = loader.client if loader is not None else None
        state["available_reports"] = reports
        state["source"] = source
        option_map = {self._report_option_label(report, source): report for report in reports}
        state["report_option_map"] = option_map
        state["dynamic_report_combo"].configure(values=list(option_map.keys()))
        state["source_var"].set(
            f"Source: {'mock mode' if source == 'mock' else source}; reports loaded: {len(reports)}"
        )
        if not reports:
            state["status_var"].set("Connected, but no reports were returned.")
            self._set_report_diagnostic(report_key, "PASSED connection, but report list was empty.")
            return

        first_label = next(iter(option_map))
        state["dynamic_report_var"].set(first_label)
        self._select_dynamic_report(report_key, option_map[first_label])
        state["status_var"].set(f"Connected. Loaded {len(reports)} reports. Loading selected report parameters...")
        self._set_report_diagnostic(report_key, f"PASSED: Loaded {len(reports)} report options from {source}.")
        self._load_report_parameters(report_key)

    def _on_dynamic_report_selected(self, report_key: str) -> None:
        state = self.report_states[report_key]
        selected = state["dynamic_report_var"].get()
        report = state.get("report_option_map", {}).get(selected)
        if report is None:
            return
        self._select_dynamic_report(report_key, report)
        self._load_report_parameters(report_key)

    def _select_dynamic_report(self, report_key: str, report: ReportConfig) -> None:
        state = self.report_states[report_key]
        state["report"] = report
        state["name_var"].set(report.name)
        state["id_var"].set(report.id)
        state["parameters"] = []
        state["queue"] = []
        self._refresh_queue_tree(report_key)

    def _build_bulk_client(self):
        settings, error = self._collect_settings_from_form()
        if error:
            raise RuntimeError(error)
        assert settings is not None
        if settings.mock_mode_enabled:
            return MockSealReportClient(settings.mock_mode)
        return SealReportRealClient(
            base_url=settings.base_url,
            headers=self._build_headers(settings),
            auth=self._build_auth(settings),
            timeout_seconds=settings.timeout_seconds,
            verify_ssl=settings.verify_ssl,
        )

    def _current_report_config(self, report_key: str) -> ReportConfig:
        state = self.report_states[report_key]
        report: ReportConfig = state["report"]
        return ReportConfig(
            id=state["id_var"].get().strip() or report.id,
            name=state["name_var"].get().strip() or report.name,
            report_path=state["id_var"].get().strip() or report.report_path,
            output_formats=report.output_formats,
            parameters=state.get("parameters", report.parameters),
            default_output_format=state["output_format_var"].get(),
            default_filename_pattern=state["filename_pattern_var"].get(),
            metadata_endpoint=report.metadata_endpoint,
            values_endpoint_template=report.values_endpoint_template,
            generation_endpoint=report.generation_endpoint,
        )

    def _load_report_parameters(self, report_key: str) -> None:
        state = self.report_states[report_key]
        report = self._current_report_config(report_key)
        state["status_var"].set(f"Loading parameters and values for {report.name}...")
        self._set_report_diagnostic(report_key, f"Loading parameters for {report.name}...")
        try:
            loader = state.get("loader") or self._make_dynamic_loader()
        except Exception as exc:
            self._finish_load_report_parameters(report_key, report, [], {}, "error", str(exc))
            return
        thread = threading.Thread(
            target=self._load_report_parameters_worker,
            args=(report_key, report, loader),
            daemon=True,
        )
        thread.start()

    def _load_report_parameters_worker(
        self,
        report_key: str,
        report: ReportConfig,
        loader: DynamicReportLoader,
    ) -> None:
        try:
            result = loader.load_parameters_with_values(report, refresh_values=True)
            self.after(
                0,
                lambda: self._finish_load_report_parameters(
                    report_key,
                    report,
                    result.parameters,
                    result.value_errors,
                    result.source,
                    None,
                ),
            )
        except Exception as exc:
            error_text = str(exc)
            self.after(
                0,
                lambda error_text=error_text: self._finish_load_report_parameters(
                    report_key,
                    report,
                    [],
                    {},
                    "fallback",
                    error_text,
                ),
            )

    def _finish_load_report_parameters(
        self,
        report_key: str,
        report: ReportConfig,
        parameters: List[ParameterMetadata],
        value_errors: Dict[str, str],
        source: str,
        error: Optional[str],
    ) -> None:
        state = self.report_states[report_key]
        if error:
            fallback = list(state["fallback_report"].parameters)
            if fallback:
                state["parameters"] = fallback
                self._render_parameter_controls(report_key, fallback, value_errors={})
                state["status_var"].set(f"Parameter load failed; using fallback config. {error}")
                self._set_report_diagnostic(report_key, f"FAILED dynamic metadata; fallback rendered.\n{error}")
                return
            state["parameters"] = []
            self._render_parameter_controls(report_key, [])
            state["status_var"].set(f"Parameter load failed: {error}")
            self._set_report_diagnostic(report_key, f"FAILED: Load parameters\n{error}")
            return

        state["parameters"] = parameters
        self._render_parameter_controls(report_key, parameters, value_errors=value_errors)
        value_error_text = f" Value load warnings: {len(value_errors)}." if value_errors else ""
        state["status_var"].set(f"Loaded {len(parameters)} parameters for {report.name}.{value_error_text}")
        detail_lines = [
            f"PASSED: Loaded {len(parameters)} parameters for {report.name}.",
            f"Source: {source}",
            f"Selectable parameters: {sum(1 for parameter in parameters if parameter_has_selectable_values(parameter))}",
        ]
        if value_errors:
            detail_lines.append("Value load warnings:")
            detail_lines.extend(f"- {name}: {message}" for name, message in value_errors.items())
        self._set_report_diagnostic(report_key, "\n".join(detail_lines))

    def _render_parameter_controls(
        self,
        report_key: str,
        parameters: List[ParameterMetadata],
        value_errors: Optional[Dict[str, str]] = None,
    ) -> None:
        value_errors = value_errors or {}
        state = self.report_states[report_key]
        frame: ttk.LabelFrame = state["parameter_frame"]
        for child in frame.winfo_children():
            child.destroy()
        state["parameter_controls"] = {}
        state["parameter_status_vars"] = {}

        if not parameters:
            ttk.Label(
                frame,
                text="No parameters loaded. Click Connect / Load Reports, then select a report.",
                style="Status.TLabel",
            ).grid(row=0, column=0, columnspan=4, sticky=tk.W, pady=4)
            state["primary_combo"].configure(values=[])
            state["primary_parameter_var"].set("")
            return

        primary_values = []
        for row, parameter in enumerate(parameters):
            label = f"{parameter.display_name}{' *' if parameter.required else ''}"
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky=tk.W, padx=(0, 12), pady=4)
            control_kind = control_kind_for_parameter(parameter)
            status_var = tk.StringVar()
            state["parameter_status_vars"][parameter.parameter_name] = status_var

            if control_kind == "multi":
                control = CheckboxDropdown(frame, parameter.allowed_values)
                default_values = normalize_ui_default(parameter.default_value)
                if default_values:
                    control.set_selected(default_values)
                control.grid(row=row, column=1, sticky="ew", pady=4)
                state["parameter_controls"][parameter.parameter_name] = ("multi", control)
                primary_values.append(parameter.parameter_name)
            elif control_kind == "select":
                variable = tk.StringVar(value=str(parameter.default_value or ""))
                control = ttk.Combobox(frame, textvariable=variable, values=parameter.allowed_values)
                control.grid(row=row, column=1, sticky="ew", pady=4)
                state["parameter_controls"][parameter.parameter_name] = ("string", variable)
            elif control_kind == "bool":
                variable = tk.BooleanVar(value=bool(parameter.default_value))
                control = ttk.Checkbutton(frame, variable=variable)
                control.grid(row=row, column=1, sticky=tk.W, pady=4)
                state["parameter_controls"][parameter.parameter_name] = ("bool", variable)
            elif control_kind == "number":
                variable = tk.StringVar(value=str(parameter.default_value or ""))
                control = ttk.Spinbox(frame, textvariable=variable, from_=-999999999, to=999999999)
                control.grid(row=row, column=1, sticky="ew", pady=4)
                state["parameter_controls"][parameter.parameter_name] = ("string", variable)
            else:
                variable = tk.StringVar(value=str(parameter.default_value or ""))
                control = ttk.Entry(frame, textvariable=variable)
                control.grid(row=row, column=1, sticky="ew", pady=4)
                state["parameter_controls"][parameter.parameter_name] = ("string", variable)

            if parameter_has_selectable_values(parameter):
                ttk.Button(
                    frame,
                    text="Reload Values",
                    command=lambda name=parameter.parameter_name: self._reload_parameter_values(report_key, name),
                ).grid(row=row, column=2, sticky=tk.W, padx=(8, 0), pady=4)
                if parameter.parameter_name in value_errors:
                    status_var.set(f"Value load failed: {value_errors[parameter.parameter_name]}")
                elif parameter.allowed_values:
                    status_var.set(f"{len(parameter.allowed_values)} values loaded")
                else:
                    status_var.set("No values returned")
                ttk.Label(frame, textvariable=status_var, style="Status.TLabel").grid(
                    row=row,
                    column=3,
                    sticky=tk.W,
                    padx=(8, 0),
                    pady=4,
                )

        state["primary_combo"].configure(values=primary_values)
        if primary_values and state["primary_parameter_var"].get() not in primary_values:
            state["primary_parameter_var"].set(primary_values[0])
        if not primary_values:
            state["primary_parameter_var"].set("")

    def _reload_parameter_values(self, report_key: str, parameter_name: str) -> None:
        state = self.report_states[report_key]
        status_var = state.get("parameter_status_vars", {}).get(parameter_name)
        if status_var is not None:
            status_var.set("Loading values...")
        try:
            loader = state.get("loader") or self._make_dynamic_loader()
            report = self._current_report_config(report_key)
        except Exception as exc:
            self._finish_reload_parameter_values(report_key, parameter_name, None, str(exc))
            return
        thread = threading.Thread(
            target=self._reload_parameter_values_worker,
            args=(report_key, report, parameter_name, loader),
            daemon=True,
        )
        thread.start()

    def _reload_parameter_values_worker(
        self,
        report_key: str,
        report: ReportConfig,
        parameter_name: str,
        loader: DynamicReportLoader,
    ) -> None:
        state = self.report_states[report_key]
        try:
            parameters = state.get("parameters", [])
            parameter = next(parameter for parameter in parameters if parameter.parameter_name == parameter_name)
            errors = loader.load_values_for_parameters(report.id, [parameter], refresh_values=True)
            error = errors.get(parameter_name)
            self.after(0, lambda: self._finish_reload_parameter_values(report_key, parameter_name, parameter, error))
        except Exception as exc:
            error_text = str(exc)
            self.after(
                0,
                lambda error_text=error_text: self._finish_reload_parameter_values(
                    report_key,
                    parameter_name,
                    None,
                    error_text,
                ),
            )

    def _finish_reload_parameter_values(
        self,
        report_key: str,
        parameter_name: str,
        parameter: Optional[ParameterMetadata],
        error: Optional[str],
    ) -> None:
        state = self.report_states[report_key]
        status_var = state.get("parameter_status_vars", {}).get(parameter_name)
        if error:
            if status_var is not None:
                status_var.set(f"Value load failed: {error}")
            self._set_report_diagnostic(report_key, f"FAILED: Reload values for {parameter_name}\n{error}")
            return

        selections = self._collect_parameter_selections(report_key)
        self._render_parameter_controls(report_key, state.get("parameters", []))
        self._apply_parameter_selections(report_key, selections)
        count = len(parameter.allowed_values) if parameter is not None else 0
        self._set_report_diagnostic(report_key, f"PASSED: Reloaded {count} values for {parameter_name}.")

    def _reload_all_parameter_values(self, report_key: str) -> None:
        state = self.report_states[report_key]
        parameters = [
            parameter
            for parameter in state.get("parameters", [])
            if parameter_has_selectable_values(parameter)
        ]
        if not parameters:
            state["status_var"].set("No selectable parameters are loaded.")
            return
        for parameter in parameters:
            status_var = state.get("parameter_status_vars", {}).get(parameter.parameter_name)
            if status_var is not None:
                status_var.set("Loading values...")
        try:
            loader = state.get("loader") or self._make_dynamic_loader()
            report = self._current_report_config(report_key)
        except Exception as exc:
            self._finish_reload_all_parameter_values(report_key, {"all": str(exc)})
            return
        thread = threading.Thread(
            target=self._reload_all_parameter_values_worker,
            args=(report_key, report, loader),
            daemon=True,
        )
        thread.start()

    def _reload_all_parameter_values_worker(
        self,
        report_key: str,
        report: ReportConfig,
        loader: DynamicReportLoader,
    ) -> None:
        state = self.report_states[report_key]
        try:
            errors = loader.load_values_for_parameters(report.id, state.get("parameters", []), refresh_values=True)
            self.after(0, lambda: self._finish_reload_all_parameter_values(report_key, errors))
        except Exception as exc:
            error_text = str(exc)
            self.after(
                0,
                lambda error_text=error_text: self._finish_reload_all_parameter_values(report_key, {"all": error_text}),
            )

    def _finish_reload_all_parameter_values(self, report_key: str, errors: Dict[str, str]) -> None:
        state = self.report_states[report_key]
        selections = self._collect_parameter_selections(report_key)
        self._render_parameter_controls(report_key, state.get("parameters", []), value_errors=errors)
        self._apply_parameter_selections(report_key, selections)
        loaded_count = sum(
            len(parameter.allowed_values)
            for parameter in state.get("parameters", [])
            if parameter_has_selectable_values(parameter)
        )
        if errors:
            state["status_var"].set(f"Reloaded parameter values with {len(errors)} warning(s).")
            self._set_report_diagnostic(
                report_key,
                "FAILED/WARNINGS: Reload all values\n"
                + "\n".join(f"- {name}: {message}" for name, message in errors.items()),
            )
        else:
            state["status_var"].set(f"Reloaded all selectable values. Total values: {loaded_count}.")
            self._set_report_diagnostic(report_key, f"PASSED: Reloaded all selectable values. Total: {loaded_count}.")

    def _set_report_diagnostic(self, report_key: str, text: str) -> None:
        diagnostic = self.report_states.get(report_key, {}).get("diagnostic_text")
        if diagnostic is None:
            return
        diagnostic.configure(state=tk.NORMAL)
        diagnostic.delete("1.0", tk.END)
        diagnostic.insert(tk.END, text)
        diagnostic.configure(state=tk.DISABLED)

    def _run_report1_diagnostic(self, action: str) -> None:
        self._set_report_diagnostic("report-1", f"Running diagnostic: {action}...")
        if action == "queue":
            queue = self._preview_generation_queue("report-1")
            if queue:
                self._set_report_diagnostic("report-1", f"PASSED: Queue contains {len(queue)} separate file/API call(s).")
            else:
                self._set_report_diagnostic("report-1", "FAILED: Queue was not built. Check required filters.")
            return
        if action == "one_file":
            queue = self._preview_generation_queue("report-1")
            if not queue:
                self._set_report_diagnostic("report-1", "FAILED: Queue was not built. Select enough values first.")
                return
            try:
                loader = self.report_states["report-1"].get("loader") or self._make_dynamic_loader()
            except Exception as exc:
                self._set_report_diagnostic("report-1", f"FAILED: one_file\n{exc}")
                return
            thread = threading.Thread(
                target=self._run_report1_one_file_diagnostic_worker,
                args=(loader, queue[0]),
                daemon=True,
            )
            thread.start()
            return
        report = self._current_report_config("report-1") if action in {"parameters", "values"} else None
        try:
            loader = self.report_states["report-1"].get("loader") or self._make_dynamic_loader()
        except Exception as exc:
            self._set_report_diagnostic("report-1", f"FAILED: {action}\n{exc}")
            return
        thread = threading.Thread(target=self._run_report1_diagnostic_worker, args=(action, loader, report), daemon=True)
        thread.start()

    def _run_report1_one_file_diagnostic_worker(
        self,
        loader: DynamicReportLoader,
        item: GenerationQueueItem,
    ) -> None:
        try:
            generator = BulkReportGenerator(loader.client, rate_limit_seconds=0)
            generator.generate([item])
            if item.status != "success":
                raise RuntimeError(item.error_message or "One-file generation failed.")
            self.after(
                0,
                lambda: self._set_report_diagnostic(
                    "report-1",
                    f"PASSED: Generated one test file: {item.generated_file_path}",
                ),
            )
        except Exception as exc:
            error_text = str(exc)
            self.after(0, lambda error_text=error_text: self._set_report_diagnostic("report-1", f"FAILED: one_file\n{error_text}"))

    def _run_report1_diagnostic_worker(
        self,
        action: str,
        loader: DynamicReportLoader,
        report: Optional[ReportConfig] = None,
    ) -> None:
        report_key = "report-1"
        try:
            state = self.report_states[report_key]
            if action == "connection":
                if not loader.client.test_connection():
                    raise RuntimeError("Connection test returned false.")
                message = "PASSED: Connection test succeeded."
            elif action == "reports":
                result = loader.connect_and_load_reports()
                message = f"PASSED: Loaded {len(result.reports)} reports from {result.source}."
            elif action == "parameters":
                assert report is not None
                result = loader.load_parameters_with_values(report, refresh_values=False)
                message = f"PASSED: Loaded {len(result.parameters)} parameters for {report.name}."
            elif action == "values":
                assert report is not None
                parameters = state.get("parameters") or loader.load_parameters_with_values(report, refresh_values=False).parameters
                errors = loader.load_values_for_parameters(report.id, parameters, refresh_values=True)
                selectable = [parameter for parameter in parameters if parameter_has_selectable_values(parameter)]
                loaded_values = sum(len(parameter.allowed_values) for parameter in selectable)
                if errors:
                    raise RuntimeError(
                        f"Loaded {loaded_values} values but {len(errors)} parameter(s) failed: {errors}"
                    )
                message = f"PASSED: Loaded {loaded_values} values across {len(selectable)} selectable parameters."
            else:
                raise RuntimeError(f"Unknown diagnostic action: {action}")
            self.after(0, lambda: self._set_report_diagnostic(report_key, message))
        except Exception as exc:
            error_text = str(exc)
            self.after(0, lambda error_text=error_text: self._set_report_diagnostic(report_key, f"FAILED: {action}\n{error_text}"))

    def _collect_parameter_selections(self, report_key: str) -> Dict[str, Any]:
        state = self.report_states[report_key]
        selections: Dict[str, Any] = {}
        for parameter_name, (control_kind, control) in state["parameter_controls"].items():
            if control_kind == "multi":
                selections[parameter_name] = control.get_selected()
            elif control_kind == "bool":
                selections[parameter_name] = control.get()
            else:
                selections[parameter_name] = control.get().strip()
        return selections

    def _apply_parameter_selections(self, report_key: str, selections: Dict[str, Any]) -> None:
        state = self.report_states[report_key]
        for parameter_name, selected_value in selections.items():
            control_info = state["parameter_controls"].get(parameter_name)
            if control_info is None:
                continue
            control_kind, control = control_info
            if control_kind == "multi":
                control.set_selected(selected_value if isinstance(selected_value, list) else [str(selected_value)])
            elif control_kind == "bool":
                control.set(bool(selected_value))
            else:
                control.set(str(selected_value))

    def _preview_generation_queue(self, report_key: str) -> List[GenerationQueueItem]:
        state = self.report_states[report_key]
        report = self._current_report_config(report_key)
        output_folder = Path(state["output_folder_var"].get().strip())
        queue, errors = build_generation_queue(
            report=report,
            selections=self._collect_parameter_selections(report_key),
            mode=state["mode_var"].get(),
            primary_parameter=state["primary_parameter_var"].get(),
            output_folder=output_folder,
            output_format=state["output_format_var"].get(),
            filename_pattern=state["filename_pattern_var"].get(),
        )
        if errors:
            messagebox.showerror("Cannot Build Queue", "\n".join(errors))
            state["status_var"].set("Queue validation failed.")
            return []
        state["queue"] = queue
        self.current_queues[report_key] = queue
        self._refresh_queue_tree(report_key)
        state["status_var"].set(f"Preview ready: {len(queue)} separate API calls/files.")
        return queue

    def _refresh_queue_tree(self, report_key: str) -> None:
        state = self.report_states[report_key]
        tree: ttk.Treeview = state["queue_tree"]
        tree.delete(*tree.get_children())
        for item in state.get("queue", []):
            tree.insert(
                "",
                tk.END,
                iid=item.id,
                values=(
                    item.status,
                    item.output_filename,
                    json.dumps(item.filters, ensure_ascii=False),
                    item.generated_file_path or item.output_path,
                    item.error_message,
                ),
            )

    def _update_queue_item(self, report_key: str, item: GenerationQueueItem) -> None:
        state = self.report_states[report_key]
        tree: ttk.Treeview = state["queue_tree"]
        if tree.exists(item.id):
            tree.item(
                item.id,
                values=(
                    item.status,
                    item.output_filename,
                    json.dumps(item.filters, ensure_ascii=False),
                    item.generated_file_path or item.output_path,
                    item.error_message,
                ),
            )
        completed = sum(1 for queue_item in state.get("queue", []) if queue_item.status in {"success", "failed", "cancelled"})
        total = len(state.get("queue", []))
        state["status_var"].set(f"Generation progress: {completed}/{total} complete.")

    def _start_generation(self, report_key: str) -> None:
        if self.is_generating:
            messagebox.showwarning("Generation Running", "A generation job is already running.")
            return

        queue = self.report_states[report_key].get("queue") or self._preview_generation_queue(report_key)
        if not queue:
            return
        if len(queue) > LARGE_QUEUE_WARNING_THRESHOLD and not messagebox.askyesno(
            "Large Generation Queue",
            f"This will generate {len(queue)} separate files/API calls. Continue?",
        ):
            return

        try:
            client = self._build_bulk_client()
        except Exception as exc:
            messagebox.showerror("Not Connected", f"Could not create API client.\n\n{exc}")
            return

        self.is_generating = True
        self.cancel_generation_event.clear()
        generator = BulkReportGenerator(client, cancel_event=self.cancel_generation_event)
        self.report_states[report_key]["status_var"].set(f"Generating {len(queue)} files...")

        thread = threading.Thread(
            target=self._run_bulk_generation,
            args=(report_key, generator, queue),
            daemon=True,
        )
        thread.start()

    def _run_bulk_generation(
        self,
        report_key: str,
        generator: BulkReportGenerator,
        queue: List[GenerationQueueItem],
    ) -> None:
        def on_progress(item: GenerationQueueItem) -> None:
            self.after(0, lambda item=item: self._update_queue_item(report_key, item))

        generator.generate(queue, progress_callback=on_progress)
        self.after(0, lambda: self._finish_bulk_generation(report_key, queue))

    def _finish_bulk_generation(self, report_key: str, queue: List[GenerationQueueItem]) -> None:
        self.is_generating = False
        self._refresh_queue_tree(report_key)
        output_folder = self.report_states[report_key]["output_folder_var"].get()
        self.history_store.append(make_history_run(queue, output_folder))
        succeeded = sum(1 for item in queue if item.status == "success")
        failed = sum(1 for item in queue if item.status in {"failed", "cancelled"})
        self.report_states[report_key]["status_var"].set(f"Generation finished. Success: {succeeded}, Failed: {failed}.")
        self._refresh_history()

    def _cancel_generation(self) -> None:
        self.cancel_generation_event.set()
        self.status_var.set("Cancellation requested. Current item will finish before stopping.")

    def _retry_failed_generation(self, report_key: str) -> None:
        state = self.report_states[report_key]
        failed_items = [item for item in state.get("queue", []) if item.status == "failed"]
        if not failed_items:
            messagebox.showinfo("Retry Failed", "There are no failed items to retry.")
            return
        for item in failed_items:
            item.status = "pending"
            item.error_message = ""
            item.completed_at = ""
        state["queue"] = failed_items
        self._refresh_queue_tree(report_key)
        self._start_generation(report_key)

    def _refresh_history(self) -> None:
        if not hasattr(self, "history_tree"):
            return
        self.history_runs = self.history_store.load()
        self.history_tree.delete(*self.history_tree.get_children())
        for index, run in enumerate(self.history_runs):
            self.history_tree.insert(
                "",
                tk.END,
                iid=str(index),
                values=(
                    run.created_at,
                    run.report_name,
                    run.requested_count,
                    run.succeeded_count,
                    run.failed_count,
                    run.status,
                    run.output_folder,
                ),
            )

    def _show_history_details(self) -> None:
        selection = self.history_tree.selection()
        if not selection:
            return
        run = self.history_runs[int(selection[0])]
        failed_lines = [
            f"{item.output_filename}: {item.error_message}"
            for item in run.items
            if item.status in {"failed", "cancelled"}
        ]
        details = (
            f"Run: {run.id}\n"
            f"Created: {run.created_at}\n"
            f"Report: {run.report_name}\n"
            f"Requested: {run.requested_count}\n"
            f"Succeeded: {run.succeeded_count}\n"
            f"Failed/Cancelled: {run.failed_count}\n"
            f"Output Folder: {run.output_folder}\n\n"
            "Failed Errors:\n"
            f"{chr(10).join(failed_lines) if failed_lines else 'None'}"
        )
        self.history_detail_text.configure(state=tk.NORMAL)
        self.history_detail_text.delete("1.0", tk.END)
        self.history_detail_text.insert(tk.END, details)
        self.history_detail_text.configure(state=tk.DISABLED)

    def _load_settings(self) -> ApiSettings:
        if not SETTINGS_FILE.exists():
            return ApiSettings()

        try:
            with SETTINGS_FILE.open("r", encoding="utf-8") as file:
                data = json.load(file)

            defaults = asdict(ApiSettings())
            secret_fields = {"api_key", "username", "password"}
            file_values = {
                key: value
                for key, value in data.items()
                if key in defaults and key not in secret_fields
            }
            settings = ApiSettings(**{**defaults, **file_values})

            # Backward compatibility: old versions stored api_key directly in JSON.
            if isinstance(data.get("api_key"), str):
                settings.api_key = data["api_key"]

            secrets = data.get("secrets", {})
            settings.api_key = _unprotect_secret(secrets.get("api_key")) or settings.api_key
            settings.username = _unprotect_secret(secrets.get("username"))
            settings.password = _unprotect_secret(secrets.get("password"))

            if settings.auth_mode not in AUTH_MODES:
                settings.auth_mode = AUTH_MODE_API_KEY
            if settings.test_method not in HTTP_METHODS:
                settings.test_method = "GET"

            return settings
        except Exception as exc:
            messagebox.showwarning("Load Settings", f"Could not load settings. Defaults will be used.\n\n{exc}")
            return ApiSettings()

    def _load_settings_into_form(self) -> None:
        settings = self._load_settings()
        self.base_url_var.set(settings.base_url)
        self.api_key_var.set(settings.api_key)
        self.username_var.set(settings.username)
        self.password_var.set(settings.password)
        self.auth_mode_var.set(settings.auth_mode)
        self.timeout_var.set(str(settings.timeout_seconds))
        self.verify_ssl_var.set(settings.verify_ssl)
        self.test_endpoint_var.set(settings.test_endpoint)
        self.test_method_var.set(settings.test_method)
        self.auth_header_name_var.set(settings.auth_header_name)
        self.auth_scheme_var.set(settings.auth_scheme)
        self.mock_mode_enabled_var.set(settings.mock_mode_enabled)
        self.mock_mode_var.set(settings.mock_mode if settings.mock_mode in MOCK_MODES else "success")
        self.request_body_text.delete("1.0", tk.END)
        self.request_body_text.insert(tk.END, settings.request_body)
        self._refresh_preview()
        self.status_var.set(f"Settings loaded from {SETTINGS_FILE}")

    def _collect_settings_from_form(self) -> Tuple[Optional[ApiSettings], Optional[str]]:
        base_url = self.base_url_var.get().strip().rstrip("/")
        api_key = self.api_key_var.get().strip()
        username = self.username_var.get().strip()
        password = self.password_var.get()
        auth_mode = self.auth_mode_var.get().strip() or AUTH_MODE_API_KEY
        test_endpoint = self.test_endpoint_var.get().strip()
        test_method = self.test_method_var.get().strip().upper() or "GET"
        request_body = self.request_body_text.get("1.0", tk.END).strip()
        auth_header_name = self.auth_header_name_var.get().strip() or "Authorization"
        auth_scheme = self.auth_scheme_var.get().strip()
        mock_mode = self.mock_mode_var.get().strip() or "success"

        if not base_url:
            return None, "Base API URL is required."

        if not base_url.startswith(("http://", "https://")):
            return None, "Base API URL must start with http:// or https://."

        if auth_mode not in AUTH_MODES:
            return None, "Choose a valid authentication mode."

        if auth_mode == AUTH_MODE_BASIC and not username:
            return None, "Username is required when Basic authentication is selected."

        if mock_mode not in MOCK_MODES:
            return None, "Choose a valid mock scenario."

        if test_method not in HTTP_METHODS:
            return None, "Choose a valid HTTP method."

        if not test_endpoint:
            return None, "Custom test endpoint is required."

        if not test_endpoint.startswith(("http://", "https://", "/")):
            test_endpoint = f"/{test_endpoint}"

        try:
            timeout_seconds = int(self.timeout_var.get().strip())
            if timeout_seconds <= 0:
                raise ValueError
        except ValueError:
            return None, "Timeout seconds must be a positive whole number."

        settings = ApiSettings(
            base_url=base_url,
            api_key=api_key,
            username=username,
            password=password,
            auth_mode=auth_mode,
            timeout_seconds=timeout_seconds,
            verify_ssl=self.verify_ssl_var.get(),
            test_endpoint=test_endpoint,
            test_method=test_method,
            request_body=request_body,
            auth_header_name=auth_header_name,
            auth_scheme=auth_scheme,
            mock_mode_enabled=self.mock_mode_enabled_var.get(),
            mock_mode=mock_mode,
        )
        return settings, None

    def _settings_to_file_data(self, settings: ApiSettings) -> Dict[str, Any]:
        data = asdict(settings)
        secrets = {
            "api_key": _protect_secret(settings.api_key),
            "username": _protect_secret(settings.username),
            "password": _protect_secret(settings.password),
        }

        for secret_name in secrets:
            data.pop(secret_name, None)

        data["secrets"] = secrets
        data["secrets_storage"] = "windows_dpapi_current_user"
        return data

    def _save_settings(self) -> None:
        settings, error = self._collect_settings_from_form()
        if error:
            messagebox.showerror("Invalid Settings", error)
            return

        assert settings is not None
        try:
            data = self._settings_to_file_data(settings)
            with SETTINGS_FILE.open("w", encoding="utf-8") as file:
                json.dump(data, file, indent=2)
        except Exception as exc:
            messagebox.showerror("Save Failed", f"Settings could not be saved securely.\n\n{exc}")
            return

        self.status_var.set("Settings saved successfully with encrypted credentials.")
        messagebox.showinfo(
            "Settings Saved",
            "Your Seal Reports API settings have been saved. Credentials were encrypted for this Windows user.",
        )
        self._refresh_preview()

    def _build_headers(self, settings: ApiSettings) -> Dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

        if settings.auth_mode == AUTH_MODE_API_KEY and settings.api_key:
            if settings.auth_scheme:
                headers[settings.auth_header_name] = f"{settings.auth_scheme} {settings.api_key}"
            else:
                headers[settings.auth_header_name] = settings.api_key

        return headers

    def _build_auth(self, settings: ApiSettings) -> Optional[Tuple[str, str]]:
        if settings.auth_mode == AUTH_MODE_BASIC:
            return settings.username, settings.password
        return None

    def _build_test_url(self, settings: ApiSettings, endpoint_override: Optional[str] = None) -> str:
        endpoint = endpoint_override if endpoint_override is not None else settings.test_endpoint
        endpoint = endpoint.strip()

        if endpoint.startswith(("http://", "https://")):
            return endpoint

        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"

        if endpoint == "/":
            return settings.base_url

        return f"{settings.base_url}{endpoint}"

    def _get_selected_test(self) -> Dict[str, Any]:
        selected_label = self.selected_test_var.get()
        for test in PRESET_API_TESTS:
            if test["label"] == selected_label:
                return test
        return PRESET_API_TESTS[0]

    def _get_request_parts(self, settings: ApiSettings, selected_test: Dict[str, Any]) -> Tuple[str, str, str]:
        if selected_test["label"] == PRESET_API_TESTS[0]["label"]:
            return settings.test_method, settings.test_endpoint, settings.request_body

        method = selected_test["method"] or settings.test_method
        endpoint = selected_test["endpoint"] or settings.test_endpoint
        body = selected_test["body"] or ""
        return method, endpoint, body or ""

    def _validate_payload_for_request(self, method: str, body: str) -> Tuple[Optional[Any], Optional[str]]:
        if not body:
            return None, None

        if method == "GET":
            return None, "GET requests do not send JSON payloads. Choose POST, PUT, PATCH, or DELETE."

        try:
            return json.loads(body), None
        except json.JSONDecodeError as exc:
            return None, f"Request payload must be valid JSON before it can be sent.\n\n{exc}"

    def _payload_preview_status(self, method: str, body: str) -> str:
        if not body:
            return "Payload: none"

        if method == "GET":
            return "Payload: not sent for GET. Choose POST, PUT, PATCH, or DELETE to send it."

        try:
            json.loads(body)
        except json.JSONDecodeError as exc:
            return f"Payload: invalid JSON ({exc.msg} at line {exc.lineno}, column {exc.colno})"

        return "Payload: valid JSON and will be sent"

    def _safe_headers_for_preview(self, settings: ApiSettings) -> Dict[str, str]:
        safe_headers = self._build_headers(settings)
        if settings.auth_header_name in safe_headers and settings.api_key:
            safe_headers[settings.auth_header_name] = safe_headers[settings.auth_header_name].replace(
                settings.api_key,
                "********",
            )
        if settings.auth_mode == AUTH_MODE_BASIC:
            safe_headers["Authorization"] = f"Basic {settings.username}:********"
        return safe_headers

    def _refresh_preview(self) -> None:
        settings, error = self._collect_settings_from_form()

        if error or settings is None:
            preview = f"Settings are incomplete: {error or 'Unknown error'}"
        else:
            selected_test = self._get_selected_test()
            method, endpoint, body = self._get_request_parts(settings, selected_test)
            url = self._build_test_url(settings, endpoint)
            preview = (
                f"{method} request preview\n\n"
                f"Test:\n{selected_test['label']}\n\n"
                f"Purpose:\n{selected_test['description']}\n\n"
                f"URL:\n{url}\n\n"
                "Headers:\n"
                f"{json.dumps(self._safe_headers_for_preview(settings), indent=2)}\n\n"
                f"Timeout: {settings.timeout_seconds} seconds\n"
                f"Verify SSL: {settings.verify_ssl}\n"
                f"{self._payload_preview_status(method, body)}\n\n"
                "Request Body:\n"
                f"{body if body else 'No request body.'}"
            )

        self.preview_text.configure(state=tk.NORMAL)
        self.preview_text.delete("1.0", tk.END)
        self.preview_text.insert(tk.END, preview)
        self.preview_text.configure(state=tk.DISABLED)

    def _set_result_text(self, text: str) -> None:
        self.result_text.configure(state=tk.NORMAL)
        self.result_text.delete("1.0", tk.END)
        self.result_text.insert(tk.END, text)
        self.result_text.configure(state=tk.DISABLED)

    def _set_sent_request_text(self, text: str) -> None:
        self.sent_request_text.configure(state=tk.NORMAL)
        self.sent_request_text.delete("1.0", tk.END)
        self.sent_request_text.insert(tk.END, text)
        self.sent_request_text.configure(state=tk.DISABLED)

    def _format_sent_request_text(
        self,
        settings: ApiSettings,
        selected_test: Dict[str, Any],
        method: str,
        endpoint: str,
        body: str,
        parsed_payload: Optional[Any],
    ) -> str:
        url = self._build_test_url(settings, endpoint)
        safe_headers = self._safe_headers_for_preview(settings)
        payload_sent = bool(body)

        if payload_sent:
            payload_text = json.dumps(parsed_payload, indent=2)
        else:
            payload_text = "No request body was sent."

        return (
            "Request sent to API.\n\n"
            f"Sent At: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"Test Sent: {selected_test['label']}\n"
            f"Method Sent: {method}\n"
            f"Endpoint Sent: {endpoint}\n"
            f"URL Sent: {url}\n"
            f"Payload Sent: {'Yes' if payload_sent else 'No'}\n"
            f"Timeout: {settings.timeout_seconds} seconds\n"
            f"Verify SSL: {settings.verify_ssl}\n\n"
            "Headers Sent (credentials masked):\n"
            f"{json.dumps(safe_headers, indent=2)}\n\n"
            "Payload JSON Sent:\n"
            f"{payload_text}"
        )

    def _set_testing_state(self, is_testing: bool) -> None:
        self.is_testing = is_testing
        state = tk.DISABLED if is_testing else tk.NORMAL
        for button in self.action_buttons:
            button.configure(state=state)

    def _clear_request_body(self) -> None:
        self.request_body_text.delete("1.0", tk.END)
        self._refresh_preview()

    def _clear_results(self) -> None:
        self._set_sent_request_text("No API request has been sent yet.")
        self._set_result_text("No response received yet. Send a request to see the API response here.")
        self.status_var.set("Ready")

    def _run_quick_test(self, label: str) -> None:
        self.selected_test_var.set(label)
        self._refresh_preview()
        self._test_api_connection()

    def _send_custom_api_request(self) -> None:
        self.selected_test_var.set(PRESET_API_TESTS[0]["label"])
        self._refresh_preview()
        self._test_api_connection()

    def _test_api_connection(self) -> None:
        if self.is_testing:
            return

        settings, error = self._collect_settings_from_form()
        if error:
            messagebox.showerror("Invalid Settings", error)
            return

        if requests is None and not settings.mock_mode_enabled:
            self._set_result_text(
                "The 'requests' package is not installed.\n\n"
                "Install it with:\n"
                "pip install requests"
            )
            return

        assert settings is not None
        selected_test = self._get_selected_test()
        method, endpoint, body = self._get_request_parts(settings, selected_test)
        parsed_payload, payload_error = self._validate_payload_for_request(method, body)
        if payload_error:
            messagebox.showerror("Invalid Payload", payload_error)
            self._refresh_preview()
            return

        self._set_testing_state(True)
        self.status_var.set(f"Running API test: {selected_test['label']}...")
        self._set_sent_request_text(
            self._format_sent_request_text(settings, selected_test, method, endpoint, body, parsed_payload)
        )
        self._set_result_text("Request sent. Waiting for API response...")

        thread = threading.Thread(
            target=self._run_api_test,
            args=(settings, selected_test, parsed_payload),
            daemon=True,
        )
        thread.start()

    def _run_api_test(
        self,
        settings: ApiSettings,
        selected_test: Dict[str, Any],
        parsed_payload: Optional[Any],
    ) -> None:
        method, endpoint, body = self._get_request_parts(settings, selected_test)
        url = self._build_test_url(settings, endpoint)
        headers = self._build_headers(settings)
        auth = self._build_auth(settings)

        try:
            if settings.mock_mode_enabled:
                client = MockSealReportClient(settings.mock_mode)
                if selected_test["label"] == "Reports list":
                    reports = client.get_reports()
                    body_preview = json.dumps([asdict(report) for report in reports], indent=2)
                elif selected_test["label"] == "Configured endpoint" and body:
                    body_preview = client.generate_report("mock-configured-report", parsed_payload or {}, "PDF").decode(
                        "utf-8",
                        errors="replace",
                    )
                else:
                    client.test_connection()
                    body_preview = json.dumps(
                        {
                            "mockMode": settings.mock_mode,
                            "test": selected_test["label"],
                            "success": True,
                        },
                        indent=2,
                    )
                result = (
                    "Response received from mock Seal Reports API.\n\n"
                    "Response Summary:\n"
                    f"Test: {selected_test['label']}\n"
                    f"Method: {method}\n"
                    f"URL: {url}\n"
                    "Status Code: 200\n"
                    "Reason: OK\n"
                    "Success: True\n"
                    f"Request Body Sent: {'Yes' if body else 'No'}\n"
                    "Content-Type: application/json\n"
                    "Elapsed Seconds: 0.000\n\n"
                    "Response Headers Received:\n"
                    "{\n  \"X-Mock-Seal-Reports\": \"true\"\n}\n\n"
                    "Response Body Received:\n"
                    f"{body_preview}"
                )
                status = f"Mock API test succeeded: {selected_test['label']}."
                self.after(0, lambda: self._finish_api_test(result, status))
                return

            request_kwargs: Dict[str, Any] = {
                "method": method,
                "url": url,
                "headers": headers,
                "timeout": settings.timeout_seconds,
                "verify": settings.verify_ssl,
            }
            if auth:
                request_kwargs["auth"] = auth
            if body:
                request_kwargs["json"] = parsed_payload

            response = requests.request(**request_kwargs)

            content_type = response.headers.get("Content-Type", "Unknown")
            response_body = response.text or "No response body."
            body_preview = response_body[:6000]
            if len(response_body) > 6000:
                body_preview += "\n\n... response body truncated after 6000 characters ..."
            result = (
                "Response received from API.\n\n"
                "Response Summary:\n"
                f"Test: {selected_test['label']}\n"
                f"Method: {method}\n"
                f"URL: {url}\n"
                f"Status Code: {response.status_code}\n"
                f"Reason: {response.reason}\n"
                f"Success: {response.ok}\n"
                f"Request Body Sent: {'Yes' if body else 'No'}\n"
                f"Content-Type: {content_type}\n"
                f"Elapsed Seconds: {response.elapsed.total_seconds():.3f}\n\n"
                "Response Headers Received:\n"
                f"{json.dumps(dict(response.headers), indent=2)}\n\n"
                "Response Body Received:\n"
                f"{body_preview}"
            )

            if response.ok:
                status = f"API test succeeded: {selected_test['label']}."
            else:
                status = f"API responded, but {selected_test['label']} returned a non-success status."

        except Exception as exc:
            result = (
                "API test failed.\n\n"
                f"Test: {selected_test['label']}\n"
                f"Method: {method}\n"
                f"URL: {url}\n"
                f"Error: {exc}"
            )
            status = f"API test failed: {selected_test['label']}."

        self.after(0, lambda: self._finish_api_test(result, status))

    def _finish_api_test(self, result: str, status: str) -> None:
        self._set_result_text(result)
        self.status_var.set(status)
        self._set_testing_state(False)


def main() -> None:
    setup_logging(LOG_FILE)
    app = SealReportApiSettingsApp()
    app.mainloop()


if __name__ == "__main__":
    main()
