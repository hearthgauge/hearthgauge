"""Release 0: a body that is a link answers 422 ``link_not_supported`` (contracts/errors.md). The link is never fetched, never queued and never echoed."""
import json
import unittest

from gateway import errors
from gateway import validation as val
from tests.api.helpers import FakeWorker, Gateway, fixture_bytes
from tests.api.test_server import OCT

LINKS = (b"https://www.ddobuildhub.com/build/abc", b"http://example.test/x", b"www.example.test/build/1", b"HTTPS://EXAMPLE.TEST/A",
         b"  \r\n\thttps://example.test/a", b"\xef\xbb\xbfhttps://example.test/a", b"\xef\xbb\xbf \nWWW.example.test")
NOT_LINKS = (b"<?xml version='1.0'?><DDOBuild/>", b"<DDOBuild>https://example.test</DDOBuild>", b"ftp://example.test", b"httpsfoo", b"wwwx.example.test",
             b"\xff\xfe<\x00", b"")


class Unit(unittest.TestCase):
    def test_links_are_caught(self):
        for raw in LINKS:
            with self.assertRaises(val.ApiError, msg=raw) as cm:
                val.check_not_link(raw)
            self.assertEqual((cm.exception.code, cm.exception.reason), ("link_not_supported", "link"))

    def test_xml_and_other_bodies_are_not_caught(self):
        for raw in NOT_LINKS:
            val.check_not_link(raw)

    def test_only_the_first_bytes_are_inspected(self):
        val.check_not_link(b" " * 200 + b"https://example.test")      # far past the look-ahead: the importer decides
        val.check_not_link(b"<!-- " + b"https://" + b" -->")

    def test_check_upload_checks_the_link_first(self):
        with self.assertRaises(val.ApiError) as cm:
            val.check_upload(b"https://example.test/a")
        self.assertEqual(cm.exception.code, "link_not_supported")

    def test_catalogue_entry_equals_the_contract(self):
        e = errors.TABLE["link_not_supported"]
        self.assertEqual(e.status, 422)
        self.assertEqual(e.message, "This service reads a .DDOBuild file exported from DDO Builder, not a link.")
        self.assertEqual(e.fix, "Open the build in DDO Builder, choose File, then Save, and upload the .DDOBuild file itself.")
        status, body, headers = errors.envelope("link_not_supported", "r_0123456789abcdef", reason="link")
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["reason"], "link")
        self.assertNotIn("Retry-After", headers)
        # a reason other than "link" is never kept
        self.assertEqual(errors.envelope("link_not_supported", "r_0123456789abcdef", reason="queue")[1]["error"]["reason"], "link")
        self.assertNotIn("reason", errors.envelope("not_found", "r_0123456789abcdef", reason="link")[1]["error"])


class Http(unittest.TestCase):
    def setUp(self):
        self.gw = Gateway()
        self.addCleanup(self.gw.close)
        self.gw.worker = FakeWorker(self.gw.app.spool)
        self.gw.worker.start()

    def test_link_body_gets_422_with_the_contract_text_and_reaches_no_worker(self):
        for raw in LINKS:
            status, _h, body = self.gw.json("POST", "/v1/report", raw, OCT)
            self.assertEqual(status, 422, raw)
            e = body["error"]
            self.assertEqual((e["code"], e["reason"]), ("link_not_supported", "link"))
            self.assertEqual(e["message"], errors.TABLE["link_not_supported"].message)
            self.assertEqual(e["fix"], errors.TABLE["link_not_supported"].fix)
            self.assertNotIn("example", json.dumps(body))             # the URL is not echoed
            self.assertTrue(e["request_id"])
        self.assertEqual(self.gw.worker.claimed, [])

    def test_the_connection_stays_usable_and_the_log_has_no_url(self):
        status, _h, _b = self.gw.json("POST", "/v1/report", b"https://secret-host.test/path?token=1", OCT)
        self.assertEqual(status, 422)
        self.assertNotIn("secret-host", json.dumps(self.gw.logs))
        self.assertNotIn("token=1", json.dumps(self.gw.logs))
        status, _h, _b = self.gw.json("POST", "/v1/report", b"", OCT)
        self.assertEqual(status, 422)                                  # an empty body still gets the importer's answer
        self.assertEqual(_b["error"]["code"], "input_rejected")

    def test_a_real_build_is_still_accepted(self):
        status, _h, body = self.gw.json("POST", "/v1/report", fixture_bytes(), OCT)
        self.assertNotEqual((body or {}).get("error", {}).get("code"), "link_not_supported", body)


if __name__ == "__main__":
    unittest.main()
