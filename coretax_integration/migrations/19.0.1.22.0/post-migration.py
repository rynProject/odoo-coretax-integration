"""Migrasi 1.22.0: asal dokumen lain yang sudah ada (kolom baru asal_dokumen)."""


def migrate(cr, version):
    # Dokumen yang dibuat di Odoo direkam sendiri: keluaran, belum disetujui, belum punya ID PajakMu, atau pernah dikirim
    # dari Odoo. Dokumen masukan disetujui tanpa riwayat kirim adalah hasil tarik dari PajakMu: asalnya (prepopulated
    # DJP atau rekaman di PajakMu) belum diketahui dan diisi saat dokumen itu ditarik/diperbarui lagi dari PajakMu.
    cr.execute("""
        UPDATE coretax_dokumen_lain
           SET asal_dokumen = 'rekam'
         WHERE asal_dokumen IS NULL
           AND (sisi = 'keluaran' OR state != 'approved' OR aksatax_id IS NULL OR submitted_at IS NOT NULL)
    """)
