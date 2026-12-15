# Riwayat perubahan Coretax Integration (PajakMu)

Terbaru di atas. Versi sebelum 17.0.1.8.0 tidak dicatat di sini.

## 17.0.1.22.1

Dokumen Lain: Perbarui status pada dokumen yang Ditolak meminta PajakMu memeriksa ulang ke Coretax, tidak hanya membaca ulang statusnya. Penolakan kiriman ulang bisa tercatat Ditolak padahal DJP sudah menyetujui kiriman pertama (uji staging 14 Des 2026); dokumen itu kini menjadi Disetujui. Perlu PajakMu yang memeriksa ulang dokumen Ditolak (pembaruan 14 Des 2026); dengan PajakMu lama statusnya tetap.

## 17.0.1.22.0

Perbaikan hasil uji ulang 1.21.0 di staging. Dokumen Lain: satuan barang/jasa mengikuti jenisnya seperti baris faktur (jasa baru bersatuan Lainnya, UM.0033; satuan yang tidak cocok diganti saat jenis berganti; pilihan Satuan disaring per jenis), dan satuan yang tidak cocok dengan jenisnya ditolak di pemeriksaan sebelum kirim dan di impor CSV/XLSX (DJP: "SatuanBrgJasa should be unit of SERVICES"). Dokumen lain masukan mencatat asalnya, rekaman sendiri atau hasil tarik prepopulated DJP: Pengkreditan hanya tampil untuk hasil tarik, dan dokumen rekaman sendiri diberi keterangan bahwa pengkreditannya tidak perlu dikonfirmasi lewat API. Saat upgrade, dokumen yang dibuat di Odoo ditandai rekaman sendiri; asal dokumen hasil tarik diisi saat ditarik lagi dari PajakMu yang mengirim kunci prepopulated (dengan PajakMu lama Pengkreditan tetap tampil, dan penolakan PajakMu untuk dokumen rekaman sendiri dicatat di dokumennya). Nota retur: wizard menjelaskan bila total DPP/PPN retur berbeda dari nota kredit, beserta alasannya.

## 17.0.1.21.0

Perbaikan hasil uji end-to-end di staging. e-Faktur: galat bentrok database tidak lagi ditelan (Odoo mengulang permintaan dengan kunci yang sama), faktur dan e-Faktur dikunci sebelum PajakMu dipanggil; dokumen pendukung kode 07/08 diambil dari Custom Documentation hanya untuk keterangan yang mewajibkannya; PDF dicoba ulang untuk galat sementara dan pengguna diberi tahu bila tetap gagal; e-Faktur tanpa ID PajakMu dari faktur yang dibatalkan diarsipkan; Satuan (Coretax) baris lama diisi saat upgrade dan pilihan satuan yang masih cocok dipertahankan saat jenis diganti. Dokumen Lain: referensi hanya untuk ekspor, kode dokumen dan dokumen transaksi mengikuti aturan DJP per detail (TD.00301, TD.00313), dan jumlah harus rupiah bulat. Bukti potong yang sudah di PajakMu tidak bisa diubah atau dihapus dari Odoo, dan peringatan pembetulan selalu memakai angka terbaru. Nota retur: Kirim ditahan bila dokumen faktur asal belum tersedia dari DJP, pencarian faktur masukan hanya sekali, isi awal sebanding konsisten, dan alasan galat batal tersimpan. SPT: kiriman SPT Tahunan yang ditolak memperbarui statusnya, kunci Pilih dasar dan Pakai cadangan tetap untuk percobaan ulang, unggahan yang diputar ulang setelah berkas dihapus di PajakMu diunggah lagi, SPT Tahunan yang sudah ada dibuka dari PajakMu, SPT Masa untuk masa yang belum berakhir ditolak lebih awal, dan Unduh SPT baru tampil setelah konsep dikirim. Riwayat Sinkronisasi mencatat Idempotency-Key. Draft e-Faktur di PajakMu dari faktur yang punya Referensi diperbarui sekali saat dikirim lagi (Referensi tidak lagi dikirim sebagai dokumen pendukung), jadi persetujuan internalnya di PajakMu diulang. Perbarui PajakMu lebih dulu (aturan Dokumen Lain, isCreditable nota retur, approvalSign barang/jasa faktur masukan), baru upgrade modul ini.

