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

Versi 16.0.1.8.0: PDF Faktur Pajak disiapkan otomatis setelah disetujui
(tanda "PDF siap"), tanda status penggantian e-Faktur, status dicek tiap menit
dan "disenggol" ke DJP lewat PajakMu, Ganti e-Faktur sekali klik, serta
pilihan Barang/Jasa dan kode barang/jasa per baris faktur.

Versi 16.0.1.9.0: Dokumen Lain (dokumen yang dipersamakan faktur pajak) untuk
ekspor, penyerahan, dan impor. Isi di Odoo atau impor dari CSV/XLSX (templat
sama dengan impor PajakMu), periksa, lalu kirim ke DJP lewat PajakMu. Status
kembali otomatis (event, webhook, dan putaran sinkron), dokumen yang disetujui
bisa dibatalkan dengan alasan dan PDF resminya diunduh. Butuh PajakMu yang
memuat /dokumen-lain; perbarui PajakMu lebih dulu.

Versi 16.0.1.19.2: kepala kolom nomor baris di tabel lampiran layar Isi SPT
tampil "No." (sebelumnya "Tidak" untuk pengguna berbahasa Indonesia). Halaman
Odoo Apps diperbarui. Tidak butuh PajakMu yang lebih baru dan tidak ada migrasi
data.

Versi 16.0.1.19.1: cron kirim e-Faktur, kirim Dokumen Lain, dan siapkan PDF
berhenti sebelum batas waktu cron Odoo dan menyisakan antrean untuk putaran
berikutnya. Tidak butuh PajakMu yang lebih baru dan tidak ada migrasi data.

Versi 16.0.1.19.0: Ringkasan menjadi dashboard masa pajak. Pita masa memuat PPN
keluaran disetujui, PPN masukan dikreditkan, perkiraan kurang atau lebih bayar,
dan tahap SPT Masa PPN; grafik PPN 12 masa dan kotak pelaporan SPT Masa (PPN,
PPh 21/26, Unifikasi) membuka masa dan SPT-nya. Tidak butuh PajakMu yang lebih
baru dan tidak ada migrasi data.

Versi 16.0.1.18.0: isian SPT Tahunan PPh Badan langsung di Odoo. Tombol Isi SPT
membuka layar isian (Induk, Lampiran dengan tabelnya, Dokumen pendukung) yang
membaca dan menyimpan ke PajakMu. Butuh PajakMu yang memuat
/spt-tahunan/formulir; perbarui PajakMu lebih dulu.

Versi 16.0.1.17.0: event PajakMu dokumen_lain.pdf_ready. PDF Coretax dokumen lain
yang terbit belakangan langsung disimpan sebagai lampiran dokumen, dicatat di
chatter, dan pembuat dokumen diberi tahu.

Versi 20.0.1.16.0: perbaikan tinjauan kode. e-Faktur dikirim dengan koneksi

Versi 16.0.1.16.0: perbaikan tinjauan kode. e-Faktur dikirim dengan koneksi
perusahaan faktur, satuan jasa diperiksa, DPP nilai lain 11/12 dikirim dan total
PajakMu dibandingkan dengan Odoo sebelum ke DJP, draft PajakMu diperbarui sebelum
dikirim, kirim otomatis lewat antrean, dokumen 404 tetap terkunci, sinkron tahan
event bermasalah dan tidak menerapkan event dua kali, data pribadi disamarkan di
riwayat, salinan database yang dinetralkan tidak mengirim ke DJP. Bukti potong,
nota retur, impor Dokumen Lain, faktur masukan, dan lawan transaksi ikut dibenahi.
Butuh PajakMu yang menerima PUT /faktur/{id}.

Versi 16.0.1.15.0: event PajakMu faktur.pdf_ready. PDF Faktur Pajak yang belum
tersimpan (menunggu jeda atau gagal karena percobaan habis) langsung dicoba lagi
begitu PajakMu mengabarkan PDF dari Coretax sudah terbit.

Versi 16.0.1.14.3: Ringkasan dirancang ulang. Daftar Yang perlu dikerjakan
(ditolak atau gagal dulu, lalu yang menunggu, lalu data master) menjadi pusat
halaman; alur e-Faktur dan masa pajak berjalan di sampingnya. Keadaan memuat
dan galat tampil di halaman, tanpa ikon font.

Versi 16.0.1.14.2: ID billing SPT Tahunan yang lewat batas bayar tampil Kedaluwarsa
dan tombol Buat ID billing muncul lagi tanpa perlu Segarkan.

Versi 16.0.1.14.1: Dokumen Lain lebih setara PajakMu (keterangan tambahan berupa pilihan,
label detail penyerahan, PPN ekspor selalu 0, NPWP kontak dalam negeri tidak terhapus, baris
baru Barang 000000 UM.0018); nilai PajakMu selalu dalam Rupiah; Unduh billing DJP di tahap
Menunggu pembayaran.

Versi 16.0.1.14.0: SPT Tahunan Badan bisa dikirim ke DJP dari Odoo, termasuk keputusan
data DJP, cek hasil, dan ID billing PPh Pasal 29.

Versi 16.0.1.13.0: formulir Dokumen Lain mengikuti dialog PajakMu (jenis transaksi
dulu, pilihan detail dan kode dokumen menurut jenis, PPN otomatis, sakelar
pengganti dan luar negeri).

Versi 16.0.1.12.0: SPT Tahunan PPh Badan (buat, muat data awal, cek konsep, templat dan impor isian
Excel, unduh SPT/BPE).

Versi 16.0.1.11.0: Faktur Masukan (daftar dan keputusan pengkreditan), pengkreditan dan tarik
Dokumen Lain masukan, serta SPT Masa (baca, buat konsep, segarkan, unduh SPT/BPE).

Versi 16.0.1.10.0: Ringkasan memuat bagian per fitur (Dokumen Lain, Nota Retur,
Bukti Potong, Lawan Transaksi) dengan jumlah per status dan jalan pintas ke
daftar yang sudah disaring.

Data baris e-Faktur memakai penyusun data bawaan Odoo
(l10n_id_efaktur_coretax), jadi angkanya sama dengan XML Coretax resmi.
""",
    "version": "16.0.1.19.2",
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
        ],
    },
    "images": ["static/description/banner.png"],
    "application": True,
    "installable": True,
    "post_init_hook": "_coretax_post_init",
}
