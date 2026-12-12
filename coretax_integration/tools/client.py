"""Klien Public API PajakMu (https://<host>/api/v1/public).

Murni HTTP - tidak tahu apa pun tentang model Odoo, supaya mudah diuji.
Kontrak (aksatax-be/apps/api/src/integrasi/public-api.controller.ts):

  * Autentikasi  : header ``Authorization: Bearer ak_live_…`` / ``ak_test_…``
                   (alias ``sk_live_…`` / ``sk_test_…``). Kunci per entitas
                   melayani satu NPWP; kunci tingkat grup wajib memilih entitas
                   lewat header ``X-PajakMu-NPWP``.
  * POST         : wajib ``Idempotency-Key`` (≤255 karakter); kunci yang sama
                   + isi yang sama = jawaban yang sama diputar ulang 24 jam.
  * Galat        : ``{"error": {"code", "message", "details"?}}``.
  * Batas laju   : 120 permintaan/menit per NPWP (429 + ``Retry-After``).
"""
import json
import logging
import re
import time
import uuid
from urllib.parse import quote

import requests

_logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1/public"
TIMEOUT = 25
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Impor isian SPT Tahunan mengirim satu panggilan ke PJAP per lembar; batas biasa terlalu pendek.
IMPORT_TIMEOUT = 180
# Kirim SPT Tahunan ke DJP berjalan sinkron di PajakMu (bisa lebih dari dua menit).
SEND_TIMEOUT = 200
# Dicoba ulang sekali bila PajakMu sibuk/batas laju (aman: POST ber-Idempotency-Key).
RETRY_STATUSES = {429, 502, 503, 504}
RETRY_MAX_WAIT = 5
# Simpan isian SPT Tahunan (induk dan tabel) tanpa kunci idempotensi: jawaban 502/503/504 bisa berarti PJAP sudah
# menyimpan, jadi hanya batas laju (belum diproses) yang dicoba ulang.
ISIAN_RETRY_STATUSES = {429}
# Pesan NotFoundException NestJS untuk rute yang tidak ada ("Cannot POST /api/v1/public/…").
# Simpan isian dan unggah dokumen SPT Tahunan: PajakMu memanggil PJAP 2–3 kali.
SPT_ISIAN_TIMEOUT = 180
ROUTE_NOT_FOUND = re.compile(r"^Cannot (GET|POST|PUT|PATCH|DELETE) ")
# Galat sementara: kiriman belum tentu diterima PajakMu, jadi percobaan ulang memakai kunci idempotensi yang sama.
TRANSIENT_CODES = ("TIMEOUT", "CONNECTION", "UNAVAILABLE", "RATE_LIMITED", "IDEMPOTENCY_IN_PROGRESS")

# Pesan galat untuk pengguna non-teknis, menurut kode galat PajakMu.
FRIENDLY_ERRORS = {
    "UNAUTHORIZED": "API key PajakMu salah, sudah dicabut, atau kedaluwarsa. Minta API key baru ke admin PajakMu.",
    "UNAUTHENTICATED": "API key PajakMu salah, sudah dicabut, atau kedaluwarsa. Minta API key baru ke admin PajakMu.",
    "API_KEY_REVOKED": "API key PajakMu ini sudah dicabut. Buat API key baru di PajakMu › Integrasi › API Key.",
    "API_KEY_ORPHANED": "Pembuat API key ini sudah tidak terdaftar di perusahaan pada PajakMu. Buat API key baru.",
    "PEMBUAT_BUKAN_ANGGOTA": "Pembuat API key grup ini bukan lagi anggota entitas NPWP tersebut di PajakMu. Buat API key baru.",
    "FORBIDDEN": "Peran pembuat API key ini di PajakMu tidak punya izin untuk tindakan tersebut.",
    "INSUFFICIENT_SCOPE": "API key ini tidak punya izin untuk tindakan tersebut. Periksa izin (scope) API key di PajakMu.",
    "ENTITAS_BELUM_DIPILIH": "API key ini tingkat grup. Isi NPWP entitas di Koneksi PajakMu agar PajakMu tahu entitas yang dipakai.",
    "ENTITAS_DI_LUAR_CAKUPAN": "NPWP entitas di Koneksi PajakMu tidak termasuk cakupan API key ini. Periksa NPWP entitas atau API key-nya.",
    "NPWP_TIDAK_VALID": "NPWP entitas di Koneksi PajakMu harus 15 atau 16 digit.",
    "PLAN_FEATURE": "Paket langganan PajakMu Anda belum mencakup Public API (minimal paket Business).",
    "FEATURE_NOT_AVAILABLE": "Paket langganan PajakMu Anda belum mencakup Public API (minimal paket Business).",
    "QUOTA_EXCEEDED": "Kuota dokumen bulanan di PajakMu sudah habis. Hubungi admin PajakMu untuk menambah kuota.",
    "RETUR_KELUARAN_DARI_PEMBELI": "Retur atas faktur keluaran dibuat oleh pembeli di Coretax, bukan dari Odoo. "
                                   "Tarik returnya dari DJP di PajakMu › Retur pajak.",
    "TENANT_FROZEN": "Akun perusahaan di PajakMu sedang dibekukan (misalnya tagihan belum dibayar).",
    "RATE_LIMITED": "Terlalu banyak permintaan dalam satu menit. Tunggu sebentar lalu coba lagi.",
    "VALIDATION": "Data ditolak PajakMu karena belum lengkap atau tidak sesuai aturan.",
    "IDEMPOTENCY_CONFLICT": "Dokumen ini pernah dikirim dengan isi berbeda. Buat ulang dokumennya dari Odoo.",
    "IDEMPOTENCY_IN_PROGRESS": "Kiriman sebelumnya masih diproses PajakMu. Coba lagi beberapa detik lagi.",
    "NOT_FOUND": "Dokumen tidak ditemukan di PajakMu (mungkin sudah dihapus di sana).",
    "NOT_SUPPORTED": "Fitur ini butuh PajakMu versi terbaru. Minta admin PajakMu memperbarui server.",
    "UNAVAILABLE": "Layanan PajakMu sedang tidak tersedia. Coba lagi nanti.",
}
STATUS_ERRORS = {
    401: "UNAUTHORIZED",
    402: "QUOTA_EXCEEDED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    423: "TENANT_FROZEN",
    429: "RATE_LIMITED",
}