## 17.0.1.20.0

Perbaikan hasil tinjauan. Baris faktur punya Satuan (Coretax): terisi dari satuan baris, dan baris jasa bersatuan barang (mis. Units) otomatis memakai Lainnya (UM.0033); dapat diganti di baris faktur atau lewat Atur barang/jasa. Perkiraan kurang atau lebih bayar di Ringkasan ikut menghitung Dokumen Lain dan Nota Retur, dengan rincian per sumber. Kirim nota retur tidak lagi kehilangan faktur masukan dan sisanya, dan sisa dibaca ulang dari PajakMu saat Kirim. Keputusan faktur masukan, pengkreditan Dokumen Lain, buat SPT Masa, impor isian, dan unggah dokumen SPT Tahunan memakai kunci idempotensi yang tetap untuk percobaan ulang, jadi kiriman ulang sesudah waktu habis tidak diproses dua kali. Layar Isi SPT Tahunan: status dicek di server, SPT dikunci saat menyimpan, galat kolom yang tidak tampil di tabel ikut terdaftar, konflik versi tanpa membuang isian, kosong berbeda dengan 0, kolom pilihan di lampiran, angka besar, dan jawaban PajakMu yang tidak lengkap. Tidak butuh PajakMu yang lebih baru. Kolom Satuan (Coretax) baris lama dibuat kosong dan memakai satuan bawaan saat dikirim. Kode E-Faktur satuan yang diisi belakangan ikut ke baris faktur yang belum punya e-Faktur. Muat data terbaru sesudah simpan yang habis waktu tidak menggandakan baris tabel yang ternyata sudah tersimpan, dan daftar dokumen pendukung dibaca ulang sendiri sesudah unggah atau hapus yang gagal. Faktur berkode 01 dengan PPN non-mewah (DPP nilai lain 11/12) ditahan di pemeriksaan dengan saran kode 04: DJP menolak DPP nilai lain pada kode 01.

## 17.0.1.19.2

Kepala kolom nomor baris di tabel lampiran layar Isi SPT tampil "No." (sebelumnya "Tidak" untuk pengguna berbahasa Indonesia). Halaman Odoo Apps diperbarui. Tidak butuh PajakMu yang lebih baru dan tidak ada migrasi data.

## 17.0.1.19.1

Cron kirim e-Faktur, kirim Dokumen Lain, dan siapkan PDF berhenti sebelum batas waktu cron Odoo dan menyisakan antrean untuk putaran berikutnya. Tidak butuh PajakMu yang lebih baru dan tidak ada migrasi data.

## 17.0.1.19.0

Ringkasan menjadi dashboard masa pajak. Pita masa memuat PPN keluaran disetujui, PPN masukan dikreditkan, perkiraan kurang atau lebih bayar, dan tahap SPT Masa PPN; grafik PPN 12 masa dan kotak pelaporan SPT Masa (PPN, PPh 21/26, Unifikasi) membuka masa dan SPT-nya. Tidak butuh PajakMu yang lebih baru dan tidak ada migrasi data.

## 17.0.1.18.0

Isian SPT Tahunan PPh Badan langsung di Odoo. Tombol Isi SPT membuka layar isian (Induk, Lampiran dengan tabelnya, Dokumen pendukung) yang membaca dan menyimpan ke PajakMu. Butuh PajakMu yang memuat /spt-tahunan/formulir; perbarui PajakMu lebih dulu.

## 17.0.1.17.0

Event PajakMu dokumen_lain.pdf_ready. PDF Coretax dokumen lain yang terbit belakangan langsung disimpan sebagai lampiran dokumen, dicatat di chatter, dan pembuat dokumen diberi tahu.

