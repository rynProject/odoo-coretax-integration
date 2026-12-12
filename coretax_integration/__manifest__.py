{
    "name": "Coretax Integration (PajakMu)",
    "summary": "e-Faktur, nota retur, Dokumen Lain, bukti potong PPh, pengkreditan faktur masukan, dan SPT Tahunan PPh Badan ke DJP (Coretax) lewat PajakMu, langsung dari Odoo.",
    "description": """
Coretax Integration (PajakMu)
=============================
Menghubungkan Odoo dengan PajakMu (https://aksatax.id) melalui Public API-nya:

* e-Faktur Keluaran: dari faktur pelanggan Odoo -> draft di PajakMu -> kirim ke
  DJP; Nomor Faktur Pajak, kode persetujuan, dan status DJP kembali ke Odoo
  otomatis (polling setiap menit atau webhook bertanda tangan HMAC).
* Batalkan e-Faktur (dengan alasan), ganti e-Faktur (faktur pengganti dengan
  NSFP asli), dan PDF faktur pajak resmi yang tersimpan otomatis di faktur
  setelah disetujui.
* Kode transaksi 07, 08, dan 10.
* Nota retur dari nota kredit vendor atas faktur masukan yang sudah ada di
  PajakMu, per barang/jasa; status kembali otomatis. Retur atas faktur
  keluaran dibuat pembeli di Coretax.
* Pemeriksaan sebelum kirim dengan bahasa yang mudah dipahami (NPWP/NIK
  pelanggan, kode transaksi, kode barang/jasa, mata uang, kelompok pajak).
* Bukti Potong PPh Unifikasi (BPPU/BPNR) dari tagihan vendor, dikirim ke
  PajakMu sebagai draft untuk ditandatangani di sana.
* PPh pada tagihan vendor: pajak PPh (mis. PPh 23, PPh 4 ayat 2) per kode objek
  dengan akun terpisah, serta bukti potong otomatis per kode objek saat
  tagihan diposting, tetap sinkron saat tagihan dibatalkan atau dibuatkan nota kredit.
* Dokumen Lain (ekspor, penyerahan, impor): isi atau impor dari CSV/XLSX, kirim
  ke DJP, status otomatis, batalkan dengan alasan, dan PDF resmi.
* Faktur Masukan hasil tarikan DJP dibaca dari PajakMu, lalu dikreditkan, tidak
  dikreditkan, atau tidak valid dari Odoo.
* SPT Masa PPN, PPh 21/26, dan Unifikasi: baca status, buat konsep, unduh SPT
  dan BPE.
* SPT Tahunan PPh Badan: buat, muat data awal DJP, isi Induk, Lampiran, dan
  dokumen pendukung di layar Isi SPT atau lewat templat Excel, kirim ke DJP,
  cek hasil, dan ID billing PPh Pasal 29.
* Pencocokan pelanggan/vendor dengan Lawan Transaksi PajakMu (per perusahaan),
  termasuk memperbarui lawan transaksi yang sudah cocok.
* API key per entitas atau tingkat grup (NPWP entitas dipilih per koneksi).
* Ringkasan per masa pajak (PPN keluaran dan masukan, perkiraan kurang atau
  lebih bayar, grafik 12 masa, pelaporan SPT Masa, dan yang perlu dikerjakan),
  daftar "Perlu tindakan", dan Riwayat Sinkronisasi.

Modul ini mengikuti Public API PajakMu terbaru (retur faktur masukan per
barang/jasa, API key grup, webhook ``X-PajakMu-*``). Perbarui PajakMu lebih dulu,
baru upgrade modul ini.

Versi 16.0.1.20.0: perbaikan hasil tinjauan. Baris faktur punya Satuan
(Coretax): terisi dari satuan baris, dan baris jasa bersatuan barang (mis.
Units) otomatis memakai Lainnya (UM.0033); dapat diganti di baris faktur atau
lewat Atur barang/jasa. Perkiraan kurang atau lebih bayar di Ringkasan ikut
menghitung Dokumen Lain dan Nota Retur, dengan rincian per sumber. Kirim nota
retur tidak lagi kehilangan faktur masukan dan sisanya, dan sisa dibaca ulang
dari PajakMu saat Kirim. Keputusan faktur masukan, pengkreditan Dokumen Lain,
buat SPT Masa, impor isian, dan unggah dokumen SPT Tahunan memakai kunci
idempotensi yang tetap untuk percobaan ulang, jadi kiriman ulang sesudah waktu
habis tidak diproses dua kali. Layar Isi SPT Tahunan: status dicek di server,
SPT dikunci saat menyimpan, galat kolom yang tidak tampil di tabel ikut
terdaftar, konflik versi tanpa membuang isian, kosong berbeda dengan 0, kolom
pilihan di lampiran, angka besar, dan jawaban PajakMu yang tidak lengkap. Tidak
butuh PajakMu yang lebih baru. Kolom Satuan (Coretax) baris lama dibuat kosong
dan memakai satuan bawaan saat dikirim. Kode E-Faktur satuan yang diisi
belakangan ikut ke baris faktur yang belum punya e-Faktur. Muat data terbaru
sesudah simpan yang habis waktu tidak menggandakan baris tabel yang ternyata
sudah tersimpan, dan daftar dokumen pendukung dibaca ulang sendiri sesudah
unggah atau hapus yang gagal. Faktur berkode 01 dengan PPN non-mewah (DPP nilai
lain 11/12) ditahan di pemeriksaan dengan saran kode 04: DJP menolak DPP nilai
lain pada kode 01.

Riwayat perubahan per versi ada di CHANGELOG.md di folder modul (terbaru di
atas).

Data baris e-Faktur memakai penyusun data bawaan Odoo
(l10n_id_efaktur_coretax), jadi angkanya sama dengan XML Coretax resmi.
""",
    "version": "16.0.1.20.0",
    "category": "Accounting/Localizations/EDI",
    "author": "Aksa",
    "website": "https://www.pajak.mu",
    "license": "LGPL-3",
    "depends": ["account", "mail", "l10n_id_efaktur_coretax"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/coretax_security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "data/coretax_tax_object_data.xml",
        "data/template_id_data.xml",
        "views/coretax_connection_views.xml",
        "views/coretax_faktur_views.xml",
        "views/coretax_bupot_views.xml",
        "views/coretax_retur_views.xml",
        "views/coretax_dokumen_lain_views.xml",
        "views/coretax_faktur_masukan_views.xml",
        "views/coretax_spt_views.xml",
        "views/coretax_spt_tahunan_views.xml",
        "views/coretax_log_views.xml",
        "views/coretax_wizard_views.xml",
        "views/account_move_views.xml",
        "views/account_tax_views.xml",
        "views/res_partner_views.xml",
        "views/res_config_settings_views.xml",
        "views/coretax_readiness_views.xml",
        "views/coretax_menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "coretax_integration/static/src/dashboard/coretax_dashboard.js",
            "coretax_integration/static/src/dashboard/coretax_dashboard.xml",
            "coretax_integration/static/src/dashboard/coretax_dashboard.scss",
            "coretax_integration/static/src/spt_tahunan_isian/isian_nilai.js",
            "coretax_integration/static/src/spt_tahunan_isian/isian_field.js",
            "coretax_integration/static/src/spt_tahunan_isian/isian_induk.js",
            "coretax_integration/static/src/spt_tahunan_isian/isian_lampiran.js",
            "coretax_integration/static/src/spt_tahunan_isian/isian_dokumen.js",
            "coretax_integration/static/src/spt_tahunan_isian/isian_action.js",
            "coretax_integration/static/src/spt_tahunan_isian/isian.xml",
            "coretax_integration/static/src/spt_tahunan_isian/isian.scss",
        ],
        "web.assets_tests": [
            "coretax_integration/static/tests/tours/spt_tahunan_isian_tour.js",
            "coretax_integration/static/tests/tours/retur_wizard_tour.js",
        ],
    },
    "images": ["static/description/banner.png"],
    "application": True,
    "installable": True,
    "post_init_hook": "_coretax_post_init",
}
