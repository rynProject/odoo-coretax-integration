# Coretax Integration (PajakMu) untuk Odoo 16

Modul Odoo yang mengirim **e-Faktur Keluaran** dan **Bukti Potong PPh** dari Odoo ke DJP (Coretax) melalui
**PajakMu**. Hasil dari DJP — status, Nomor Faktur Pajak, kode persetujuan — kembali ke Odoo secara otomatis.

Modul ada di folder [`coretax_integration/`](coretax_integration/).

## Apa yang bisa dilakukan

| Fitur | Keterangan |
|---|---|
| Kirim e-Faktur | Dari faktur pelanggan (tombol **Kirim e-Faktur**), tombol **Kirim** per baris, atau banyak sekaligus (centang di **e-Faktur › Siap dikirim**). Pilihannya: langsung kirim ke DJP, atau simpan sebagai draft di PajakMu untuk disetujui di sana. |
| Pemeriksaan sebelum kirim | Sebelum mengirim, setiap faktur diperiksa: NPWP/NIK pelanggan, kode transaksi, kode barang/jasa, satuan yang cocok dengan jenis barang/jasa, mata uang IDR, kelompok pajak, tanggal (WIB). Total PPN dan DPP nilai lain hasil hitungan PajakMu dibandingkan dengan Odoo sebelum dikirim ke DJP. Pesannya ditulis dalam bahasa yang mudah dipahami. |
| Status otomatis | Odoo menanyakan kabar terbaru ke PajakMu setiap menit; tiap e-Faktur dicek ulang menurut umurnya (60 detik di 10 menit pertama, lalu 5 menit, lalu 15 menit) dan yang sedang diproses DJP "disenggol" lewat PajakMu agar DJP diperiksa saat itu juga. Bisa juga memakai webhook bertanda tangan HMAC supaya lebih cepat (header `X-PajakMu-*` atau `AksaTax-*`). Status, nomor faktur pajak, status lapor SPT Masa PPN, dan penggantian faktur/bukti potong yang dibuat di PajakMu tampil di Odoo. |
| Perlu tindakan | e-Faktur yang ditolak DJP atau gagal dikirim dikumpulkan di satu daftar, lengkap dengan alasannya dan tombol **Buat ulang e-Faktur**. Penanggung jawab faktur juga menerima **aktivitas** "Perbaiki e-Faktur" di Odoo. |
| Batal e-Faktur | Tombol **Batalkan e-Faktur** di faktur yang sudah disetujui meminta alasan (minimal 5 karakter). Status menjadi **Proses batal**, lalu **Dibatalkan**. Ditahan selama e-Faktur masih punya nota retur aktif. |
| Ganti e-Faktur | Satu klik pada **Ganti e-Faktur**: penggantian dibuka dan faktur Odoo langsung kembali ke draft. Setelah diperbaiki dan diposting ulang, faktur pengganti dikirim dengan NSFP asli. Tanda status penggantian tampil di e-Faktur dan faktur Odoo: **dibuka**, **diproses DJP**, **selesai** (e-Faktur lama berstatus **Diganti**, pengguna menerima notifikasi), atau **ditolak**. |
| PDF faktur pajak | Begitu e-Faktur disetujui, Odoo menyiapkan PDF resminya otomatis (dicoba ulang sampai Coretax selesai mencetaknya) dan menyimpannya sebagai satu lampiran di faktur. Tanda **PDF siap** tampil di e-Faktur dan faktur Odoo, pengguna menerima notifikasi, dan **Unduh PDF Faktur Pajak** langsung mengunduh tanpa menunggu. **Perbarui PDF** mengambil ulang dari PajakMu; **Siapkan ulang PDF** bila gagal. Bisa dimatikan di Pengaturan › Koneksi PajakMu. |
| Barang/jasa per baris | Kolom **Jenis (Coretax)** (Barang/Jasa) dan **Kode barang/jasa (Coretax)** pada baris faktur pelanggan, terisi dari produk dan bisa diganti; pilihan kode menurut jenisnya. Untuk faktur yang sudah diposting, tombol **Atur barang/jasa e-Faktur** (juga dari pemeriksaan kirim) membuka wizard pengaturannya. Jenis dan kode yang tidak sejenis ditolak sebelum kirim. |
| Kode transaksi 07/08/10 | e-Faktur bisa dikirim dengan kode 07 dan 08 (keterangan tambahan dari tab Info Lainnya; 07: 1-31, 08: 1-10) dan kode 10. |
| Nota retur | Dari nota kredit vendor yang sudah diposting, tombol **Kirim nota retur** mencari faktur masukannya di PajakMu dan menampilkan barang/jasa dari DJP beserta sisanya. Nilai retur per barang/jasa terisi dari nota kredit dan bisa diubah. Status kembali otomatis; **Batalkan nota retur** meminta alasan. Nota kredit terkunci selama nota retur aktif. Retur atas faktur keluaran dibuat pembeli di Coretax. |
| Dokumen Lain | Menu **Coretax › Dokumen Lain**: dokumen yang dipersamakan faktur pajak untuk ekspor (TD.00311 sampai TD.00313), penyerahan (TD.00301 sampai TD.00310), dan impor (TD.00314 sampai TD.00316). Isi di Odoo (lawan transaksi bisa diisi dari kontak, barang/jasa untuk TD.00312 dan TD.00313), diperiksa sebelum kirim, lalu **Kirim ke DJP** lewat PajakMu. Status kembali otomatis; dokumen yang disetujui bisa **dibatalkan** (alasan minimal 5 karakter) dan **PDF resminya diunduh**. |
| Impor Dokumen Lain | **Coretax › Dokumen Lain › Impor**: unggah CSV atau XLSX bertemplat, hasilnya draf per nomor dokumen (opsi **Langsung kirim ke DJP**). Satu baris yang salah tidak menghentikan yang lain; hasilnya ditampilkan per dokumen. |
| Lawan transaksi | Pelanggan dan vendor ditautkan ke *Lawan Transaksi* PajakMu lewat NPWP (**Cocokkan semua**, wizard **Cocokkan dengan PajakMu**, atau otomatis saat mengirim). Yang belum ada bisa **didaftarkan dari Odoo** di **Data Master › Lawan Transaksi** (satu per satu atau massal); NPWP yang ternyata sudah terdaftar langsung ditautkan. Lawan transaksi yang sudah cocok bisa diperbarui lewat tombol **Perbarui di PajakMu** (di kontak, atau aksi daftar). Bila diaktifkan, kontak baru juga didaftarkan otomatis saat mengirim e-Faktur/bukti potong. |
| Pemetaan field | Data lawan transaksi (NPWP, NIK, nomor paspor/identitas lain, NITKU/TKU, nama, alamat, email) diambil dari field kontak standar Odoo, dan bisa diganti field lain termasuk field kustom/Studio di **Pengaturan › Koneksi PajakMu**. Pencocokan dan pemeriksaan memakai pemetaan yang sama. |
| Kesiapan data | **Data Master › Kesiapan data**: produk yang masih berkode barang/jasa umum 000000, satuan tanpa kode Coretax, dan pelanggan di faktur siap kirim yang belum punya NPWP/NIK - semuanya bisa diperbaiki langsung dari daftarnya. Angkanya juga tampil di Ringkasan. |
| Bukti Potong PPh | Dibuat dari tagihan vendor (tombol **Buat Bukti Potong**) lalu dikirim ke PajakMu sebagai draft. Penandatanganan dan pengiriman ke DJP dilakukan di PajakMu. |
| PPh di tagihan vendor | Pajak PPh adalah pajak pembelian bernilai negatif yang diberi **kode objek PPh (Coretax)**; empat pajak siap pakai tersedia untuk chart Indonesia (`l10n_id.l10n_id_chart`) (PPh 23, PPh 23 SKB, PPh 4(2), dll). Tiap baris tagihan punya kolom **Kode objek** yang terisi otomatis dari pajaknya. Saat tagihan diposting, Odoo membuat satu bukti potong per kode objek (DPP dari baris, PPh dari jurnal). Pajak PPh tidak boleh dipasang di dalam pajak grup. |
| Pengaman bukti potong | Tagihan yang bukti potongnya sudah ada di PajakMu tidak bisa direset, dibatalkan, atau dihapus. Bukti potong yang belum dikirim ikut diperbarui saat diposting ulang dan dihapus bila tagihan dibatalkan atau dihapus. Nota kredit mengurangi DPP; bila bukti potong sudah di PajakMu, muncul peringatan dan aktivitas pembetulan per bukti potong. |
| Pajak PPh | Saat modul dipasang, pajak PPh bawaan (PPh 23, PPh 23 SKB, PPh 4(2) sewa, PPh 26) dimuat otomatis untuk perusahaan yang memakai chart Indonesia (`l10n_id.l10n_id_chart`), beserta akun Hutang Pajak PPh 26 (21210060) yang belum ada di chart Odoo 16. Tagihan lama tanpa PPh tidak berubah. |
| Ringkasan | Dashboard masa pajak. **Pita masa** di atas: PPN keluaran disetujui, PPN masukan dikreditkan, **perkiraan kurang atau lebih bayar** (PPN keluaran yang dipungut sendiri dikurangi PPN masukan; angka resmi tetap di SPT Masa PPN), dan tahap SPT Masa PPN; pindah masa lewat **Masa sebelumnya/berikutnya** atau klik kolom grafik. Di bawahnya grafik PPN keluaran dan masukan 12 masa, **Alur e-Faktur**, dan **Pelaporan SPT Masa** (PPN, PPh 21/26, Unifikasi per masa; klik kotak untuk membuka SPT-nya). Di samping **Yang perlu dikerjakan** mengurutkan tindakan: yang ditolak atau gagal lebih dulu, lalu yang menunggu Anda, lalu data master yang kurang. Paling bawah e-Faktur yang terakhir berubah dan **Modul lain**. Selama koneksi belum terhubung atau belum ada e-Faktur, panel **Persiapan** menunjukkan empat langkah awal. |
| Riwayat Sinkronisasi | Setiap panggilan ke PajakMu tercatat selama 90 hari, termasuk ID Permintaan untuk dukungan PajakMu. API key tidak pernah ikut dicatat; NIK, alamat, email, dan telepon disamarkan. |
| Pengaman | Faktur yang e-Faktur-nya sedang diproses atau sudah disetujui DJP tidak bisa dikembalikan ke draft atau dibatalkan di Odoo sebelum e-Faktur-nya dibatalkan di PajakMu. |

