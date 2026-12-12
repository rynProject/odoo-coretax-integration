"""Migrasi 1.21.0, dengan SQL supaya upgrade database besar tidak menulis ulang journal item lewat ORM (tanpa
_check_balanced/_sync_* per faktur, tanpa kunci baris lama)."""

# Satuan Coretax khusus jasa (sama dengan models/account_move_line.SERVICE_ONLY_UNITS); UM.0033 sah untuk keduanya
SERVICE_ONLY_UNITS = tuple(f"UM.{n:04d}" for n in range(23, 32))
RECREATE_STATES = ("rejected", "cancelled", "error")
# galat sementara (tools/client.TRANSIENT_CODES): draft mungkin sudah dibuat di PajakMu, jadi tidak diarsipkan
TRANSIENT_CODES = ("TIMEOUT", "CONNECTION", "UNAVAILABLE", "RATE_LIMITED", "IDEMPOTENCY_IN_PROGRESS")


def _xmlid(cr, name):
    cr.execute("SELECT res_id FROM ir_model_data WHERE module = 'l10n_id_efaktur_coretax' AND name = %s", [name])
    row = cr.fetchone()
    return row and row[0]


def _fill_missing_uom_codes(cr):
    """Satuan (Coretax) baris lama yang masih kosong (kolom dibuat kosong saat upgrade 1.20.0) diisi satuan yang akan
    dikirim (account.move.line._coretax_default_uom_code), supaya tampil di daftar baris: hanya baris produk faktur
    pelanggan perusahaan Indonesia yang tidak dibatalkan dan belum punya e-Faktur aktif."""
    unit_id, both_id = _xmlid(cr, "uom_code_0018"), _xmlid(cr, "uom_code_0033")
    if not (unit_id and both_id):
        return
    cr.execute("""
        WITH cand AS (
            SELECT l.id,
                   COALESCE(l.coretax_item_type,
                            CASE WHEN pt.type = 'service' THEN 'service' ELSE 'goods' END) = 'service' AS service,
                   COALESCE(u.l10n_id_uom_code, %(unit)s) AS unit_id
              FROM account_move_line l
              JOIN account_move m ON m.id = l.move_id
              JOIN res_company c ON c.id = m.company_id
              JOIN res_partner cp ON cp.id = c.partner_id
              JOIN res_country co ON co.id = cp.country_id AND co.code = 'ID'
              LEFT JOIN uom_uom u ON u.id = l.product_uom_id
              LEFT JOIN product_product pp ON pp.id = l.product_id
              LEFT JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE l.display_type = 'product' AND l.coretax_uom_code_id IS NULL
               AND m.move_type = 'out_invoice' AND m.state != 'cancel'
               AND (m.coretax_faktur_id IS NULL OR m.coretax_state IN %(recreate)s)
        )
        UPDATE account_move_line l
           SET coretax_uom_code_id = CASE
                   WHEN uc.code = 'UM.0033' OR (uc.code IN %(service_only)s) = cand.service THEN cand.unit_id
                   ELSE %(both)s END
          FROM cand
          JOIN l10n_id_efaktur_coretax_uom_code uc ON uc.id = cand.unit_id
         WHERE l.id = cand.id
    """, {"unit": unit_id, "both": both_id, "recreate": RECREATE_STATES, "service_only": SERVICE_ONLY_UNITS})


def _settle_efaktur_of_cancelled_invoices(cr):
    """e-Faktur dari faktur yang sudah dibatalkan sebelum versi ini: tidak Perlu tindakan lagi; yang tidak pernah ada
    di PajakMu (tanpa ID, galat bukan sementara) diarsipkan."""
    cr.execute("""
        UPDATE coretax_faktur f SET attention = FALSE
          FROM account_move m
         WHERE m.id = f.move_id AND m.state = 'cancel' AND f.attention
    """)
    cr.execute("""
        UPDATE coretax_faktur f SET active = FALSE
          FROM account_move m
         WHERE m.id = f.move_id AND m.state = 'cancel' AND f.active AND f.aksatax_id IS NULL
           AND (f.error_code IS NULL OR f.error_code NOT IN %s)
    """, [TRANSIENT_CODES])


def migrate(cr, version):
    _fill_missing_uom_codes(cr)
    _settle_efaktur_of_cancelled_invoices(cr)
