# Whitelisted methods: the webhook Beep eTIMS posts to (guest, proven by its HMAC signature), and the buttons of the
# settings and the invoice (Accounts Managers / System Managers; "Send again" also for Accounts Users).
#
# Webhook: POST /api/method/beep_etims.api.webhook?t=<company token>. The token only says which company's secret to
# check; the proof is Beep-Signature (HMAC-SHA256 over the raw body, +-300 s); then the event id is claimed once (a
# replayed delivery changes nothing) and the event must name this company's Beep account. The document in the event
# is read exactly like an API answer: "signed" only with a KRA invoice number.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import re
import time

import frappe

from beep_etims import platform as pf
from beep_etims.beep_core import connector, keys, strings, webhook as wh
from beep_etims.beep_core.worker import Worker

_TOKEN = re.compile(r'^[A-Za-z0-9_\-]{32,64}$')
MANAGERS = {'System Manager', 'Accounts Manager'}


def _manager():
    if not MANAGERS & set(frappe.get_roles()):
        frappe.throw(strings.t('erp.not_allowed'), frappe.PermissionError)


@frappe.whitelist(allow_guest=True, methods=['POST'])
def webhook():
    from werkzeug.wrappers import Response
    token = frappe.request.args.get('t') or ''  # the query string (form_dict holds the JSON body)
    if not _TOKEN.match(token):
        return Response('not found', status=404, content_type='text/plain')
    raw = frappe.request.get_data(cache=True)
    if len(raw) > 1024 * 1024:
        return Response('too large', status=413, content_type='text/plain')
    name = frappe.db.get_value('Beep eTIMS Settings', {'webhook_token': token}, 'name')
    if not name:
        return Response('not found', status=404, content_type='text/plain')
    cfg = frappe.get_doc('Beep eTIMS Settings', name)
    secret = cfg.get_password('webhook_secret', raise_exception=False) or ''
    bad = wh.verify([secret], frappe.get_request_header('Beep-Signature') or '', raw, int(time.time()))
    if bad:
        frappe.logger('beep_etims').warning('Beep eTIMS webhook refused: %s', bad)
        return Response(bad, status=401, content_type='text/plain')
    ev = wh.event(raw)
    if ev is None:
        return Response('not an event', status=400, content_type='text/plain')
    if cfg.beep_account and ev.get('account') and ev.get('account') != cfg.beep_account:
        return Response('another account', status=403, content_type='text/plain')
    if cfg.key_mode and ev.get('mode') and ev.get('mode') != cfg.key_mode:
        return Response('ignored', status=200, content_type='text/plain')
    st = pf.store()
    if not st.claim_event(ev['id'], int(time.time())):
        return Response('already', status=200, content_type='text/plain')
    p = pf.FrappePlatform(commit=False)
    did = Worker(st, p).event(cfg.company, ev)
    frappe.db.commit()  # nosemgrep - a guest request: keep the receipt
    return Response(did, status=200, content_type='text/plain')


@frappe.whitelist(methods=['POST'])
def test_connection(company):
    _manager()
    cfg = pf.settings_for(company)
    if not cfg:
        frappe.throw(strings.t('err.not_configured'))
    cfg.check_permission('write')
    c = pf.client_for(cfg, require_enabled=False)
    if c is None:
        frappe.throw(strings.t('err.not_configured'))
    o = c.account()
    if o.http != 200 or o.data.get('object') != 'account':
        msg = strings.t('set.test_fail', 'en', (o.message or o.code or 'HTTP %s' % o.http,))
        frappe.db.set_value('Beep eTIMS Settings', cfg.name, 'status_text', msg)
        frappe.msgprint(msg, indicator='red')
        return {'ok': False}
    d = o.data
    lines = [strings.t('set.test_ok', 'en', (d.get('name', ''), d.get('kra_pin', ''), d.get('mode', '')))]
    billing = d.get('billing') if isinstance(d.get('billing'), dict) else {}
    month = billing.get('month') if isinstance(billing.get('month'), dict) else {}
    if billing:
        lines.append('%s: %s. %s' % (strings.t('pl.plan'), billing.get('plan_name') or billing.get('plan') or '',
                                     strings.t('pl.month', 'en', (month.get('documents', 0), month.get('included', 0)))))
    vals = {'beep_account': str(d.get('id', ''))[:64]}
    base = frappe.utils.get_url()
    if base.startswith('https://'):
        if not cfg.webhook_url:
            url = '%s/api/method/beep_etims.api.webhook?t=%s' % (base.rstrip('/'), cfg.webhook_token)
            w = c.create_webhook_endpoint(url, ['sale.signed', 'sale.rejected', 'credit_note.signed', 'credit_note.rejected'],
                                          keys.sale(pf.PLATFORM, cfg.company, 'webhook-%d' % int(time.time())))
            if w.http in (200, 201) and str(w.data.get('secret', '')).startswith('whsec_'):
                cfg.db_set('webhook_url', url)
                from frappe.utils.password import set_encrypted_password
                set_encrypted_password('Beep eTIMS Settings', cfg.name, w.data['secret'], 'webhook_secret')
                lines.append(strings.t('set.webhook_ok'))
            else:
                lines.append(strings.t('set.webhook_fail', 'en', (w.message or w.code,)))
    else:
        lines.append(strings.t('erp.https'))
    vals['status_text'] = '\n'.join(lines)
    frappe.db.set_value('Beep eTIMS Settings', cfg.name, vals)
    frappe.msgprint('<br>'.join(frappe.utils.escape_html(x) for x in lines), indicator='green')
    return {'ok': True}


@frappe.whitelist(methods=['POST'])
def send_now():
    _manager()
    from beep_etims.tasks import send_queue
    return send_queue(seconds=20)


@frappe.whitelist(methods=['POST'])
def retry(invoice):
    """Send again: only a failed or waiting document of an invoice the user may submit; never a new document."""
    doc = frappe.get_doc('Sales Invoice', invoice)
    if not frappe.has_permission('Sales Invoice', 'submit', doc):
        frappe.throw(strings.t('erp.not_allowed'), frappe.PermissionError)
    cfg = pf.settings_for(doc.company)
    st = pf.store()
    job = st.by_key(keys.credit(pf.PLATFORM, doc.company, doc.name) if doc.is_return else keys.sale(pf.PLATFORM, doc.company, doc.name))
    if not job or not cfg:
        return False
    ok = connector.retry(st, doc.company, job['id'], pf.core_settings(cfg), pf.PLATFORM)
    if ok:
        doc.db_set('beep_etims_status', 'Pending', update_modified=False)
        frappe.enqueue('beep_etims.tasks.send_queue', queue='short', enqueue_after_commit=True)
    return ok


@frappe.whitelist(methods=['POST'])
def test_sms():
    _manager()
    c = pf.sms_client()
    if c is None:
        frappe.throw(strings.t('err.not_configured'))
    r = c.balance()
    msg = strings.t('sms.test_ok', 'en', (r.message,)) if r.kind == 'sent' else strings.t('sms.failed', 'en', (r.message,))
    frappe.db.set_single_value('Beep SMS Settings', 'status_text', msg)
    frappe.msgprint(frappe.utils.escape_html(msg))
    return {'ok': r.kind == 'sent'}
