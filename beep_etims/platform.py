# The bridge between the shared core (beep_core: worker, store, builders) and ERPNext: the queue's SQL through
# frappe.db (bound parameters only; table and column names come from the core), the invoice read into the core's
# invoice shape (beep_core/erp_invoice.py), and what the worker needs (the client of a company, writing the receipt
# to the Sales Invoice, logs).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import json
import secrets
import time

import frappe

from beep_etims.beep_core import client as api_client, connector, erp_invoice, keys, money, sale_builder, scrub, sms as beep_sms, strings
from beep_etims.beep_core.errors import BuildError

PLATFORM = 'erpnext'
TABLES = {'job': '`tabBeep eTIMS Job`', 'event': '`tabBeep eTIMS Event`', 'state': '`tabBeep eTIMS State`'}
DOCTYPES = {'job': 'Beep eTIMS Job', 'event': 'Beep eTIMS Event', 'state': 'Beep eTIMS State'}
STATUS = {'pending': 'Pending', 'sending': 'Pending', 'waiting': 'Waiting for KRA', 'signed': 'Signed', 'failed': 'Needs attention'}
BUYER = {'KRA PIN only': 'pin', 'KRA PIN and business name': 'pin_name', 'KRA PIN, name and phone': 'pin_name_phone'}


def api_base():
    """Fixed in code; only the site's configuration (site_config.json, server access) can change it, for a local fake."""
    return frappe.conf.get('beep_etims_api_url') or api_client.BASE_URL


def sms_base():
    return frappe.conf.get('beep_sms_api_url') or beep_sms.BASE_URL


class FrappeAdapter:
    dialect = 'mariadb'
    ID = 'name'

    def table(self, t):
        return TABLES[t]

    @staticmethod
    def _q(sql):
        return sql.replace('?', '%s')

    def rows(self, sql, params=()):
        return frappe.db.sql(self._q(sql), tuple(params), as_dict=True)

    def exec(self, sql, params=()):
        frappe.db.sql(self._q(sql), tuple(params))
        return frappe.db._cursor.rowcount

    def _std(self, table, v):
        now = frappe.utils.now()
        v = dict(v)
        if table == 'job':
            v['name'] = frappe.db.get_next_sequence_val(DOCTYPES['job'])
        elif table == 'event':
            v['name'] = v['event_id']
        elif table == 'state':
            v['name'] = v['shop']
        v.update({'creation': now, 'modified': now, 'owner': 'Administrator', 'modified_by': 'Administrator', 'docstatus': 0, 'idx': 0})
        return v

    def insert_ignore(self, table, values):
        v = self._std(table, values)
        cols = ', '.join('`%s`' % c for c in v)
        marks = ', '.join('%s' for _ in v)
        frappe.db.sql('INSERT IGNORE INTO %s (%s) VALUES (%s)' % (TABLES[table], cols, marks), tuple(v.values()))
        return frappe.db._cursor.rowcount > 0

    def upsert(self, table, key, values):
        v = self._std(table, values)
        cols = ', '.join('`%s`' % c for c in v)
        marks = ', '.join('%s' for _ in v)
        upd = ', '.join('`%s` = VALUES(`%s`)' % (c, c) for c in values if c != key)
        frappe.db.sql('INSERT INTO %s (%s) VALUES (%s) ON DUPLICATE KEY UPDATE %s' % (TABLES[table], cols, marks, upd), tuple(v.values()))


def store():
    from beep_etims.beep_core.store import JobStore
    return JobStore(FrappeAdapter())


def store_key(company):
    """What new Idempotency-Keys name: the company and this site, so that two sites (a company of the same name, invoices
    of the same number) never answer for each other."""
    site = frappe.db.get_global('beep_etims_install')
    if not site:
        site = secrets.token_hex(4)
        frappe.db.set_global('beep_etims_install', site)
    return '%s.%s' % (company, site)


def job_of(company, name, is_return):
    """The queued document of a Sales Invoice."""
    site = frappe.db.get_global('beep_etims_install')  # reading never makes one
    return connector.find(store(), keys.credit if is_return else keys.sale, PLATFORM, company, '%s.%s' % (company, site) if site else company, name)


def settings_for(company):
    name = frappe.db.get_value('Beep eTIMS Settings', {'company': company}, 'name')
    return frappe.get_doc('Beep eTIMS Settings', name) if name else None


