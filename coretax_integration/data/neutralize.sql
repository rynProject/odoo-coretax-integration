-- Salinan database (staging/uji) tidak boleh mengirim ke PajakMu/DJP atas nama perusahaan:
-- API key dan webhook secret dihapus, kirim otomatis dimatikan, koneksi harus diatur dan diuji ulang.
UPDATE coretax_connection
   SET api_key = NULL,
       webhook_secret = NULL,
       auto_mode = 'manual',
       state = 'draft',
       last_error = NULL;

-- Faktur yang masih antre kirim otomatis tidak dikirim dari salinan. Kolom antrean baru ada sejak 1.16.0: salinan dari
-- database yang belum di-upgrade tetap dinetralkan (tanpa pemeriksaan ini seluruh berkas gagal dan API key tertinggal).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_name = 'account_move' AND column_name = 'coretax_send_queued') THEN
        UPDATE account_move
           SET coretax_send_queued = FALSE
         WHERE coretax_send_queued;
    END IF;
END $$;

-- Dokumen Lain hasil impor yang masih antre kirim juga tidak dikirim dari salinan.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_name = 'coretax_dokumen_lain' AND column_name = 'send_queued') THEN
        UPDATE coretax_dokumen_lain
           SET send_queued = FALSE
         WHERE send_queued;
    END IF;
END $$;
