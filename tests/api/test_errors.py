"""API-2: the error table of the gateway equals the spec (03-api.md 5.12) and maps every engine code (``service.errors.CODES``)."""
import json
import re
import unittest
from pathlib import Path

from gateway import errors
from service.errors import CODES, ServiceError

REPO = Path(__file__).resolve().parents[2]
SPEC = REPO / "research" / "release" / "v1-plan" / "03-api.md"


def spec_rows():
    text = SPEC.read_text(encoding="utf-8")
    start = text.index("### 5.12 Error catalogue and wording")
    end = text.index("Rule: the response never echoes", start)
    rows = {}
    for line in text[start:end].splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split(" | ")]
        code = cells[0].strip("`")
        rows[code] = {"http": cells[1], "source": cells[2], "text": " | ".join(cells[3:])}
    return rows


@unittest.skipUnless(SPEC.exists(), "spec not in this checkout")
class SpecTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = spec_rows()

    def test_same_codes_in_the_same_order(self):
        self.assertEqual([c for c in errors.TABLE if c not in errors.RELEASE0_CODES], list(self.rows))
        self.assertEqual(list(errors.TABLE)[-len(errors.RELEASE0_CODES):], list(errors.RELEASE0_CODES))

    def test_http_status_equals_spec(self):
        for code, row in self.rows.items():
            first = int(re.search(r"\d{3}", row["http"]).group(0))
            self.assertEqual(errors.TABLE[code].status, first, code)

    def test_retry_after_flag_codes(self):
        for code, row in self.rows.items():
            if "Retry-After" in row["http"] and code not in ("rate_limited", "busy", "release_changed"):      # release_changed surfaces as busy
                self.assertIsNotNone(errors.TABLE[code].retry_after, code)

    def test_message_and_fix_equal_spec_where_the_spec_fixes_them(self):
        checked = []
        for code, row in self.rows.items():
            entry = errors.TABLE[code]
            quoted = re.findall(r'"([^"]+)"', row["text"])
            if entry.message is None or code == "busy" or len(quoted) < 2:
                continue
            self.assertEqual(quoted[0], entry.message, code)
            self.assertEqual(quoted[1], entry.fix, code)
            checked.append(code)
        # every gateway-owned code with a fixed text in the spec was compared
        for code in ("payload_too_large", "pass_required", "rate_limited", "job_timeout", "release_mismatch", "forbidden", "not_found", "gone",
                     "read_only", "unmaintained", "internal_error", "stopped", "data_error"):
            self.assertIn(code, checked)

    def test_busy_reasons_equal_spec(self):
        text = self.rows["busy"]["text"]
        quoted = re.findall(r'"([^"]+)"', text)
        self.assertEqual(quoted[:2], ["queue", "daily_cap"])
        self.assertEqual(quoted[2:4], list(errors.BUSY_REASONS["queue"]))
        self.assertEqual(quoted[4:6], list(errors.BUSY_REASONS["daily_cap"]))

    def test_bad_request_415_for_content_type(self):
        self.assertIn("415", self.rows["bad_request"]["http"])
        self.assertEqual(errors.status_for("bad_request", "content_type"), 415)
        self.assertEqual(errors.status_for("bad_request"), 400)

    def test_release_changed_is_internal_and_surfaces_as_busy(self):
        self.assertIn("surfaces at once as 503 `busy` with `Retry-After`", self.rows["release_changed"]["http"])
        status, body, _ = errors.envelope("release_changed", "r_0123456789abcdef")
        self.assertEqual((status, body["error"]["code"]), (503, "busy"))


