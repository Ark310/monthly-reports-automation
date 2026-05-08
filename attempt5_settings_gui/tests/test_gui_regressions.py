from __future__ import annotations

import re
import unittest
from pathlib import Path


class GuiRegressionTests(unittest.TestCase):
    def test_tk_after_callbacks_do_not_capture_exception_variable_late(self) -> None:
        source = Path("seal_reports_api_settings_gui.py").read_text(encoding="utf-8")
        risky_patterns = [
            r"after\([^)]*lambda:[^\n]*str\(exc\)",
            r"after\([^)]*lambda:[^\n]*\{exc\}",
        ]
        for pattern in risky_patterns:
            self.assertIsNone(
                re.search(pattern, source),
                f"Delayed Tk callback captures cleared exception variable: {pattern}",
            )


if __name__ == "__main__":
    unittest.main()
