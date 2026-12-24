# Whitelisted methods: the webhook Beep Tax posts to (guest, proven by its HMAC signature), and the buttons of the
# settings and the invoice (Accounts Managers / System Managers; "Send again" also for Accounts Users).
#
# Webhook: POST /api/method/beep_etims.api.webhook?t=<company token>. The token only says which company's secret to
# check; the proof is X-Signature (HMAC-SHA256 over the raw body, +-300 s); then the event id is claimed once (a
# replayed delivery changes nothing) and the event must name this company's Beep account. The document in the event
# is read exactly like an API answer: "signed" only with a KRA invoice number.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import re
import time

import frappe

from beep_etims import platform as pf
from beep_etims.beep_core import account, connector, keys, strings, webhook as wh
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
    bad = wh.verify([secret], frappe.get_request_header(wh.HEADER) or '', raw, int(time.time()))
    if bad:
        frappe.logger('beep_etims').warning('Beep Tax webhook refused: %s', bad)
        return Response(bad, status=401, content_type='text/plain')
    ev = wh.event(raw)
    if ev is None:
        return Response('not an event', status=400, content_type='text/plain')
    if cfg.beep_account and str(ev.get('account_id')) != cfg.beep_account:
        return Response('another account', status=403, content_type='text/plain')
    if cfg.key_mode and ev['data'].get('mode') != cfg.key_mode:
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
        frappe.throw(strings.t('set.key_old' if pf.old_key(cfg) else 'err.not_configured'))
    r = account.check(c.account(), branch=cfg.branch or '')
    lines = r['lines']
    if not r['ok']:
        frappe.db.set_value('Beep eTIMS Settings', cfg.name, 'status_text', '\n'.join(lines))
        frappe.msgprint(frappe.utils.escape_html(lines[0]), indicator='red')
        return {'ok': False}
    base = frappe.utils.get_url()
    if base.startswith('https://'):
        if not cfg.webhook_url:
            url = '%s/api/method/beep_etims.api.webhook?t=%s' % (base.rstrip('/'), cfg.webhook_token)
            w = c.register_webhook(url, wh.EVENTS, 'ERPNext: ' + cfg.company)
            if w.http == 201 and str(w.data.get('secret', '')).startswith('whsec_'):
                cfg.db_set('webhook_url', url)
                from frappe.utils.password import set_encrypted_password
                set_encrypted_password('Beep eTIMS Settings', cfg.name, w.data['secret'], 'webhook_secret')
                lines.append(strings.t('set.webhook_ok'))
            else:
                lines.append(strings.t('set.webhook_fail', 'en', (w.message or w.code,)))
    else:
        lines.append(strings.t('erp.https'))
    frappe.db.set_value('Beep eTIMS Settings', cfg.name, {'beep_account': r['account'], 'status_text': '\n'.join(lines)})
    pf.store().key_changed(cfg.company, int(time.time()))
    frappe.msgprint('<br>'.join(frappe.utils.escape_html(x) for x in lines), indicator='green')
    return {'ok': True}


@frappe.whitelist()
def problem(company):
    """Why nothing is being sent for this company, for the top of the settings page."""
    _manager()
    cfg = pf.settings_for(company)
    if cfg:
        cfg.check_permission('read')  # a manager of another company learns nothing
    return account.problem(pf.store(), company, pf.old_key(cfg), frappe.local.lang or 'en') if cfg and cfg.enabled else ''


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
    ok = connector.retry(st, doc.company, job['id'], pf.core_settings(cfg), pf.PLATFORM, make=pf.rebuild)
    if ok:
        doc.db_set({'beep_etims_status': 'Pending', 'beep_etims_error': ''}, update_modified=False)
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