## Struktur menu

```
Coretax
├── Ringkasan
├── e-Faktur
│   ├── Siap dikirim          (faktur pelanggan ber-PPN yang belum punya e-Faktur)
│   ├── Semua e-Faktur        (daftar / kanban per status)
│   ├── Nota Retur            (nota retur masukan; retur keluaran lama tetap tersinkron)
│   └── Perlu tindakan        (ditolak DJP / gagal dikirim)
├── Faktur Masukan
│   ├── Daftar Faktur Masukan (hasil tarikan DJP di PajakMu; kreditkan / tidak dikreditkan / tidak valid)
│   └── Segarkan dari PajakMu
├── Dokumen Lain
│   ├── Semua Dokumen Lain    (ekspor, penyerahan, impor; kirim, status, batal, PDF, pengkreditan masukan)
│   ├── Impor                 (CSV / XLSX, templat bisa diunduh)
│   └── Tarik masukan dari PajakMu
├── SPT Masa
│   ├── Daftar SPT Masa       (PPN, PPh 21/26, PPh Unifikasi: tahap, BPE, unduh SPT dan BPE)
│   └── Baca dari PajakMu
├── SPT Tahunan Badan
│   ├── Daftar SPT Tahunan    (konsep, isian, keputusan data DJP, kirim ke DJP, cek hasil, ID billing; unduh SPT, BPE, billing)
│   ├── Buat SPT Tahunan
│   └── Baca dari PajakMu
├── Bukti Potong
├── Data Master
│   ├── Lawan Transaksi       (status di PajakMu, cocokkan / daftarkan)
│   ├── Kode Objek Pajak PPh
│   ├── Kode Barang/Jasa      (dari l10n_id_efaktur_coretax)
│   ├── Kode Satuan
│   └── Kesiapan data         (produk berkode umum, satuan tanpa kode, pelanggan tanpa NPWP/NIK)
└── Pengaturan                (khusus Administrator Coretax)
    ├── Koneksi PajakMu
    └── Riwayat Sinkronisasi
```

Hak akses ada dua tingkat:
- **Pengguna:** semua pengguna *Invoicing* otomatis termasuk.
- **Administrator:** pengguna dengan hak *Administrator Akuntansi* otomatis termasuk.

## Syarat

- Odoo 16 (versi terbaru dari branch 16.0) dengan modul `account` dan `l10n_id_efaktur_coretax` (bawaan Odoo, ikut
  terpasang otomatis). Versi untuk Odoo 17, 18, 19 dan 20 ada di branch `17.0`, `18.0`, `19.0` dan `20.0`.
- Akun PajakMu dengan **paket Business atau lebih tinggi**, karena paket Starter tidak mencakup Public API.
- API key PajakMu yang dibuat oleh **Owner/Admin Pajak**, dengan izin `faktur:baca`, `faktur:tulis`, `faktur:kirim`,
  `bupot:tulis`, `master:baca`, dan `status:baca` (kunci lama dengan `bupot:*` tetap diterima). Prefiks `ak_…` atau
  alias `sk_…`. Untuk faktur masukan dan SPT tambahkan `faktur:kredit` (pengkreditan faktur masukan dan Dokumen Lain
  masukan), `spt:baca` (membaca SPT Masa, SPT Tahunan, dan isiannya), `spt:kirim` (membuat konsep, menyimpan isian,
  mengunggah dokumen pendukung, dan mengirim SPT Tahunan), dan `billing:tulis` (ID billing PPh Pasal 29).
- API key per entitas mewakili satu NPWP. API key **tingkat grup** juga bisa: isi **NPWP entitas** di Koneksi PajakMu
  tiap perusahaan (dikirim sebagai header `X-PajakMu-NPWP`).
- Modul mengikuti Public API PajakMu terbaru (lihat **Upgrade**).
- Untuk mendaftarkan lawan transaksi dari Odoo, PajakMu harus sudah menyediakan `POST /api/v1/public/lawan-transaksi`
  (izin `faktur:tulis`).

## Instalasi

1. Tambahkan folder proyek ini ke `addons_path` Odoo, misalnya `addons_path = ...,/opt/coretax-integration`.
2. Restart Odoo, buka **Apps › Update Apps List**, cari **Coretax Integration (PajakMu)**, lalu klik **Install**.
3. Buka **Coretax › Pengaturan › Koneksi PajakMu** (juga ada di Akuntansi › Pengaturan › Coretax):
   1. Isi **Alamat PajakMu** dan **API Key** (serta **NPWP entitas** bila API key-nya tingkat grup), simpan, lalu klik
      **Uji koneksi**.
   2. Pilih cara mengirim: manual dari faktur, atau otomatis saat faktur diposting.
   3. Opsional: pilih **Webhook**. Salin **Alamat webhook untuk PajakMu** ke PajakMu › Integrasi › Webhook, lalu
      tempel **Webhook Secret** (`whsec_…`) ke Odoo. Alamat Odoo harus bisa diakses dari internet (https).
4. Klik **Cocokkan semua lawan transaksi** (di Ringkasan atau form Koneksi). Yang tidak ketemu bisa didaftarkan dari
   **Data Master › Lawan Transaksi** (tombol **Daftarkan ke PajakMu**); yang ganda dicocokkan manual.
5. Pasang **Kode Barang/Jasa Coretax** di produk (tab Akuntansi). Produk tanpa kode akan memakai kode umum `000000`.

