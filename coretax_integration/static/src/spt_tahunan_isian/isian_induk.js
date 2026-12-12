/** @odoo-module **/
import { Component } from "@odoo/owl";

import { IsianField } from "./isian_field";
import { opsiPilihan } from "./isian_lampiran";

// Tab Induk: bagian B–H berurutan (butir: nomor, uraian, petunjuk, rumus, lalu isiannya), lalu kelompok "Isian lain".
export class IsianInduk extends Component {
    static template = "coretax_integration.IsianInduk";
    static components = { IsianField };
    static props = ["*"];

    nilai(kunci) {
        const lokal = this.props.lokal;
        return kunci in lokal ? lokal[kunci] : this.props.induk[kunci];
    }

    pilihan(def) {
        return opsiPilihan(def, this.props.formulir.pilihan);
    }

    idKolom(kunci) {
        return "o_isi_" + kunci.replace(/[^A-Za-z0-9_-]/g, "_");
    }
}
