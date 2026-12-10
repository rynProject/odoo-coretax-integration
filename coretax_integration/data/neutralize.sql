-- Salinan database (staging/uji) tidak boleh mengirim ke PajakMu/DJP atas nama perusahaan:
-- API key dan webhook secret dihapus, kirim otomatis dimatikan, koneksi harus diatur dan diuji ulang.
UPDATE coretax_connection
   SET api_key = NULL,
       webhook_secret = NULL,
       auto_mode = 'manual',
       state = 'draft',
       last_error = NULL;

-- Faktur yang masih antre kirim otomatis tidak dikirim dari salinan.
UPDATE account_move
   SET coretax_send_queued = FALSE
 WHERE coretax_send_queued;

-- Dokumen Lain hasil impor yang masih antre kirim juga tidak dikirim dari salinan.
UPDATE coretax_dokumen_lain
   SET send_queued = FALSE
 WHERE send_queued;
