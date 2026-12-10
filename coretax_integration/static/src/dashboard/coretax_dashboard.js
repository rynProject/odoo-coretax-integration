/** @odoo-module **/
import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { formatCurrency } from "@web/core/currency";
import { deserializeDate, deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

// Ringkasan Coretax: layar kerja harian. Pertanyaan utamanya "apa yang harus saya kerjakan sekarang?",
// jadi daftar tindakan berurutan (bermasalah dulu, lalu yang menunggu, lalu data master) menjadi pusat halaman;
// alur e-Faktur, masa pajak berjalan, dan modul lain mendukungnya.
const STATE_TONE = {
    approved: "success",
    rejected: "danger",
    error: "danger",
    submitted: "info",
    processing: "info",
    draft: "warning",
    pending_approval: "warning",
    validated: "warning",
    cancel_requested: "muted",
    cancelled: "muted",
    replaced: "muted",
};

// Kata kerja tombol per modul dan angka (kunci dari _dashboard_features); tanpa padanan memakai "Buka daftar".
const FEATURE_VERBS = {
    dokumen_lain: { draft: "Buka draft", rejected: "Tinjau" },
    retur: { todo: "Kirim retur", attention: "Tinjau" },
    bupot: { todo: "Kirim bukti potong", rejected: "Tinjau" },
    faktur_masukan: { todo: "Putuskan kredit", failed: "Tinjau" },
    spt: { todo: "Buat SPT", failed: "Tinjau" },
    spt_tahunan: { todo: "Isi SPT", failed: "Tinjau" },
};

export class CoretaxDashboard extends Component {
    static template = "coretax_integration.Dashboard";
    // Owl 3 mengabaikan `static props` dan menolaknya; skema props lewat useProps.
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        // busy: "" / "sync" (ambil status) / "match" (cocokkan lawan transaksi); selama ada, tombol yang memanggil server nonaktif.
        this.state = proxy({ data: null, error: "", loading: true, busy: "" });
        // Tidak ditunggu: halaman tampil dengan keadaan memuat, lalu terisi atau menampilkan galat.
        onWillStart(() => {
            this.load();
        });
    }

    async load() {
        this.state.loading = true;
        this.state.error = "";
        try {
            this.state.data = await this.orm.call("coretax.faktur", "get_dashboard_data", []);
        } catch (error) {
            this.state.error = (error && error.data && error.data.message) || (error && error.message) || String(error);
        } finally {
            this.state.loading = false;
        }
    }

    get d() {
        return this.state.data;
    }

    get connected() {
        return Boolean(this.d.connection && this.d.connection.state === "ok");
    }

    /** ok / error / draft (belum diuji) / none (belum diatur): warna titik status koneksi di kepala. */
    get connectionTone() {
        const c = this.d.connection;
        if (!c) {
            return "none";
        }
        return c.state === "ok" ? "ok" : c.state === "error" ? "error" : "draft";
    }

    // ── persiapan ──────────────────────────────────────────────────────
    /** Persiapan tampil sampai koneksi terhubung dan e-Faktur pertama ada. */
    get showSetup() {
        return !this.connected || !this.d.recent.length;
    }

    get setupSteps() {
        const c = this.d.connection;
        return [
            { done: Boolean(c && c.has_api_key), title: "Isi API key PajakMu",
              sub: "Salin dari PajakMu › Integrasi, tempel di Pengaturan › Koneksi PajakMu." },
            { done: this.connected, title: "Uji koneksi", sub: "Klik Uji koneksi sampai statusnya Terhubung." },
            { done: this.d.counts.partners_unmatched === 0, title: "Cocokkan lawan transaksi",
              sub: "Pelanggan dan vendor ber-NPWP/NIK ditautkan ke Lawan Transaksi PajakMu." },
            { done: this.d.recent.length > 0, title: "Kirim e-Faktur pertama",
              sub: "Pilih faktur ber-PPN di e-Faktur › Siap dikirim." },
        ];
    }

    get setupDone() {
        return this.setupSteps.filter((s) => s.done).length;
    }

    /** Indeks langkah pertama yang belum selesai; langkah itu ditandai sebagai langkah berikutnya. */
    get setupNext() {
        return this.setupSteps.findIndex((s) => !s.done);
    }

    // ── yang perlu dikerjakan ──────────────────────────────────────────
    /**
     * Daftar tindakan berurutan: bermasalah (ditolak/gagal), menunggu pengguna, lalu data master. Hanya baris
     * yang angkanya lebih dari nol. Tombol baris pertama menjadi satu-satunya tombol utama di halaman.
     */
    get actionGroups() {
        const c = this.d.counts;
        const problem = [];
        const waiting = [];
        const data = [];
        if (c.attention) {
            const parts = [];
            if (c.rejected) {
                parts.push(`${c.rejected} ditolak DJP`);
            }
            if (c.failed) {
                parts.push(`${c.failed} gagal dikirim`);
            }
            problem.push({ key: "efaktur_attention", count: c.attention, title: "e-Faktur ditolak atau gagal",
                           detail: parts.join(", "), verb: "Tinjau", run: () => this.openFaktur("attention") });
        }
        if (c.ready) {
            waiting.push({ key: "efaktur_ready", count: c.ready, title: "Faktur siap dikirim",
                           detail: "Faktur ber-PPN di Odoo yang belum punya e-Faktur",
                           verb: this.connected ? "Pilih dan kirim" : "Lihat faktur", run: () => this.openReady() });
        }
        if (c.draft) {
            waiting.push({ key: "efaktur_draft", count: c.draft, title: "e-Faktur draft di PajakMu",
                           detail: "Sudah ada di PajakMu, belum dikirim ke DJP", verb: "Buka draft",
                           run: () => this.openFaktur("draft") });
        }
        for (const f of this.d.features || []) {
            if (f.key === "partners") {
                continue; // dicakup baris "Lawan transaksi belum dicocokkan" di bawah
            }
            for (const stat of f.stats) {
                if (!stat.count || !["danger", "warning"].includes(stat.tone)) {
                    continue;
                }
                const row = { key: `${f.key}_${stat.key}`, count: stat.count, title: `${f.title}: ${stat.label.toLowerCase()}`,
                              detail: "", verb: (FEATURE_VERBS[f.key] || {})[stat.key] || "Buka daftar",
                              run: () => this.openFeature(stat) };
                (stat.tone === "danger" ? problem : waiting).push(row);
            }
        }
        if (c.partners_unmatched) {
            data.push({ key: "partners_unmatched", count: c.partners_unmatched, title: "Lawan transaksi belum dicocokkan",
                        detail: "Pelanggan dan vendor yang belum tertaut ke Lawan Transaksi PajakMu",
                        verb: this.connected ? "Cocokkan" : "Lihat kontak",
                        busy: "match", busyVerb: "Mencocokkan…",
                        run: () => (this.connected ? this.matchAll() : this.openPartners()) });
        }
        for (const r of this.readiness) {
            if (r.count) {
                data.push({ key: r.kind, count: r.count, title: r.label, detail: r.hint, verb: r.verb,
                            run: () => this.openReadiness(r.kind) });
            }
        }
        const groups = [
            { key: "problem", title: "Ditolak atau gagal", tone: "danger", rows: problem },
            { key: "waiting", title: "Menunggu Anda", tone: "default", rows: waiting },
            { key: "data", title: "Data master", tone: "default", rows: data },
        ].filter((g) => g.rows.length);
        // Saat koneksi belum diatur, tombol utama halaman adalah "Atur koneksi PajakMu" di Persiapan.
        if (groups.length && !(this.showSetup && !this.connected && this.d.is_manager)) {
            groups[0].rows[0].primary = true;
        }
        return groups;
    }

    get readiness() {
        const c = this.d.counts;
        return [
            { kind: "partners_no_id", count: c.partners_no_id, label: "Pelanggan tanpa NPWP/NIK",
              hint: "Dipakai di faktur yang siap dikirim", verb: "Lengkapi identitas" },
            { kind: "products_generic", count: c.products_generic, label: "Produk berkode umum 000000",
              hint: "Kode barang/jasa Coretax belum dipilih", verb: "Pilih kode barang" },
            { kind: "uoms_no_code", count: c.uoms_no_code, label: "Satuan tanpa kode Coretax",
              hint: "Dipakai produk yang dijual", verb: "Isi kode satuan" },
        ];
    }

    // ── alur e-Faktur ──────────────────────────────────────────────────
    /** Tahap e-Faktur sesuai urutan sebenarnya, dari faktur Odoo sampai disetujui DJP. */
    get flow() {
        const c = this.d.counts;
        return [
            { key: "ready", value: c.ready, label: "Siap dikirim", hint: "Faktur ber-PPN tanpa e-Faktur",
              open: () => this.openReady() },
            { key: "draft", value: c.draft, label: "Draft di PajakMu", hint: "Belum dikirim ke DJP",
              open: () => this.openFaktur("draft") },
            { key: "in_progress", value: c.in_progress, label: "Diproses DJP", hint: "Menunggu jawaban DJP",
              open: () => this.openFaktur("in_progress") },
            { key: "approved", value: c.approved_month, label: "Disetujui bulan ini", hint: "Nomor Faktur Pajak terbit",
              open: () => this.openFaktur("approved") },
        ];
    }

    // ── masa pajak ─────────────────────────────────────────────────────
    get monthLabel() {
        return deserializeDate(this.d.month.start).toFormat("LLLL yyyy");
    }

    get monthTotal() {
        return this.d.month.by_state.reduce((sum, row) => sum + row.count, 0);
    }

    /** Potongan bar komposisi status masa pajak berjalan (lebar dalam persen). */
    get monthBar() {
        const total = this.monthTotal;
        return this.d.month.by_state.map((row) => ({ ...row, tone: this.tone(row.state), width: (row.count / total) * 100 }));
    }

    tone(state) {
        return STATE_TONE[state] || "warning";
    }

    /** Nilai PajakMu selalu Rupiah; simbol ditambahkan bila mata uang IDR tidak aktif di Odoo (formatter tanpa simbol). */
    money(amount) {
        const text = formatCurrency(amount || 0, this.d.currency_id, { digits: [16, 0] });
        return /Rp|IDR/.test(text) ? text : `Rp ${text}`;
    }

    /** Modul tanpa satu pun data dan tanpa angka: diringkas menjadi satu baris "Belum ada data". */
    isEmptyFeature(f) {
        return !f.total && f.stats.every((stat) => !stat.count);
    }

    when(value) {
        return value ? formatDateTime(deserializeDateTime(value)) : "-";
    }

    /** "5 menit yang lalu" mengikuti bahasa pengguna. */
    ago(value) {
        return value ? deserializeDateTime(value).toRelative() : "-";
    }

    // ── navigasi ───────────────────────────────────────────────────────
    open(xmlid, context = {}) {
        return this.action.doAction(xmlid, { additionalContext: context });
    }

    openReady() {
        return this.open("coretax_integration.action_coretax_invoice_ready");
    }

    openFaktur(filter) {
        return this.open("coretax_integration.action_coretax_faktur", filter ? { [`search_default_${filter}`]: 1 } : {});
    }

    /** Angka atau tautan modul: buka daftarnya (atau wizardnya) dengan saringan yang sama dengan angkanya. */
    openFeature(item) {
        return this.open(item.xmlid, item.context || {});
    }

    openFakturRecord(id) {
        return this.action.doAction({
            type: "ir.actions.act_window", res_model: "coretax.faktur", res_id: id, views: [[false, "form"]],
        });
    }

    openPartners() {
        return this.open("coretax_integration.action_coretax_partner");
    }

    /** Daftar kesiapan data (produk berkode umum, satuan tanpa kode, pelanggan tanpa NPWP/NIK). */
    async openReadiness(kind) {
        const action = await this.orm.call("coretax.faktur", "action_readiness", [kind]);
        return this.action.doAction(action);
    }

    openConnection() {
        return this.action.doAction("coretax_integration.action_coretax_connection_open");
    }

    async matchAll() {
        if (this.state.busy) {
            return;
        }
        this.state.busy = "match";
        try {
            const result = await this.orm.call("res.partner", "action_coretax_match_all", [[]]);
            await this.load();
            if (result) {
                await this.action.doAction({ ...result, params: { ...result.params, next: undefined } });
            }
        } finally {
            this.state.busy = "";
        }
    }

    async syncNow() {
        const c = this.d.connection;
        if (!c || this.state.busy) {
            return;
        }
        this.state.busy = "sync";
        try {
            const result = await this.orm.call("coretax.connection", "action_sync_now", [[c.id]]);
            await this.load();
            if (result) {
                await this.action.doAction({ ...result, params: { ...result.params, next: undefined } });
            }
        } finally {
            this.state.busy = "";
        }
    }
}

registry.category("actions").add("coretax_dashboard", CoretaxDashboard);
