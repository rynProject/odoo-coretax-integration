from unittest.mock import patch

import psycopg2
from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..tools.client import mask_personal
from .common import CP_ID, FAKTUR_ID, CoretaxTestCommon, FakeResponse, faktur_body

CP_BARU = "33333333-3333-4333-8333-333333333333"
NIK = "3171012345678901"


@tagged("post_install", "-at_install", "post_install_l10n")
class TestLawanTransaksi(CoretaxTestCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner_a.write({"name": "PT Pelanggan", "street": "Jl. Merdeka 1", "city": "Jakarta", "zip": "10110",
                             "email": "pajak@pelanggan.test"})

    def _created(self, params, body):
        return 201, {"id": CP_BARU, "jenisId": body["jenisId"], "npwp": body["npwp"], "nama": body["nama"],
                     "vswpStatus": None}

    # ── data yang dikirim ─────────────────────────────────────────────
    def test_payload_uses_default_partner_fields(self):
        payload = self.partner_a._coretax_counterparty_payload(self.connection)
        self.assertEqual(payload, {
            "jenisId": "NPWP", "npwp": "1234567890123457", "nik": "", "nomorIdLain": "", "nitku": "",
            "nama": "PT Pelanggan", "alamat": "Jl. Merdeka 1, Jakarta, 10110",
            "email": "pajak@pelanggan.test", "negara": "IDN",
        })

    def test_payload_headquarters_tku_000000_is_left_empty(self):
        # Odoo 19 mengosongkan TKU kantor pusat, tetapi 000000 dari Odoo 18 (bawaan lama) ikut terbawa saat upgrade
        self.partner_a.l10n_id_tku = "000000"
        self.assertEqual(self.partner_a._coretax_counterparty_payload(self.connection)["nitku"], "")
        self.partner_a.l10n_id_tku = "000001"
        self.assertEqual(self.partner_a._coretax_counterparty_payload(self.connection)["nitku"], "1234567890123457000001")

    def test_payload_follows_custom_field_mapping(self):
        # mis. NPWP disimpan di field lain (field kustom/Studio) - di sini memakai `ref`
        self.connection.map_npwp_field_id = self.env["ir.model.fields"]._get("res.partner", "ref")
        self.partner_a.ref = "0013456785073000"
        payload = self.partner_a._coretax_counterparty_payload(self.connection)
        self.assertEqual(payload["npwp"], "0013456785073000")
        self.assertEqual(self.partner_a._coretax_identity(), "0013456785073000",
                         "pencocokan dan pemeriksaan memakai pemetaan yang sama")

    def test_payload_foreign_buyer_uses_passport_and_iso3_country(self):
        buyer = self.env["res.partner"].create({
            "name": "Tan Ah Kow", "street": "1 Raffles Place", "city": "Singapore", "is_company": False,
            "country_id": self.env.ref("base.sg").id, "l10n_id_buyer_document_type": "Passport",
            "l10n_id_buyer_document_number": "E1234567",
        })
        payload = buyer._coretax_counterparty_payload(self.connection)
        self.assertEqual((payload["jenisId"], payload["nomorIdLain"], payload["npwp"], payload["negara"]),
                         ("PASPOR", "E1234567", "", "SGP"))

    def test_register_check_lists_missing_data(self):
        partner = self.env["res.partner"].create({"name": "CV Tanpa Data", "is_company": True,
                                                  "country_id": self.env.ref("base.id").id})
        problems = partner._coretax_register_check(self.connection)
        self.assertTrue(any("NPWP" in p for p in problems))
        self.assertTrue(any("Alamat" in p for p in problems))
        self.assertFalse(self.partner_a._coretax_register_check(self.connection))

    # ── mendaftarkan ──────────────────────────────────────────────────
    def test_register_creates_counterparty_and_links_partner(self):
        fake, patcher = self._patch({("POST", "/lawan-transaksi"): self._created})
        with patcher:
            result = self.partner_a._coretax_register(self.connection)
        self.assertEqual(result, "created")
        self.assertEqual(self.partner_a.coretax_counterparty_id, CP_BARU)
        self.assertEqual(self.partner_a.coretax_counterparty_name, "PT Pelanggan")
        [call] = fake.calls
        self.assertTrue(call["headers"].get("Idempotency-Key"))
        self.assertEqual(call["json"]["npwp"], "1234567890123457")

    def test_register_log_masks_personal_data(self):
        """Riwayat Sinkronisasi menyimpan data dikirim/jawaban PajakMu tanpa data pribadi utuh; NPWP tetap terlihat."""
        _fake, patcher = self._patch({("POST", "/lawan-transaksi"): lambda params, body: (201, {
            "id": CP_BARU, "npwp": body["npwp"], "nama": body["nama"], "alamat": body["alamat"], "email": body["email"],
            "kontak": [{"NIK": "3171234567890123", "telepon": "081234567890"}]})})
        with patcher:
            self.partner_a._coretax_register(self.connection)
        log = self.env["coretax.log"].search([("path", "like", "/lawan-transaksi")], limit=1)
        logged = log.payload + log.response
        for secret in ("Jl. Merdeka", "pajak@pelanggan.test", "3171234567890", "081234567890"):
            self.assertNotIn(secret, logged)
        self.assertIn("1234567890123457", log.payload)
        self.assertIn('"***0123"', log.response)

    def test_mask_personal_nested_and_case_insensitive(self):
        data = {"pembeli": {"NIK": "3171234567890123", "Alamat": "Jl. X", "npwp": "1234567890123457",
                            "alamatPembeli": "Jl. Y", "emailPembeli": "a@b.test"},
                "items": [{"Phone": "+62811", "noTelepon": "0812"}], "kirimEmailPembeli": True, "nik": ""}
        self.assertEqual(mask_personal(data), {
            "pembeli": {"NIK": "***0123", "Alamat": "***", "npwp": "1234567890123457", "alamatPembeli": "***",
                        "emailPembeli": "***"},
            "items": [{"Phone": "***", "noTelepon": "***"}], "kirimEmailPembeli": True, "nik": ""})
        self.assertEqual(data["pembeli"]["NIK"], "3171234567890123", "data asli tidak diubah")

    def test_register_existing_npwp_links_to_existing_counterparty(self):
        _fake, patcher = self._patch({
            ("POST", "/lawan-transaksi"): (409, {"error": {"code": "COUNTERPARTY_EXISTS",
                                                           "message": "NPWP ini sudah terdaftar sebagai PT LAMA",
                                                           "details": {"id": CP_ID}}}),
            ("GET", "/lawan-transaksi"): (200, {"data": [{"id": CP_ID, "jenisId": "NPWP", "npwp": "1234567890123457",
                                                         "nama": "PT LAMA", "vswpStatus": "AKTIF"}]}),
        })
        with patcher:
            result = self.partner_a._coretax_register(self.connection)
        self.assertEqual(result, "linked")
        self.assertEqual(self.partner_a.coretax_counterparty_id, CP_ID)
        self.assertEqual(self.partner_a.coretax_vswp_status, "AKTIF")

    def test_register_wizard_registers_ready_partners_and_skips_incomplete(self):
        incomplete = self.env["res.partner"].create({"name": "CV Tanpa Data", "is_company": True,
                                                     "country_id": self.env.ref("base.id").id})
        wizard = self.env["coretax.partner.register.wizard"].with_context(
            default_partner_ids=[(6, 0, (self.partner_a | incomplete).ids)]).create({})
        levels = {line.partner_id: line.level for line in wizard.line_ids}
        self.assertEqual(levels, {self.partner_a: "ok", incomplete: "error"})
        fake, patcher = self._patch({("POST", "/lawan-transaksi"): self._created})
        with patcher:
            wizard.action_register()
        results = {line.partner_id: line.result for line in wizard.line_ids}
        self.assertEqual(results, {self.partner_a: "created", incomplete: "skipped"})
        self.assertEqual(len(fake.calls), 1, "kontak yang datanya belum lengkap tidak dikirim")

    def test_register_wizard_does_not_swallow_db_conflicts(self):
        """Galat konkurensi database tidak dicatat sebagai gagal per kontak: dilempar ulang supaya Odoo mengulang."""
        wizard = self.env["coretax.partner.register.wizard"].with_context(
            default_partner_ids=[(6, 0, self.partner_a.ids)]).create({})
        conflict = psycopg2.errors.SerializationFailure("could not serialize access due to concurrent update")
        with patch.object(type(self.partner_a), "_coretax_register", side_effect=conflict), \
                self.assertRaises(psycopg2.errors.SerializationFailure):
            wizard.action_register()

    def test_register_wizard_all_linked_says_so_and_hides_button(self):
        """A20: semua kontak sudah tertaut: tombol Daftarkan disembunyikan, pesannya bukan "lengkapi data"."""
        self.partner_a.with_company(self.env.company).coretax_counterparty_id = CP_ID
        wizard = self.env["coretax.partner.register.wizard"].with_context(
            default_partner_ids=[(6, 0, self.partner_a.ids)]).create({})
        self.assertEqual(wizard.line_ids.level, "matched")
        with self.assertRaisesRegex(UserError, "sudah tertaut"):
            wizard.action_register()
        arch = self.env["coretax.partner.register.wizard"].get_view(
            self.env.ref("coretax_integration.view_coretax_partner_register_wizard_form").id)["arch"]
        button = etree.fromstring(arch).xpath("//button[@name='action_register']")[0]
        self.assertIn("ready_count", button.get("invisible"))
        incomplete = self.env["res.partner"].create({"name": "CV Tanpa Data", "is_company": True,
                                                     "country_id": self.env.ref("base.id").id})
        wizard = self.env["coretax.partner.register.wizard"].with_context(
            default_partner_ids=[(6, 0, incomplete.ids)]).create({})
        with self.assertRaisesRegex(UserError, "Lengkapi dulu datanya"):
            wizard.action_register()

    # ── otomatis saat mengirim e-Faktur ───────────────────────────────
    def test_send_registers_unknown_customer_when_enabled(self):
        self.assertTrue(self.connection.auto_register_partner, "aktif secara bawaan")
        move = self._invoice()
        _fake, patcher = self._patch({
            ("GET", "/lawan-transaksi"): (200, {"data": []}),
            ("POST", "/lawan-transaksi"): self._created,
            ("POST", "/faktur"): (201, faktur_body()),
            ("POST", f"/faktur/{FAKTUR_ID}/kirim"): (202, {"id": FAKTUR_ID, "status": "SUBMITTED"}),
        })
        with patcher:
            faktur = move._coretax_create_faktur(mode="send", connection=self.connection)
        self.assertEqual(faktur.state, "submitted")
        self.assertEqual(self.partner_a.with_company(move.company_id).coretax_counterparty_id, CP_BARU)

    # ── mencocokkan ───────────────────────────────────────────────────
    def test_match_wizard_opens_saved_so_choose_works(self):
        """Hasil pencarian saat wizard dibuka harus berupa baris tersimpan:
        tombol "Pilih ini" pada baris x2many yang belum tersimpan hanya
        memunculkan "Please save your changes first"."""
        self.partner_a.write({"coretax_counterparty_id": False, "coretax_counterparty_name": False})
        row = {"id": CP_BARU, "nama": "PT Pelanggan", "npwp": "1234567890123457", "jenisId": "NPWP",
               "vswpStatus": "AKTIF"}
        _fake, patcher = self._patch({("GET", "/lawan-transaksi"): (200, {"data": [row]})})
        with patcher:
            action = self.partner_a.action_coretax_match()
        self.assertTrue(action.get("res_id"), "wizard harus sudah tersimpan saat dibuka")
        wizard = self.env["coretax.partner.match.wizard"].browse(action["res_id"])
        self.assertEqual(wizard.line_ids.mapped("counterparty_id"), [CP_BARU])
        self.assertTrue(wizard.line_ids.same_id)
        wizard.line_ids.action_choose()
        self.assertEqual(self.partner_a.coretax_counterparty_id, CP_BARU)

    def _find_by_npwp(self, rows):
        """GET /lawan-transaksi yang hanya menjawab NPWP yang dikenal: {npwp: id}."""
        def answer(params, _body):
            npwp = (params or {}).get("npwp")
            found = [{"id": rows[npwp], "jenisId": "NPWP", "npwp": npwp, "nama": "Hasil", "vswpStatus": "AKTIF"}] \
                if npwp in rows else []
            return 200, {"data": found}
        return answer

    def test_bulk_match_covers_vendors_and_nik_contacts_not_child_contacts(self):
        Partner = self.env["res.partner"]
        vendor = Partner.create({"name": "PT Pemasok", "vat": "0013456785073000", "is_company": True,
                                 "supplier_rank": 1, "country_id": self.env.ref("base.id").id})
        person = Partner.create({"name": "Budi", "l10n_id_buyer_document_type": "NIK",
                                 "l10n_id_buyer_document_number": NIK, "customer_rank": 1})
        child = Partner.create({"name": "Staf Pemasok", "parent_id": vendor.id, "supplier_rank": 1})
        neither = Partner.create({"name": "PT Bukan Mitra", "vat": "0023456785073000", "is_company": True})
        domain = Partner._coretax_unmatched_domain()
        found = Partner.search(domain)
        self.assertIn(vendor, found, "pemasok ber-NPWP juga lawan transaksi")
        self.assertIn(person, found, "kontak ber-NIK saja juga ikut dicocokkan")
        self.assertNotIn(child, found, "hanya kontak induk")
        self.assertNotIn(neither, found, "bukan pelanggan maupun pemasok")
        data = self.env["coretax.faktur"].get_dashboard_data()
        self.assertEqual(data["counts"]["partners_unmatched"], Partner.search_count(domain))
        _fake, patcher = self._patch({("GET", "/lawan-transaksi"): self._find_by_npwp({"0013456785073000": CP_BARU})})
        with patcher:
            Partner.action_coretax_match_all()
        self.assertEqual(vendor.coretax_counterparty_id, CP_BARU)

    def test_bulk_match_rate_limited_keeps_matches_so_far(self):
        """PajakMu membatasi permintaan di tengah pencocokan massal: yang sudah cocok tetap tersimpan (tidak dibatalkan
        oleh galat) dan pengguna diminta mencoba lagi untuk sisanya."""
        Partner = self.env["res.partner"]
        first, second = (Partner.create({"name": name, "vat": vat, "is_company": True, "supplier_rank": 1,
                                         "country_id": self.env.ref("base.id").id})
                         for name, vat in (("PT Satu", "0013456785073000"), ("PT Dua", "0013456785173000")))
        limited = FakeResponse(429, {"error": {"code": "RATE_LIMITED", "message": "x"}}, headers={"Retry-After": "0"})
        find = self._find_by_npwp({"0013456785073000": CP_BARU})

        def answer(params, body):
            return find(params, body) if params["npwp"] == "0013456785073000" else limited

        _fake, patcher = self._patch({("GET", "/lawan-transaksi"): answer})
        with patcher:
            action = (first | second).action_coretax_match_all()
        self.assertEqual(first.coretax_counterparty_id, CP_BARU)
        self.assertFalse(second.coretax_counterparty_id)
        self.assertEqual(action["params"]["type"], "warning")
        self.assertIn("1 kontak berhasil dicocokkan", action["params"]["message"])
        self.assertIn("coba lagi sebentar lagi", action["params"]["message"])

    def test_auto_match_finds_nik_only_contact_by_nik_as_npwp(self):
        person = self.env["res.partner"].create({"name": "Budi", "l10n_id_buyer_document_type": "NIK",
                                                 "l10n_id_buyer_document_number": NIK, "customer_rank": 1})
        fake, patcher = self._patch({("GET", "/lawan-transaksi"): self._find_by_npwp({NIK: CP_BARU})})
        with patcher:
            self.assertEqual(person._coretax_auto_match(self.connection), CP_BARU)
        self.assertEqual(person.coretax_counterparty_id, CP_BARU)
        self.assertEqual([call["params"]["npwp"] for call in fake.calls], [NIK])

    # ── hak akses ─────────────────────────────────────────────────────
    def _plain_user(self, *xmlids):
        groups = self.env.ref("base.group_user")
        for xmlid in xmlids:
            groups |= self.env.ref(xmlid)
        company = self.env.company
        return self.env["res.users"].create({
            "name": "Pengguna biasa", "login": "plain_" + "_".join(xmlids), "company_id": company.id,
            "company_ids": [(6, 0, company.ids)], "group_ids": [(6, 0, groups.ids)]})

    def test_partner_buttons_refuse_users_without_coretax_group(self):
        """Tombol PajakMu pada kontak bisa dipanggil lewat RPC oleh pengguna internal mana pun."""
        self.partner_a.coretax_counterparty_id = CP_ID
        user = self._plain_user("base.group_partner_manager")  # boleh mengubah kontak, bukan pengguna Coretax
        self.assertFalse(user.has_group("coretax_integration.group_coretax_user"))
        fake, patcher = self._patch({
            ("GET", "/lawan-transaksi"): self._find_by_npwp({"1234567890123457": CP_ID}),
            ("PUT", f"/lawan-transaksi/{CP_ID}"): (200, {"id": CP_ID, "nama": "PT Pelanggan"}),
        })
        with patcher:
            for method in ("action_coretax_update_counterparty", "action_coretax_match_all", "action_coretax_unlink",
                           "action_coretax_register", "action_coretax_match"):
                with self.subTest(method=method), self.assertRaises(AccessError):
                    getattr(self.partner_a.with_user(user), method)()
            with self.assertRaises(AccessError):
                self.env["res.partner"].with_user(user).action_coretax_match_all()
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.partner_a.coretax_counterparty_id, CP_ID)

    def test_partner_buttons_work_for_coretax_user(self):
        self.partner_a.coretax_counterparty_id = CP_ID
        user = self._plain_user("coretax_integration.group_coretax_user", "base.group_partner_manager")
        self.partner_a.with_user(user).action_coretax_unlink()
        self.assertFalse(self.partner_a.coretax_counterparty_id)
