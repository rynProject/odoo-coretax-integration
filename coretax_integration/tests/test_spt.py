from freezegun import freeze_time

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models.coretax_connection import EVENT_TYPES
from .common import CoretaxTestCommon, FakeResponse

SPT_ID = "99999999-9999-4999-8999-999999999999"
LIST = ("GET", "/spt")


def spt_row(jenis="ppn", stage="POSTED", sid=SPT_ID, **extra):
    return {"jenis": jenis, "masa": 10, "tahun": 2026, "id": sid, "stage": stage, "pembetulan": 0, "nominal": 1250000,
            "jumlahDokumen": 12, "bpeNomor": None, "reportedAt": None, "pesan": None,
            "updatedAt": "2026-10-20T03:00:00.000Z", **extra}


def three(**ppn):
    return (200, {"data": [spt_row(**ppn), spt_row("pph21", "BELUM", None, nominal=0, jumlahDokumen=0),
                           spt_row("unifikasi", "REPORTED", "88888888-8888-4888-8888-888888888888", bpeNomor="BPE-1",
                                   reportedAt="2026-10-21T02:00:00.000Z")]})


@tagged("post_install", "-at_install")
class TestSptMasa(CoretaxTestCommon):
    """SPT Masa dari PajakMu: lihat status per masa, buat konsep, segarkan, dan unduh BPE/SPT. Tanpa kirim ke DJP."""

    @property
    def Spt(self):
        return self.env["coretax.spt"]

    def _sync(self, routes, masa=10, tahun=2026):
        fake, patcher = self._patch(routes)
        with patcher:
            count = self.Spt._sync_period(self.connection, masa, tahun)
        return fake, count

    def _spt(self, jenis="ppn", **vals):
        return self.Spt.sudo().create({"company_id": self.connection.company_id.id, "jenis": jenis, "masa": 10,
                                       "tahun": 2026, **vals})

    def test_period_sync_lists_three_types(self):
        fake, count = self._sync({LIST: three()})
        self.assertEqual(count, 3)
        self.assertEqual((fake.calls[0]["params"]["masa"], fake.calls[0]["params"]["tahun"]), (10, 2026))
        by_jenis = {rec.jenis: rec for rec in self.Spt.search([("tahun", "=", 2026)])}
        self.assertEqual(set(by_jenis), {"ppn", "pph21", "unifikasi"})
        self.assertEqual((by_jenis["ppn"].stage, by_jenis["ppn"].aksatax_id, by_jenis["ppn"].nominal), ("POSTED", SPT_ID, 1250000))
        self.assertEqual((by_jenis["pph21"].stage, by_jenis["pph21"].aksatax_id), ("BELUM", False))
        self.assertEqual((by_jenis["unifikasi"].stage, by_jenis["unifikasi"].bpe_nomor), ("REPORTED", "BPE-1"))

    def test_sync_updates_the_same_record(self):
        self._sync({LIST: three()})
        self._sync({LIST: three(stage="REPORTED", bpeNomor="BPE-9")})
        records = self.Spt.search([("jenis", "=", "ppn"), ("masa", "=", 10), ("tahun", "=", 2026)])
        self.assertEqual((len(records), records.stage, records.bpe_nomor), (1, "REPORTED", "BPE-9"))

    def test_old_pajakmu_message(self):
        _fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "PajakMu versi terbaru"):
            self.Spt._sync_period(self.connection, 10, 2026)

    @freeze_time("2026-10-25")
    def test_wizard_defaults_to_previous_month(self):
        wizard = self.env["coretax.spt.sync.wizard"].create({})
        self.assertEqual((wizard.masa, wizard.tahun), ("9", 2026))

    @freeze_time("2026-01-15")
    def test_wizard_default_in_january_is_december_last_year(self):
        wizard = self.env["coretax.spt.sync.wizard"].create({})
        self.assertEqual((wizard.masa, wizard.tahun), ("12", 2025))

    def test_wizard_reports_and_opens_list(self):
        wizard = self.env["coretax.spt.sync.wizard"].create({"masa": "10", "tahun": 2026})
        _fake, patcher = self._patch({LIST: three()})
        with patcher:
            result = wizard.action_sync()
        self.assertEqual(result["tag"], "display_notification")
        self.assertIn("3 SPT", result["params"]["message"])

    def test_create_posts_period_and_applies_result(self):
        spt = self._spt(stage="BELUM")
        answer = (200, {"spt": spt_row(stage="DRAFT")})
        fake, patcher = self._patch({("POST", "/spt/ppn/buat"): answer})
        with patcher:
            spt.action_create()
        self.assertEqual(fake.calls[0]["json"], {"masa": 10, "tahun": 2026})
        self.assertTrue(fake.calls[0]["headers"].get("Idempotency-Key"))
        self.assertEqual((spt.stage, spt.aksatax_id), ("DRAFT", SPT_ID))

    @freeze_time("2026-12-12 10:00:00")
    def test_create_waits_until_the_masa_has_ended(self):
        """DJP menolak konsep untuk masa yang belum berakhir ("Tidak dapat membuat SPT dengan kode periode ... hubungi
        admin"): ditolak di Odoo sebelum memanggil PajakMu."""
        spt = self._spt()
        spt.write({"masa": 12})
        fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "setelah masa pajaknya berakhir"):
            spt.action_create()
        self.assertEqual(fake.calls, [])

    @freeze_time("2026-12-31 18:00:00")  # 1 Januari 2027 di Asia/Jakarta: masa Desember 2026 sudah berakhir
    def test_create_allowed_once_the_masa_ended_in_jakarta(self):
        spt = self._spt()
        spt.write({"masa": 12})
        fake, patcher = self._patch({("POST", "/spt/ppn/buat"): (201, {"spt": spt_row(stage="DRAFT", masa=12)})})
        with patcher:
            spt.action_create()
        self.assertEqual(len(fake.calls), 1)

    def test_create_translates_the_generic_djp_refusal(self):
        spt = self._spt()
        refusal = (422, {"error": {"code": "PJAP_VALIDATION", "message": "Tidak dapat membuat SPT dengan kode periode = "
                                                                          "10102026, jenis SPT = VAT_VATR. Silakan hubungi admin."}})
        _fake, patcher = self._patch({("POST", "/spt/ppn/buat"): refusal})
        with patcher, self.assertRaises(UserError) as caught:
            spt.action_create()
        message = str(caught.exception)
        self.assertIn("masa sebelumnya", message)
        self.assertNotIn("hubungi admin", message.split("Pesan DJP")[0])
        self.assertIn("Pesan DJP", message)

    def test_create_refuses_when_already_created(self):
        spt = self._spt(stage="POSTED", aksatax_id=SPT_ID)
        with self.assertRaisesRegex(UserError, "sudah dibuat"):
            spt.action_create()

    def test_refresh_updates_stage_and_message(self):
        spt = self._spt(stage="DRAFT", aksatax_id=SPT_ID)
        answer = (200, {"spt": spt_row(stage="FAILED", pesan="DJP menolak: NPWP tidak cocok")})
        _fake, patcher = self._patch({("POST", f"/spt/ppn/{SPT_ID}/segarkan"): answer})
        with patcher:
            spt.action_refresh()
        self.assertEqual((spt.stage, spt.pesan), ("FAILED", "DJP menolak: NPWP tidak cocok"))

    def test_refresh_without_id_rereads_the_period(self):
        spt = self._spt(stage="BELUM")
        fake, patcher = self._patch({LIST: three()})
        with patcher:
            spt.action_refresh()
        self.assertEqual(fake.calls[0]["params"]["jenis"], "ppn")
        self.assertEqual(spt.stage, "POSTED")

    def test_download_bpe_only_when_reported(self):
        spt = self._spt(stage="POSTED", aksatax_id=SPT_ID)
        with self.assertRaisesRegex(UserError, "dilaporkan"):
            spt.action_download_bpe()
        spt.write({"stage": "REPORTED"})
        pdf = FakeResponse(200, raw=b"%PDF-1.4 bpe", headers={"Content-Type": "application/pdf"})
        fake, patcher = self._patch({("GET", f"/spt/ppn/{SPT_ID}/dokumen/bpe"): pdf})
        with patcher:
            action = spt.action_download_bpe()
        self.assertEqual(action["type"], "ir.actions.act_url")
        attachment = self.env["ir.attachment"].search([("res_model", "=", "coretax.spt"), ("res_id", "=", spt.id)])
        self.assertEqual(bytes(attachment.raw), b"%PDF-1.4 bpe")
        self.assertTrue(attachment.name.startswith("BPE"))

    def test_spt_document_is_not_offered_before_it_is_signed(self):
        """Konsep siap (POSTED): DJP belum menyediakan dokumen SPT ("Dokumen SPT belum tersedia dari DJP", sandbox 12 Des
        2026), jadi Unduh SPT belum ditawarkan."""
        spt = self._spt(stage="POSTED", aksatax_id=SPT_ID)
        fake, patcher = self._patch({})
        with patcher, self.assertRaisesRegex(UserError, "Dokumen SPT"):
            spt.action_download_spt()
        self.assertEqual(fake.calls, [])
        arch = self.env["coretax.spt"].get_view(view_type="form")["arch"]
        # Odoo 16: attrs dikirim ke klien sebagai `modifiers`
        modifiers = etree.fromstring(arch).xpath("//button[@name='action_download_spt']")[0].get("modifiers") or ""
        self.assertIn("SIGNED", modifiers)
        self.assertNotIn("POSTED", modifiers)

    def test_download_spt_rejects_non_pdf(self):
        spt = self._spt(stage="SIGNED", aksatax_id=SPT_ID)
        html = FakeResponse(200, raw=b"<html>error</html>", headers={"Content-Type": "text/html"})
        _fake, patcher = self._patch({("GET", f"/spt/ppn/{SPT_ID}/dokumen/spt"): html})
        with patcher, self.assertRaisesRegex(UserError, "bukan PDF"):
            spt.action_download_spt()

    def test_events_are_processed_by_rereading_the_period(self):
        for kind in ("reported", "failed"):
            self.assertIn(f"spt.{kind}", EVENT_TYPES)
        self.assertLess(len(",".join(EVENT_TYPES)), 1000)
        event = {"id": "evt_9", "type": "spt.reported", "object": {"type": "spt_masa", "id": SPT_ID},
                 "data": {"id": SPT_ID, "jenis": "PPN", "status": "REPORTED", "masa": 10, "tahun": 2026, "pembetulan": 0, "bpe": "BPE-1"}}
        fake, patcher = self._patch({LIST: three(stage="REPORTED", bpeNomor="BPE-1")})
        with patcher:
            self.assertTrue(self.connection._process_event(event))
        self.assertEqual((fake.calls[0]["params"]["masa"], fake.calls[0]["params"]["tahun"]), (10, 2026))
        self.assertEqual(self.Spt.search([("jenis", "=", "ppn"), ("masa", "=", 10)]).stage, "REPORTED")

    def test_sending_to_djp_is_not_offered(self):
        """Kirim SPT butuh passphrase penandatangan; klien web Odoo menyimpan isian wizard ke database, jadi tidak ada di Odoo."""
        self.assertFalse([name for name in dir(self.Spt) if name.startswith("action_") and ("send" in name or "kirim" in name or "submit" in name)])
        arch = self.env["coretax.spt"].get_view(view_type="form")["arch"].lower()
        self.assertNotIn('name="passphrase"', arch)
        self.assertNotIn("passphrase", self.env["coretax.spt"]._fields)
        self.assertNotIn("action_send", arch)

    def test_company_rule_isolates(self):
        other = self.env["res.company"].create({"name": "Perusahaan Lain"})
        self.Spt.sudo().create({"company_id": other.id, "jenis": "ppn", "masa": 1, "tahun": 2026})
        mine = self._spt()
        user = self.env["res.users"].create({
            "name": "spt", "login": "spt_user", "company_id": mine.company_id.id, "company_ids": [(6, 0, mine.company_id.ids)],
            "groups_id": [(6, 0, (self.env.ref("coretax_integration.group_coretax_user") | self.env.ref("base.group_user")).ids)]})
        self.assertEqual(self.Spt.with_user(user).search([]), mine)