## Alur e-Faktur

```
Faktur Odoo (posted, ber-PPN)
   │  Kirim e-Faktur  →  pemeriksaan  →  POST /api/v1/public/faktur        (draft di PajakMu)
   │                                  →  POST /api/v1/public/faktur/{id}/kirim (antre ke DJP)
   ▼
PajakMu → PJAP → DJP
   │  hasil: event faktur.approved / faktur.rejected / faktur.cancelled
   ▼
Odoo (polling /api/v1/public/events setiap menit, atau webhook)
   → status, Nomor Faktur Pajak, kode persetujuan, alasan penolakan
```

- Data baris e-Faktur disusun dengan builder bawaan Odoo (`l10n_id_efaktur_coretax`), jadi angkanya sama dengan XML Coretax resmi.
  PajakMu menghitung ulang DPP dan PPN di sisinya.
- Bila PajakMu sibuk (HTTP 429/502/503/504), permintaan dicoba ulang sekali mengikuti `Retry-After`.
- Setiap `POST` memakai `Idempotency-Key` yang stabil per faktur dan versi. Kalau pengiriman diulang karena jaringan
  putus, PajakMu tidak membuat dokumen ganda.
- Setelah ditolak atau dibatalkan, **Buat ulang e-Faktur** membuat versi baru. Versi lama tetap tersimpan sebagai riwayat.

### Persetujuan internal di PajakMu

Bila PajakMu memakai persetujuan berjenjang, kirim dari Odoo dijawab **Menunggu persetujuan di PajakMu** (beserta
langkah yang ditunggu, mis. "Langkah 1 dari 2, menunggu Admin Pajak"). e-Faktur belum terkirim ke DJP: wizard kirim
menghitungnya terpisah dari yang terkirim, dan **Dikirim ke DJP pada** baru terisi setelah disetujui.

- Disetujui: PajakMu mengirimnya ke DJP otomatis (event `faktur.submitted`), Odoo mencatatnya di faktur.
- Ditolak penyetuju atau pengajuannya ditarik: e-Faktur kembali **Draft di PajakMu** (event
  `faktur.approval_rejected` / `faktur.approval_withdrawn`), alasan penolakan tampil di faktur.
- Disetujui tetapi gagal diantrekan: status **Siap dikirim ke DJP**, kirim lagi dengan **Kirim ke DJP**.
- Selama menunggu persetujuan, faktur Odoo tidak bisa direset ke draft atau dibatalkan, karena setelah disetujui PajakMu
  mengirim isi yang lama. Tarik dulu pengajuannya di PajakMu, lalu klik **Perbarui status e-Faktur**.
- Nota retur yang menunggu persetujuan berstatus **Menunggu persetujuan di PajakMu** dan diperbarui lewat polling.
- PajakMu lama yang menjawab 409 untuk faktur/nota retur yang menunggu persetujuan tetap dikenali: Odoo membaca status
  dokumennya dari PajakMu.

### Batalkan e-Faktur

Tombol **Batalkan e-Faktur** membuka wizard alasan (minimal 5 karakter). Status menjadi **Proses batal**, lalu
**Dibatalkan** saat DJP mengonfirmasi. Pembatalan ditahan selama e-Faktur masih punya nota retur aktif.

### Ganti e-Faktur (faktur pengganti)

Tombol **Ganti e-Faktur** (sekali klik, dengan konfirmasi) membuka penggantian dan mengembalikan faktur ke draft. Saat dikirim lagi, Odoo mengirim faktur pengganti
(`fgPengganti`) dengan NSFP asli. Setelah disetujui, status e-Faktur lama menjadi **Diganti**. Dari Odoo, satu
e-Faktur bisa diganti satu kali; penggantian kedua dilakukan di PajakMu/DJP. Faktur tidak bisa dibatalkan selama
penggantian berjalan.

Status penggantian (`Penggantian` di daftar e-Faktur): **Penggantian dibuka** (belum dikirim), **Penggantian diproses
DJP** (pengganti sudah dikirim), **Penggantian selesai** (pengganti disetujui; chatter dan notifikasi memberi tahu),
dan **Penggantian ditolak** (alasannya tampil; perbaiki lalu kirim lagi).

### PDF faktur pajak

Begitu e-Faktur disetujui DJP, Odoo mengambil PDF resminya di latar belakang (cron setiap menit) dan menyimpannya
sebagai satu lampiran di faktur, lalu menandai **PDF siap**. Coretax kadang belum selesai mencetak; Odoo mencoba lagi
dengan jeda yang makin panjang dan berhenti setelah beberapa kali (tanda **PDF gagal**, tombol **Siapkan ulang PDF**).
Begitu PDF dari Coretax terbit, PajakMu mengirim event `faktur.pdf_ready` dan Odoo langsung mencoba lagi PDF yang
belum tersimpan, termasuk yang sudah **PDF gagal**.
**Unduh PDF Faktur Pajak** memakai lampiran yang sudah ada, sehingga langsung; **Perbarui PDF** menimpanya dengan
PDF terbaru dari PajakMu.

### Nota retur

- Hanya untuk nota kredit **vendor** (retur faktur masukan). Retur atas faktur keluaran dibuat pembeli di Coretax dan
  ditarik di PajakMu › Retur pajak; nota retur keluaran lama di Odoo tetap tersinkron dan bisa dibatalkan.
- Isi **Nomor Faktur Pajak vendor** (13/16/17 digit, tab Info Lainnya) di tagihan vendor asal. Faktur masukannya harus
  sudah ditarik dari DJP di PajakMu dan berstatus Dikreditkan / Tidak dikreditkan.
- Klik **Kirim nota retur** di nota kredit yang sudah diposting. Wizard mencari faktur masukan di PajakMu (tombol
  **Cari ulang** bila nomornya diubah) dan menampilkan barang/jasa dari DJP beserta sisa yang masih bisa diretur.
- Nilai retur per barang/jasa terisi dari nota kredit: baris yang namanya sama dengan barang/jasa DJP memakai nilai
  barisnya, selain itu dibagi sebanding sisa DPP. Nilai bisa diubah tetapi tidak boleh melebihi sisa.
- Status kembali otomatis. **Batalkan nota retur** meminta alasan.
- Selama nota retur aktif, nota kredit tidak bisa direset, dibatalkan, atau dihapus.
- Daftarnya ada di tombol pintar **Nota Retur** dan menu **Coretax › e-Faktur › Nota Retur**. Di aplikasi PajakMu
  ada halaman Nota Retur.

### Dokumen Lain

- Menu **Coretax › Dokumen Lain › Semua Dokumen Lain**. Formulirnya mengikuti dialog **Buat dokumen lain** di PajakMu:
  pilih **Faktur** (keluaran atau masukan), lalu **Jenis transaksi** (Ekspor atau Penyerahan; masukan = Impor); **Detail
  transaksi** dan **Kode dokumen** hanya menampilkan pilihan jenis itu. Dokumen baru dimulai sebagai ekspor TD.00311
  dengan kode OSD.00704 (PEB) dan lawan transaksi luar negeri (NPWP 16 nol); mengganti jenis mengembalikan detail dan kode
  ke pilihan awalnya. **Masa pajak** mengikuti tanggal dokumen (paling awal 1 Jan 2025). PPN terisi otomatis 12% x DPP
  nilai lain 11/12 (ekspor selalu 0) sampai Anda mengubahnya. Sakelar **Dokumen pengganti (TD.00401)** memunculkan nomor
  dan tanggal dokumen yang diganti. Lawan transaksi bisa juga diisi dari kontak (NPWP 15 digit otomatis menjadi 16
  digit; luar negeri tanpa NPWP memakai 16 nol).
- Dokumen keluaran: kode dokumen (ekspor wajib, mis. `OSD.00704` PEB), dokumen transaksi `OSD.006xx`, keterangan
  tambahan (hanya TD.00307 dan TD.00308), dan barang/jasa (wajib untuk TD.00312 dan TD.00313; DPP dan PPN dihitung dari
  barang/jasa). Dokumen masukan (impor) berisi jumlah DPP/PPN/PPnBM dan dokumen referensi.
