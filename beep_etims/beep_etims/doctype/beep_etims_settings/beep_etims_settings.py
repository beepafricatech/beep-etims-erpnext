# Beep Tax settings, one per company. Only System Managers and Accounts Managers can read or change them; the API
# key and the webhook secret are Password fields (encrypted with the site's key, never sent to the browser).
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import secrets
import time

import frappe
from frappe.model.document import Document

from beep_etims.beep_core import client as api_client, sale_builder, strings


def _is_new_secret(v):
    return bool(v) and not set(str(v)) <= {'*'}


class BeepeTIMSSettings(Document):
    def before_insert(self):
        self.webhook_token = secrets.token_urlsafe(32)

    def validate(self):
        if _is_new_secret(self.api_key):
            k = str(self.api_key).strip()
            if not api_client.valid_key(k):
                frappe.throw(strings.t('set.key_invalid'))
            self.api_key = k
            self.api_key_hint = api_client.masked(k)
            self.key_mode = api_client.mode(k)
            self.beep_account = ''
            self.webhook_url = ''
            self.flags.new_key = True
        if self.item_class and not sale_builder.item_class(self.item_class):
            frappe.throw('A KRA item class has 8 digits (10-digit codes also work).')
        if self.branch and not (len(self.branch) == 2 and self.branch.isdigit()):
            frappe.throw('A KRA branch is two digits, e.g. 00.')
        if not self.webhook_token:
            self.webhook_token = secrets.token_urlsafe(32)

    def on_update(self):
        if self.flags.new_key:  # what waited for the key is sent now
            from beep_etims import platform as pf
            pf.store().key_changed(self.company, int(time.time()))
            frappe.enqueue('beep_etims.tasks.send_queue', queue='short', enqueue_after_commit=True)
