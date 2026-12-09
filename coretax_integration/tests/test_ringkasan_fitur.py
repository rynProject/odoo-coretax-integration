from freezegun import freeze_time

from odoo.tests import tagged

from .test_dokumen_lain import DokumenLainCommon

TAX_OBJECT = "coretax_integration.tax_object_24_104_01"


@tagged("post_install", "-at_install", "post_install_l10n")
class TestRingkasanFitur(DokumenLainCommon):
    """Ringkasan Coretax: bagian per fitur (Dokumen Lain, Nota Retur, Bukti Potong, Lawan Transaksi)."""

    def _features(self, user=None):
        Faktur = self.env["coretax.faktur"]
        return {f["key"]: f for f in (Faktur.with_user(user) if user else Faktur)._dashboard_features()}

    @staticmethod
    def _counts(section):
        return {stat["key"]: stat["count"] for stat in section["stats"]}

    def _retur(self, state, tanggal="2026-10-05", **vals):
        return self.env["coretax.retur"].create({
            "sisi": "masukan", "move_id": self._invoice().id, "nomor_faktur": "0400260000000001",
            "nomor_dokumen_retur": f"RTR/{state}/{tanggal}", "tanggal_retur": tanggal, "state": state, **vals})

    def _bupot(self, state, tanggal="2026-10-05", **vals):
        return self.env["coretax.bupot"].create({
            "partner_id": self.partner_a.id, "tax_object_id": self.env.ref(TAX_OBJECT).id, "jumlah_bruto": 1000000,
            "dok_nomor": f"INV/{state}", "tanggal_pemotongan": tanggal, "state": state, **vals})

    def test_features_keys_and_order(self):
        data = self.env["coretax.faktur"].get_dashboard_data()
        self.assertEqual([f["key"] for f in data["features"]], ["dokumen_lain", "faktur_masukan", "retur", "bupot", "spt", "spt_tahunan", "partners"])
        for feature in data["features"]:
            self.assertEqual(set(feature), {"key", "title", "icon", "total", "attention", "stats", "links"})
            for stat in feature["stats"]:
                self.assertEqual(set(stat), {"key", "label", "count", "tone", "xmlid", "context"})
        self.assertIn("counts", data)  # kunci lama tetap ada

    def test_empty_sections_show_zero(self):
        for feature in self._features().values():
            if feature["key"] != "partners":  # lawan transaksi bawaan uji bisa belum cocok
                self.assertEqual((feature["total"], feature["attention"]), (0, 0), feature["key"])
            self.assertTrue(feature["stats"])
            self.assertTrue(all(stat["count"] == 0 for stat in feature["stats"] if stat["key"] != "unmatched"), feature["key"])

    @freeze_time("2026-10-25")
    def test_dokumen_lain_counts_by_state(self):
        self._doc(nomor_dokumen="D1")
        self._doc(nomor_dokumen="D2").last_error = "Kode dokumen tidak berlaku"
        for number, state in (("S1", "submitted"), ("S2", "cancel_requested"), ("A1", "approved"), ("R1", "rejected"),
                              ("C1", "cancelled")):
            self._doc(nomor_dokumen=number).write({"state": state})
        feature = self._features()["dokumen_lain"]
        self.assertEqual(self._counts(feature), {"draft": 2, "in_progress": 2, "approved_month": 1, "rejected": 1})
        self.assertEqual(feature["total"], 7)
        self.assertEqual(feature["attention"], 2)  # ditolak DJP + draft yang gagal dikirim
        by_key = {stat["key"]: stat for stat in feature["stats"]}
        self.assertEqual(by_key["draft"]["context"], {"search_default_draft": 1})
        self.assertEqual(by_key["rejected"]["xmlid"], "coretax_integration.action_coretax_dokumen_lain")
        self.assertEqual([link["xmlid"] for link in feature["links"]], ["coretax_integration.action_coretax_dokumen_lain_import"])

    @freeze_time("2026-10-25")
    def test_dokumen_lain_approved_counts_current_month_only(self):
        self._doc(nomor_dokumen="A-OKT", tanggal_dokumen="2026-10-02").state = "approved"
        self._doc(nomor_dokumen="A-SEP", tanggal_dokumen="2026-09-30").state = "approved"
        self._doc(nomor_dokumen="A-NOV", tanggal_dokumen="2026-11-01").state = "approved"
        self.assertEqual(self._counts(self._features()["dokumen_lain"])["approved_month"], 1)

    @freeze_time("2026-10-25")
    def test_retur_and_bupot_counts(self):
        for state in ("new", "draft", "pending_approval", "submitted", "cancel_requested", "approved", "rejected", "error",
                      "cancelled"):
            self._retur(state)
        self._retur("approved", tanggal="2026-09-01")
        retur = self._features()["retur"]
        self.assertEqual(self._counts(retur), {"todo": 1, "in_progress": 4, "approved_month": 1, "attention": 2})
        self.assertEqual(retur["total"], 10)
        self.assertEqual(retur["attention"], 2)
        for state in ("new", "error", "draft", "validated", "processing", "approved", "rejected", "cancelled"):
            self._bupot(state)
        self._bupot("approved", tanggal="2026-09-01")
        bupot = self._features()["bupot"]
        self.assertEqual(self._counts(bupot), {"todo": 2, "in_progress": 3, "approved_month": 1, "rejected": 1})
        self.assertEqual((bupot["total"], bupot["attention"]), (9, 2))  # gagal dan ditolak

    def test_partners_section_matches_existing_count(self):
        data = self.env["coretax.faktur"].get_dashboard_data()
        partners = {f["key"]: f for f in data["features"]}["partners"]
        self.assertEqual(self._counts(partners)["unmatched"], data["counts"]["partners_unmatched"])
        self.assertEqual(partners["stats"][0]["xmlid"], "coretax_integration.action_coretax_partner")

    @freeze_time("2026-10-25")
    def test_other_company_not_counted(self):
        other = self.env["res.company"].create({"name": "Perusahaan Lain"})
        self.env["coretax.dokumen.lain"].create({
            "company_id": other.id, "sisi": "masukan", "detail_transaksi": "TD.00314", "nomor_dokumen": "X-1",
            "tanggal_dokumen": "2026-10-02", "npwp_lawan": "0" * 16, "nama_lawan": "X", "state": "approved"})
        feature = self._features()["dokumen_lain"]
        self.assertEqual((feature["total"], self._counts(feature)["approved_month"]), (0, 0))

    def test_plain_coretax_user_can_load(self):
        user = self._user("rk_plain", "coretax_integration.group_coretax_user", "base.group_user")
        self._doc(nomor_dokumen="D1")
        features = self._features(user)
        self.assertEqual(features["dokumen_lain"]["total"], 1)
        self.assertEqual(set(features), {"dokumen_lain", "faktur_masukan", "retur", "bupot", "spt", "spt_tahunan", "partners"})

    def test_every_stat_points_to_existing_action_and_filter(self):
        for feature in self._features().values():
            for item in [*feature["stats"], *feature["links"]]:
                action = self.env.ref(item["xmlid"])
                self.assertEqual(action._name, "ir.actions.act_window", item["xmlid"])
                wanted = {key.removeprefix("search_default_") for key in item.get("context", {})
                          if key.startswith("search_default_")}
                if not wanted or not action.res_model:
                    continue
                arch = self.env[action.res_model].get_view(view_id=action.search_view_id.id or False, view_type="search")["arch"]
                for name in wanted:
                    self.assertIn(f'name="{name}"', arch, f"{feature['key']}.{item['key'] if 'key' in item else item['xmlid']}: {name}")

    def test_template_uses_only_known_keys(self):
        """Tidak ada Chrome untuk uji JS: templat diurai dan setiap kunci data yang dipakainya harus ada di `features`."""
        import re
        from pathlib import Path

        from odoo.tools import file_path

        base = Path(file_path("coretax_integration/static/src/dashboard"))
        template = (base / "coretax_dashboard.xml").read_text()
        script = (base / "coretax_dashboard.js").read_text()
        self.assertIn('t-foreach="this.d.features"', template)
        self.assertIn("openFeature(", script)
        self.assertIn("this.openFeature(", template)
        feature = self._features()["dokumen_lain"]
        known = {"f": set(feature), "stat": set(feature["stats"][0]), "link": set(feature["links"][0])}
        used = re.findall(r"\b(f|stat|link)\.(\w+)", template)
        self.assertTrue(used)
        for scope, key in used:
            self.assertIn(key, known[scope], f"{scope}.{key} tidak ada di data features")
        for scope in known:
            self.assertTrue(any(s == scope for s, _k in used), f"templat tidak memakai {scope}")

    def test_faktur_masukan_section(self):
        FM = self.env["coretax.faktur.masukan"].sudo()
        for index, (state, error) in enumerate([("prepopulated", False), ("prepopulated", False), ("dikreditkan", False),
                                                ("tidak_dikreditkan", False), ("dikreditkan", "DJP menolak konfirmasi")]):
            FM.create({"company_id": self.env.company.id, "aksatax_id": f"{index:08d}-0000-4000-8000-000000000000",
                       "nomor_faktur": f"N{index}", "state": state, "last_error": error})
        section = self._features()["faktur_masukan"]
        stats = {stat["key"]: stat for stat in section["stats"]}
        self.assertEqual((section["total"], section["attention"]), (5, 3))  # belum diputuskan + gagal dikonfirmasi
        self.assertEqual({key: stat["count"] for key, stat in stats.items()},
                         {"todo": 2, "credited": 2, "uncredited": 1, "failed": 1})
        self.assertEqual(stats["todo"]["xmlid"], "coretax_integration.action_coretax_faktur_masukan")
        self.assertEqual(stats["todo"]["context"], {"search_default_todo": 1})
        self.assertEqual(section["links"][0]["xmlid"], "coretax_integration.action_coretax_faktur_masukan_sync")

    def test_spt_section(self):
        Spt = self.env["coretax.spt"].sudo()
        for jenis, stage in (("ppn", "POSTED"), ("pph21", "REPORTED"), ("unifikasi", "FAILED")):
            Spt.create({"company_id": self.env.company.id, "jenis": jenis, "masa": 9, "tahun": 2026, "stage": stage})
        Spt.create({"company_id": self.env.company.id, "jenis": "ppn", "masa": 10, "tahun": 2026, "stage": "BELUM"})
        section = self._features()["spt"]
        stats = {stat["key"]: stat for stat in section["stats"]}
        self.assertEqual((section["total"], section["attention"]), (4, 1))
        self.assertEqual({key: stat["count"] for key, stat in stats.items()},
                         {"todo": 1, "in_progress": 1, "reported": 1, "failed": 1})
        self.assertEqual(stats["failed"]["context"], {"search_default_failed": 1})
        self.assertEqual(section["links"][0]["xmlid"], "coretax_integration.action_coretax_spt_sync")

    def test_spt_tahunan_section(self):
        Spt = self.env["coretax.spt.tahunan"].sudo()
        for index, stage in enumerate(["KONSEP_PROSES", "KONSEP_SIAP", "DRAF", "LAPOR", "KONSEP_GAGAL", "TOLAK"]):
            Spt.create({"company_id": self.env.company.id, "aksatax_id": f"{index:08d}-0000-4000-8000-000000000000",
                        "jns_spt": "ICT_RCITR", "tahun_pajak": 2020 + index, "stage": stage})
        section = self._features()["spt_tahunan"]
        stats = {stat["key"]: stat for stat in section["stats"]}
        self.assertEqual((section["total"], section["attention"]), (6, 4))  # perlu diisi (2) + gagal/ditolak (2)
        self.assertEqual({key: stat["count"] for key, stat in stats.items()},
                         {"todo": 2, "in_progress": 1, "reported": 1, "failed": 2})
        self.assertEqual(stats["todo"]["xmlid"], "coretax_integration.action_coretax_spt_tahunan")
        self.assertEqual(stats["failed"]["context"], {"search_default_failed": 1})
        self.assertEqual({link["xmlid"] for link in section["links"]},
                         {"coretax_integration.action_coretax_spt_tahunan_create", "coretax_integration.action_coretax_spt_tahunan_sync"})

    @freeze_time("2026-10-25")
    def test_stat_filters_open_the_same_rows_as_the_count(self):
        """Angka di kartu dan daftar yang dibuka kliknya harus sama: saringan awalnya memakai domain yang sama."""
        from datetime import datetime, time

        from dateutil.relativedelta import relativedelta
        from lxml import etree

        from odoo.tools.safe_eval import safe_eval

        for state in ("new", "draft", "pending_approval", "submitted", "approved", "rejected", "error"):
            self._retur(state)
            self._bupot(state)
        self._retur("approved", tanggal="2026-09-01")
        self._bupot("approved", tanggal="2026-09-01")
        for number, state in (("D1", "draft"), ("A1", "approved"), ("R1", "rejected"), ("S1", "submitted")):
            self._doc(nomor_dokumen=number).write({"state": state})
        self._doc(nomor_dokumen="A-SEP", tanggal_dokumen="2026-09-30").state = "approved"
        names = {"context_today": lambda: datetime.now(), "datetime": datetime, "time": time, "relativedelta": relativedelta}
        checked = 0
        for feature in self._features().values():
            for stat in feature["stats"]:
                wanted = [key.removeprefix("search_default_") for key in stat["context"]]
                action = self.env.ref(stat["xmlid"])
                if not wanted or not action.res_model:
                    continue
                arch = self.env[action.res_model].get_view(view_id=action.search_view_id.id or False, view_type="search")["arch"]
                node = etree.fromstring(arch).xpath(f"//filter[@name='{wanted[0]}']")[0]
                domain = safe_eval(node.get("domain"), names)
                rows = self.env[action.res_model].search_count(domain + [("company_id", "=", self.env.company.id)])
                self.assertEqual(rows, stat["count"], f"{feature['key']}.{stat['key']}: kartu {stat['count']}, daftar {rows}")
                checked += 1
        self.assertGreater(checked, 10)
