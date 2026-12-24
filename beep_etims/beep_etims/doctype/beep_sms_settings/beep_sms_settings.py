# Beep SMS settings (one per site). The key is a Password field (encrypted, never sent to the browser).
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import frappe
from frappe.model.document import Document

from beep_etims.beep_core import sms as beep_sms


class BeepSMSSettings(Document):
    def validate(self):
        if self.api_key and not set(str(self.api_key)) <= {'*'}:
            k = str(self.api_key).strip()
            if not beep_sms.KEY_RE.match(k):
                frappe.throw('This does not look like a Beep SMS API key.')
            self.api_key = k
            self.api_key_hint = '…' + k[-4:]
        if self.sender_id and not beep_sms.SENDER_RE.match(self.sender_id):
            frappe.throw('A sender ID is 2 to 11 letters, digits or spaces.')
        before = self.get_doc_before_save()
        if (self.route_erp_sms or (before and before.route_erp_sms)) and self.has_value_changed('route_erp_sms') | self.has_value_changed('api_key_hint') \
                and 'System Manager' not in frappe.get_roles():
            # all of the site's SMS go this way, sign-in codes too: whose gateway that is, only a System Manager decides
            frappe.throw("Only a System Manager can send ERPNext's own SMS through Beep SMS, or change the key while they go there.", frappe.PermissionError)
        if self.route_erp_sms:
            # ERPNext only calls its SMS gateway when SMS Settings has an address: point it at Beep SMS.
            frappe.db.set_single_value('SMS Settings', 'sms_gateway_url', beep_sms.BASE_URL + '/send')
