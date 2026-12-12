from unittest.mock import patch

import requests

from odoo.tests import HttpCase, tagged

from .common import CoretaxTestCommon, FakeAksaTax
from . import test_retur as retur
from .test_retur import FM_ID, FM_NOMOR, RETUR_ID, lookup_routes, retur_body

REAL_REQUEST = requests.Session.request


@tagged("post_install", "-at_install")
class TestReturWizardTour(CoretaxTestCommon, HttpCase):
    """Wizard nota retur di browser: buka dari nota kredit vendor, lalu langsung Kirim. Isian readonly hasil pencarian
    (ID faktur masukan, sisa per barang/jasa) baru ada di layar dan tidak dikirim web client tanpa force_save."""

    _in_credit = retur.TestRetur._in_credit
    _credit_note = retur.TestRetur._credit_note

    def test_retur_wizard_tour(self):
        credit = self._in_credit()
        company = self.connection.company_id
        self.env.ref("base.user_admin").write({
            "company_ids": [(4, company.id)], "company_id": company.id,
            "groups_id": [(4, self.env.ref("coretax_integration.group_coretax_user").id)]})
        fake = FakeAksaTax(lookup_routes({
            ("POST", "/nota-retur"): (201, retur_body()),
            ("POST", f"/nota-retur/{RETUR_ID}/kirim"): (202, {"id": RETUR_ID, "status": "SUBMITTED"}),
        }))

        def route(session, method, url, *args, **kwargs):
            # Chrome DevTools juga dipanggil lewat requests: hanya PajakMu yang dipalsukan.
            if url.startswith(self.connection.base_url):
                return fake(session, method, url, *args, **kwargs)
            return REAL_REQUEST(session, method, url, *args, **kwargs)

        with patch("requests.Session.request", new=route):
            self.start_tour(f"/web#id={credit.id}&model=account.move&view_type=form", "coretax_retur_wizard_tour",
                            login="admin", timeout=120)
        retur = self.env["coretax.retur"].search([("move_id", "=", credit.id)])
        self.assertEqual((retur.state, retur.faktur_masukan_id, retur.nomor_faktur), ("submitted", FM_ID, FM_NOMOR))
        sent = next(c["json"] for c in fake.calls if c["method"] == "POST" and c["path"] == "/nota-retur")
        self.assertEqual([item["index"] for item in sent["items"]], [0])