# Data pribadi yang disamarkan di Riwayat Sinkronisasi: kunci yang memuat salah satu kata ini (huruf besar/kecil
# diabaikan; camelCase/snake_case dipisah per kata, jadi alamatPembeli dan no_telepon ikut). NPWP tetap terlihat.
PERSONAL_WORDS = {"nik", "alamat", "email", "telepon", "telp", "phone"}
KEY_WORDS = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


def _personal_words(key):
    return {word.lower() for word in KEY_WORDS.findall(str(key))} & PERSONAL_WORDS


def mask_personal(value):
    """Salinan `value` (dict/list bertingkat) dengan data pribadi disamarkan untuk dicatat: NIK hanya 4 karakter
    terakhir, data pribadi lain ``***``. Nilai kosong dan ya/tidak dibiarkan."""
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            words = _personal_words(key)
            if not words or item in (None, "") or isinstance(item, bool):
                masked[key] = mask_personal(item)
            elif words == {"nik"} and isinstance(item, (str, int)):
                masked[key] = "***" + str(item)[-4:] if len(str(item)) > 4 else "***"
            else:
                masked[key] = "***"
        return masked
    if isinstance(value, list):
        return [mask_personal(item) for item in value]
    return value


def _mask_text(text):
    """Teks jawaban PajakMu (rincian teknis galat): disamarkan bila berupa JSON."""
    try:
        return json.dumps(mask_personal(json.loads(text)), ensure_ascii=False)
    except ValueError:
        return text


class AksaTaxError(Exception):
    """Galat dari PajakMu atau jaringan, dengan pesan yang bisa dibaca
    pengguna (`user_message`) dan rincian teknis untuk log."""

    def __init__(self, user_message, code=None, status=None, details=None, request_id=None, technical=None, data=None):
        super().__init__(user_message)
        self.user_message = user_message
        self.code = code
        self.status = status
        self.details = details or []
        self.request_id = request_id
        self.technical = technical or ""
        # `details` berbentuk objek (bukan daftar galat per field), mis. {"id": …} pada COUNTERPARTY_EXISTS
        self.data = data or {}

    def full_message(self):
        lines = [self.user_message]
        for detail in self.details:
            # Butir pemeriksaan SPT Tahunan berbentuk {label, detail}, galat isian berbentuk {path, message}.
            path = (detail.get("path") or detail.get("label") or "") if isinstance(detail, dict) else ""
            message = (detail.get("message") or detail.get("detail") or "") if isinstance(detail, dict) else str(detail)
            if isinstance(path, list):
                path = ".".join(str(p) for p in path)
            lines.append("• " + (f"{path}: {message}" if path and message else path or message))
        return "\n".join(lines)


