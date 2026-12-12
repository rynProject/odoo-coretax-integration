from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import CP_ID, FAKTUR_ID, CoretaxTestCommon


@tagged("post_install", "-at_install", "post_install_l10n")
class TestBarangJasa(CoretaxTestCommon):
    """Pilihan jenis Barang/Jasa dan kode barang/jasa Coretax per baris faktur."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.code_service = cls.env.ref("l10n_id_efaktur_coretax.product_code_010101_service")
        cls.code_goods = cls.env.ref("l10n_id_efaktur_coretax.product_code_010000_goods")
        cls.service = cls.env["product.product"].create({"name": "Jasa Konsultasi", "type": "service", "list_price": 1000})

    def _service_invoice(self):
        return self._invoice(invoice_line_ids=[(0, 0, {
            "product_id": self.service.id, "quantity": 2, "price_unit": 50000, "discount": 10,
            "tax_ids": [(6, 0, self.tax_sale_a.ids)]})])

    def _line(self, move):
        return move.invoice_line_ids.filtered(lambda l: l.display_type == "product")

    def test_unit_choices_follow_effective_type_on_invoice_line(self):
        """Jenis baris kosong (ikut produk): pilihan Satuan (Coretax) di baris faktur mengikuti jenis produk."""
        line = self._line(self._service_invoice())
        line.coretax_item_type = False
        self.assertEqual(line.coretax_unit_kind, "service")
        line.coretax_item_type = "goods"
        self.assertEqual(line.coretax_unit_kind, "goods")

    def test_kind_filled_from_xmlid(self):
        Code = self.env["l10n_id_efaktur_coretax.product.code"]
        self.assertEqual(self.code_service.coretax_kind, "service")
        self.assertEqual(self.code_goods.coretax_kind, "goods")
        self.assertEqual(Code.search_count([("coretax_kind", "=", False)]), 0)

    def test_line_defaults_from_product(self):
        line = self._line(self._service_invoice())
        self.assertEqual(line.coretax_item_type, "service")
        self.assertEqual(line.coretax_product_code_id, self.service.l10n_id_product_code)
        goods_line = self._line(self._invoice())
        self.assertEqual(goods_line.coretax_item_type, "goods")
        self.assertEqual(goods_line.coretax_product_code_id, self.product_a.l10n_id_product_code)

    def test_override_goes_into_payload(self):
        move = self._invoice()
        before = move._coretax_line_vals()[0]
        self.assertEqual(before["jenis"], "BARANG")
        self._line(move).write({"coretax_item_type": "service", "coretax_product_code_id": self.code_service.id})
        after = move._coretax_line_vals()[0]
        self.assertEqual((after["jenis"], after["kodeObjek"]), ("JASA", "010101"))
        for key in ("hargaSatuan", "diskon", "jumlahBarang"):
            self.assertEqual(after[key], before[key], key)

    def test_lines_without_override_follow_product(self):
        move = self._service_invoice()
        before = move._coretax_line_vals()
        self.assertEqual(before[0]["jenis"], "JASA")
        self._line(move).write({"coretax_item_type": False, "coretax_product_code_id": False})
        self.assertEqual(move._coretax_line_vals(), before)

    def test_mismatch_is_error_in_check(self):
        move = self._invoice()
        line = self._line(move)
        line.write({"coretax_item_type": "service", "coretax_product_code_id": self.code_goods.id})
        errors = [msg for level, msg in move._coretax_check() if level == "error"]
        self.assertTrue(any("jenis baris dipilih jasa" in msg and "010000" in msg for msg in errors), errors)
        line.write({"coretax_product_code_id": self.code_service.id})
        errors = [msg for level, msg in move._coretax_check() if level == "error"]
        self.assertFalse(any("jenis baris dipilih" in msg for msg in errors), errors)
        self.code_goods.sudo().coretax_kind = False
        line.write({"coretax_product_code_id": self.code_goods.id})
        errors = [msg for level, msg in move._coretax_check() if level == "error"]
        self.assertFalse(any("jenis baris dipilih" in msg for msg in errors), errors)
        self.assertFalse(line._coretax_item_mismatch())

    def test_unit_must_fit_line_type(self):
        """Satuan (Coretax) harus cocok dengan jenis baris, seperti satuanCocokJenis PajakMu: UM.0023-UM.0031
        khusus jasa, UM.0033 (Lainnya) untuk barang dan jasa."""
        unit = self.env.ref("uom.product_uom_unit")
        self.assertEqual(unit.l10n_id_uom_code.code, "UM.0018")
        jam = self.env.ref("l10n_id_efaktur_coretax.uom_code_0027")
        unit_0018 = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")

        def unit_errors(move):
            return [msg for level, msg in move._coretax_check() if level == "error" and "Satuan (Coretax)" in msg]

        service_move, goods_move = self._service_invoice(), self._invoice()
        self.assertFalse(unit_errors(service_move))
        self.assertFalse(unit_errors(goods_move))
        # pilihan pengguna yang tidak cocok tetap ditolak, dengan arahan ke kolom Satuan (Coretax)
        self._line(service_move).coretax_uom_code_id = unit_0018
        [error] = unit_errors(service_move)
        for text in ("Jasa Konsultasi", "UM.0018", "Jam (UM.0027)", "Hari (UM.0026)", "Kegiatan (UM.0030)",
                     "Lainnya (UM.0033)", "pilih Satuan (Coretax) di baris faktur"):
            self.assertIn(text, error)
        self._line(goods_move).coretax_uom_code_id = jam
        [error] = unit_errors(goods_move)
        self.assertIn("UM.0027", error)
        # baris negatif (diskon global, sering produk jasa bersatuan Unit) dibagikan ke baris lain, tidak dikirim
        taxes = [(6, 0, self.tax_sale_a.ids)]
        discounted = self._invoice(invoice_line_ids=[
            (0, 0, {"product_id": self.product_a.id, "quantity": 1, "price_unit": 100000, "tax_ids": taxes}),
            (0, 0, {"product_id": self.service.id, "quantity": 1, "price_unit": -10000, "tax_ids": taxes}),
        ])
        self._line(discounted).filtered(lambda l: l.price_unit < 0).coretax_uom_code_id = unit_0018
        self.assertFalse(unit_errors(discounted))

    def test_service_line_with_goods_unit_defaults_to_lainnya(self):
        """Tanpa Manage Multiple Units of Measure semua baris bersatuan Units (UM.0018, khusus barang): baris jasa
        otomatis memakai Lainnya (UM.0033), yang sah untuk barang dan jasa; baris barang tetap UM.0018."""
        service_line = self._line(self._service_invoice())
        self.assertEqual(service_line.product_uom_id, self.env.ref("uom.product_uom_unit"))
        self.assertEqual(service_line.coretax_uom_code_id.code, "UM.0033")
        vals = service_line.move_id._coretax_line_vals()[0]
        self.assertEqual((vals["satuan"], vals["kodeSatuan"]), ("UM.0033", "UM.0033"))
        goods_line = self._line(self._invoice())
        self.assertEqual(goods_line.coretax_uom_code_id.code, "UM.0018")
        self.assertEqual(goods_line.move_id._coretax_line_vals()[0]["kodeSatuan"], "UM.0018")
        # baris barang yang dijadikan jasa ikut pindah ke Lainnya
        goods_line.coretax_item_type = "service"
        self.assertEqual(goods_line.coretax_uom_code_id.code, "UM.0033")

    def test_manual_unit_choice_is_kept(self):
        jam = self.env.ref("l10n_id_efaktur_coretax.uom_code_0027")
        move = self._invoice(invoice_line_ids=[(0, 0, {
            "product_id": self.service.id, "quantity": 2, "price_unit": 50000, "coretax_uom_code_id": jam.id,
            "tax_ids": [(6, 0, self.tax_sale_a.ids)]})])
        line = self._line(move)
        self.assertEqual(line.coretax_uom_code_id, jam)
        line.sudo().write({"name": "Jasa konsultasi Desember"})
        self.assertEqual(line.coretax_uom_code_id, jam)
        self.assertEqual(move._coretax_line_vals()[0]["kodeSatuan"], "UM.0027")

    def test_unit_code_set_later_reaches_unsent_invoices_only(self):
        """Kode E-Faktur satuan diisi sesudah faktur dibuat (dulu dibaca saat kirim): baris faktur yang belum punya
        e-Faktur ikut kode baru; pilihan manual dan faktur yang e-Fakturnya sudah ada tetap."""
        unit = self.env.ref("uom.product_uom_unit")
        kilogram = self.env.ref("l10n_id_efaktur_coretax.uom_code_0003")
        unsent = self._line(self._invoice())
        manual = self._line(self._invoice())
        manual.coretax_uom_code_id = self.env.ref("l10n_id_efaktur_coretax.uom_code_0033")
        sent_move = self._invoice()
        self.env["coretax.faktur"].create({"move_id": sent_move.id, "state": "approved", "aksatax_id": FAKTUR_ID,
                                           "nomor_faktur": "0400260000000001"})
        unit.l10n_id_uom_code = kilogram
        self.assertEqual(unsent.coretax_uom_code_id, kilogram)
        self.assertEqual(unsent.move_id._coretax_line_vals()[0]["kodeSatuan"], "UM.0003")
        self.assertEqual(manual.coretax_uom_code_id.code, "UM.0033")
        self.assertEqual(self._line(sent_move).coretax_uom_code_id.code, "UM.0018")

    def test_old_lines_without_unit_choice_use_default(self):
        """Baris lama (kolom dibuat kosong saat upgrade) memakai satuan bawaan saat dikirim."""
        line = self._line(self._service_invoice())
        self.env.flush_all()
        self.env.cr.execute("UPDATE account_move_line SET coretax_uom_code_id = NULL WHERE id = %s", [line.id])
        line.invalidate_recordset(["coretax_uom_code_id"])
        self.assertFalse(line.coretax_uom_code_id)
        self.assertEqual(line.move_id._coretax_line_vals()[0]["kodeSatuan"], "UM.0033")

    def test_no_code_warning_considers_line_code(self):
        self.product_a.l10n_id_product_code = False
        move = self._invoice()
        warnings = [msg for level, msg in move._coretax_check() if level == "warning"]
        self.assertTrue(any("tanpa Kode Barang/Jasa" in msg for msg in warnings), warnings)
        self._line(move).coretax_product_code_id = self.code_goods
        warnings = [msg for level, msg in move._coretax_check() if level == "warning"]
        self.assertFalse(any("tanpa Kode Barang/Jasa" in msg for msg in warnings), warnings)


@tagged("post_install", "-at_install", "post_install_l10n")
class TestItemWizard(CoretaxTestCommon):
    """Wizard Atur barang/jasa e-Faktur: mengubah jenis dan kode pada faktur yang sudah diposting."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.code_service = cls.env.ref("l10n_id_efaktur_coretax.product_code_010101_service")
        cls.code_goods = cls.env.ref("l10n_id_efaktur_coretax.product_code_010000_goods")
        # Satuan Lainnya (UM.0033) cocok untuk barang dan jasa, jadi jenis baris bebas diganti.
        cls.env.ref("uom.product_uom_unit").l10n_id_uom_code = cls.env.ref("l10n_id_efaktur_coretax.uom_code_0033")

    def _move(self):
        """Faktur terposting dengan satu baris berpajak dan satu baris tanpa pajak."""
        return self._invoice(invoice_line_ids=[
            (0, 0, {"product_id": self.product_a.id, "quantity": 2, "price_unit": 50000, "discount": 10,
                    "tax_ids": [(6, 0, self.tax_sale_a.ids)]}),
            (0, 0, {"product_id": self.product_b.id, "quantity": 1, "price_unit": 1000, "tax_ids": [(5, 0, 0)]}),
        ])

    def _wizard(self, move, user=None, **context):
        Wizard = self.env["coretax.item.wizard"]
        if user:
            Wizard = Wizard.with_user(user)
        return Wizard.with_context(default_move_id=move.id, **context).create({})

    def _efaktur(self, move, **vals):
        return self.env["coretax.faktur"].create({
            "move_id": move.id, "version": 1, "state": "approved", "aksatax_id": FAKTUR_ID,
            "nomor_faktur": "0400260000000001", **vals})

    def test_wizard_defaults_list_product_lines(self):
        move = self._move()
        taxed = move.invoice_line_ids.filtered(lambda l: l.display_type == "product" and l.tax_ids)
        wiz = self._wizard(move)
        self.assertEqual(len(wiz.line_ids), len(taxed))
        self.assertEqual(wiz.line_ids.move_line_id, taxed)
        self.assertEqual(wiz.line_ids.item_type, taxed.coretax_item_type)
        self.assertEqual(wiz.line_ids.product_code_id, taxed.coretax_product_code_id)

    def test_wizard_writes_posted_invoice_lines(self):
        move = self._move()
        wiz = self._wizard(move)
        wiz.line_ids.write({"item_type": "service", "product_code_id": self.code_service.id})
        action = wiz.action_save()
        self.assertEqual(action["type"], "ir.actions.act_window_close")
        line = wiz.line_ids.move_line_id
        self.assertEqual((line.coretax_item_type, line.coretax_product_code_id), ("service", self.code_service))
        self.assertEqual(move._coretax_line_vals()[0]["jenis"], "JASA")
        self.assertIn("diubah pada 1 baris", " ".join(move.message_ids.mapped("body")))

    def test_wizard_rejects_mismatch(self):
        move = self._move()
        wiz = self._wizard(move)
        wiz.line_ids.write({"item_type": "service", "product_code_id": self.code_goods.id})
        with self.assertRaises(UserError) as caught:  # assertRaises memutar balik savepoint; assertRaisesRegex tidak di Odoo 19
            wiz.action_save()
        self.assertIn("kode", str(caught.exception))
        self.assertEqual(wiz.line_ids.move_line_id.coretax_item_type, "goods")

    def test_wizard_changes_unit_of_posted_invoice(self):
        move = self._move()
        jam = self.env.ref("l10n_id_efaktur_coretax.uom_code_0027")
        wiz = self._wizard(move)
        self.assertEqual(wiz.line_ids.uom_code_id, wiz.line_ids.move_line_id.coretax_uom_code_id)
        wiz.line_ids.write({"item_type": "service", "product_code_id": self.code_service.id, "uom_code_id": jam.id})
        wiz.action_save()
        line = wiz.line_ids.move_line_id
        self.assertEqual((line.coretax_item_type, line.coretax_uom_code_id), ("service", jam))
        self.assertEqual(move._coretax_line_vals()[0]["kodeSatuan"], "UM.0027")

    def test_wizard_switching_to_service_moves_goods_unit_to_lainnya(self):
        self.env.ref("uom.product_uom_unit").l10n_id_uom_code = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")
        wiz_line = self._wizard(self._move()).line_ids
        self.assertEqual(wiz_line.uom_code_id.code, "UM.0018")
        wiz_line.item_type = "service"
        wiz_line._onchange_item_type()
        self.assertEqual(wiz_line.uom_code_id.code, "UM.0033")

    def test_wizard_leaves_old_lines_without_unit_untouched(self):
        """Baris lama (Satuan (Coretax) kosong sejak upgrade) yang tidak diubah di wizard tidak ditulis dan tidak
        dihitung sebagai perubahan."""
        move = self._move()
        line = move.invoice_line_ids.filtered(lambda l: l.display_type == "product" and l.tax_ids)
        self.env.flush_all()
        self.env.cr.execute("UPDATE account_move_line SET coretax_uom_code_id = NULL WHERE id = %s", [line.id])
        line.invalidate_recordset(["coretax_uom_code_id"])
        wiz = self._wizard(move)
        self.assertEqual(wiz.line_ids.uom_code_id.code, "UM.0033")  # yang akan dikirim
        wiz.action_save()
        self.assertFalse(line.coretax_uom_code_id)
        self.assertNotIn("diubah pada", " ".join(move.message_ids.mapped("body")))

    def test_wizard_unit_choices_follow_effective_type(self):
        """Jenis baris kosong (ikut produk): pilihan satuan mengikuti jenis produk, jadi baris jasa bisa memilih Jam."""
        service = self.env["product.product"].create({"name": "Jasa Lama", "type": "service"})
        move = self._invoice(invoice_line_ids=[(0, 0, {"product_id": service.id, "quantity": 1, "price_unit": 1000,
                                                       "tax_ids": [(6, 0, self.tax_sale_a.ids)]})])
        wiz_line = self._wizard(move).line_ids
        wiz_line.item_type = False
        self.assertEqual(wiz_line.unit_kind, "service")

    def test_wizard_rejects_unit_that_does_not_fit(self):
        """Baris yang dijadikan jasa harus memakai satuan jasa: Unit (UM.0018) hanya untuk barang."""
        self.env.ref("uom.product_uom_unit").l10n_id_uom_code = self.env.ref("l10n_id_efaktur_coretax.uom_code_0018")
        move = self._move()
        wiz = self._wizard(move)
        wiz.line_ids.write({"item_type": "service", "product_code_id": self.code_service.id})
        with self.assertRaises(UserError) as caught:  # assertRaises memutar balik savepoint; assertRaisesRegex tidak
            wiz.action_save()
        self.assertIn("UM.0018", str(caught.exception))
        self.assertEqual(wiz.line_ids.move_line_id.coretax_item_type, "goods")

    def test_wizard_blocked_when_efaktur_running(self):
        move = self._move()
        faktur = self._efaktur(move)
        wiz = self._wizard(move)
        wiz.line_ids.write({"item_type": "service", "product_code_id": self.code_service.id})
        with self.assertRaisesRegex(UserError, "Ganti e-Faktur"):
            wiz.action_save()
        faktur.state = "rejected"
        wiz.action_save()
        self.assertEqual(wiz.line_ids.move_line_id.coretax_item_type, "service")

    def test_wizard_rejects_line_of_other_invoice(self):
        """Baris wizard harus milik faktur wizard itu sendiri: penjaga e-Faktur hanya memeriksa faktur wizard."""
        move = self._move()
        other = self._move()
        other_line = other.invoice_line_ids.filtered(lambda l: l.display_type == "product" and l.tax_ids)
        wiz = self._wizard(move)
        wiz.write({"line_ids": [(0, 0, {"move_line_id": other_line.id, "item_type": "service",
                                        "product_code_id": self.code_service.id})]})
        with self.assertRaisesRegex(UserError, "bukan baris faktur"):
            wiz.action_save()
        self.assertEqual(other_line.coretax_item_type, "goods")

    def test_wizard_allowed_while_replacement_open(self):
        move = self._move()
        self._efaktur(move, replace_requested=True)
        wiz = self._wizard(move)
        wiz.line_ids.write({"item_type": "service", "product_code_id": self.code_service.id})
        wiz.action_save()
        self.assertEqual(wiz.line_ids.move_line_id.coretax_item_type, "service")

    def test_wizard_as_plain_coretax_user(self):
        move = self._move()
        company = move.company_id
        groups = self.env.ref("account.group_account_invoice") | self.env.ref("coretax_integration.group_coretax_user")
        user = self.env["res.users"].create({
            "name": "Operator Faktur", "login": "itemuser", "email": "itemuser@example.com", "company_id": company.id,
            "company_ids": [(6, 0, company.ids)], "groups_id": [(6, 0, groups.ids)]})
        wiz = self._wizard(move, user=user)
        wiz.line_ids.write({"item_type": "service", "product_code_id": self.code_service.id})
        wiz.action_save()
        self.assertEqual(wiz.line_ids.move_line_id.sudo().coretax_item_type, "service")

    def test_send_wizard_row_action(self):
        move = self._move()
        send = self.env["coretax.send.wizard"].with_context(default_move_ids=[(6, 0, move.ids)]).create({})
        action = send.line_ids.action_open_items()
        self.assertEqual(action["res_model"], "coretax.item.wizard")
        self.assertEqual(action["context"]["default_move_id"], move.id)
        self.assertTrue(action["context"]["coretax_from_send"])

    def test_wizard_from_send_reopens_send_wizard(self):
        move = self._move()
        wiz = self._wizard(move, coretax_from_send=True)
        wiz.line_ids.write({"item_type": "service", "product_code_id": self.code_service.id})
        action = wiz.action_save()
        self.assertEqual(action["res_model"], "coretax.send.wizard")
        self.assertEqual(action["context"]["default_move_ids"], [(6, 0, move.ids)])

    def test_button_visible_only_when_sendable(self):
        arch = etree.fromstring(self.env["account.move"].get_view(
            self.env.ref("account.view_move_form").id, "form")["arch"])
        [button] = arch.xpath("//button[@name='action_coretax_open_item_wizard']")
        self.assertIn("coretax_can_send", button.get("modifiers"))  # Odoo 16: attrs -> modifiers (JSON)
        move = self._move()
        self.assertEqual(move.action_coretax_open_item_wizard()["res_model"], "coretax.item.wizard")
