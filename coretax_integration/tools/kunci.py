"""Kunci idempotensi yang dibentuk dari isi tindakan dan keadaan data sebelum tindakan.

Percobaan ulang (mis. sesudah waktu tunggu habis) menghasilkan kunci yang sama, jadi PajakMu tidak memprosesnya dua
kali; keputusan baru sesudah keadaannya berubah menghasilkan kunci baru."""
import hashlib
import json


def ringkas(*parts):
    """Ringkasan sha256 (32 heksa) dari bagian-bagian kunci; bytes dipakai apa adanya, nilai lain sebagai JSON urut."""
    digest = hashlib.sha256()
    for part in parts:
        if not isinstance(part, bytes):
            part = json.dumps(part, sort_keys=True, default=str, ensure_ascii=False).encode()
        digest.update(hashlib.sha256(part).digest())
    return digest.hexdigest()[:32]


def db_uuid(env):
    return env["ir.config_parameter"].sudo().get_param("database.uuid", "odoo")