- **Kirim ke DJP** memeriksa isiannya, membuat atau memperbarui draf di PajakMu, lalu mengirimnya. Aturan Coretax lainnya
  diperiksa PajakMu; jawabannya ditampilkan apa adanya dan dokumen tetap draft. Kunci idempotensi tetap sama selama
  galatnya sementara, jadi mengirim ulang tidak menggandakan dokumen.
- Status: **Draft**, **Diproses**, **Disetujui DJP**, **Ditolak DJP**, **Proses batal**, **Dibatalkan**. Kembali
  otomatis lewat event/webhook dan putaran sinkron (jeda menurut umur, dokumen yang diproses DJP "disenggol");
  **Perbarui status** memeriksa saat itu juga. Hasilnya tercatat di chatter dan pembuat dokumen menerima notifikasi.
- Setelah dikirim, isiannya terkunci. Hanya draf yang bisa dihapus (draf di PajakMu ikut dihapus).
- **Batalkan dokumen** (hanya yang **Disetujui DJP**) meminta alasan minimal 5 karakter; **Unduh PDF** mengambil PDF
  resmi Coretax sebagai satu lampiran dokumen (bila belum tersedia, coba lagi sebentar lagi). Coretax kadang baru
  menerbitkan PDF beberapa jam sesudah disetujui; begitu PajakMu mengirim event `dokumen_lain.pdf_ready`, Odoo langsung
  menyimpannya sebagai lampiran, mencatat "PDF dokumen lain … siap diunduh" di chatter, dan memberi tahu pembuat dokumen.
- Status pengkreditan dokumen masukan dari DJP (Dikreditkan, Tidak dikreditkan) ditampilkan; mengkreditkan dilakukan di
  PajakMu.

#### Impor Dokumen Lain

- Unduh templat di wizard **Impor**: XLSX (sheet Petunjuk, Keluaran, Masukan, Referensi Kode) atau CSV satu sisi.
  Kepala kolom sama dengan impor di PajakMu. Keluaran: Nomor Dokumen, Tanggal Dokumen, Masa Pajak, Tahun Pajak, Detail
  Transaksi, Kode Dokumen, Dokumen Transaksi, Keterangan Tambahan, NPWP Lawan, Nama Lawan, Alamat Lawan, Jumlah
  DPP/PPN/PPnBM, Referensi, Dokumen Pengganti (Ya/Tidak), Nomor dan Tanggal Dokumen Diganti, lalu kolom barang/jasa
  (Barang/Jasa, Kode Barang/Jasa, Nama Barang/Jasa, Satuan, Harga Satuan, Jumlah Barang/Jasa, Diskon, Tarif PPN, PPN
  Objek, Tarif PPnBM, PPnBM Objek). Masukan: kolom dokumen yang sama tanpa Kode Dokumen sampai Alamat Lawan dan tanpa
  barang/jasa, ditambah Dokumen Referensi.
- Satu nomor dokumen menjadi satu draf; baris bernomor sama (atau tanpa nomor) menjadi barang/jasa tambahan. Tanggal
  `DD/MM/YYYY`; angka `1.234,56` atau `1234.56`. Masa/Tahun Pajak yang kosong diambil dari tanggal.
- CSV memakai pemisah `;` (atau `,`/tab, dikenali otomatis), UTF-8 dengan atau tanpa BOM. **XLSX butuh pustaka
  `openpyxl` di server Odoo**; tanpanya wizard meminta berkas disimpan sebagai CSV.
- Nomor yang sudah ada (sisi, masa, tahun sama, bukan ditolak/dibatalkan) dilewati. Satu berkas paling banyak 2000
  baris. Hasilnya draf; centang **Langsung kirim ke DJP** untuk mengirim tiap draf yang berhasil.
- Semua draf dibuat dulu, baru dikirim: paling banyak 25 dokumen sekali jalan, berhenti bila PajakMu membatasi
  permintaan atau setelah 3 kegagalan beruntun. Sisanya tetap draf; kirim dari daftar dengan memilih barisnya lalu
  **Kirim ke DJP**. Baris tanpa Tanggal Dokumen, dengan Kode Dokumen yang tidak dikenal, atau baris contoh templat yang
  belum diubah ditolak. Nomor yang berulang tanpa kolom barang/jasa dilaporkan sebagai kembar, bukan digabung.
- Bila jawaban pembuatan draf hilang (mis. koneksi putus) dan PajakMu sudah menyimpannya, kirim ulang memakai draf itu
  (dikenali dari nomor dan referensi yang sama) alih-alih gagal "nomor sudah dipakai".

## Batasan saat ini (dari sisi PajakMu Public API)

Hal berikut belum dikerjakan dari Odoo, jadi dilakukan langsung di aplikasi PajakMu. Tombol **Buka di PajakMu**
membuka dokumennya.

- penandatanganan dan pengiriman Bukti Potong ke DJP
- memicu tarik Faktur Masukan dari DJP (PajakMu menariknya sendiri; Odoo membaca hasilnya), dan retur atas faktur
  keluaran (dibuat pembeli di Coretax)
- **Kirim SPT Masa ke DJP** tidak ada di Odoo: butuh passphrase penandatangan, dan klien web Odoo menyimpan isian wizard
  ke database sebelum tombolnya dipanggil, jadi rahasia itu tidak dilewatkan Odoo. Hapus dan buat ulang konsep SPT
  Tahunan, pembayaran ID billing dari deposit (pemindahbukuan), Bukti Potong PPh 21, dan pembetulan bukti potong juga
  tetap di PajakMu. SPT Tahunan dikirim dari Odoo karena penandatangannya dipilih dari daftar PajakMu (NIK dan passphrase
  tidak lewat Odoo).
- Isian SPT Tahunan yang berupa rincian bertingkat (ditandai *Isian rinci* di layar **Isi SPT**) dan centang
  pernyataan bukti penerimaan elektronik di dokumen pendukung tetap diubah di PajakMu.
- Dokumen Lain: retur dokumen lain dan pembuatan dokumen lain dari faktur Odoo belum ada di Odoo

Saat ini PajakMu terhubung ke DJP melalui PJAP PajakExpress dengan kontrak pra-Coretax (NSFP 13 digit). Format nomor
Coretax 17 digit menunggu spesifikasi dari PJAP. Modul ini hanya menampilkan nomor yang dikembalikan PajakMu.

### Faktur Masukan, pengkreditan, dan SPT Masa

- **Faktur Masukan › Segarkan dari PajakMu**: membaca faktur masukan hasil tarikan DJP yang tersimpan di PajakMu untuk satu
  masa (kosongkan masa untuk semuanya). Event `faktur_masukan.prepopulated` menyegarkan masanya otomatis. Daftar ini hanya
  baca; baris yang hilang dari PajakMu tidak dihapus.
  Daftar yang lebih panjang dari batas baca (5.000 faktur, 5.000 dokumen lain) dipotong: Odoo memberi peringatan, lalu
  segarkan per masa untuk sisanya.
- Pilih faktur di daftar lalu **Kreditkan** (pilih masa dan tahun kredit), **Tidak dikreditkan** (alasan minimal 3
  karakter), atau **Tidak valid** (alasan dan keterangan minimal 10 karakter). PajakMu menyimpan keputusan lalu
  mengonfirmasinya ke DJP lewat antrean; faktur yang dilewati PajakMu ditampilkan beserta alasannya, dan keputusan yang
  menyentuh SPT Masa PPN yang sudah dilaporkan diberi tahu (perlu pembetulan).
- **Dokumen Lain › Tarik masukan dari PajakMu** membaca dokumen lain masukan yang sudah disetujui di PajakMu. Pada
  dokumen masukan yang disetujui, tombol **Pengkreditan** mengajukan keputusan kredit; PajakMu hanya menerimanya untuk
  dokumen hasil tarikan DJP dan menjelaskan penolakannya.
