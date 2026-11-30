# Stress on a real ERPNext 15 site: 1,000 submitted Sales Invoices and 100 returns sent through a faulty network
# (tests/erp/fault_proxy.py: 429, 503, slow answers, answers lost after Beep stored the document, 502s) with KRA away
# for a while. Every document must end signed exactly once, KRA numbers gap-free. Runs only with BEEP_ETIMS_STRESS_URL
# (STRESS=1 tests/erp/run-erpnext.sh); the queue's back-off waits are skipped by moving next_at between rounds.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import json
import os
import time
import unittest
import urllib.request

import frappe

from beep_etims.tasks import send_queue
from beep_etims.tests.test_beep_etims import BeepCase, api, control

PROXY = os.environ.get('BEEP_ETIMS_STRESS_URL', '')
N, NC = int(os.environ.get('BEEP_STRESS_N', '1000')), 100


@unittest.skipUnless(PROXY, 'BEEP_ETIMS_STRESS_URL not set')
class TestBeepEtimsStress(BeepCase):

    def test_stress(self):
        from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
        t0 = time.time()
        docs = []
        for n in range(N):
            docs.append(self.invoice([('MUG', 3, 333.33), ('UNGA 2KG', 1, 100 + n % 50, {'item_tax_template': 'Exempt (test) - UT'})]))
        for d in docs[:NC]:
            r = make_sales_return(d.name)
            r.items = r.items[:1]
            r.items[0].qty = -1
            r.insert()
            r.submit()
        posted = time.time() - t0
        frappe.local.conf['beep_etims_api_url'] = PROXY
        t1 = time.time()
        rounds = 0
        try:
            while rounds < 2000 and time.time() - t1 < 1800:
                rounds += 1
                if rounds == 3:
                    api('/v1/test/kra', {'state': 'down'})
                if rounds == 8:
                    api('/v1/test/kra', {'state': 'up'})
                send_queue(seconds=60, limit=2000)
                if not frappe.db.sql("SELECT COUNT(*) FROM `tabBeep eTIMS Job` WHERE status <> 'signed'")[0][0]:
                    break
                self.due_now()
        finally:
            frappe.local.conf['beep_etims_api_url'] = os.environ['BEEP_ETIMS_FAKE_URL']
        st = control('stats')
        counts = dict(frappe.db.sql('SELECT status, COUNT(*) FROM `tabBeep eTIMS Job` GROUP BY status'))
        nos = [int(r[0]) for r in frappe.db.sql("SELECT invoice_no FROM `tabBeep eTIMS Job` WHERE status = 'signed'")]
        faults = json.loads(urllib.request.urlopen(PROXY + '/__proxy/stats', timeout=10).read())  # noqa: S310 - the local proxy
        report = {'invoices': N, 'returns': NC, 'submit_s': round(posted, 1), 'send_s': round(time.time() - t1, 1), 'rounds': rounds,
                  'counts': counts, 'fake': st, 'faults': faults}
        print('BEEP-STRESS ' + json.dumps(report))
        self.assertEqual(counts, {'signed': N + NC}, report)
        self.assertEqual((st['sales'], st['credits'], st['distinct_refs'], st['max_invoice']), (N, NC, N + NC, N + NC), report)
        self.assertEqual(len(set(nos)), N + NC)
        self.assertGreater(faults['lost'], 0)
        self.assertEqual(frappe.db.count('Sales Invoice', {'name': ['in', [d.name for d in docs]], 'beep_etims_status': 'Signed'}), N)
