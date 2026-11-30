# The eTIMS queue (and invoice SMS). Rows are written by the app only (in_create; every field read-only), through the
# shared core's JobStore (beep_etims/platform.py). The body sent to Beep is visible to System Managers only.
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

from frappe.model.document import Document


class BeepeTIMSJob(Document):
    pass