def _bagian(body, key, operation):
    """`body[key]` jawaban PajakMu (objek); bila tidak ada, galat yang bisa dibaca pengguna, bukan KeyError."""
    value = body.get(key) if isinstance(body, dict) else None
    if not isinstance(value, dict):
        raise AksaTaxError(f"Jawaban PajakMu untuk {operation.lower()} tidak lengkap (tanpa '{key}'). Coba lagi; bila "
                           "berulang, hubungi pengelola PajakMu.", code="BAD_RESPONSE", technical=str(body)[:2000])
    return value


class AksaTaxClient:
    """Satu klien per koneksi. `logger` (opsional) dipanggil setelah setiap
    permintaan dengan dict ringkas untuk Riwayat Sinkronisasi."""

    def __init__(self, base_url, api_key, logger=None, session=None, timeout=TIMEOUT, npwp=None):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = (api_key or "").strip()
        # NPWP entitas (header X-PajakMu-NPWP): wajib untuk kunci tingkat grup, opsional untuk kunci per entitas.
        self.npwp = re.sub(r"\D", "", npwp or "")
        self.logger = logger
        self.session = session or requests.Session()
        self.timeout = timeout
        # Jawaban terakhir adalah putar ulang PajakMu untuk Idempotency-Key yang sama (header Idempotent-Replayed)
        self.replayed = False

    # ── inti ──────────────────────────────────────────────────────────
    def request(self, method, path, params=None, payload=None, idempotency_key=None, operation="", raw=False,
                files=None, form=None, timeout=None, log_payload=None, log_response=True, retry=RETRY_STATUSES):
        """`files` {bidang: (nama, isi, tipe)} + `form` {bidang: teks} = unggahan multipart; riwayat hanya mencatat nama dan
        ukuran berkasnya, tidak pernah isinya. `log_payload` menggantikan payload di riwayat; `log_response=False` mencatat
        jawaban sukses hanya sebagai ukurannya (isian SPT Tahunan: besar dan berisi angka keuangan). `retry`: status jawaban
        yang dicoba ulang sekali."""
        if not self.base_url or not self.api_key:
            raise AksaTaxError("Koneksi PajakMu belum diatur. Isi alamat dan API key di Coretax › Pengaturan › Koneksi PajakMu.",
                               code="NOT_CONFIGURED")
        url = f"{self.base_url}{API_PREFIX}{path}"
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/pdf, application/json" if raw else "application/json",
                   "User-Agent": "Odoo-Coretax-Integration/1.0"}
        if self.npwp:
            headers["X-PajakMu-NPWP"] = self.npwp
        if payload is not None and files is None:
            headers["Content-Type"] = "application/json"
        logged = payload if files is None else {**(form or {}), **{
            field: {"filename": item[0], "bytes": len(item[1])} for field, item in files.items()}}
        if log_payload is not None:
            logged = log_payload
        if method == "POST":
            if not idempotency_key:
                raise ValueError("POST ke PajakMu wajib memakai Idempotency-Key")
            headers["Idempotency-Key"] = idempotency_key[:255]
        idem = headers.get("Idempotency-Key", "")
        started = time.monotonic()
        response = None
        self.replayed = False
        try:
            response = self._send(method, url, params, payload, headers, files, form, timeout, retry)
        except requests.Timeout as exc:
            error = AksaTaxError("PajakMu tidak menjawab tepat waktu. Periksa koneksi internet server lalu coba lagi.",
                                 code="TIMEOUT", technical=str(exc))
            self._log(method, path, operation, None, started, error=error, payload=logged, idempotency_key=idem)
            raise error from exc
        except requests.RequestException as exc:
            error = AksaTaxError("Tidak bisa terhubung ke PajakMu. Periksa alamat PajakMu dan koneksi internet server.",
                                 code="CONNECTION", technical=str(exc))
            self._log(method, path, operation, None, started, error=error, payload=logged, idempotency_key=idem)
            raise error from exc

        request_id = response.headers.get("X-Request-Id")
        self.replayed = str(response.headers.get("Idempotent-Replayed") or "").lower() == "true"
        if raw and response.status_code < 400:
            content = response.content or b""
            self._log(method, path, operation, response, started, payload=logged,
                      body={"binary": True, "bytes": len(content)}, idempotency_key=idem)
            return content
        body = None
        if response.content:
            try:
                body = response.json()
            except ValueError:
                body = None
        if response.status_code >= 400 or body is None and response.status_code != 204:
            error = self._error_from_response(response, body, request_id)
            self._log(method, path, operation, response, started, error=error, payload=logged, body=body, idempotency_key=idem)
            raise error
        self._log(method, path, operation, response, started, payload=logged,
                  body=body if log_response else {"bytes": len(response.content or b"")}, idempotency_key=idem)
        return body if body is not None else {}

    def _send(self, method, url, params, payload, headers, files=None, form=None, timeout=None, retry=RETRY_STATUSES):
        data = form if files is not None else (json.dumps(payload) if payload is not None else None)
        extra = {"files": files} if files is not None else {}
        response = self.session.request(method, url, params=params, data=data, headers=headers, timeout=timeout or self.timeout, **extra)
        if response.status_code in retry:
            try:
                wait = min(float(response.headers.get("Retry-After") or 1), RETRY_MAX_WAIT)
            except ValueError:
                wait = 1
            time.sleep(wait)
            response = self.session.request(method, url, params=params, data=data, headers=headers, timeout=timeout or self.timeout, **extra)
        return response

    def _error_from_response(self, response, body, request_id):
        err = body.get("error") if isinstance(body, dict) else None
        if not isinstance(err, dict):  # NestJS 404 bawaan: "error" berupa string
            err = None
        code = (err or {}).get("code") or STATUS_ERRORS.get(response.status_code) or (
            "UNAVAILABLE" if response.status_code >= 500 else "HTTP_%s" % response.status_code)
        if response.status_code == 404 and (not err or (
                err.get("code") == "NOT_FOUND" and ROUTE_NOT_FOUND.match(err.get("message") or ""))):
            # Rute belum ada di PajakMu versi lama: amplop NestJS bawaan, atau amplop PajakMu
            # {"error": {"code": "NOT_FOUND", "message": "Cannot POST …"}}. 404 domain tetap NOT_FOUND.
            code = "NOT_SUPPORTED"
        if response.status_code == 403 and err and "paket" in (err.get("message") or "").lower():
            code = "PLAN_FEATURE"
        friendly = FRIENDLY_ERRORS.get(code)
        server_message = (err or {}).get("message") or ""
        if code == "VALIDATION" and server_message:
            friendly = f"{friendly} {server_message}"
        elif not friendly:
            friendly = server_message or f"PajakMu mengembalikan galat HTTP {response.status_code}."
        if code == "RATE_LIMITED" and response.headers.get("Retry-After"):
            friendly += f" (coba lagi dalam {response.headers['Retry-After']} detik)"
        raw_details = (err or {}).get("details")
        return AksaTaxError(friendly, code=code, status=response.status_code,
                            details=raw_details if isinstance(raw_details, list) else [], request_id=request_id,
                            technical=(response.text or "")[:2000],
                            data=raw_details if isinstance(raw_details, dict) else {})

    def _log(self, method, path, operation, response, started, error=None, payload=None, body=None, idempotency_key=""):
        if not self.logger:
            return
        try:
            self.logger({
                "operation": operation or f"{method} {path}",
                "method": method,
                "path": f"{API_PREFIX}{path}",
                "status_code": response.status_code if response is not None else 0,
                "success": error is None,
                "request_id": (response.headers.get("X-Request-Id") if response is not None else "") or "",
                "idempotency_key": idempotency_key or "",
                "duration_ms": int((time.monotonic() - started) * 1000),
                "message": error.full_message() if error else "",
                "technical": _mask_text(error.technical if error else "")[:4000],
                "payload": json.dumps(mask_personal(payload), ensure_ascii=False)[:8000] if payload is not None else "",
                "response": json.dumps(mask_personal(body), ensure_ascii=False, default=str)[:8000]
                if body is not None else "",
            })
        except Exception:  # noqa: BLE001 - log sinkronisasi tidak boleh menggagalkan proses utama
            _logger.exception("Gagal mencatat riwayat PajakMu")

    # ── endpoint ──────────────────────────────────────────────────────
    def list_faktur(self, limit=1, **filters):
        return self.request("GET", "/faktur", params={"limit": limit, **filters}, operation="Daftar faktur")

    def create_faktur(self, payload, idempotency_key):
        return self.request("POST", "/faktur", payload=payload, idempotency_key=idempotency_key,
                            operation="Buat e-Faktur (draft)")

    def update_faktur(self, faktur_id, payload):
        """Ganti penuh isi faktur yang masih Draf/Siap kirim/Ditolak di PajakMu (body sama dengan POST /faktur; status
        kembali DRAFT, total dihitung ulang). PUT idempoten, tanpa Idempotency-Key; status lain → 409 NOT_EDITABLE."""
        return self.request("PUT", f"/faktur/{faktur_id}", payload=payload, operation="Perbarui e-Faktur (draft)")

    def get_faktur(self, faktur_id):
        return self.request("GET", f"/faktur/{faktur_id}", operation="Ambil e-Faktur")

    def find_faktur_by_nomor(self, nomor):
        """e-Faktur PajakMu dengan nomor Faktur Pajak ini (data faktur dari ``GET /faktur``), atau None.
        Dipakai bila id yang tersimpan tidak ada lagi (data dibuat ulang di PajakMu, mis. lewat Tarik dari DJP,
        sehingga id-nya baru). PajakMu lama mengabaikan filter ``nomorFaktur`` dan menjawab daftar biasa, jadi
        hasilnya selalu disaring lagi menurut nomor di sini."""
        digits = re.sub(r"\D", "", nomor or "")
        if not digits:
            return None
        rows = self.request("GET", "/faktur", params={"nomorFaktur": digits, "limit": 100},
                            operation="Cari e-Faktur menurut nomor").get("data") or []
        for row in rows:
            if re.sub(r"\D", "", row.get("nomorFaktur") or "") == digits and row.get("id"):
                return row
        return None

    def refresh_faktur(self, faktur_id):
        """Minta PajakMu memeriksa status faktur ke DJP sekarang (diantrekan; hasilnya lewat event atau GET).
        PajakMu lama menjawab NOT_SUPPORTED. Kunci idempotensi unik tiap panggilan: jawaban kunci yang sama
        diputar ulang 24 jam, padahal yang dibutuhkan pemeriksaan baru."""
        return self.request("POST", f"/faktur/{faktur_id}/segarkan", payload={},
                            idempotency_key=f"odoo-segarkan-{faktur_id}-{uuid.uuid4().hex}",
                            operation="Periksa status e-Faktur ke DJP")

    def send_faktur(self, faktur_id, idempotency_key):
        return self.request("POST", f"/faktur/{faktur_id}/kirim", payload={}, idempotency_key=idempotency_key,
                            operation="Kirim e-Faktur ke DJP")

    def document_status(self, jenis, document_id):
        return self.request("GET", f"/dokumen/{jenis}/{document_id}", operation="Status dokumen")

    def events(self, after=0, types=None, limit=200):
        params = {"after": after, "limit": limit}
        if types:
            params["type"] = ",".join(types)
        return self.request("GET", "/events", params=params, operation="Ambil event")

    def find_counterparties(self, npwp=None, query=None):
        params = {}
        if npwp:
            params["npwp"] = npwp
        if query:
            params["q"] = query
        return self.request("GET", "/lawan-transaksi", params=params, operation="Cari lawan transaksi").get("data", [])

    def create_counterparty(self, payload, idempotency_key):
        """NPWP yang sudah terdaftar → AksaTaxError COUNTERPARTY_EXISTS, `data["id"]` = lawan transaksi yang ada."""
        return self.request("POST", "/lawan-transaksi", payload=payload, idempotency_key=idempotency_key,
                            operation="Daftarkan lawan transaksi")

    def create_bupot_unifikasi(self, payload, idempotency_key):
        return self.request("POST", "/bupot-unifikasi", payload=payload, idempotency_key=idempotency_key,
                            operation="Buat bukti potong (draft)")

    def update_counterparty(self, counterparty_id, payload):
        return self.request("PUT", f"/lawan-transaksi/{counterparty_id}", payload=payload,
                            operation="Perbarui lawan transaksi")

    def cancel_faktur(self, faktur_id, alasan, idempotency_key):
        return self.request("POST", f"/faktur/{faktur_id}/batal", payload={"alasan": alasan},
                            idempotency_key=idempotency_key, operation="Batalkan e-Faktur")

    def faktur_pdf(self, faktur_id):
        return self.request("GET", f"/faktur/{faktur_id}/pdf", operation="Unduh PDF e-Faktur", raw=True)

    def create_retur(self, payload, idempotency_key):
        return self.request("POST", "/nota-retur", payload=payload, idempotency_key=idempotency_key,
                            operation="Buat nota retur (draft)")

    def get_retur(self, retur_id):
        return self.request("GET", f"/nota-retur/{retur_id}", operation="Ambil nota retur")

    def send_retur(self, retur_id, idempotency_key):
        return self.request("POST", f"/nota-retur/{retur_id}/kirim", payload={}, idempotency_key=idempotency_key,
                            operation="Kirim nota retur ke DJP")

    def retur_faktur_masukan(self, query=None):
        """Faktur masukan di PajakMu yang masih bisa diretur (Dikreditkan / Tidak dikreditkan)."""
        params = {"q": query} if query else None
        return self.request("GET", "/nota-retur/faktur-masukan", params=params,
                            operation="Cari faktur masukan untuk retur").get("data", [])

    def retur_faktur_masukan_items(self, faktur_masukan_id):
        """Barang/jasa faktur masukan dari DJP (`items`) dan nilai yang sudah diretur (`sudahDiretur`), indeks sama."""
        return self.request("GET", f"/nota-retur/faktur-masukan/{faktur_masukan_id}/items",
                            operation="Ambil barang/jasa faktur masukan")

    # SPT Tahunan PPh Badan: buat, muat data awal, cek konsep, isian lewat Excel, keputusan data DJP, kirim ke DJP, ID billing, dokumen.
    def list_spt_tahunan(self, tahun=None):
        return self.request("GET", "/spt-tahunan", params={"tahun": tahun} if tahun else {}, operation="Daftar SPT Tahunan")

    def create_spt_tahunan(self, payload, idempotency_key):
        return self.request("POST", "/spt-tahunan", payload=payload, idempotency_key=idempotency_key,
                            operation="Buat SPT Tahunan")

    def get_spt_tahunan(self, spt_id):
        return self.request("GET", f"/spt-tahunan/{spt_id}", operation="Baca SPT Tahunan")

    def load_spt_tahunan(self, spt_id, idempotency_key):
        return self.request("POST", f"/spt-tahunan/{spt_id}/muat", payload={}, idempotency_key=idempotency_key,
                            operation="Muat data awal SPT Tahunan")

    def check_spt_tahunan(self, spt_id, idempotency_key):
        return self.request("POST", f"/spt-tahunan/{spt_id}/cek-konsep", payload={}, idempotency_key=idempotency_key,
                            operation="Cek konsep SPT Tahunan")

    def spt_tahunan_template(self, spt_id):
        return self.request("GET", f"/spt-tahunan/{spt_id}/templat.xlsx", operation="Unduh templat SPT Tahunan", raw=True)

    def spt_tahunan_formulir(self):
        """Definisi form isian SPT Tahunan (sama untuk semua SPT)."""
        operation = "Definisi form SPT Tahunan"
        return _bagian(self.request("GET", "/spt-tahunan/formulir", operation=operation, log_response=False), "formulir",
                       operation)

    def spt_tahunan_isian(self, spt_id):
        operation = "Baca isian SPT Tahunan"
        return _bagian(self.request("GET", f"/spt-tahunan/{spt_id}/isian", operation=operation, log_response=False), "isian",
                       operation)

    def save_spt_tahunan_induk(self, spt_id, versi_spt, nilai):
        """Simpan isian induk (kunci yang berubah saja). Riwayat mencatat nama kuncinya, tidak pernah nilainya."""
        return self.request("PUT", f"/spt-tahunan/{spt_id}/induk", payload={"versiSpt": versi_spt, "nilai": nilai},
                            operation="Simpan isian induk SPT Tahunan", timeout=SPT_ISIAN_TIMEOUT,
                            log_payload={"versiSpt": versi_spt, "kunci": sorted(nilai)}, log_response=False,
                            retry=ISIAN_RETRY_STATUSES)

    def save_spt_tahunan_tabel(self, spt_id, versi_spt, bagian, baris, hapus):
        """Simpan satu tabel lampiran. Riwayat mencatat bagian dan jumlah baris, tidak pernah nilainya."""
        return self.request("PUT", f"/spt-tahunan/{spt_id}/tabel",
                            payload={"versiSpt": versi_spt, "bagian": bagian, "baris": baris, "hapus": hapus},
                            operation="Simpan tabel SPT Tahunan", timeout=SPT_ISIAN_TIMEOUT,
                            log_payload={"versiSpt": versi_spt, "bagian": bagian, "baris": len(baris), "hapus": len(hapus)},
                            log_response=False, retry=ISIAN_RETRY_STATUSES)

    def spt_tahunan_dokumen_pendukung(self, spt_id):
        operation = "Daftar dokumen pendukung SPT Tahunan"
        return _bagian(self.request("GET", f"/spt-tahunan/{spt_id}/dokumen-pendukung", operation=operation), "berkas",
                       operation)

    def upload_spt_tahunan_dokumen(self, spt_id, jns, filename, content, mimetype, idempotency_key):
        return self.request("POST", f"/spt-tahunan/{spt_id}/dokumen-pendukung/{quote(jns, safe='')}", idempotency_key=idempotency_key,
                            files={"file": (filename, content, mimetype)}, operation="Unggah dokumen pendukung SPT Tahunan",
                            timeout=SPT_ISIAN_TIMEOUT, retry=ISIAN_RETRY_STATUSES)

    def delete_spt_tahunan_dokumen(self, spt_id, jns):
        return self.request("DELETE", f"/spt-tahunan/{spt_id}/dokumen-pendukung/{quote(jns, safe='')}",
                            operation="Kosongkan dokumen pendukung SPT Tahunan", timeout=SPT_ISIAN_TIMEOUT,
                            retry=ISIAN_RETRY_STATUSES)

    def import_spt_tahunan(self, spt_id, filename, content, versi_spt, idempotency_key):
        return self.request("POST", f"/spt-tahunan/{spt_id}/impor", idempotency_key=idempotency_key,
                            files={"file": (filename, content, XLSX_MIME)}, form={"versiSpt": str(versi_spt)},
                            operation="Impor isian SPT Tahunan", timeout=IMPORT_TIMEOUT)

    def spt_tahunan_document(self, spt_id, kind):
        """PDF `spt`, `bpe`, atau lembar kode `billing` DJP."""
        return self.request("GET", f"/spt-tahunan/{spt_id}/dokumen/{kind}", operation="Unduh dokumen SPT Tahunan", raw=True)

    def decide_spt_tahunan_base(self, spt_id, choice, idempotency_key):
        """Data DJP berubah: `choice` DJP_TERBARU atau ISIAN_SAYA. Jawabannya `spt` dan `hasil` (isian dibawa/tidak dipakai/bentrok)."""
        return self.request("POST", f"/spt-tahunan/{spt_id}/keputusan-dasar", payload={"pilihan": choice},
                            idempotency_key=idempotency_key, operation="Putuskan sumber data DJP SPT Tahunan",
                            timeout=IMPORT_TIMEOUT)

    def apply_spt_tahunan_backup(self, spt_id, idempotency_key):
        return self.request("POST", f"/spt-tahunan/{spt_id}/terapkan-cadangan", payload={}, idempotency_key=idempotency_key,
                            operation="Pakai lagi isian cadangan SPT Tahunan", timeout=IMPORT_TIMEOUT)

    def send_spt_tahunan(self, spt_id, payload, idempotency_key):
        """Tandatangani dan kirim ke DJP (tidak bisa ditarik kembali). `payload`: penandatanganId, setuju, dan bila perlu
        versiSpt, bayarDenganDeposit, kirimKonsepApaAdanya, lanjutkanMasaBerlaku."""
        return self.request("POST", f"/spt-tahunan/{spt_id}/kirim", payload=payload, idempotency_key=idempotency_key,
                            operation="Kirim SPT Tahunan ke DJP", timeout=SEND_TIMEOUT)

    def check_spt_tahunan_result(self, spt_id, idempotency_key):
        return self.request("POST", f"/spt-tahunan/{spt_id}/cek-hasil", payload={}, idempotency_key=idempotency_key,
                            operation="Cek hasil DJP SPT Tahunan", timeout=IMPORT_TIMEOUT)

    def create_spt_tahunan_billing(self, spt_id, amount, idempotency_key):
        """ID billing PPh Pasal 29 untuk SPT yang menunggu pembayaran (KAP, KJS, masa, dan tahun dari SPT)."""
        return self.request("POST", f"/spt-tahunan/{spt_id}/billing", payload={"jumlah": amount},
                            idempotency_key=idempotency_key, operation="Buat ID billing SPT Tahunan")

    # SPT Masa: ringkasan per masa, buat konsep, segarkan, dan dokumen (PDF). Kirim SPT tidak ada di klien ini.
    def list_spt(self, **params):
        return self.request("GET", "/spt", params=params, operation="Daftar SPT Masa")

    def create_spt(self, jenis, masa, tahun, idempotency_key):
        return self.request("POST", f"/spt/{jenis}/buat", payload={"masa": masa, "tahun": tahun},
                            idempotency_key=idempotency_key, operation="Buat konsep SPT Masa")

    def refresh_spt(self, jenis, spt_id, idempotency_key):
        return self.request("POST", f"/spt/{jenis}/{spt_id}/segarkan", payload={}, idempotency_key=idempotency_key,
                            operation="Segarkan SPT Masa")

    def spt_document(self, jenis, spt_id, kind):
        """PDF `bpe` atau `spt` dari tautan DJP."""
        return self.request("GET", f"/spt/{jenis}/{spt_id}/dokumen/{kind}", operation="Unduh dokumen SPT Masa", raw=True)

    # Faktur Masukan: daftar hasil tarikan DJP yang tersimpan di PajakMu dan keputusan pengkreditan (diantrekan ke DJP).
    def list_faktur_masukan(self, limit=100, **filters):
        return self.request("GET", "/faktur-masukan", params={"limit": limit, **filters}, operation="Daftar faktur masukan")

    def credit_faktur_masukan(self, ids, masa, tahun, idempotency_key):
        return self.request("POST", "/faktur-masukan/kredit", payload={"ids": ids, "masaKredit": masa, "tahunKredit": tahun},
                            idempotency_key=idempotency_key, operation="Kreditkan faktur masukan")

    def uncredit_faktur_masukan(self, ids, alasan, idempotency_key):
        return self.request("POST", "/faktur-masukan/tidak-dikreditkan", payload={"ids": ids, "alasan": alasan},
                            idempotency_key=idempotency_key, operation="Tandai faktur masukan tidak dikreditkan")

    def invalid_faktur_masukan(self, ids, alasan, keterangan, idempotency_key):
        return self.request("POST", "/faktur-masukan/tidak-valid",
                            payload={"ids": ids, "alasan": alasan, "keterangan": keterangan},
                            idempotency_key=idempotency_key, operation="Tandai faktur masukan tidak valid")

    # Dokumen Lain (dipersamakan faktur pajak). PajakMu lama menjawab 404 NOT_FOUND untuk semua rute ini.
    def list_dokumen_lain(self, limit=25, **filters):
        return self.request("GET", "/dokumen-lain", params={"limit": limit, **filters}, operation="Daftar dokumen lain")

    def create_dokumen_lain(self, payload, idempotency_key):
        return self.request("POST", "/dokumen-lain", payload=payload, idempotency_key=idempotency_key,
                            operation="Buat dokumen lain (draft)")

    def update_dokumen_lain(self, dokumen_id, payload):
        """Ganti penuh draf (PUT idempoten, tanpa Idempotency-Key)."""
        return self.request("PUT", f"/dokumen-lain/{dokumen_id}", payload=payload, operation="Ubah dokumen lain")

    def get_dokumen_lain(self, dokumen_id):
        return self.request("GET", f"/dokumen-lain/{dokumen_id}", operation="Ambil dokumen lain")

    def delete_dokumen_lain(self, dokumen_id):
        return self.request("DELETE", f"/dokumen-lain/{dokumen_id}", operation="Hapus draf dokumen lain")

    def send_dokumen_lain(self, dokumen_id, idempotency_key, lanjutkan_masa_berlaku=False):
        payload = {"lanjutkanMasaBerlaku": True} if lanjutkan_masa_berlaku else {}
        return self.request("POST", f"/dokumen-lain/{dokumen_id}/kirim", payload=payload,
                            idempotency_key=idempotency_key, operation="Kirim dokumen lain ke DJP")

    def refresh_dokumen_lain(self, dokumen_id):
        """Periksa status ke DJP sekarang (sinkron) dan ambil dokumen terbaru. Kunci idempotensi unik tiap panggilan:
        jawaban kunci yang sama diputar ulang 24 jam, padahal yang dibutuhkan pemeriksaan baru."""
        return self.request("POST", f"/dokumen-lain/{dokumen_id}/segarkan", payload={},
                            idempotency_key=f"odoo-segarkan-dl-{dokumen_id}-{uuid.uuid4().hex}",
                            operation="Periksa status dokumen lain ke DJP")

    def dokumen_lain_pdf(self, dokumen_id):
        return self.request("GET", f"/dokumen-lain/{dokumen_id}/pdf", operation="Unduh PDF dokumen lain", raw=True)

    def credit_dokumen_lain(self, dokumen_id, payload, idempotency_key):
        """Keputusan pengkreditan dokumen lain masukan (diantrekan ke DJP); jawabannya `publicDokumenLain`."""
        return self.request("POST", f"/dokumen-lain/{dokumen_id}/kredit", payload=payload,
                            idempotency_key=idempotency_key, operation="Kreditkan dokumen lain")

    def cancel_dokumen_lain(self, dokumen_id, alasan, idempotency_key):
        return self.request("POST", f"/dokumen-lain/{dokumen_id}/batal", payload={"alasan": alasan},
                            idempotency_key=idempotency_key, operation="Batalkan dokumen lain")

    def cancel_retur(self, retur_id, alasan, idempotency_key):
        return self.request("POST", f"/nota-retur/{retur_id}/batal", payload={"alasan": alasan},
                            idempotency_key=idempotency_key, operation="Batalkan nota retur")
