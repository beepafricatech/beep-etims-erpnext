# Sales Invoice and Payment Entry events: submitted -> queued for Beep Tax (in the submit's transaction, so a failed
# submit leaves nothing) and sent by a background job after the commit (and every minute by the scheduler); a signed
# (or possibly signed) invoice cannot be cancelled: a return (credit note) corrects it. An amended invoice
# (INV-0001-1) is a new document with its own key and reference. ERPNext gives the number of a deleted invoice to the
# next one: when the deleted one left nothing at Beep Tax, the new one takes its place in the queue.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import time

import frappe

from beep_etims import platform as pf
from beep_etims.beep_core import connector, erp_invoice, keys, money, sms as beep_sms, strings
from beep_etims.beep_core.errors import BuildError


def _kick():
    frappe.enqueue('beep_etims.tasks.send_queue', queue='short', enqueue_after_commit=True, job_id='beep_etims_send', deduplicate=True)


def queue_invoice(doc, now=None):
    cfg = pf.settings_for(doc.company)
    if not cfg or not cfg.enabled:
        return None
    if doc.get('is_opening') == 'Yes':
        return _not_sent(doc, strings.t('erp.opening'))
    now = int(now or time.time())
    st = pf.store()
    settings = pf.core_settings(cfg)
    shop, key = doc.company, pf.store_key(doc.company)
    prefix = cfg.reference_prefix or ''
    try:
        body = (erp_invoice.credit_refund if doc.is_return else erp_invoice.sale_order)(pf.describe(doc, cfg, now), settings, prefix)
        err = None
    except BuildError as e:
        if e.key == 'erp.zero':
            return _not_sent(doc, str(e))
        body, err = None, e
    if not doc.is_return:
        if body is None:
            r = connector.failed(st, pf.PLATFORM, shop, key, 'sale', doc.name, doc.name, keys.reference(prefix, doc.name), doc.name, str(err), now)
        else:
            r = connector.sale(st, pf.PLATFORM, shop, key, body, settings, now)
    else:
        against = doc.return_against or ''
        sale_job = pf.job_of(doc.company, against, False) if against else None
        ref = keys.reference(prefix, doc.name)
        if body is None or not sale_job:
            r = connector.failed(st, pf.PLATFORM, shop, key, 'credit', doc.name, against, ref, doc.name,
                                 str(err) if body is None else strings.t('erp.no_sale' if against else 'erp.no_original'), now)
        else:
            r = connector.credit(st, pf.PLATFORM, shop, key, against, doc.name, body, now, sale_job['idem_key'])
    job = pf.job_of(doc.company, doc.name, doc.is_return) or {}  # what the queue says, also when this document was already there
    status = pf.STATUS.get(job.get('status'), 'Pending')
    doc.db_set({'beep_etims_status': status, 'beep_etims_error': job.get('error', '') if status == 'Needs attention' else ''}, update_modified=False)
    if r == 'queued':
        _kick()
    return r


def _not_sent(doc, why):
    doc.add_comment('Info', 'Beep Tax: ' + why)


def keep_receipt(doc, method=None):
    """What Beep Tax and KRA answered is written by this app only (straight to the database): saving an invoice, by
    form or by API, leaves it as it was. Frappe's read_only binds the form alone."""
    fields = ('beep_etims_status', 'beep_kra_invoice_no', 'beep_etims_test', 'beep_etims_error')
    was = {} if doc.is_new() else frappe.db.get_value('Sales Invoice', doc.name, fields, as_dict=True) or {}
    for f in fields:
        doc.set(f, was.get(f) or (0 if f == 'beep_etims_test' else ''))


def sales_invoice_submitted(doc, method=None):
    queue_invoice(doc)
    queue_sms(doc, 'submitted')
    if doc.is_pos and float(doc.outstanding_amount or 0) <= 0 and not doc.is_return:
        queue_sms(doc, 'paid')


def sales_invoice_before_cancel(doc, method=None):
    if not frappe.db.exists('Beep eTIMS Settings', {'company': doc.company}):
        return
    job = pf.job_of(doc.company, doc.name, doc.is_return)
    if job and not (job['status'] == 'failed' and not job['sale_id']):
        frappe.throw(strings.t('erp.no_cancel'), title='KRA eTIMS')


def payment_entry_submitted(doc, method=None):
    for ref in doc.get('references') or []:
        if ref.reference_doctype == 'Sales Invoice' and ref.reference_name:
            inv = frappe.get_doc('Sales Invoice', ref.reference_name)
            if float(inv.outstanding_amount or 0) <= 0 and not inv.is_return:
                queue_sms(inv, 'paid')


def queue_sms(doc, event):
    s = frappe.get_single('Beep SMS Settings')
    if not (s.on_submit if event == 'submitted' else s.on_paid) or doc.is_return:
        return None
    cust = frappe.get_cached_doc('Customer', doc.customer)
    if not cust.get('beep_sms_consent'):
        return None  # consent first: no agreement, no SMS
    to = beep_sms.normalize(doc.get('contact_mobile') or cust.get('mobile_no') or '')
    if not to:
        return None
    vals = {'company': doc.company, 'customer': doc.customer_name or '', 'invoice': doc.name,
            'amount': '%s %s' % (doc.currency, money.kes(money.cents('%.2f' % float(doc.grand_total or 0)) or 0)[4:]),
            'kra': doc.get('beep_kra_invoice_no') or ''}
    msg = str((s.tpl_submit if event == 'submitted' else s.tpl_paid) or '')
    for k, v in vals.items():
        msg = msg.replace('{' + k + '}', str(v))
    msg = beep_sms.plain(msg)
    if not msg:
        return None
    r = connector.sms(pf.store(), pf.PLATFORM, doc.company, doc.company, doc.name, event, to, msg)
    if r == 'queued':
        _kick()
    return r