- **SPT Masa › Baca dari PajakMu** membaca status SPT PPN, PPh 21/26, dan Unifikasi satu masa (bawaan: masa sebelumnya).
  Dari tiap SPT: **Buat konsep**, **Segarkan**, **Unduh SPT**, dan **Unduh BPE** (setelah dilaporkan). Event `spt.reported`
  dan `spt.failed` menyegarkan masanya otomatis. Mengirim SPT ke DJP dilakukan di PajakMu (lihat Batasan).

### SPT Tahunan PPh Badan

- **SPT Tahunan Badan › Buat SPT Tahunan**: pilih jenis (Rupiah/Dolar, umum/migas), bulan dan tahun mulai tahun buku, dan
  BUT. Tahun buku harus sudah berakhir dan tahun pajaknya 2025 ke atas; PajakMu menolak selain itu dan alasannya
  ditampilkan. Bila SPT tahun itu sudah ada di PajakMu, yang ada ditautkan, bukan dibuat ulang.
- DJP menyiapkan konsepnya beberapa saat: **Segarkan** (cek konsep) sampai tahapnya *Konsep siap dimuat*, lalu **Muat
  data awal** (konsep DJP disalin ke form isian, sering sudah berisi data DJP).
- **Isi SPT** (tahap Draf ke atas) membuka layar isian langsung di Odoo, seperti form isian PajakMu. Isian dibaca dan
  disimpan langsung di PajakMu (tidak disimpan di Odoo); definisi form diambil dari PajakMu dan disimpan per koneksi
  sampai versinya berubah.
  - Tab **Induk**: bagian B sampai H per butir (nomor, uraian, petunjuk, rumus) dan **Isian lain**. Angka ditulis
    menurut format bahasa pengguna (pemisah ribuan per 3 digit, paling banyak 2 desimal); isian hitungan PajakMu dan
    isian baca-saja terkunci. Kolom yang berubah ditandai; **Simpan** mengirim kolom yang berubah saja.
  - Tab **Lampiran**: daftar lampiran dengan tanda **Dikirim**/**Tidak dikirim** ke DJP dan pertanyaan pemicunya
    (dijawab di tab Induk). Lampiran I hanya menampilkan tabel sektor usaha yang tersimpan. Tabel bisa diisi langsung
    di gridnya; **Rinci** membuka semua kolom satu baris; **Tambah baris**, **Hapus baris**, dan **Simpan tabel** per
    tabel (pohon akun Lampiran I: hanya kolom nilai yang bisa diubah, tanpa tambah/hapus).
  - Tab **Dokumen pendukung**: **Unggah**/**Ganti** per slot (laporan keuangan dan dokumen lain PDF; dokumen lainnya
    juga xlsx, csv, docx, jpg, png, bisa lebih dari satu berkas), maksimal 10 MB per berkas, dan **Hapus** dengan
    konfirmasi.
  - Bila isian diubah di tempat lain (PajakMu, impor Excel, pengguna lain) sejak layar dibuka, simpan ditolak dengan
    pesan "Isian diubah di tempat lain"; perubahan Anda tetap di layar sampai **Muat ulang**. Galat isian dari PajakMu
    ditandai merah di kolomnya. Pindah tab, pindah lampiran, atau keluar dengan perubahan yang belum disimpan meminta
    konfirmasi (Simpan atau Buang perubahan); menutup atau memuat ulang tab browser meminta konfirmasi browser. Selama
    menyimpan, isian terkunci. Setelah SPT dikirim layar tetap bisa dibuka, hanya baca.
  - Riwayat Sinkronisasi hanya mencatat nama kunci yang disimpan dan jumlah baris, tidak pernah nilainya. Simpan dan
    unggah menunggu PajakMu sampai 180 detik. Bila waktu tunggu habis atau PajakMu sibuk, isian mungkin sudah tersimpan:
    layar meminta **Muat ulang** dulu sebelum menyimpan lagi (simpan tabel tidak diulang otomatis agar baris baru tidak
    ganda).
- Selain layar **Isi SPT**: **Unduh templat Excel**, isi, lalu **Impor isian Excel** (xlsx, maksimal 10 MB). Tiap lembar berisi data dikirim
  berurutan ke PajakMu; bila satu lembar gagal, lembar sesudahnya tidak dikirim dan yang sebelumnya tetap tersimpan;
  pesan lembar yang gagal dan jumlah sel yang dilewati ditampilkan. Isian tidak bisa diubah saat konsep belum dimuat,
  setelah SPT dikirim, atau saat data DJP berubah dan sumber datanya belum dipilih di PajakMu.
- Baris tabel yang diimpor ditambahkan sebagai baris baru: mengimpor ulang berkas yang sama menambah barisnya dua kali.
  Setelah impor gagal di tengah jalan atau waktu habis (batas tunggu impor 180 detik), periksa isian SPT di PajakMu dulu,
  lalu kosongkan lembar yang sudah tersimpan di berkas sebelum mengimpor lagi. Lembar yang dilewati dan sel yang tidak
  terbaca ditampilkan sebagai peringatan; impor tanpa lembar berisi data juga diperingatkan.
- Riwayat Sinkronisasi hanya mencatat nama dan ukuran berkas impor, tidak pernah isinya.
- **Data DJP berubah** (DJP menerbitkan berkas baru, mis. setelah SPT ditolak): isian jadi baca-saja sampai Anda memilih
  **Pakai data DJP terbaru** (isian lama tersimpan sebagai cadangan; **Pakai lagi isian cadangan** mengembalikannya) atau
  **Pertahankan isian saya** (konsep DJP dibaca ulang; isian yang dibawa, tidak dipakai, dan bentrok dilaporkan).
- **Kirim ke DJP** (tahap Draf atau Ditolak): Odoo membaca ulang status, versi isian, dan penandatangan dari PajakMu,
  lalu membuka konfirmasi. Pilih **Penandatangan** dari daftar PajakMu (Pengguna & peran › Akses Coretax; NIK tidak lewat
  Odoo) dan centang pernyataan bahwa pengiriman tidak bisa ditarik kembali. PajakMu memeriksa kelengkapan isian dan
  butir yang belum lolos ditampilkan. Bila Kode Otorisasi penandatangan sudah habis, Odoo meminta konfirmasi lalu Anda
  mengirim lagi (dicatat di PajakMu). Bila form isian PJAP belum tersedia, yang dikirim adalah konsep DJP apa adanya
  (wajib dikonfirmasi) dan kurang bayarnya dibayar dari deposit atau lewat ID billing DJP. Pengiriman berjalan sinkron
  dan bisa lebih dari dua menit (batas tunggu 200 detik; proxy Odoo dan PajakMu perlu ≥ 180 detik, dan `limit_time_real`
  worker Odoo ≥ 210 detik agar permintaannya tidak dihentikan lebih dulu). Bila waktunya habis,
  segarkan status dulu: PajakMu membaca status DJP sebelum mengirim, jadi mengirim ulang tidak melapor dua kali.
- **Cek hasil DJP** (tahap Terkirim atau Menunggu pembayaran) memeriksa DJP saat itu juga: dilaporkan (BPE terbit),
  ditolak (pesan DJP ditampilkan), atau menunggu pembayaran.
- **Buat ID billing** (tahap Menunggu pembayaran) membuat ID billing PPh Pasal 29 (KAP 411126, KJS 200; masa dan tahun
  dari SPT) dengan jumlah setor yang Anda periksa (bawaan: kurang bayar konsep DJP awal). Kode billing, jumlah, dan status
  tampil di tab **ID billing**; bayar di bank atau Coretax dengan kodenya, lalu **Cek hasil DJP**. Selama ada ID billing
  aktif atau lunas, yang baru tidak dibuat; ID billing yang lewat batas bayar tidak dihitung aktif. **Unduh billing DJP** (tahap Menunggu pembayaran) mengambil lembar kode
  billing yang diterbitkan DJP sendiri, yaitu bila SPT dikirim dengan pilihan ID billing DJP; tanpa itu PajakMu menjawab
  bahwa lembarnya belum ada. ID billing yang dibuat dari Odoo dibayar dengan kode di tab **ID billing**.
