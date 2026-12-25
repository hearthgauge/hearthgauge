"""``GET /v1/servers`` and :mod:`gateway.worlds`: what is read from the game's status service, and how seldom."""
import threading
import unittest

from gateway import worlds
from tests.api.helpers import Gateway

ROLES = "TurbineEmployee,TurbineVIP,StormreachLimited,StormreachStandard"
OPEN = f"<?xml version='1.0'?><Status><allow_billing_role>{ROLES}</allow_billing_role></Status>".encode()
STAFF = b"<Status><allow_billing_role>TurbineEmployee</allow_billing_role></Status>"


def world(name, key, order):
    return (f"<World><Name>{name}</Name><StatusServerUrl>http://elsewhere.example/x.aspx?s={key}</StatusServerUrl><Order>{order}</Order></World>")


def listing(*rows, key="DDO"):
    return (f"<?xml version='1.0'?><A><DatacenterStruct><KeyName>LOTRO</KeyName><Worlds>{world('Other', '9.9.9.9', 0)}</Worlds></DatacenterStruct>"
            f"<DatacenterStruct><KeyName>{key}</KeyName><Worlds>{''.join(rows)}</Worlds></DatacenterStruct></A>").encode()


LIST = listing(world("Thrane [US]", "1.1.1.3", 3), world("Moonsea [EU]", "1.1.1.1", 1), world("Khyber [Old]", "1.1.1.7", 0))


class Reading(unittest.TestCase):
    def test_the_list_keeps_the_worlds_one_can_play_on(self):
        self.assertEqual(worlds.read_list(LIST), [{"name": "Moonsea", "region": "EU", "key": "1.1.1.1"}, {"name": "Thrane", "region": "US", "key": "1.1.1.3"}])

    def test_what_is_not_a_list_is_refused(self):
        for body in (b"<html></html>", b"not xml", listing(), listing(world("Moonsea [EU]", "1.1.1.1", 1), key="X"),
                     listing(world("Moonsea", "../../admin", 1)), b"<!DOCTYPE a [<!ENTITY b 'c'>]>" + LIST):
            with self.assertRaises(Exception):
                worlds.read_list(body)

    def test_a_world_is_open_when_players_may_log_in(self):
        self.assertIs(worlds.read_status(OPEN), True)
        self.assertIs(worlds.read_status(STAFF), False)
        self.assertIsNone(worlds.read_status(b"<Status></Status>"))
        self.assertIsNone(worlds.read_status(b"<Error/>"))


class Rounds(unittest.TestCase):
    def setUp(self):
        self.now, self.asked, self.answers = 1_800_000_000.0, [], {"Datacenters.xml": LIST, "1.1.1.1": OPEN, "1.1.1.3": STAFF}
        self.worlds = worlds.Worlds(fetch=self.fetch, clock=lambda: self.now)

    def fetch(self, path):
        self.asked.append(path)
        body = self.answers.get(path.rpartition("=")[2])
        if body is None:
            raise OSError("no answer")
        return body

    def settle(self):
        thread = self.worlds._round
        if thread is not None:
            thread.join(5)

    def test_one_round_for_many_visitors_and_none_without_them(self):
        first = self.worlds.current()
        self.assertEqual([(w["name"], w["online"]) for w in first], [("Moonsea", True), ("Thrane", False)])
        self.assertRegex(first[0]["checked_at"], r"^2027-01-15T\d\d:\d\d:\d\dZ$")
        for _ in range(50):
            self.worlds.current()
        self.assertEqual(len(self.asked), 3)                 # the list and two worlds
        self.now += worlds.EVERY_S
        self.worlds.current()
        self.settle()
        self.assertEqual(len(self.asked), 5)                 # two worlds: the list is kept for a day
        self.now += worlds.LIST_EVERY_S
        self.worlds.current()
        self.assertEqual(self.asked.count("Datacenters.xml"), 2)

    def test_a_failure_is_unknown_never_closed(self):
        self.answers["1.1.1.1"] = None
        self.assertEqual([w["online"] for w in self.worlds.current()], [None, False])

    def test_no_list_no_answer_and_no_insisting(self):
        self.answers["Datacenters.xml"] = None
        self.assertIsNone(self.worlds.current())
        self.assertIsNone(self.worlds.current())
        self.assertEqual(self.asked, ["Datacenters.xml"])

    def test_the_list_of_before_is_kept(self):
        self.worlds.current()
        self.answers["Datacenters.xml"] = b"broken"
        self.now += worlds.LIST_EVERY_S
        self.assertEqual(len(self.worlds.current()), 2)

    def test_a_slow_game_does_not_hold_the_visitor(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        slow = worlds.Worlds(fetch=lambda path: gate.wait(20) and b"", clock=lambda: self.now)
        self.assertIsNone(slow.current(wait_s=0.05))
        self.assertIsNone(slow.current(wait_s=0.05))


class Route(unittest.TestCase):
    def test_the_route(self):
        gw = Gateway()
        self.addCleanup(gw.close)
        gw.app.worlds = worlds.Worlds(fetch=lambda path: LIST if path == "Datacenters.xml" else OPEN)
        status, headers, body = gw.json("GET", "/v1/servers")
        self.assertEqual((status, headers["Cache-Control"]), (200, "public, max-age=60"))
        self.assertEqual([sorted(w) for w in body["worlds"]], [["checked_at", "name", "online", "region"]] * 2)

        def silent(_path):
            raise OSError

        gw.app.worlds = worlds.Worlds(fetch=silent)
        status, headers, body = gw.json("GET", "/v1/servers")
        self.assertEqual((status, body["error"]["code"], headers["Retry-After"]), (503, "busy", "120"))
        self.assertEqual(body["error"]["fix"], "Try again in 120 seconds.")


if __name__ == "__main__":
    unittest.main()