## 17.0.1.16.0

Perbaikan tinjauan kode. e-Faktur dikirim dengan koneksi perusahaan faktur, satuan jasa diperiksa, DPP nilai lain 11/12 dikirim dan total PajakMu dibandingkan dengan Odoo sebelum ke DJP, draft PajakMu diperbarui sebelum dikirim, kirim otomatis lewat antrean, dokumen 404 tetap terkunci, sinkron tahan event bermasalah dan tidak menerapkan event dua kali, data pribadi disamarkan di riwayat, salinan database yang dinetralkan tidak mengirim ke DJP. Bukti potong, nota retur, impor Dokumen Lain, faktur masukan, dan lawan transaksi ikut dibenahi. Butuh PajakMu yang menerima PUT /faktur/{id}.

## 17.0.1.15.0

Event PajakMu faktur.pdf_ready. PDF Faktur Pajak yang belum tersimpan (menunggu jeda atau gagal karena percobaan habis) langsung dicoba lagi begitu PajakMu mengabarkan PDF dari Coretax sudah terbit.

## 17.0.1.14.3

Ringkasan dirancang ulang. Daftar Yang perlu dikerjakan (ditolak atau gagal dulu, lalu yang menunggu, lalu data master) menjadi pusat halaman; alur e-Faktur dan masa pajak berjalan di sampingnya. Keadaan memuat dan galat tampil di halaman, tanpa ikon font.

## 17.0.1.14.2

ID billing SPT Tahunan yang lewat batas bayar tampil Kedaluwarsa dan tombol Buat ID billing muncul lagi tanpa perlu Segarkan.

## 17.0.1.14.1

Dokumen Lain lebih setara PajakMu (keterangan tambahan berupa pilihan, label detail penyerahan, PPN ekspor selalu 0, NPWP kontak dalam negeri tidak terhapus, baris baru Barang 000000 UM.0018); nilai PajakMu selalu dalam Rupiah; Unduh billing DJP di tahap Menunggu pembayaran.

## 17.0.1.14.0

SPT Tahunan Badan bisa dikirim ke DJP dari Odoo, termasuk keputusan data DJP, cek hasil, dan ID billing PPh Pasal 29.

## 17.0.1.13.0

Formulir Dokumen Lain mengikuti dialog PajakMu (jenis transaksi dulu, pilihan detail dan kode dokumen menurut jenis, PPN otomatis, sakelar pengganti dan luar negeri).

## 17.0.1.12.0

SPT Tahunan PPh Badan (buat, muat data awal, cek konsep, templat dan impor isian Excel, unduh SPT/BPE).

## 17.0.1.11.0

Faktur Masukan (daftar dan keputusan pengkreditan), pengkreditan dan tarik Dokumen Lain masukan, serta SPT Masa (baca, buat konsep, segarkan, unduh SPT/BPE).

## 17.0.1.10.0

Ringkasan memuat bagian per fitur (Dokumen Lain, Nota Retur, Bukti Potong, Lawan Transaksi) dengan jumlah per status dan jalan pintas ke daftar yang sudah disaring.

## 17.0.1.9.0

Dokumen Lain (dokumen yang dipersamakan faktur pajak) untuk ekspor, penyerahan, dan impor. Isi di Odoo atau impor dari CSV/XLSX (templat sama dengan impor PajakMu), periksa, lalu kirim ke DJP lewat PajakMu. Status kembali otomatis (event, webhook, dan putaran sinkron), dokumen yang disetujui bisa dibatalkan dengan alasan dan PDF resminya diunduh. Butuh PajakMu yang memuat /dokumen-lain; perbarui PajakMu lebih dulu.

## 17.0.1.8.0

PDF Faktur Pajak disiapkan otomatis setelah disetujui (tanda "PDF siap"), tanda status penggantian e-Faktur, status dicek tiap menit dan "disenggol" ke DJP lewat PajakMu, Ganti e-Faktur sekali klik, serta pilihan Barang/Jasa dan kode barang/jasa per baris faktur.