- Mengirim, memutuskan data DJP, dan membuat ID billing hanya untuk grup **Administrator** Coretax (seperti izin SPT di
  PajakMu); kunci API PajakMu perlu izin `spt:kirim` dan, untuk ID billing, `billing:tulis` atau `spt:kirim`.
- Tahap SPT Tahunan tidak punya event webhook: gunakan **Segarkan**, **Cek hasil DJP**, atau **Baca dari PajakMu**.
  **Unduh SPT** dan **Unduh BPE** mengambil PDF dari DJP lewat PajakMu (BPE setelah dilaporkan).

## Upgrade

Versi 16.0.1.6.0 mengikuti Public API PajakMu terbaru: retur faktur masukan per barang/jasa
(`GET /nota-retur/faktur-masukan`, `…/{id}/items`), API key tingkat grup (`X-PajakMu-NPWP`), alias kunci `sk_`, header
webhook `X-PajakMu-*`, serta event `faktur.amended`, `faktur.reported`, dan `bupot.amended`. Urutannya: perbarui
PajakMu lebih dulu, baru upgrade modul Odoo. Dengan PajakMu lama, wizard nota retur menampilkan pesan "butuh PajakMu
versi terbaru".

Versi ini juga memperbaiki penerima webhook: di Odoo 18/19 rute `auth='none'` bawaannya read-only, sehingga webhook
sebelumnya selalu ditolak (401) dan status hanya datang dari polling 5 menit.

Versi 16.0.1.7.0 mengikuti persetujuan internal PajakMu: jawaban 202 `PENDING_APPROVAL` dari `…/kirim`, field
`persetujuan`, dan event `faktur.approval_rejected` / `faktur.approval_withdrawn` (lihat **Persetujuan internal di
PajakMu**).

Versi 16.0.1.7.1 mengirim baris produk jasa ke PajakMu sebagai JASA (sebelumnya semua baris dikirim sebagai barang) dan memakai logo PajakMu yang baru.

Versi 16.0.1.7.2 memperbaiki tiga galat yang menggagalkan uji integrasi: (1) status lapor SPT Masa PPN dibaca dari `dilaporkan` yang berupa objek (sebelumnya `TypeError` pada setiap e-Faktur yang disetujui); (2) bukti potong dikirim dengan kode `jenisDok` PajakMu dan fasilitas sebagai `sertifikatInsentif` (SKB hanya untuk kode objek Pasal 22 dan 23), sebelumnya ditolak 422; (3) sinkron berkala tidak lagi ditolak 422 karena daftar tipe event, tetapi butuh PajakMu dari 8 Des 2026 (batas query `type` 200 menjadi 1000 karakter). Perbarui PajakMu lebih dulu; dengan PajakMu yang belum diperbarui, status tetap datang lewat webhook.

Versi 16.0.1.7.3: (1) bila id e-Faktur yang tersimpan di Odoo sudah tidak ada di PajakMu (404, mis. data dibuat ulang lewat Tarik dari DJP sehingga id-nya baru), Odoo mencari ulang e-Faktur itu lewat nomor Faktur Pajak (`GET /faktur?nomorFaktur=`), menautkan ID PajakMu yang baru, lalu melanjutkan unduh PDF, perbarui status, dan sinkron berkala. Perubahan ID dicatat di chatter faktur Odoo. Pencarian hanya untuk e-Faktur yang sudah bernomor dan tidak menautkan ID yang sudah dipakai e-Faktur Odoo lain. Butuh PajakMu dari 9 Des 2026 (filter `nomorFaktur`); PajakMu yang lebih lama mengabaikan filter, dan Odoo hanya memakai baris yang nomornya sama. (2) Tombol **Pilih ini** pada hasil pencarian lawan transaksi (Cocokkan dengan PajakMu) tidak lagi memunculkan "Please save your changes first": wizard pencocokan dibuat dan dicari di server lalu dibuka sebagai record tersimpan.

Versi 16.0.1.8.0: (1) PDF Faktur Pajak disiapkan otomatis setelah e-Faktur disetujui, dengan tanda **PDF siap** dan notifikasi; (2) tanda status penggantian e-Faktur (dibuka, diproses DJP, selesai, ditolak); (3) sinkron status berjalan setiap menit dengan jeda menurut umur dokumen, dan e-Faktur yang sedang diproses DJP \"disenggol\" lewat `POST /faktur/{id}/segarkan` agar DJP diperiksa saat itu juga; (4) **Ganti e-Faktur** sekali klik; (5) pilihan Barang/Jasa dan kode barang/jasa per baris faktur, plus wizard **Atur barang/jasa e-Faktur** untuk faktur yang sudah diposting. Urutan upgrade: perbarui PajakMu lebih dulu (percepatan penuh butuh PajakMu yang punya `POST /faktur/{id}/segarkan`; tanpa itu Odoo tetap berjalan dan hanya memakai cek berkala), baru upgrade modul ini. Migrasi mengubah interval cron sinkron menjadi 1 menit, mengaktifkan **Simpan PDF Faktur Pajak otomatis** pada semua koneksi (matikan di Pengaturan › Koneksi PajakMu bila tidak diinginkan), dan menandai PDF yang sudah pernah tersimpan di faktur sebagai siap.

Versi 16.0.1.9.0: menu **Dokumen Lain** (isi, impor CSV/XLSX, kirim ke DJP, status otomatis, batal, dan PDF; lihat
**Dokumen Lain**). Butuh PajakMu yang memuat `/dokumen-lain` dan event `dokumen_lain.approved|rejected|cancelled`:
perbarui PajakMu lebih dulu, baru upgrade modul ini. Dengan PajakMu lama, tombol **Kirim ke DJP** menampilkan pesan
"Dokumen Lain butuh PajakMu versi terbaru". Tidak ada migrasi data (model baru). Webhook kini dijalankan sebagai
pengguna OdooBot supaya catatan chatter tidak gagal, dan masa/tahun pajak dokumen lain dihitung terpisah dari tanggal.

Versi 16.0.1.19.2: kepala kolom nomor baris di tabel lampiran layar **Isi SPT** tampil "No."; sebelumnya pengguna
berbahasa Indonesia melihat "Tidak" karena Odoo menerjemahkan "No" sebagai jawaban ya/tidak. Halaman Odoo Apps dan
ringkasan modul diperbarui mengikuti fitur 1.13 sampai 1.19. Tidak butuh PajakMu yang lebih baru dan tidak ada migrasi
data.

Versi 16.0.1.19.1: cron kirim e-Faktur, kirim Dokumen Lain, dan siapkan PDF berhenti sebelum batas waktu cron Odoo
(`limit_time_real_cron`, atau `limit_time_real` bila -1) dan menyisakan antrean untuk putaran berikutnya. Sebelumnya
Odoo 16 tidak memberi tahu sisa waktu, sehingga antrean panjang bisa terhenti paksa di tengah kiriman. Tidak
butuh PajakMu yang lebih baru dan tidak ada migrasi data.

Versi 16.0.1.19.0: **Ringkasan** menjadi dashboard masa pajak (lihat **Ringkasan** di tabel fitur). Pita masa di atas
memuat PPN keluaran disetujui, PPN masukan dikreditkan (menurut masa kredit), perkiraan kurang atau lebih bayar, dan tahap
SPT Masa PPN. Faktur berkode transaksi 02, 03, 07, dan 08 tidak masuk perkiraan karena PPN-nya tidak disetor penjual.
Grafik PPN keluaran dan masukan 12 masa memilih masa, dan kotak **Pelaporan SPT Masa** membuka SPT tiap jenis dan masa.
Di ponsel tampil 6 masa terakhir. Tidak butuh PajakMu yang lebih baru dan tidak ada migrasi data.

