class SyncCount(int):
    """Jumlah baris yang dibaca sebuah sinkron, plus `truncated`: daftar di PajakMu lebih panjang dari batas halaman, jadi
    sebagian baris belum terbaca. Berperilaku seperti int biasa."""

    truncated = False

    def __new__(cls, value, truncated=False):
        obj = super().__new__(cls, value)
        obj.truncated = bool(truncated)
        return obj