def core_settings(cfg):
    m = {}
    for r in frappe.get_all('Item Tax Template', filters={'beep_tax_type': ['is', 'set'], 'company': cfg.company}, fields=['name', 'beep_tax_type']):
        m[r.name] = r.beep_tax_type
    for r in frappe.get_all('Account', filters={'beep_tax_type': ['is', 'set'], 'company': cfg.company}, fields=['name', 'beep_tax_type']):
        m['acct:' + r.name] = r.beep_tax_type
    return {'vat_registered': bool(cfg.vat_registered), 'zero_rate': cfg.zero_rate or '', 'map': m, 'shipping': '',
            'charges': cfg.charges_tax_type or 'B', 'item_class': cfg.item_class or '', 'branch': cfg.branch or '',
            'buyer_details': BUYER.get(cfg.buyer_details or '', 'pin')}


def client_for(cfg, require_enabled=True):
    if not cfg or (require_enabled and not cfg.enabled):
        return None
    k = cfg.get_password('api_key', raise_exception=False) or ''
    if not api_client.valid_key(k):
        return None
    return api_client.Client(k, PLATFORM, base=api_base())


def old_key(cfg):
    """The saved key is of the service Beep Tax replaced."""
    return bool(cfg) and api_client.old_key(cfg.get_password('api_key', raise_exception=False) or '')


def rebuild(job):
    """The body for a queued document, from its submitted invoice as it is now (raises BuildError when it cannot be
    described); None when that invoice is cancelled or gone."""
    cfg = settings_for(job['shop'])
    if not cfg or frappe.db.get_value('Sales Invoice', job['source_id'], 'docstatus') != 1:
        return None
    doc = frappe.get_doc('Sales Invoice', job['source_id'])
    settings, prefix = core_settings(cfg), cfg.reference_prefix or ''
    inv = describe(doc, cfg, int(job['created_at']))
    if job['kind'] == 'sale':
        return sale_builder.build(erp_invoice.sale_order(inv, settings, prefix), settings, PLATFORM)
    if not doc.return_against:
        raise BuildError('erp.no_original')
    sale_job = job_of(doc.company, doc.return_against, False)
    if not sale_job:
        raise BuildError('erp.no_sale')
    return connector.credit_body(store(), PLATFORM, doc.company, doc.return_against, erp_invoice.credit_refund(inv, settings, prefix),
                                 sale_job['idem_key'], job)


def sms_client():
    s = frappe.get_single('Beep SMS Settings')
    k = s.get_password('api_key', raise_exception=False) or ''
    if not k or not s.sender_id:
        return None
    return beep_sms.SmsClient(k, s.sender_id, base=sms_base(), platform=PLATFORM)


class FrappePlatform:
    def __init__(self, commit=True):
        self.do_commit = commit and not frappe.flags.in_test
        self._clients = {}

    def client(self, shop):
        if shop not in self._clients:
            self._clients[shop] = client_for(settings_for(shop))
        return self._clients[shop]

    def no_client(self, shop):
        return 'set.key_old' if old_key(settings_for(shop)) else 'err.not_configured'

    def sms_client(self, shop):
        return sms_client()

    def signed(self, job, rc):
        name = job['source_id']
        if not frappe.db.exists('Sales Invoice', name):
            return True
        frappe.db.set_value('Sales Invoice', name, {'beep_etims_status': 'Signed', 'beep_kra_invoice_no': rc.get('invoice_no') or '',
                                                   'beep_etims_error': '', 'beep_etims_test': 1 if rc.get('test') else 0},
                            update_modified=False)
        return True

    def changed(self, job):
        if job['kind'] not in ('sale', 'credit') or not frappe.db.exists('Sales Invoice', job['source_id']):
            return
        st = STATUS.get(job['status'], 'Pending')
        frappe.db.set_value('Sales Invoice', job['source_id'], {'beep_etims_status': st, 'beep_etims_error': (job['error'] or '')[:1000] if st == 'Needs attention' else ''},
                            update_modified=False)

    def log(self, level, message):
        frappe.logger('beep_etims').log({'warning': 30, 'error': 40}.get(level, 20), scrub.text(message))

    def commit(self):
        if self.do_commit:
            frappe.db.commit()  # nosemgrep - each answer is kept at once (a crash later never loses it)


