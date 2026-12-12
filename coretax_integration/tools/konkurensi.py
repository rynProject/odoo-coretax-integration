"""Galat konkurensi database yang diulang Odoo untuk seluruh permintaan atau job (seperti
odoo.sql_db PG_CONCURRENCY_EXCEPTIONS_TO_RETRY). Tidak boleh ditelan per dokumen: kunci idempotensi yang sama membuat
PajakMu memutar ulang jawabannya saat diulang, jadi dokumen yang sudah sampai tetap tertaut dan tidak ganda."""
from psycopg2 import errors

DB_CONCURRENCY_ERRORS = (errors.SerializationFailure, errors.DeadlockDetected, errors.LockNotAvailable)
