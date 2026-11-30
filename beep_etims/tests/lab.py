# The test company for tests/erp/run-erpnext.sh: "Umoja Traders" in Kenya (KES), set up once with ERPNext's own setup
# wizard. Run: bench --site <test site> execute beep_etims.tests.lab.setup  (never on a real site).
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import frappe


def setup():
    if not frappe.conf.get('allow_tests'):
        frappe.throw('Only on a test site (allow_tests).')
    if frappe.db.exists('Company', 'Umoja Traders'):
        return 'exists'
    from frappe.desk.page.setup_wizard.setup_wizard import setup_complete
    setup_complete({'currency': 'KES', 'full_name': 'Test Admin', 'company_name': 'Umoja Traders', 'timezone': 'Africa/Nairobi',
                    'company_abbr': 'UT', 'industry': 'Retail', 'country': 'Kenya', 'fy_start_date': '2026-01-01',
                    'fy_end_date': '2026-12-31', 'language': 'english', 'company_tagline': 'Test', 'email': 'admin@umoja.example',
                    'password': 'admin_lab_pw', 'chart_of_accounts': 'Standard'})
    frappe.db.commit()
    return 'created'
