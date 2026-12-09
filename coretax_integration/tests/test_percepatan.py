from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import CP_ID, FAKTUR_ID, CoretaxTestCommon, FakeResponse, faktur_body

OTHER_ID = "44444444-4444-4444-8444-444444444444"
SEGARKAN = ("POST", f"/faktur/{FAKTUR_ID}/segarkan")
GET = ("GET", f"/faktur/{FAKTUR_ID}")
RATE_LIMITED = FakeResponse(429, {"error": {"code": "RATE_LIMITED", "message": "x"}}, headers={"Retry-After": "0"})


def _queued(status="PROCESSING"):
    return (202, {"id": FAKTUR_ID, "queued": True, "status": status})


@tagged("post_install", "-at_install", "post_install_l10n")
class TestPercepatan(CoretaxTestCommon):
    """Sinkron status lebih cepat: jeda menurut umur dokumen, senggol DJP lewat /faktur/{id}/segarkan."""

    def _faktur(self, state="processing", age_minutes=5, last_sync_seconds_ago=None, aksatax_id=FAKTUR_ID):
        move = self._invoice()
        self.partner_a.with_company(move.company_id).coretax_counterparty_id = CP_ID
        _fake, patcher = self._patch({
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        now = fields.Datetime.now()
        faktur.write({
            "state": state, "aksatax_id": aksatax_id, "submitted_at": now - timedelta(minutes=age_minutes),
            "last_sync": now - timedelta(seconds=last_sync_seconds_ago) if last_sync_seconds_ago is not None else False,
        })
        return faktur

    def _round(self, routes, faktur):
        fake, patcher = self._patch(routes)
        with patcher:
            count = self.connection._refresh_pending(self.connection._client(faktur))
        return fake, count

    @staticmethod
    def _paths(fake):
        return [(c["method"], c["path"]) for c in fake.calls]

    def test_interval_by_age(self):
        faktur = self._faktur(age_minutes=5)
        self.assertEqual(faktur._refresh_interval(), timedelta(seconds=60))
        faktur.submitted_at = fields.Datetime.now() - timedelta(minutes=30)
        self.assertEqual(faktur._refresh_interval(), timedelta(seconds=300))
        faktur.submitted_at = fields.Datetime.now() - timedelta(hours=2)
        self.assertEqual(faktur._refresh_interval(), timedelta(seconds=900))
        faktur.write({"state": "pending_approval", "submitted_at": False})
        self.assertEqual(faktur._refresh_interval(), timedelta(seconds=300))

    def test_refresh_pending_respects_due(self):
        faktur = self._faktur(last_sync_seconds_ago=30)
        fake, count = self._round({SEGARKAN: _queued(), GET: (200, faktur_body("PROCESSING"))}, faktur)
        self.assertEqual((fake.calls, count), ([], 0))
        faktur.last_sync = fields.Datetime.now() - timedelta(seconds=90)
        fake, count = self._round({SEGARKAN: _queued(), GET: (200, faktur_body("PROCESSING"))}, faktur)
        self.assertIn(("GET", f"/faktur/{FAKTUR_ID}"), self._paths(fake))
        self.assertEqual(count, 1)

    def test_processing_is_nudged_then_read(self):
        faktur = self._faktur(last_sync_seconds_ago=90)
        routes = {SEGARKAN: _queued(), GET: (200, faktur_body("PROCESSING"))}
        fake, _count = self._round(routes, faktur)
        self.assertEqual(self._paths(fake), [SEGARKAN, GET])
        key_one = fake.calls[0]["headers"]["Idempotency-Key"]
        faktur.last_sync = fields.Datetime.now() - timedelta(seconds=90)
        fake2, _count = self._round(routes, faktur)
        self.assertEqual(self._paths(fake2), [SEGARKAN, GET])
        self.assertNotEqual(key_one, fake2.calls[0]["headers"]["Idempotency-Key"])

    def test_submitted_and_pending_approval_not_nudged(self):
        for state in ("submitted", "pending_approval"):
            faktur = self._faktur(state=state, last_sync_seconds_ago=900)
            fake, _count = self._round({SEGARKAN: _queued(), GET: (200, faktur_body(state.upper()))}, faktur)
            self.assertNotIn(SEGARKAN, self._paths(fake), state)
            self.assertIn(GET, self._paths(fake), state)

    def test_not_supported_is_remembered_in_round(self):
        first = self._faktur(last_sync_seconds_ago=90)
        second = self._faktur(last_sync_seconds_ago=90, aksatax_id=OTHER_ID)
        routes = {GET: (200, faktur_body("PROCESSING")), ("GET", f"/faktur/{OTHER_ID}"): (200, faktur_body("PROCESSING", id=OTHER_ID))}
        fake, count = self._round(routes, first)
        posts = [p for p in self._paths(fake) if p[0] == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertEqual(count, 2)
        self.assertEqual(len([p for p in self._paths(fake) if p[0] == "GET"]), 2)
        self.assertTrue(second.last_sync > fields.Datetime.now() - timedelta(seconds=30))

    def test_nudge_batch_limit(self):
        first = self._faktur(last_sync_seconds_ago=90)
        self._faktur(last_sync_seconds_ago=90, aksatax_id=OTHER_ID)
        routes = {SEGARKAN: _queued(), ("POST", f"/faktur/{OTHER_ID}/segarkan"): _queued(),
                  GET: (200, faktur_body("PROCESSING")), ("GET", f"/faktur/{OTHER_ID}"): (200, faktur_body("PROCESSING", id=OTHER_ID))}
        with patch("odoo.addons.coretax_integration.models.coretax_connection.NUDGE_BATCH", 1):
            fake, _count = self._round(routes, first)
        self.assertEqual(len([p for p in self._paths(fake) if p[0] == "POST"]), 1)

    def test_rate_limited_stops_round(self):
        faktur = self._faktur(last_sync_seconds_ago=90)
        fake, count = self._round({SEGARKAN: RATE_LIMITED, GET: (200, faktur_body("APPROVED"))}, faktur)
        self.assertNotIn(GET, self._paths(fake))
        self.assertEqual(count, 0)
        self.assertEqual(faktur.state, "processing")

    def test_action_refresh_nudges_then_gets(self):
        faktur = self._faktur()
        fake, patcher = self._patch({SEGARKAN: _queued(), GET: (200, faktur_body("PROCESSING"))})
        with patcher:
            result = faktur.action_refresh()
        self.assertEqual(self._paths(fake), [SEGARKAN, GET])
        self.assertEqual(result["tag"], "display_notification")
        self.assertIn("diminta", result["params"]["message"])
        _fake, patcher = self._patch({GET: (200, faktur_body("PROCESSING"))})
        with patcher:
            self.assertIs(faktur.action_refresh(), True)

    def test_touch_webhook(self):
        self.assertFalse(self.connection.last_webhook_at)
        self.connection._touch_webhook()
        self.assertTrue(self.connection.last_webhook_at)

    def test_touch_webhook_is_throttled(self):
        """Webhook tidak menulis baris koneksi tiap kiriman: bentrok dengan putaran sinkron yang sedang berjalan."""
        self.connection._touch_webhook()
        recent = fields.Datetime.now() - timedelta(minutes=1)
        self.connection.last_webhook_at = recent
        self.connection._touch_webhook()
        self.assertEqual(self.connection.last_webhook_at, recent)
        self.connection.last_webhook_at = fields.Datetime.now() - timedelta(minutes=10)
        self.connection._touch_webhook()
        self.assertGreater(self.connection.last_webhook_at, fields.Datetime.now() - timedelta(minutes=1))

    def test_client_refresh_faktur_request_shape(self):
        fake, patcher = self._patch({SEGARKAN: _queued()})
        with patcher:
            self.connection._client().refresh_faktur(FAKTUR_ID)
        [call] = fake.calls
        self.assertEqual((call["method"], call["path"], call["json"]), ("POST", f"/faktur/{FAKTUR_ID}/segarkan", {}))
        self.assertTrue(call["headers"]["Idempotency-Key"])
