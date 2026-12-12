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


@tagged("post_install", "-at_install", "post_install_l10n")
class TestRingkasanMasa(DokumenLainCommon):
    """Ringkasan Coretax sebagai dashboard: 12 masa terakhir (PPN keluaran, PPN masukan dikreditkan, perkiraan
    kurang bayar) dan tahap SPT Masa per jenis. Semua angka dari data Odoo perusahaan aktif."""

    def _periods(self, user=None):
        Faktur = self.env["coretax.faktur"]
        data = (Faktur.with_user(user) if user else Faktur).get_dashboard_data()
        return {p["key"]: p for p in data["periods"]}

    def _faktur(self, invoice_date, state="approved", ppn=11000, dpp=100000, kode="01"):
        return self.env["coretax.faktur"].create({
            "move_id": self._invoice(invoice_date=invoice_date).id, "state": state, "total_ppn": ppn, "total_dpp": dpp,
            "kd_jenis_transaksi": kode})

    def _masukan(self, state, ppn, masa_pajak=10, tahun_pajak=2026, masa_kredit=0, tahun_kredit=0, company=None):
        count = self.env["coretax.faktur.masukan"].sudo().search_count([])
        return self.env["coretax.faktur.masukan"].sudo().create({
            "company_id": (company or self.env.company).id, "aksatax_id": f"{count:08d}-0000-4000-8000-000000000000",
            "nomor_faktur": f"FM{count}", "state": state, "nilai_ppn": ppn, "masa_pajak": masa_pajak,
            "tahun_pajak": tahun_pajak, "masa_kredit": masa_kredit, "tahun_kredit": tahun_kredit})

    def _dl(self, sisi, ppn, detail, state="approved", tanggal="2026-10-05", **vals):
        count = self.env["coretax.dokumen.lain"].search_count([])
        return self.env["coretax.dokumen.lain"].create({
            "sisi": sisi, "detail_transaksi": detail, "nomor_dokumen": f"DL-{count}", "tanggal_dokumen": tanggal,
            "npwp_lawan": "0" * 16, "nama_lawan": "Lawan", "jumlah_dpp": ppn * 100 // 12, "jumlah_ppn": ppn,
            "state": state, **vals})

    def test_replacement_reusing_the_replaced_number_counts_once(self):
        """Dokumen pengganti boleh memakai nomor dokumen yang diganti: hanya yang diganti yang disingkirkan."""
        self._dl("keluaran", 10000, "TD.00301", nomor_dokumen="DL-SAMA")
        self._dl("keluaran", 12000, "TD.00301", nomor_dokumen="DL-SAMA", fg_pengganti="TD.00401",
                 nomor_dokumen_diganti="DL-SAMA", tanggal_dokumen_diganti="2026-10-05")
        period = self._periods()["2026-10"]
        self.assertEqual((period["dl_keluaran_count"], period["dl_keluaran_ppn"]), (1, 12000))

    def _nota_retur(self, sisi, state, ppn, tanggal="2026-10-05", faktur=None, **vals):
        count = self.env["coretax.retur"].search_count([])
        return self.env["coretax.retur"].create({
            "sisi": sisi, "move_id": self._invoice().id, "faktur_id": faktur.id if faktur else False,
            "nomor_faktur": "0400260000000001", "nomor_dokumen_retur": f"RTR/{count}", "tanggal_retur": tanggal,
            "state": state, "nilai_ppn": ppn, **vals})

    def _spt(self, jenis, masa, stage, tahun=2026, **vals):
        return self.env["coretax.spt"].sudo().create({
            "company_id": self.env.company.id, "jenis": jenis, "masa": masa, "tahun": tahun, "stage": stage, **vals})

    @freeze_time("2026-10-25")
    def test_twelve_periods_end_at_current_month(self):
        data = self.env["coretax.faktur"].get_dashboard_data()
        keys = [p["key"] for p in data["periods"]]
        self.assertEqual(len(keys), 12)
        self.assertEqual((keys[0], keys[-1]), ("2025-11", "2026-10"))
        self.assertEqual(data["periods"][-1]["start"], "2026-10-01")
        self.assertEqual([j["key"] for j in data["spt_jenis"]], ["ppn", "pph21", "unifikasi"])

    @freeze_time("2026-10-25")
    def test_empty_periods_are_zero_and_without_spt(self):
        period = self._periods()["2026-10"]
        self.assertEqual((period["keluaran_count"], period["keluaran_ppn"], period["masukan_ppn"], period["ppn_net"]),
                         (0, 0, 0, 0))
        self.assertEqual(period["spt"], {"ppn": False, "pph21": False, "unifikasi": False})

    @freeze_time("2026-10-25")
    def test_keluaran_counts_approved_by_invoice_month(self):
        self._faktur("2026-10-02", ppn=11000, dpp=100000)
        self._faktur("2026-10-20", ppn=22000, dpp=200000)
        self._faktur("2026-10-21", state="draft", ppn=99000)
        self._faktur("2026-10-22", state="rejected", ppn=99000)
        self._faktur("2026-09-30", ppn=5500, dpp=50000)
        periods = self._periods()
        october = periods["2026-10"]
        self.assertEqual((october["keluaran_count"], october["keluaran_dpp"], october["keluaran_ppn"]), (2, 300000, 33000))
        self.assertEqual((periods["2026-09"]["keluaran_count"], periods["2026-09"]["keluaran_ppn"]), (1, 5500))

    @freeze_time("2026-10-25")
    def test_ppn_not_collected_by_seller_is_left_out_of_estimate(self):
        """Kode 02/03 dipungut pemungut, 07 tidak dipungut, 08 dibebaskan: tidak menambah kurang bayar penjual."""
        self._faktur("2026-10-02", ppn=11000, kode="01")
        for kode in ("02", "03", "07", "08"):
            self._faktur("2026-10-03", ppn=1000, kode=kode)
        self._faktur("2026-10-04", ppn=2000, kode="TD.00304")  # bentuk kode Coretax
        october = self._periods()["2026-10"]
        self.assertEqual((october["keluaran_count"], october["keluaran_ppn"]), (6, 17000))
        self.assertEqual(october["keluaran_ppn_pungut"], 13000)
        self.assertEqual(october["ppn_net"], 13000)

    @freeze_time("2026-10-25")
    def test_masukan_counts_credited_by_credit_period(self):
        self._faktur("2026-10-02", ppn=50000)
        self._masukan("dikreditkan", 12000, masa_pajak=9, masa_kredit=10, tahun_kredit=2026)  # dikreditkan di Oktober
        self._masukan("dikreditkan", 3000, masa_pajak=10)  # tanpa masa kredit: ikut masa pajaknya
        self._masukan("dikreditkan", 7000, masa_pajak=9)
        self._masukan("tidak_dikreditkan", 40000, masa_pajak=10)
        self._masukan("prepopulated", 40000, masa_pajak=10)
        periods = self._periods()
        october = periods["2026-10"]
        self.assertEqual((october["masukan_count"], october["masukan_ppn"]), (2, 15000))
        self.assertEqual(october["ppn_net"], 35000)  # perkiraan kurang bayar
        self.assertEqual((periods["2026-09"]["masukan_ppn"], periods["2026-09"]["ppn_net"]), (7000, -7000))  # lebih bayar

    @freeze_time("2026-10-25")
    def test_estimate_includes_dokumen_lain_and_nota_retur(self):
        """Perkiraan memakai semua sumber PPN masa itu. Keluaran: e-Faktur dan Dokumen Lain disetujui (ekspor PPN 0
        tidak dihitung) dikurangi Nota Retur keluaran disetujui. Masukan: faktur masukan dan Dokumen Lain dikreditkan
        (masa kredit) dikurangi Nota Retur masukan disetujui (masa returnya). PPN yang tidak dipungut sendiri (kode
        02, 03, 07, 08) tidak menambah, dan returnya tidak mengurangi, kurang bayar."""
        self._faktur("2026-10-02", ppn=100000)
        self.assertEqual(self._periods()["2026-10"]["ppn_net"], 100000)
        self._dl("keluaran", 24000, "TD.00301")
        self._dl("keluaran", 5000, "TD.00307")
        self._dl("keluaran", 0, "TD.00311", kode_dokumen="OSD.00704")
        self._dl("keluaran", 9000, "TD.00301", state="draft")
        self._dl("masukan", 36000, "TD.00314", tanggal="2026-09-10", status_kredit="CREDITED", masa_kredit=10,
                 tahun_kredit=2026)
        self._dl("masukan", 7000, "TD.00314", status_kredit="UNCREDITED")
        self._masukan("dikreditkan", 20000, masa_pajak=10)
        self._nota_retur("keluaran", "approved", 6000, faktur=self._faktur("2026-09-01", ppn=50000))
        self._nota_retur("keluaran", "approved", 1000, faktur=self._faktur("2026-09-01", ppn=50000, kode="07"))
        self._nota_retur("keluaran", "submitted", 3000)
        self._nota_retur("masukan", "approved", 4000)
        self._nota_retur("masukan", "approved", 2500, tanggal="2026-09-30")
        self._nota_retur("masukan", "draft", 8000)
        # retur atas faktur masukan yang tidak dikreditkan: PPN-nya tidak pernah masuk PPN masukan
        self._nota_retur("masukan", "approved", 9000, is_creditable=False)
        # dokumen lain pengganti: yang diganti tidak dihitung lagi
        self._dl("keluaran", 10000, "TD.00301", nomor_dokumen="DL-ASAL")
        self._dl("keluaran", 12000, "TD.00301", nomor_dokumen="DL-GANTI", fg_pengganti="TD.00401",
                 nomor_dokumen_diganti="DL-ASAL", tanggal_dokumen_diganti="2026-10-05")
        # dokumen lain masukan yang sudah dibatalkan tidak lagi mengurangi
        self._dl("masukan", 5000, "TD.00314", state="cancelled", status_kredit="CREDITED", masa_kredit=10,
                 tahun_kredit=2026)
        periods = self._periods()
        october = periods["2026-10"]
        expected = {
            "keluaran_ppn": 100000, "keluaran_ppn_pungut": 100000,
            "dl_keluaran_count": 3, "dl_keluaran_ppn": 41000, "dl_keluaran_ppn_pungut": 36000,
            "retur_keluaran_count": 2, "retur_keluaran_ppn": 7000, "retur_keluaran_ppn_pungut": 6000,
            "masukan_count": 1, "masukan_ppn": 20000, "dl_masukan_count": 1, "dl_masukan_ppn": 36000,
            "retur_masukan_count": 1, "retur_masukan_ppn": 4000,
            "keluaran_total": 134000, "masukan_total": 52000, "ppn_net": 130000 - 52000,
        }
        self.assertEqual({key: october[key] for key in expected}, expected)
        september = periods["2026-09"]
        self.assertEqual((september["dl_masukan_ppn"], september["retur_masukan_ppn"]), (0, 2500))
        self.assertEqual(september["ppn_net"], 50000 + 2500)  # faktur kode 07 tidak dipungut sendiri

    @freeze_time("2026-10-25")
    def test_spt_stage_per_jenis(self):
        self._spt("ppn", 9, "POSTED", pembetulan=1, nominal=175000)
        self._spt("pph21", 9, "FAILED")
        self._spt("unifikasi", 10, "BELUM")
        self._spt("ppn", 9, "REPORTED", tahun=2025)  # di luar 12 masa
        periods = self._periods()
        ppn = periods["2026-09"]["spt"]["ppn"]
        self.assertEqual((ppn["stage"], ppn["label"], ppn["nominal"], ppn["pembetulan"]),
                         ("POSTED", "Konsep siap dikirim", 175000, 1))
        self.assertTrue(ppn["id"])
        self.assertEqual(periods["2026-09"]["spt"]["pph21"]["stage"], "FAILED")
        self.assertFalse(periods["2026-09"]["spt"]["unifikasi"])
        self.assertEqual(periods["2026-10"]["spt"]["unifikasi"]["stage"], "BELUM")
        self.assertFalse(periods["2025-11"]["spt"]["ppn"])

    @freeze_time("2026-10-25")
    def test_other_company_left_out_of_periods(self):
        other = self.env["res.company"].create({"name": "Perusahaan Lain"})
        self._masukan("dikreditkan", 9000, masa_pajak=10, company=other)
        self.env["coretax.spt"].sudo().create({"company_id": other.id, "jenis": "ppn", "masa": 10, "tahun": 2026,
                                               "stage": "REPORTED"})
        october = self._periods()["2026-10"]
        self.assertEqual((october["masukan_ppn"], october["spt"]["ppn"]), (0, False))

    @freeze_time("2026-10-25")
    def test_plain_coretax_user_can_load_periods(self):
        user = self._user("rk_masa", "coretax_integration.group_coretax_user", "account.group_account_invoice",
                          "base.group_user")
        self._faktur("2026-10-02", ppn=11000)
        self._spt("ppn", 10, "DRAFT")
        october = self._periods(user)["2026-10"]
        self.assertEqual((october["keluaran_ppn"], october["spt"]["ppn"]["stage"]), (11000, "DRAFT"))

    @freeze_time("2026-10-25")
    def test_template_uses_only_known_period_keys(self):
        """Tidak ada Chrome untuk uji JS: setiap kunci masa (`p.`) dan SPT (`cell.`) di templat harus ada di data."""
        import re
        from pathlib import Path

        from odoo.tools import file_path

        template = (Path(file_path("coretax_integration/static/src/dashboard")) / "coretax_dashboard.xml").read_text()
        script = (Path(file_path("coretax_integration/static/src/dashboard")) / "coretax_dashboard.js").read_text()
        self._spt("ppn", 10, "DRAFT")
        data = self.env["coretax.faktur"].get_dashboard_data()
        period = data["periods"][-1]
        known = set(period) | {"label", "short", "selected"}  # turunan di JS (lihat `periodRows`)
        used = re.findall(r"\bp\.(\w+)", template) + re.findall(r"\bp\.(\w+)", script)
        self.assertTrue(used)
        for key in used:
            self.assertIn(key, known, f"p.{key} tidak ada di data periods")
        spt_known = set(period["spt"]["ppn"]) | {"jenis", "period", "tone", "title"}
        for key in re.findall(r"\bcell\.(\w+)", template):
            self.assertIn(key, spt_known, f"cell.{key} tidak ada di data SPT")