Versi 16.0.1.18.0: isian SPT Tahunan PPh Badan langsung di Odoo. Tombol **Isi SPT** di form SPT Tahunan membuka layar
isian dengan tab **Induk**, **Lampiran** (termasuk tabel), dan **Dokumen pendukung** (lihat **SPT Tahunan PPh Badan**).
Butuh PajakMu yang memuat `GET /spt-tahunan/formulir`, `GET /spt-tahunan/{id}/isian`, `PUT /spt-tahunan/{id}/induk`,
`PUT /spt-tahunan/{id}/tabel`, dan `/spt-tahunan/{id}/dokumen-pendukung`: perbarui PajakMu lebih dulu, baru upgrade
modul ini. Dengan PajakMu lama, layar menampilkan pesan bahwa fitur ini butuh PajakMu versi terbaru. Kunci API perlu
izin `spt:baca` untuk membuka dan `spt:kirim` untuk menyimpan dan mengunggah. Tidak ada migrasi data (dua kolom cache
definisi form di koneksi).

Versi 16.0.1.17.0: Odoo mengikuti event `dokumen_lain.pdf_ready`. Begitu PDF Coretax dokumen lain terbit (bisa beberapa
jam sesudah disetujui DJP), PajakMu mengirim event ini dan Odoo langsung menyimpan PDF-nya sebagai lampiran dokumen,
mencatatnya di chatter, dan memberi tahu pembuat dokumen. Dokumen yang di Odoo belum tercatat disetujui dibaca ulang
lebih dulu (bila tidak ditemukan di PajakMu, ditandai **Tidak ditemukan di PajakMu** seperti event lain); PDF yang sudah
tersimpan dibiarkan; bila pengambilan gagal, sinkron tetap berjalan dan PDF tetap bisa diambil
lewat **Unduh PDF**. Butuh PajakMu yang memancarkan `dokumen_lain.pdf_ready` (PajakMu lama mengabaikan tipe yang tidak
dikenal). Webhook yang sudah ada tidak ikut otomatis: centang `dokumen_lain.pdf_ready` di PajakMu › Integrasi › Webhook,
atau biarkan putaran sinkron yang mengambilnya. Retur pajak di Odoo belum menyimpan PDF, jadi `retur.pdf_ready` tidak
diikuti. Tidak ada migrasi data.

Versi 20.0.1.16.0: perbaikan dari tinjauan kode modul.

Versi 16.0.1.16.0: perbaikan dari tinjauan kode modul.
- **Kirim e-Faktur**: memakai koneksi PajakMu milik perusahaan faktur, bukan perusahaan yang sedang aktif. Satuan baris
  jasa diperiksa sebelum kirim: Unit (`UM.0018`) untuk jasa ditolak, pakai misalnya Jam, Hari, Kegiatan (`UM.0030`), atau
  Lainnya (`UM.0033`). Baris PPN non-mewah dikirim dengan DPP nilai lain 11/12 apa pun kode transaksinya, termasuk
  kode 01 (seperti `l10n_id_efaktur_coretax` Odoo 20; penyusun Odoo 16 memakai DPP penuh untuk semua kode selain 04),
  dan baris PPN barang mewah dengan DPP nilai lain = DPP. Total PPN serta DPP nilai lain dari PajakMu dibandingkan
  dengan Odoo (PPN 12% x DPP nilai lain) sebelum dikirim ke DJP. Bila berbeda lebih dari selisih pembulatan (Rp1 +
  Rp0,005 x jumlah barang per baris), e-Faktur berhenti sebagai draft di PajakMu dengan keterangan kedua angka. NITKU
  cabang pembeli ikut dikirim. Faktur yang hanya berisi PPh tidak lagi dianggap calon e-Faktur. Cek "tanggal di masa
  depan" memakai WIB.
- **Draft di PajakMu**: faktur yang e-Faktur-nya masih draft di PajakMu dan diposting ulang memperbarui draft itu
  (`PUT /faktur/{id}`) sebelum dikirim, hanya bila isinya berubah. e-Faktur **Siap dikirim** (sudah disetujui di
  PajakMu) yang isinya sama langsung dikirim tanpa persetujuan ulang. **Kirim ke DJP** menolak faktur Odoo yang belum
  diposting.
- **Kirim lewat antrean**: e-Faktur otomatis setelah posting dan Dokumen Lain hasil impor **Langsung kirim ke DJP**
  dikirim oleh cron setelah transaksi posting atau impor selesai, biasanya dalam beberapa detik. Posting yang gagal tidak
  lagi meninggalkan e-Faktur di DJP tanpa jejak di Odoo. Faktur yang sudah dikirim lewat jalur lain tidak dikirim lagi
  oleh cron. Bila PajakMu membatasi permintaan setelah draft dibuat, draft itu tetap tertaut dan dikirim putaran
  berikutnya.
- **Tidak ditemukan di PajakMu (404)**: e-Faktur, Dokumen Lain, dan bukti potong yang sudah dikirim tetap terkunci dan
  ditandai **Tidak ditemukan di PajakMu**. Hanya Administrator Coretax yang bisa **Lepas tautan PajakMu** setelah
  memeriksa di Coretax. Draft yang dihapus di PajakMu dilepas seperti sebelumnya.
- **Sinkron**: satu event atau dokumen yang bermasalah tidak lagi menghentikan sinkron perusahaan. Event yang sama dari
  webhook dan polling hanya diterapkan sekali, dan event lama tidak menimpa status yang lebih baru. Galat sinkron tampil
  di koneksi. Pesan galat kirim dan batal tidak lagi hilang.
- **Bukti potong**: kirim ulang setelah timeout memakai kunci idempotensi yang sama. Tagihan tidak terkunci selamanya bila
  bupot dihapus atau dibetulkan di PajakMu; `bupot.amended` mengikuti bupot pengganti. Tanggal pemotongan dan dokumen
  referensi yang diisi user tidak ditimpa. DPP dibulatkan ke rupiah dan selisih PPh sekecil apa pun ditampilkan. Bupot
  valas punya **Kurs pajak (KMK)** yang harus dicek sebelum dikirim. Kiriman yang bentrok dengan kiriman sebelumnya
  (`IDEMPOTENCY_CONFLICT`) bisa dilepas Administrator Coretax dengan **Lepas tautan PajakMu** setelah memeriksa PajakMu.
- **Nota retur**: nilai retur tidak boleh melebihi nota kredit. DPP hanya dibatasi untuk nota kredit Rupiah, dan PPN
  hanya bila nota kreditnya ber-PPN (mis. PPN masukan tidak dapat dikreditkan tidak membatasi PPN retur).
- **Impor Dokumen Lain**: kolom identitas di templat berformat teks. NIK atau nomor dokumen yang terbaca sebagai angka
  ditolak. Angka seperti `1,500` dan `12%` dibaca dengan aturan yang jelas. Berkas dibatasi 10 MB.
- **Faktur masukan**: pilihan dari beberapa perusahaan diproses lewat koneksi masing-masing. Masa kredit diperiksa (masa
  faktur sampai 3 masa sesudahnya) sebelum dikirim.
- **Lawan transaksi**: **Cocokkan semua lawan transaksi** kini mencakup vendor dan kontak ber-NIK, dan NIK juga dicari
  sebagai NPWP. Bila PajakMu membatasi permintaan, pencocokan berhenti dan yang sudah cocok tetap tersimpan. Tombol lawan
  transaksi di kontak mensyaratkan grup Coretax.
- **Salinan database**: database yang dinetralkan (`neutralize`) mengosongkan API key dan webhook secret serta
  mematikan kirim otomatis, sehingga salinan produksi di staging tidak mengirim ke DJP.

Butuh PajakMu yang menerima `PUT /faktur/{id}`. Dengan PajakMu lama, draft tidak diperbarui dan pengiriman berhenti
dengan pesan yang jelas. Tidak ada migrasi data.

