from odoo.tests import tagged

from .common import CoretaxTestCommon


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

    def test_no_code_warning_considers_line_code(self):
        self.product_a.l10n_id_product_code = False
        move = self._invoice()
        warnings = [msg for level, msg in move._coretax_check() if level == "warning"]
        self.assertTrue(any("tanpa Kode Barang/Jasa" in msg for msg in warnings), warnings)
        self._line(move).coretax_product_code_id = self.code_goods
        warnings = [msg for level, msg in move._coretax_check() if level == "warning"]
        self.assertFalse(any("tanpa Kode Barang/Jasa" in msg for msg in warnings), warnings)
