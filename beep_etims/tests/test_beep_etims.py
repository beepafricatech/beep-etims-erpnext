# Beep eTIMS and Beep SMS on a real ERPNext 15 site, against the connectors' fake Beep Tax API (fake-api/server.php,
# contract-checked) and the fake Beep SMS API (tests/erp/fake_sms.py). Run by tests/erp/run-erpnext.sh, which starts
# the fakes and a web server of the test site (BEEP_ETIMS_FAKE_URL, BEEP_SMS_FAKE_URL, BEEP_SITE_URL); the API
# addresses come from the site's configuration only (site_config.json), never from a settings page.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import json
import os
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, now_datetime, nowdate

from beep_etims import platform as pf, sms_gateway
from beep_etims.beep_core import keys, sku, webhook
from beep_etims.tasks import send_queue

FAKE = os.environ.get('BEEP_ETIMS_FAKE_URL', '')
SMS = os.environ.get('BEEP_SMS_FAKE_URL', '')
SITE = os.environ.get('BEEP_SITE_URL', '')
KEY = 'bt_test_' + 'e1' * 24
CO = 'Umoja Traders'


def http(base, path, body=None, method=None, headers=None):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(base + path, data=data, method=method or ('POST' if data is not None else 'GET'),
                                 headers=dict({'Content-Type': 'application/json', 'X-Fake-Control': '1'}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 - local fakes and the local test site only
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def control(path, body=None):
    return json.loads(http(FAKE, '/__control/' + path, body if path != 'stats' else None)[1] or b'{}')


def sms_ctl(path, body=None):
    return json.loads(http(SMS.rsplit('/SMSApi', 1)[0], path, None if path == '/__control/sent' else (body or {}))[1] or b'{}')


@unittest.skipUnless(FAKE and SMS, 'BEEP_ETIMS_FAKE_URL / BEEP_SMS_FAKE_URL not set (tests/erp/run-erpnext.sh sets them)')
class BeepCase(FrappeTestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.local.conf['beep_etims_api_url'] = FAKE
        frappe.local.conf['beep_sms_api_url'] = SMS
        frappe.set_user('Administrator')
        if not frappe.db.exists('Beep eTIMS Settings', CO):
            frappe.get_doc({'doctype': 'Beep eTIMS Settings', 'company': CO, 'enabled': 1, 'api_key': KEY,
                            'buyer_details': 'KRA PIN and business name'}).insert()
        frappe.db.set_value('Beep eTIMS Settings', CO, 'buyer_details', 'KRA PIN and business name')
        cls.vat = cls.tax_account('VAT 16 (test)', 16)
        cls.vat8 = cls.tax_account('VAT 8 (test)', 8)
        for code, stock in (('MUG', 1), ('SERVICE-FEE', 0), ('UNGA 2KG', 1)):
            if not frappe.db.exists('Item', code):
                frappe.get_doc({'doctype': 'Item', 'item_code': code, 'item_name': code.title(), 'item_group': 'All Item Groups',
                                'stock_uom': 'Nos', 'is_stock_item': stock, 'beep_item_class': '10101501' if code == 'MUG' else ''}).insert()
        if not frappe.db.exists('Customer', 'Kilima Farmers Group'):
            frappe.get_doc({'doctype': 'Customer', 'customer_name': 'Kilima Farmers Group', 'customer_type': 'Company',
                            'tax_id': 'P000000000A', 'mobile_no': '0700 000 012', 'beep_sms_consent': 1}).insert()
        if not frappe.db.exists('Customer', 'No SMS please'):
            frappe.get_doc({'doctype': 'Customer', 'customer_name': 'No SMS please', 'customer_type': 'Individual', 'mobile_no': '0700000013'}).insert()
        if not frappe.db.exists('Item Tax Template', 'Exempt (test) - UT'):
            frappe.get_doc({'doctype': 'Item Tax Template', 'title': 'Exempt (test)', 'company': CO, 'beep_tax_type': 'A',
                            'taxes': [{'tax_type': cls.vat, 'tax_rate': 0}]}).insert()
        frappe.db.commit()

    @classmethod
    def tax_account(cls, name, rate):
        full = '%s - UT' % name
        if not frappe.db.exists('Account', full):
            parent = frappe.db.get_value('Account', {'company': CO, 'account_type': 'Tax', 'is_group': 1}) or \
                frappe.db.get_value('Account', {'company': CO, 'root_type': 'Liability', 'is_group': 1})
            frappe.get_doc({'doctype': 'Account', 'account_name': name, 'company': CO, 'parent_account': parent, 'account_type': 'Tax',
                            'tax_rate': rate}).insert()
        return full

    def setUp(self):
        control('reset')
        control('api', {'state': 'up'})
        sms_ctl('/__control/reset')
        frappe.db.sql('DELETE FROM `tabBeep eTIMS Job`')
        frappe.db.sql('DELETE FROM `tabBeep eTIMS State`')
        frappe.db.sql('DELETE FROM `tabBeep eTIMS Event`')
        s = frappe.get_single('Beep SMS Settings')
        s.update({'api_key': 'smsKeyUmoja0001', 'sender_id': 'UMOJA', 'on_submit': 0, 'on_paid': 0, 'route_erp_sms': 0})
        s.save()

    def invoice(self, lines=None, customer='Kilima Farmers Group', taxes=None, submit=True, **kw):
        lines = lines or [('MUG', 2, 500)]
        d = frappe.get_doc(dict({'doctype': 'Sales Invoice', 'customer': customer, 'company': CO, 'posting_date': nowdate(),
                                 'due_date': add_days(nowdate(), 14), 'currency': 'KES', 'disable_rounded_total': 1,
                                 'items': [dict({'item_code': c, 'qty': q, 'rate': r}, **(x[3] if len(x) > 3 else {})) for x in lines for c, q, r in [x[:3]]],
                                 'taxes': taxes if taxes is not None else [{'charge_type': 'On Net Total', 'account_head': self.vat, 'rate': 16, 'description': 'VAT 16%'}]},
                                **kw))
        d.insert()
        if submit:
            d.submit()
        return d

    def job(self, doc):
        k = keys.credit(pf.PLATFORM, CO, doc.name) if doc.is_return else keys.sale(pf.PLATFORM, CO, doc.name)
        return pf.store().by_key(k)

    def due_now(self):
        frappe.db.sql('UPDATE `tabBeep eTIMS Job` SET next_at = 0')
        frappe.db.sql('UPDATE `tabBeep eTIMS State` SET paused_until = 0')


class TestBeepEtims(BeepCase):

    def test_01_submit_signs_and_prints(self):
        d = self.invoice([('MUG', 2, 500), ('SERVICE-FEE', 1, 300)])
        self.assertEqual(frappe.db.get_value('Sales Invoice', d.name, 'beep_etims_status'), 'Pending')
        self.assertEqual(self.job(d)['status'], 'pending', 'submitting only queues: nothing waits for Beep')
        r = send_queue(seconds=30)
        self.assertEqual(r['signed'], 1, r)
        d.reload()
        self.assertEqual(d.beep_etims_status, 'Signed')
        self.assertTrue(d.beep_kra_invoice_no)
        body = json.loads(self.job(d)['payload'])
        self.assertEqual(body['reference'], d.name)
        self.assertEqual(body['customer'], {'tax_id': 'P000000000A', 'name': 'Kilima Farmers Group'})
        self.assertEqual({x['sku'] for x in body['lines']}, {'MUG-B', 'SERVICE-FEE-B'})
        self.assertEqual(sum(round(float(x['quantity']) * float(x['unit_price']) * 100) for x in body['lines']), round(d.base_grand_total * 100))
        self.assertEqual([x.get('class_code') for x in body['lines'] if x['sku'] == 'MUG-B'], ['10101501'])
        html = frappe.get_print('Sales Invoice', d.name, print_format='Sales Invoice KRA eTIMS')
        for s in ('KRA invoice number', d.beep_kra_invoice_no, 'TEST receipt: not a tax invoice', 'data:image/png;base64,', 'https://etims-sbx.kra.go.ke/'):
            self.assertIn(s, html)

    def test_02_never_signed_twice(self):
        d = self.invoice()
        from beep_etims.events import queue_invoice
        self.assertEqual(queue_invoice(d), 'exists')
        send_queue(seconds=30)
        frappe.db.sql("UPDATE `tabBeep eTIMS Job` SET status = 'pending', next_at = 0, sale_id = '', receipt = '', pushed = 0")
        send_queue(seconds=30)
        st = control('stats')
        self.assertEqual((st['invoices'], st['replays']), (1, 1))
        self.assertEqual(self.job(d)['status'], 'signed')

    def test_03_kra_down_then_polled(self):
        control('kra', {'state': 'down'})
        d = self.invoice()
        send_queue(seconds=30)
        self.assertEqual(self.job(d)['status'], 'waiting')
        self.assertEqual(frappe.db.get_value('Sales Invoice', d.name, 'beep_etims_status'), 'Waiting for KRA')
        control('flush')
        self.due_now()
        send_queue(seconds=30)
        self.assertEqual(self.job(d)['status'], 'signed')

    def test_04_outage_backs_off_in_order(self):
        control('api', {'state': 'error500'})
        ds = [self.invoice() for _ in range(3)]
        r = send_queue(seconds=30)
        self.assertEqual((r['signed'], r.get('stop')), (0, 1))
        control('api', {'state': 'up'})
        self.due_now()
        send_queue(seconds=30)
        nos = [int(self.job(x)['invoice_no']) for x in ds]
        self.assertEqual(nos, sorted(nos))

    def test_05_return_is_a_credit_note(self):
        from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
        d = self.invoice([('MUG', 3, 500)])
        ret = make_sales_return(d.name)
        ret.items[0].qty = -1
        ret.beep_credit_reason = 'damaged'
        ret.insert()
        ret.submit()
        send_queue(seconds=30)
        j = self.job(ret)
        self.assertEqual((j['kind'], j['status']), ('credit', 'signed'), j['error'])
        body = json.loads(j['payload'])
        self.assertEqual(body['reason'], 'damaged')
        self.assertEqual(body['lines'], [{'sku': 'MUG-B', 'quantity': '1', 'unit_price': '580.00'}])

    def test_06_signed_invoice_cannot_be_cancelled(self):
        d = self.invoice()
        self.assertRaises(frappe.ValidationError, d.cancel)
        send_queue(seconds=30)
        d.reload()
        self.assertRaises(frappe.ValidationError, d.cancel)

    def test_07_refused_before_numbering_retry_and_cancel(self):
        control('fault', {'fault': 'refuse'})
        d = self.invoice()
        send_queue(seconds=30)
        j = self.job(d)
        self.assertEqual((j['status'], j['error_code']), ('failed', 'rejected'))
        self.assertEqual(frappe.db.get_value('Sales Invoice', d.name, 'beep_etims_status'), 'Needs attention')
        from beep_etims.api import retry
        self.assertTrue(retry(d.name))
        send_queue(seconds=30)
        self.assertEqual(self.job(d)['status'], 'signed')
        control('fault', {'fault': 'refuse'})
        d2 = self.invoice()
        send_queue(seconds=30)
        d2.reload()
        d2.cancel()  # nothing at Beep: may be cancelled (and amended: a new document)
        self.assertEqual(d2.docstatus, 2)

    def test_08_tax_types_and_currency(self):
        d = self.invoice([('MUG', 1, 100), ('UNGA 2KG', 1, 100, {'item_tax_template': 'Exempt (test) - UT'})])
        body = json.loads(self.job(d)['payload'])
        got = sorted((x['sku'], x['tax']) for x in body['lines'])
        self.assertEqual(got, [('MUG-B', 'standard'), (sku.of('UNGA 2KG', 'UNGA 2KG') + '-A', 'exempt')])
        d8 = self.invoice([('MUG', 1, 100)], taxes=[{'charge_type': 'On Net Total', 'account_head': self.vat8, 'rate': 8, 'description': 'VAT 8%'}])
        self.assertEqual(json.loads(self.job(d8)['payload'])['lines'][0]['tax'], 'reduced')
        d0 = self.invoice([('MUG', 1, 100)], taxes=[])
        self.assertEqual(json.loads(self.job(d0)['payload'])['lines'][0]['tax'], 'zero')
        dc = self.invoice([('MUG', 1, 100)], taxes=[{'charge_type': 'On Net Total', 'account_head': self.vat, 'rate': 16, 'description': 'VAT'},
                                                    {'charge_type': 'Actual', 'account_head': self.vat, 'tax_amount': 50, 'description': 'Delivery'}])
        body = json.loads(self.job(dc)['payload'])
        self.assertIn({'sku': 'CHARGES-B', 'quantity': '1', 'unit_price': '50.00', 'name': 'Charges', 'tax': 'standard', 'type': 'service'}, body['lines'])

    def test_09_key_storage(self):
        cfg = frappe.get_doc('Beep eTIMS Settings', CO)
        self.assertNotIn(KEY, json.dumps(cfg.as_dict(), default=str))
        self.assertEqual(cfg.get_password('api_key'), KEY)
        raw = frappe.db.sql("SELECT password FROM `__Auth` WHERE doctype = 'Beep eTIMS Settings' AND fieldname = 'api_key'")[0][0]
        self.assertNotIn(KEY, raw)
        cfg.api_key = 'sk_live_not_beep'
        self.assertRaises(frappe.ValidationError, cfg.save)

    def test_10_test_connection(self):
        from beep_etims.api import test_connection
        self.assertTrue(test_connection(CO)['ok'])
        self.assertTrue(frappe.db.get_value('Beep eTIMS Settings', CO, 'beep_account').isdigit())


    def test_11_change_to_beep_tax(self):
        """The patch of 2.0.0: payment types and the old account go; the old key stays only to say that a new one is needed."""
        from frappe.utils.password import set_encrypted_password
        from beep_etims.api import problem
        from beep_etims.patches.v2_0 import execute
        try:
            set_encrypted_password('Beep eTIMS Settings', CO, 'etk_live_' + 'A' * 40, 'api_key')
            frappe.db.set_value('Beep eTIMS Settings', CO, {'payment_type': 'bank_check', 'beep_account': 'ten_1', 'webhook_url': 'https://old.example'})
            execute()
            execute()
            self.assertEqual(frappe.db.get_value('Beep eTIMS Settings', CO, ['payment_type', 'beep_account', 'webhook_url']), ('cheque', '', ''))
            d = self.invoice()
            old = {'reference': d.name, 'payment_type': 'bank_check', 'lines': [{'sku': 'MUG-B', 'quantity': '2', 'unit_price': '580.00', 'name': 'Mug', 'tax_type': 'B'}],
                   'metadata': {'source': 'erpnext', 'order_id': d.name}}
            frappe.db.set_value('Beep eTIMS Job', self.job(d)['id'], 'payload', json.dumps(old, separators=(',', ':')))
            send_queue(seconds=30)
            j = self.job(d)
            self.assertEqual((j['status'], j['error_code'], json.loads(j['payload'])['payment_method']), ('pending', 'not_configured', 'cheque'))
            self.assertIn('Beep Tax key', problem(CO))
            self.assertEqual(control('stats')['posts'], 0)
            cfg = frappe.get_doc('Beep eTIMS Settings', CO)
            cfg.api_key = KEY
            cfg.save()  # everything waiting is due at once
            self.assertEqual(problem(CO), '')
            send_queue(seconds=30)
            self.assertEqual(self.job(d)['status'], 'signed')
        finally:
            set_encrypted_password('Beep eTIMS Settings', CO, KEY, 'api_key')
            frappe.db.set_value('Beep eTIMS Settings', CO, 'payment_type', 'credit')


class TestBeepSms(BeepCase):

    def sent(self):
        return sms_ctl('/__control/sent')['sent']

    def test_01_submit_and_paid_sms_with_consent(self):
        s = frappe.get_single('Beep SMS Settings')
        s.on_submit = s.on_paid = 1
        s.save()
        d = self.invoice()
        self.invoice(customer='No SMS please')
        send_queue(seconds=30)
        sent = self.sent()
        self.assertEqual(len(sent), 1, 'no consent, no SMS')
        self.assertEqual(sent[0]['to'], '254700000012')
        self.assertIn(d.name, sent[0]['msg'])
        self.assertIn('KES 1,160.00', sent[0]['msg'])
        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
        pe = get_payment_entry('Sales Invoice', d.name)
        pe.reference_no, pe.reference_date = 'TEST-1', nowdate()
        pe.insert()
        pe.submit()
        send_queue(seconds=30)
        sent = self.sent()
        self.assertEqual(len(sent), 2)
        self.assertIn('we received your payment', sent[1]['msg'])

    def test_02_erpnext_sms_through_beep(self):
        s = frappe.get_single('Beep SMS Settings')
        s.route_erp_sms = 1
        s.save()
        sms_gateway.install()
        from frappe.core.doctype.sms_settings.sms_settings import send_sms
        send_sms(['0700 000 012', '12'], 'Our shop opens at 8 today.')
        sent = self.sent()
        self.assertEqual([x['to'] for x in sent], ['254700000012'])
        self.assertEqual(sent[0]['sender'], 'UMOJA')

    def test_03_configuration_only_path_and_its_limits(self):
        """ERPNext's SMS Settings pointed at Beep SMS without this app: works for 2547... numbers, but a refusal is
        reported as sent (HTTP 200) and the key sits in plain text in SMS Parameter (docs/ERP-SMS.md)."""
        ss = frappe.get_single('SMS Settings')
        ss.sms_gateway_url = SMS + '/send'
        ss.message_parameter, ss.receiver_parameter, ss.use_post = 'msg', 'mobile', 1
        ss.set('parameters', [])
        for k, v, h in (('apiKey', 'smsKeyUmoja0001', 1), ('sendMethod', 'quick', 0), ('senderid', 'UMOJA', 0), ('msgType', 'text', 0), ('output', 'json', 0)):
            ss.append('parameters', {'parameter': k, 'value': v, 'header': h})
        ss.save()
        from frappe.core.doctype.sms_settings.sms_settings import send_sms
        send_sms(['254700000012'], 'Configuration only')
        self.assertEqual([x['msg'] for x in self.sent()], ['Configuration only'])
        ss.parameters[0].value = 'revoked-key-1'
        ss.save()
        frappe.local.message_log = []
        send_sms(['254700000012'], 'Wrong key')
        self.assertEqual(len(self.sent()), 1, 'not sent ...')
        self.assertIn('SMS sent successfully', json.dumps(frappe.local.message_log, default=str), '... yet reported as sent')
        raw = frappe.db.sql("SELECT value FROM `tabSMS Parameter` WHERE parameter = 'apiKey'")[0][0]
        self.assertEqual(raw, 'revoked-key-1', 'the key in plain text')


@unittest.skipUnless(SITE, 'BEEP_SITE_URL not set')
class TestBeepHttp(BeepCase):
    """Over HTTP to the running test site: webhooks (signed, forged, replayed, another account) and a low-privileged
    user trying the settings, the key and the queue through the REST API."""

    SECRET = 'whsec_' + 'a' * 48

    def setUp(self):
        super().setUp()
        from frappe.utils.password import set_encrypted_password
        set_encrypted_password('Beep eTIMS Settings', CO, self.SECRET, 'webhook_secret')
        frappe.db.set_value('Beep eTIMS Settings', CO, 'beep_account', '')
        self.token = frappe.db.get_value('Beep eTIMS Settings', CO, 'webhook_token')
        frappe.db.commit()

    def tearDown(self):
        frappe.db.commit()

    def post(self, ev, sig=None, token=None, ctype='application/json'):
        raw = ev if isinstance(ev, bytes) else json.dumps(ev).encode()
        return http(SITE, '/api/method/beep_etims.api.webhook?t=' + (token or self.token), raw,
                    headers={'Content-Type': ctype, webhook.HEADER: sig if sig is not None else webhook.sign(self.SECRET, raw, int(time.time()))})

    def waiting(self):
        control('kra', {'state': 'down'})
        d = self.invoice()
        send_queue(seconds=30)
        j = self.job(d)
        self.assertEqual(j['status'], 'waiting')
        control('flush')
        doc = next(x for x in control('docs')['data'] if x['id'] == j['sale_id'])
        frappe.db.commit()
        return d, {'event': 'document.signed', 'id': 'evt_%d' % time.time_ns(), 'created': now_datetime().strftime('%Y-%m-%dT%H:%M:%SZ'), 'account_id': 7001, 'data': doc}

    def test_01_webhook_signed_replayed(self):
        d, ev = self.waiting()
        s, b = self.post(ev)
        self.assertEqual((s, b), (200, b'signed'))
        self.assertEqual(self.post(ev), (200, b'already'))
        self.assertEqual(self.job(d)['status'], 'signed')
        self.assertEqual(frappe.db.get_value('Sales Invoice', d.name, 'beep_etims_status'), 'Signed')

    def test_02_webhook_forged_stale_tampered(self):
        d, ev = self.waiting()
        raw = json.dumps(ev).encode()
        self.assertEqual(self.post(raw, sig=webhook.sign('whsec_' + 'b' * 48, raw, int(time.time())))[0], 401)
        self.assertEqual(self.post(raw, sig=webhook.sign(self.SECRET, raw, int(time.time()) - 400))[0], 401)
        self.assertEqual(self.post(raw, sig='')[0], 401)
        self.assertEqual(self.post(raw, token='x' * 43)[0], 404)
        t = json.loads(raw)
        t['data']['fiscal']['number'] = '999999'
        self.assertEqual(self.post(json.dumps(t).encode(), sig=webhook.sign(self.SECRET, raw, int(time.time())))[0], 401)
        frappe.db.set_value('Beep eTIMS Settings', CO, 'beep_account', '7001')
        frappe.db.commit()
        self.assertEqual(self.post(dict(ev, account_id=7002))[0], 403)
        self.assertEqual(self.job(d)['status'], 'waiting')

    def test_05_large_body_and_garbage(self):
        big = b'{"id": "evt_big00001", "event": "document.signed", "pad": "' + b'x' * (1024 * 1024) + b'"}'
        self.assertIn(self.post(big)[0], (413,))
        self.assertEqual(self.post(b'not json at all', ctype='text/plain')[0], 400)
        # Declared JSON that is not JSON: Frappe itself refuses it before the app runs (its own error page); nothing changes.
        self.assertGreaterEqual(self.post(b'not json at all')[0], 400)
        self.assertNotEqual(http(SITE, '/api/method/beep_etims.api.webhook?t=' + self.token)[0], 200, 'POST only')

    def user(self, email, roles):
        if not frappe.db.exists('User', email):
            u = frappe.get_doc({'doctype': 'User', 'email': email, 'first_name': email.split('@')[0], 'send_welcome_email': 0,
                                'user_type': 'System User', 'roles': [{'role': r} for r in roles]}).insert(ignore_permissions=True)
        else:
            u = frappe.get_doc('User', email)
        secret = frappe.generate_hash(length=15)
        u.api_key = u.api_key or frappe.generate_hash(length=15)
        u.api_secret = secret
        u.save(ignore_permissions=True)
        frappe.db.commit()
        return {'Authorization': 'token %s:%s' % (u.api_key, secret)}

    def test_00_receipt_only_from_beep(self):
        d = self.invoice()
        for f, v in (('beep_kra_invoice_no', 'KRA-1'), ('beep_etims_status', 'Signed'), ('beep_etims_test', 1)):
            frappe.client.set_value('Sales Invoice', d.name, f, v)
        self.assertEqual(frappe.db.get_value('Sales Invoice', d.name, ['beep_kra_invoice_no', 'beep_etims_status', 'beep_etims_test']), ('', 'Pending', 0))
        new = self.invoice(submit=False, beep_kra_invoice_no='KRA-1', beep_etims_status='Signed')
        self.assertFalse(new.beep_kra_invoice_no or new.beep_etims_status)
        send_queue(seconds=30)
        self.assertEqual(frappe.db.get_value('Sales Invoice', d.name, 'beep_etims_status'), 'Signed')

    def test_03_low_privilege_user(self):
        h = self.user('clerk@umoja.example', ['Accounts User'])
        q = urllib.parse.quote
        s, b = http(SITE, '/api/resource/' + q('Beep eTIMS Settings') + '/' + q(CO), headers=h)
        self.assertEqual(s, 403, b)
        s, b = http(SITE, '/api/resource/' + q('Beep eTIMS Settings') + '/' + q(CO), {'enabled': 0}, method='PUT', headers=h)
        self.assertIn(s, (403, 417), b)
        s, b = http(SITE, '/api/method/frappe.client.get_password', {'doctype': 'Beep eTIMS Settings', 'name': CO, 'fieldname': 'api_key'}, headers=h)
        self.assertNotIn(KEY.encode(), b)
        s, b = http(SITE, '/api/method/beep_etims.api.test_connection', {'company': CO}, headers=h)
        self.assertEqual(s, 403, b)
        s, b = http(SITE, '/api/resource/' + q('Beep SMS Settings') + '/' + q('Beep SMS Settings'), headers=h)
        self.assertEqual(s, 403, b)
        d = self.invoice()
        frappe.db.commit()
        s, b = http(SITE, '/api/resource/' + q('Beep eTIMS Job') + '?fields=' + q('["name","status","payload"]'), headers=h)
        self.assertNotIn(b'"payload"', b, 'the body sent to Beep is for System Managers only')
        s, b = http(SITE, '/api/resource/' + q('Beep eTIMS Job') + '/' + str(self.job(d)['id']), {'status': 'signed'}, method='PUT', headers=h)
        self.assertNotEqual(s, 200)
        self.assertEqual(self.job(d)['status'], 'pending')
        m = self.user('accountant@umoja.example', ['Accounts Manager'])
        s, b = http(SITE, '/api/resource/' + q('Beep eTIMS Settings') + '/' + q(CO), headers=m)
        self.assertEqual(s, 200)
        self.assertNotIn(KEY.encode(), b, 'even a manager never reads the key back')

    def test_04_xss_in_customer_name_on_print(self):
        evil = '<script>alert(1)</script><img src=x onerror=alert(2)>'
        c = frappe.get_doc({'doctype': 'Customer', 'customer_name': 'XSS test %d' % time.time_ns(), 'customer_type': 'Company', 'tax_id': 'P000000000A'})
        c.flags.ignore_permissions = True
        c.insert()
        frappe.db.sql('UPDATE `tabCustomer` SET customer_name = %s WHERE name = %s', (evil, c.name))  # even if the form had let it through
        frappe.db.set_value('Beep eTIMS Settings', CO, 'buyer_details', 'KRA PIN, name and phone')
        d = self.invoice(customer=c.name)
        frappe.db.set_value('Sales Invoice', d.name, 'customer_name', evil)
        send_queue(seconds=30)
        html = frappe.get_print('Sales Invoice', d.name, print_format='Sales Invoice KRA eTIMS')
        self.assertIn('KRA invoice number', html)
        self.assertNotIn('<script>alert(1)', html)
        self.assertNotIn('<img src=x onerror', html)
        self.assertNotIn('<', json.loads(self.job(d)['payload'])['customer']['name'], 'markup never goes to KRA')
        frappe.db.set_value('Beep eTIMS Settings', CO, 'buyer_details', 'KRA PIN and business name')
