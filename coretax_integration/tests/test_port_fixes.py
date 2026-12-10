import importlib.util

from odoo.modules.module import get_module_resource
from odoo.tests import TransactionCase, tagged

CRONS = ("coretax_integration.ir_cron_coretax_sync", "coretax_integration.ir_cron_coretax_pdf")
QUEUE_CRONS = ("coretax_integration.ir_cron_coretax_send", "coretax_integration.ir_cron_coretax_dokumen_lain_send")


@tagged("post_install", "-at_install")
class TestPortFixes(TransactionCase):
    """Odoo 16: cron tanpa numbercall hanya berjalan sekali, kanban memakai kanban-box, chatter berupa div.oe_chatter."""

    def test_crons_have_no_call_limit(self):
        for xmlid in CRONS + QUEUE_CRONS:
            cron = self.env.ref(xmlid)
            self.assertEqual(cron.numbercall, -1, xmlid)
            self.assertTrue(cron.active, xmlid)

    def test_migration_repairs_installed_crons(self):
        path = get_module_resource("coretax_integration", "migrations", "16.0.1.12.0", "post-migration.py")
        spec = importlib.util.spec_from_file_location("coretax_mig_12", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        crons = [self.env.ref(xmlid) for xmlid in CRONS]
        crons[0].write({"numbercall": 1, "active": False})
        crons[1].write({"numbercall": -1, "active": False})  # dimatikan sengaja oleh admin: dibiarkan
        module.migrate(self.env.cr, "16.0.1.7.3")
        crons[0].invalidate_recordset()
        crons[1].invalidate_recordset()
        self.assertEqual((crons[0].numbercall, crons[0].active), (-1, True))
        self.assertEqual((crons[1].numbercall, crons[1].active), (-1, False))

    def test_faktur_kanban_uses_kanban_box(self):
        arch = self.env.ref("coretax_integration.view_coretax_faktur_kanban").arch_db
        self.assertIn('t-name="kanban-box"', arch)
        self.assertNotIn('t-name="card"', arch)

    def test_dokumen_lain_form_has_chatter_div(self):
        arch = self.env.ref("coretax_integration.view_coretax_dokumen_lain_form").arch_db
        self.assertIn("oe_chatter", arch)
        self.assertNotIn("<chatter", arch)

    def test_dashboard_template_is_owl(self):
        """Odoo 16 hanya memuat templat Owl yang bertanda owl="1"; tanpanya layar Ringkasan galat "Missing template"."""
        path = get_module_resource("coretax_integration", "static", "src", "dashboard", "coretax_dashboard.xml")
        with open(path, encoding="utf-8") as handle:
            self.assertIn('t-name="coretax_integration.Dashboard" owl="1"', handle.read())
