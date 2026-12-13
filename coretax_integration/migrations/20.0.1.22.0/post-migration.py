"""Migrasi 1.22.0: asal dokumen lain yang sudah ada (kolom baru asal_dokumen) dan satuan barang/jasa draft."""

# Satuan Coretax khusus jasa (sama dengan models/account_move_line.SERVICE_ONLY_UNITS); UM.0033 sah untuk keduanya
SERVICE_ONLY_UNITS = tuple(f"UM.{n:04d}" for n in range(23, 32))


def _xmlid(cr, name):
    cr.execute("SELECT res_id FROM ir_model_data WHERE module = 'l10n_id_efaktur_coretax' AND name = %s", [name])
    row = cr.fetchone()
    return row and row[0]


def _mark_self_recorded(cr):
    """Dokumen yang dibuat di Odoo direkam sendiri: keluaran, belum punya ID PajakMu, pernah dikirim dari Odoo, atau
    belum disetujui. Dokumen tarikan dibuat berstatus disetujui (lalu bisa dibatalkan) tanpa riwayat kirim: asalnya
    (prepopulated DJP atau rekaman di PajakMu) belum diketahui dan diisi saat ditarik/diperbarui lagi dari PajakMu."""
    cr.execute("""
        UPDATE coretax_dokumen_lain
           SET asal_dokumen = 'rekam'
         WHERE asal_dokumen IS NULL
           AND (sisi = 'keluaran' OR aksatax_id IS NULL OR submitted_at IS NOT NULL
                OR state IN ('draft', 'submitted', 'rejected'))
    """)


def _fit_draft_object_units(cr):
    """Baris barang/jasa dokumen draft yang satuannya tidak cocok dengan jenisnya (DJP: "SatuanBrgJasa should be unit
    of SERVICES") diganti satuan bawaan jenisnya, sama dengan coretax.dokumen.lain.objek._satuan_bawaan: jasa Lainnya
    (UM.0033), barang Unit (UM.0018). Dokumen yang sudah dikirim terkunci dan tidak diubah."""
    unit_id, both_id = _xmlid(cr, "uom_code_0018"), _xmlid(cr, "uom_code_0033")
    if not (unit_id and both_id):
        return
    cr.execute("""
        UPDATE coretax_dokumen_lain_objek o
           SET satuan_id = CASE WHEN o.brg_jasa = 'services' THEN %(both)s ELSE %(unit)s END
          FROM coretax_dokumen_lain d, l10n_id_efaktur_coretax_uom_code u
         WHERE d.id = o.dokumen_id AND d.state = 'draft' AND u.id = o.satuan_id AND u.code <> 'UM.0033'
           AND (o.brg_jasa = 'services') <> (u.code IN %(service_only)s)
    """, {"unit": unit_id, "both": both_id, "service_only": SERVICE_ONLY_UNITS})


def migrate(cr, version):
    _mark_self_recorded(cr)
    _fit_draft_object_units(cr)