Versi 16.0.1.15.0: Odoo mengikuti event `faktur.pdf_ready`. Coretax kadang baru menerbitkan PDF beberapa jam sesudah
e-Faktur disetujui; begitu event ini datang (putaran sinkron atau webhook), PDF Faktur Pajak yang belum tersimpan dicoba
lagi saat itu juga, termasuk yang sudah ditandai **PDF gagal**. Status e-Faktur dan catatan chatter tidak berubah. Butuh
PajakMu yang memancarkan `faktur.pdf_ready`; PajakMu lama tetap berjalan seperti sebelumnya (tipe yang tidak dikenal
diabaikan). Webhook yang sudah ada tidak ikut otomatis: centang `faktur.pdf_ready` di PajakMu › Integrasi › Webhook, atau
biarkan putaran sinkron yang mengambilnya. Tidak ada migrasi data.

Versi 16.0.1.14.3: **Ringkasan** dirancang ulang untuk kerja harian. Daftar **Yang perlu dikerjakan** menjadi pusat
halaman dan mengurutkan tindakan (ditolak atau gagal, menunggu Anda, data master); tombol pertamanya satu-satunya tombol
utama. Alur e-Faktur tampil sebagai rel bertahap, masa pajak berjalan sebagai buku kecil dengan PPN bergaris ganda, dan
modul lain sebagai daftar per baris. Halaman menampilkan keadaan memuat dan galat beserta **Muat ulang ringkasan**, tidak
memakai ikon font (tampil sama di Odoo 16 sampai 20), dan tombolnya setinggi 44px di ponsel. Tidak ada migrasi data dan
tidak butuh PajakMu yang lebih baru.

Versi 16.0.1.14.2: tab **ID billing** SPT Tahunan menampilkan batas bayar. ID billing yang belum dibayar dan sudah lewat
batas bayarnya tampil **Kedaluwarsa**, dan **Buat ID billing** muncul lagi tanpa perlu Segarkan (butuh PajakMu yang
mengirim `kedaluwarsaPada`; PajakMu lama tetap seperti sebelumnya). Tidak ada migrasi data.

Versi 16.0.1.14.1: perbaikan audit. **Dokumen Lain**: keterangan tambahan TD.00307/TD.00308 dipilih dari daftar
Coretax, label detail penyerahan sama dengan PajakMu, PPN ekspor tersimpan dan terkirim 0, memilih kontak dalam negeri
tidak lagi menghapus NPWP-nya, sisi dan entitas terkunci setelah draf ada di PajakMu, baris barang/jasa baru berisi
Barang (Jasa untuk TD.00313), kode 000000, satuan UM.0018. Nilai dari PajakMu (Dokumen Lain, Faktur Masukan, Nota
Retur, SPT Masa, SPT Tahunan) selalu ditampilkan dalam Rupiah walau mata uang perusahaan bukan IDR. **SPT Tahunan**:
**Unduh billing DJP** tampil di tahap Menunggu pembayaran, PajakMu lama tanpa daftar penandatangan diberi pesan
versi, konfirmasi Kode Otorisasi tidak terbawa saat penandatangan diganti. Tidak ada migrasi data.

Versi 16.0.1.14.0: **SPT Tahunan Badan** bisa diselesaikan dari Odoo: keputusan sumber data DJP (pakai data DJP terbaru,
pertahankan isian, isian cadangan), **Kirim ke DJP** dengan penandatangan dari daftar PajakMu, **Cek hasil DJP**, dan ID
billing PPh Pasal 29 beserta unduhan lembar billing (lihat **SPT Tahunan PPh Badan**). Butuh PajakMu dari 10 Des 2026
(`POST /spt-tahunan/{id}/kirim`, `/keputusan-dasar`, `/terapkan-cadangan`, `/cek-hasil`, `/billing`; detail SPT memuat
`dasar`, `penandatangan`, dan `billing`): perbarui PajakMu lebih dulu, baru upgrade modul. Dengan PajakMu lama, tombol
menampilkan "butuh PajakMu versi terbaru". Tidak ada migrasi data (model baru: penandatangan dan ID billing SPT Tahunan).
Tombol Impor dan Unduh templat kini juga ada pada SPT yang ditolak DJP.

Versi 16.0.1.13.0: formulir **Dokumen Lain** mengikuti dialog PajakMu (jenis transaksi dulu, pilihan detail dan kode
dokumen menurut jenis, isian awal ekspor TD.00311 OSD.00704, sakelar pengganti dan luar negeri, masa pajak otomatis,
PPN otomatis). Tidak ada migrasi data; kolom baru `ppn_diubah` ditambahkan saat upgrade.

Versi 16.0.1.12.0: menu **SPT Tahunan Badan** (buat, muat data awal, cek konsep, templat dan impor isian Excel, unduh
SPT/BPE) dan kartu SPT Tahunan Badan di Ringkasan. Butuh PajakMu yang memuat `/spt-tahunan` di Public API (izin
`spt:baca` dan `spt:kirim` yang sudah ada); dengan PajakMu lama muncul pesan "butuh PajakMu versi terbaru". Perbarui
PajakMu lebih dulu, baru upgrade modul. Tidak ada migrasi data (model baru). Form isian PJAP baru hidup sejak 5 Des 2026
menurut catatan PajakMu; alur ini diuji dengan jawaban tiruan, belum terhadap PJAP sungguhan.

Versi 16.0.1.11.0: menu **Faktur Masukan** (daftar, segarkan, keputusan pengkreditan), **Tarik masukan dari PajakMu** dan
**Pengkreditan** pada Dokumen Lain, menu **SPT Masa** (baca, buat konsep, segarkan, unduh SPT/BPE), serta kartu Faktur
Masukan dan SPT Masa di Ringkasan. Butuh PajakMu yang memuat `/faktur-masukan`, `/spt`, dan event
`faktur_masukan.prepopulated`, `spt.reported`, `spt.failed`; dengan PajakMu lama muncul pesan "butuh PajakMu versi
terbaru". Tidak ada migrasi data (model baru).

Versi 16.0.1.10.0 juga memuat perbaikan impor Dokumen Lain dari tinjauan akhir: kirim massal berbatas (lihat
**Impor Dokumen Lain**), Tanggal dan Kode Dokumen divalidasi per baris, nomor kembar tidak lagi digabung diam-diam,
baris contoh templat ditolak, draf yatim di PajakMu diadopsi saat kirim ulang, dan objek Dokumen Lain mengikuti aturan
perusahaan. Tombol **Kirim ke DJP** tersedia di daftar Dokumen Lain.

Versi 16.0.1.10.0: Ringkasan memuat bagian **Fitur lain** (Dokumen Lain, Nota Retur, Bukti Potong, Lawan Transaksi) dengan jumlah per status dan jalan pintas ke daftar tersaring; Nota Retur dan Bukti Potong mendapat saringan pencarian baru (**Belum dikirim**, **Diproses**, **Ditolak DJP**). Tidak ada migrasi data dan tidak butuh PajakMu yang lebih baru.

## Pengujian

```bash
odoo-bin -d <db_uji> --addons-path=<odoo>/addons,<folder ini> -i coretax_integration \
  --test-tags /coretax_integration --stop-after-init
```

Tes layar **Isi SPT** di browser (tour) butuh Chromium di `PATH`; tanpa Chromium tes itu dilewati. Konversi nilai isian
layar itu diuji dengan Node.js:

```bash
node --test coretax_integration/tests/js/*.test.mjs
```

Tes memakai server PajakMu tiruan dan tidak menghubungi internet. Yang diuji:
- isi data yang dikirim (payload);
- pencocokan pelanggan otomatis;
- kirim ke DJP;
- event disetujui dan posisi event terakhir (cursor);
- pesan galat validasi;
- pelanggan yang belum terdaftar;
- kode transaksi yang belum didukung;
- wizard kirim;
- bukti potong;
- ringkasan;
- tanda tangan webhook.
