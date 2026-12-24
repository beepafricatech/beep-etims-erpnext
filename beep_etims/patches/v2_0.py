# The change to Beep Tax: payment types Beep Tax names differently, and what belonged to the previous service's account.
# The saved key stays (encrypted) so the settings can say that a new one is needed; the queue brings its own rows up to
# date when it first runs (beep_core/upgrade.py).
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import frappe


def execute():
    for old, new in (('bank_check', 'cheque'), ('cash_credit', 'credit')):
        frappe.db.set_value('Beep eTIMS Settings', {'payment_type': old}, 'payment_type', new, update_modified=False)
    for name in frappe.get_all('Beep eTIMS Settings', pluck='name'):
        frappe.db.set_value('Beep eTIMS Settings', name, {'webhook_url': '', 'beep_account': '', 'status_text': ''}, update_modified=False)
