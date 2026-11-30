# The KRA eTIMS block for print formats: {{ beep_etims_block(doc) }} (a Jinja method, see hooks.py). Built by
# beep_core/view.py, which escapes every value; the QR code is drawn here (pyqrcode, shipped with Frappe) from the
# checked KRA link only (receipt.safe_url).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import json

import frappe
from markupsafe import Markup

from beep_etims import platform as pf
from beep_etims.beep_core import keys, receipt as rcpt, view


def _qr(url):
    try:
        import pyqrcode
        return 'data:image/png;base64,' + pyqrcode.create(url, error='M').png_as_base64_str(scale=4)
    except Exception:  # noqa: BLE001 - without the picture the link is still printed
        return ''


def job_of(doc):
    if not doc or doc.get('doctype') != 'Sales Invoice' or not frappe.db.exists('DocType', 'Beep eTIMS Job'):
        return None
    k = keys.credit(pf.PLATFORM, doc.company, doc.name) if doc.get('is_return') else keys.sale(pf.PLATFORM, doc.company, doc.name)
    return pf.store().by_key(k)


def beep_etims_block(doc, lang=None, staff=False):
    j = job_of(doc)
    if not j:
        return ''
    qr = ''
    if j['status'] == 'signed':
        try:
            rc = json.loads(j['receipt'] or '{}')
        except ValueError:
            rc = {}
        url = rcpt.safe_url(str(rc.get('qr_url') or '')) if isinstance(rc, dict) else ''
        if url:
            qr = _qr(url)
    html = '<style>%s</style>' % view.CSS + view.block(j, lang or frappe.local.lang or 'en', qr, admin=bool(staff))
    return Markup(html)  # every value inside is escaped by view.py
