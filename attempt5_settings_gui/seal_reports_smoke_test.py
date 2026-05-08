from __future__ import annotations

import json
import os
from pathlib import Path

from seal_reports_api_settings_gui import ApiSettings, SETTINGS_FILE, _unprotect_secret
from seal_reports_bulk import (
    DEFAULT_OUTPUT_FOLDER,
    SealReportRealClient,
    default_report_configs,
    output_extension,
    sanitize_filename,
)


def load_settings() -> ApiSettings:
    settings = ApiSettings(
        base_url=os.getenv("SEAL_BASE_URL", "http://localhost:5000"),
        api_key=os.getenv("SEAL_API_KEY", ""),
        username=os.getenv("SEAL_USERNAME", ""),
        password=os.getenv("SEAL_PASSWORD", ""),
        auth_mode=os.getenv("SEAL_AUTH_MODE", "API Key / Token Header"),
    )
    if SETTINGS_FILE.exists():
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        for key, value in data.items():
            if hasattr(settings, key) and key not in {"api_key", "username", "password", "secrets"}:
                setattr(settings, key, value)
        secrets = data.get("secrets", {})
        settings.api_key = os.getenv("SEAL_API_KEY", _unprotect_secret(secrets.get("api_key")))
        settings.username = os.getenv("SEAL_USERNAME", _unprotect_secret(secrets.get("username")))
        settings.password = os.getenv("SEAL_PASSWORD", _unprotect_secret(secrets.get("password")))

    env_overrides = {
        "SEAL_BASE_URL": "base_url",
        "SEAL_AUTH_MODE": "auth_mode",
        "SEAL_AUTH_HEADER_NAME": "auth_header_name",
        "SEAL_AUTH_SCHEME": "auth_scheme",
        "SEAL_API_KEY": "api_key",
        "SEAL_USERNAME": "username",
        "SEAL_PASSWORD": "password",
    }
    for env_name, attr_name in env_overrides.items():
        value = os.getenv(env_name)
        if value is not None:
            setattr(settings, attr_name, value)

    if os.getenv("SEAL_TIMEOUT_SECONDS"):
        settings.timeout_seconds = int(os.environ["SEAL_TIMEOUT_SECONDS"])
    if os.getenv("SEAL_VERIFY_SSL"):
        settings.verify_ssl = os.environ["SEAL_VERIFY_SSL"].strip().lower() not in {"0", "false", "no"}
    return settings


def main() -> None:
    settings = load_settings()
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    auth = None
    if settings.auth_mode == "API Key / Token Header" and settings.api_key:
        headers[settings.auth_header_name] = (
            f"{settings.auth_scheme} {settings.api_key}" if settings.auth_scheme else settings.api_key
        )
    elif settings.auth_mode == "Basic Username / Password":
        auth = (settings.username, settings.password)

    client = SealReportRealClient(
        base_url=settings.base_url,
        headers=headers,
        auth=auth,
        timeout_seconds=settings.timeout_seconds,
        verify_ssl=settings.verify_ssl,
    )

    print("Testing connection...")
    print(client.test_connection())

    report = default_report_configs()[0]
    report_id = os.getenv("SEAL_SMOKE_REPORT_ID", report.id)
    filters = {}
    for parameter in report.parameters:
        if parameter.allowed_values:
            filters[parameter.parameter_name] = parameter.allowed_values[0]
        elif parameter.default_value not in ("", None):
            filters[parameter.parameter_name] = parameter.default_value
        elif parameter.required:
            filters[parameter.parameter_name] = os.getenv(f"SEAL_PARAM_{parameter.parameter_name}", "test")

    output_format = os.getenv("SEAL_SMOKE_FORMAT", report.default_output_format)
    content = client.generate_report(report_id, filters, output_format)
    if not content:
        raise RuntimeError("Smoke generation returned empty content.")

    output_folder = Path(os.getenv("SEAL_SMOKE_OUTPUT_FOLDER", str(DEFAULT_OUTPUT_FOLDER / "smoke_tests")))
    output_folder.mkdir(parents=True, exist_ok=True)
    report_file_label = sanitize_filename(Path(report_id).stem or report_id)
    output_path = output_folder / f"smoke_{report_file_label}{output_extension(output_format)}"
    output_path.write_bytes(content)
    if output_path.stat().st_size <= 0:
        raise RuntimeError("Smoke output file was empty after saving.")
    print(f"Smoke output saved: {output_path}")


if __name__ == "__main__":
    main()