class EngineCodes(unittest.TestCase):
    def test_every_engine_code_has_a_status(self):
        errors.check_engine_codes()
        for code in CODES:
            self.assertIn(code, errors.TABLE)

    def test_engine_code_statuses(self):
        expected = {"bad_request": 400, "incompatible_answers": 400, "input_rejected": 422, "unsupported_engine": 422, "data_error": 500}
        self.assertEqual({c: errors.TABLE[c].status for c in CODES}, expected)

    def test_a_new_engine_code_would_fail_loudly(self):
        import service.errors as se
        old = se.CODES
        se.CODES = old + ("brand_new",)
        try:
            with self.assertRaises(RuntimeError) as cm:
                errors.check_engine_codes()
            self.assertIn("Fix:", str(cm.exception))
        finally:
            se.CODES = old

    def test_public_roundtrip_through_the_envelope(self):
        exc = ServiceError("input_rejected", "empty file", "pass a non-empty .DDOBuild file")
        pub = exc.public()
        status, body, _ = errors.envelope(pub["code"], "r_aaaaaaaaaaaaaaaa", message=pub["message"], fix=pub["fix"])
        self.assertEqual(status, 422)
        self.assertEqual(body["error"], {"code": "input_rejected", "message": "empty file", "fix": "pass a non-empty .DDOBuild file",
                                         "request_id": "r_aaaaaaaaaaaaaaaa"})
        self.assertNotIn("Fix:", pub["message"])

    def test_str_of_service_error_is_unchanged(self):
        self.assertEqual(str(ServiceError("bad_request", "m", "f")), "m\nFix: f")


class Envelope(unittest.TestCase):
    RID = "r_0123456789abcdef"

    def test_every_code_has_a_status_and_a_clean_envelope(self):
        for code, entry in errors.TABLE.items():
            status, body, _ = errors.envelope(code, self.RID, message=("engine text" if entry.message is None else None),
                                              fix=("engine fix" if entry.fix is None else None), retry_after=7)
            e = body["error"]
            self.assertIsInstance(status, int)
            self.assertGreaterEqual(status, 400)
            self.assertEqual(set(e) - {"reason"}, {"code", "message", "fix", "request_id"}, code)
            self.assertNotIn("Fix:", e["message"], code)
            self.assertNotIn("{n}", e["message"] + e["fix"], code)
            self.assertTrue(e["message"] and e["fix"], code)

    def test_unknown_code_never_leaks(self):
        status, body, _ = errors.envelope("made_up", self.RID, message="secret text")
        self.assertEqual((status, body["error"]["code"]), (500, "internal_error"))
        self.assertNotIn("secret", json.dumps(body))

    def test_rate_limited_carries_retry_after_and_fills_n(self):
        status, body, headers = errors.envelope("rate_limited", self.RID, retry_after=42)
        self.assertEqual((status, headers["Retry-After"]), (429, "42"))
        self.assertEqual(body["error"]["fix"], "Wait 42 seconds and try again.")

    def test_busy_reason_texts_and_header(self):
        status, body, headers = errors.envelope("busy", self.RID, reason="daily_cap", retry_after=60)
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["reason"], "daily_cap")
        self.assertEqual(body["error"]["message"], errors.BUSY_REASONS["daily_cap"][0])
        _, body, _ = errors.envelope("busy", self.RID, reason="queue", retry_after=5)
        self.assertEqual(body["error"]["fix"], "Try again in 5 seconds.")
        _, body, _ = errors.envelope("not_found", self.RID, reason="queue")
        self.assertNotIn("reason", body["error"])           # reason only on busy

    def test_read_only_has_fixed_retry_after_600(self):
        _, _, headers = errors.envelope("read_only", self.RID)
        self.assertEqual(headers["Retry-After"], "600")

    def test_message_override_does_not_get_a_fix_line_appended(self):
        _, body, _ = errors.envelope("bad_request", self.RID, message="Option not available in this version.", fix="Remove the option.")
        self.assertEqual(body["error"]["message"], "Option not available in this version.")


class ExportedJson(unittest.TestCase):
    def test_api_errors_json_is_current(self):
        path = REPO / "gateway" / "api-errors.json"
        self.assertEqual(path.read_text(encoding="utf-8"), errors.render_json(),
                         "Fix: python3 -m gateway.errors --write")

    def test_export_lists_busy_reasons_and_every_code(self):
        data = json.loads(errors.render_json())
        self.assertEqual(list(data["codes"]), list(errors.TABLE))
        self.assertEqual(set(data["busy_reasons"]), {"queue", "daily_cap", "daily_cap_leveling"})
        self.assertEqual(set(data["rate_limited_reasons"]), set(errors.RATE_REASONS))
        self.assertTrue(data["codes"]["release_changed"]["internal"])


if __name__ == "__main__":
    unittest.main()
