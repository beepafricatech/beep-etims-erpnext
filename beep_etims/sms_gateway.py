# ERPNext's own SMS through Beep SMS. Frappe sends every SMS (SMS Center, notifications with channel SMS, ...) through
# frappe.core.doctype.sms_settings.sms_settings.send_via_gateway, looked up at call time. When "Send ERPNext's own SMS
# through Beep SMS" is on, install() (hooks: before_request, before_job) puts send_via_gateway below in its place:
# each number is normalised (2547.../2541...), the text is sent as plain text with the approved sender ID, and only
# numbers Beep SMS accepted count as sent. Off: Frappe's own gateway call, unchanged.
#
# Why not configuration only (SMS Settings with Beep's address and parameters)? It works for simple use, but: the key
# would be kept in plain text in the SMS Parameter table; local numbers (07...) are sent without the country code;
# Beep SMS answers a refusal (wrong key, sender ID) with HTTP 200, which Frappe counts as sent; Unicode text is not
# flagged. docs/ERP-SMS.md shows that set-up and the test that proves these limits.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import frappe

_ORIGINAL = {}


def install():
    try:
        from frappe.core.doctype.sms_settings import sms_settings as mod
    except ImportError:  # pragma: no cover
        return
    if getattr(mod.send_via_gateway, '_beep', False):
        return
    _ORIGINAL['send_via_gateway'] = mod.send_via_gateway
    mod.send_via_gateway = send_via_gateway


def enabled():
    try:
        return bool(frappe.db.get_single_value('Beep SMS Settings', 'route_erp_sms'))
    except Exception:  # noqa: BLE001 - not installed yet
        return False


def send_via_gateway(arg):
    if not enabled():
        return _ORIGINAL['send_via_gateway'](arg)
    from beep_etims import platform as pf
    from frappe.core.doctype.sms_settings.sms_settings import create_sms_log
    c = pf.sms_client()
    if c is None:
        frappe.throw('Beep SMS is not set up: add the API key and sender ID in Beep SMS Settings.')
    message = frappe.safe_decode(arg.get('message'))
    sent, failed = [], []
    for number in arg.get('receiver_list') or []:
        r = c.send(number, message)
        (sent if r.kind == 'sent' else failed).append(number)
    if sent:
        create_sms_log({'message': arg.get('message') if isinstance(arg.get('message'), bytes) else message.encode(),
                        'receiver_list': arg.get('receiver_list')}, sent)
        if arg.get('success_msg'):
            frappe.msgprint('SMS sent to %d of %d numbers.' % (len(sent), len(sent) + len(failed)))
    elif failed:
        frappe.msgprint('Beep SMS did not send the SMS (%d numbers).' % len(failed))
    return sent


send_via_gateway._beep = True