def describe(doc, cfg, now=None):
    """A Sales Invoice in the shape of beep_core/erp_invoice.py, in the company's currency (KES): base_* amounts."""
    now = int(now or time.time())
    cur = frappe.get_cached_value('Company', doc.company, 'default_currency')
    if cur != 'KES':
        raise BuildError('err.currency', (cur,))
    ret = -1 if doc.is_return else 1
    item_tax = {}  # item key -> [rate, base tax amount] over the taxes table (charges in "Actual" rows excluded)
    for t in doc.taxes or []:
        if t.charge_type == 'Actual':
            continue
        try:
            detail = json.loads(t.item_wise_tax_detail or '{}')
        except ValueError:
            detail = {}
        sign = -1 if getattr(t, 'add_deduct_tax', 'Add') == 'Deduct' else 1
        for key, v in detail.items():
            if not isinstance(v, (list, tuple)) or len(v) < 2:
                continue
            r = item_tax.setdefault(key, [0.0, 0.0, ''])
            r[0] += float(v[0] or 0) * sign
            r[1] += float(v[1] or 0) * sign  # already in the company's currency (ERPNext multiplies by the rate)
            if not r[2]:
                r[2] = 'acct:' + (t.account_head or '')
    # Share each item's tax over its lines (the same item can be on several lines) by their net amounts.
    by_key = {}
    for it in doc.items:
        by_key.setdefault(it.item_code or it.item_name, []).append(it)
    lines = []
    for key, its in by_key.items():
        rate, tax_amount, acct = item_tax.get(key, [0.0, 0.0, ''])
        nets = [money.cents('%.2f' % (float(i.base_net_amount or 0) * ret)) or 0 for i in its]
        tax_cents = money.cents('%.2f' % (tax_amount * ret)) or 0
        # the same item sold and taken back on one invoice: what is taken back at its rate, the rest of the tax on what is sold
        back = [money.cents('%.2f' % (n * rate / 10000)) if n < 0 < sum(nets) else 0 for n in nets]
        if sum(nets) > 0:
            parts = [a + b for a, b in zip(money.allocate(max(0, tax_cents - sum(back)), [max(0, n) for n in nets]), back)]
        else:
            parts = [-p for p in money.allocate(abs(tax_cents), [abs(n) for n in nets])] if sum(nets) else [0] * len(its)
        for i, it in enumerate(its):
            item = frappe.get_cached_doc('Item', it.item_code) if it.item_code and frappe.db.exists('Item', it.item_code) else None
            cls = (item.get('beep_item_class') if item else '') or ''
            if not cls and item and item.item_group:
                cls = frappe.get_cached_value('Item Group', item.item_group, 'beep_item_class') or ''
            unit = frappe.get_cached_value('UOM', it.uom, 'beep_kra_unit') if it.uom else ''
            gross = nets[i] + parts[i]
            lines.append({'sku': it.item_code or '', 'product_id': it.item_code or it.name, 'name': it.item_name or it.item_code,
                          'quantity': '%.6f' % abs(float(it.qty or 0)),
                          'gross': money.decimal(gross), 'rate': '%.4f' % abs(rate),
                          'class_key': it.item_tax_template or acct or '', 'letter': '', 'item_class': cls,
                          'product_type': 'goods' if (item and item.is_stock_item) else 'service', 'unit': unit or ''})
    pay = cfg.payment_type or 'credit'
    if doc.is_pos and doc.get('payments'):
        from beep_etims.beep_core import payment_type
        best = max(doc.payments, key=lambda p: abs(float(p.base_amount or 0)))
        mtype = frappe.get_cached_value('Mode of Payment', best.mode_of_payment, 'type') or ''
        pay = payment_type.of(best.mode_of_payment) if mtype != 'Cash' else 'cash'
    phone = doc.get('contact_mobile') or frappe.get_cached_value('Customer', doc.customer, 'mobile_no') or ''
    return {'id': doc.name, 'number': doc.name, 'currency': 'KES', 'total': '%.2f' % abs(float(doc.base_grand_total or 0)), 'posted_at': now, 'date': str(doc.posting_date or ''),
            'payment_type': pay, 'reason': doc.get('beep_credit_reason') or 'refund', 'lines': lines,
            'customer': {'pin': (doc.tax_id or '').strip().upper(), 'company': doc.customer_name if frappe.get_cached_value('Customer', doc.customer, 'customer_type') == 'Company' else '',
                         'name': doc.customer_name or '', 'phone': phone}}


def strings_t(key, lang='en', args=()):
    return strings.t(key, lang, args)
