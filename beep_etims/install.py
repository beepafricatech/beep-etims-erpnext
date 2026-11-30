# Custom fields the app adds (and removes when it is uninstalled): the KRA receipt on Sales Invoice, eTIMS codes on
# Item, Item Group, UOM, Item Tax Template and Account, and the customer's SMS consent.
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import frappe

REASONS = '\n'.join(['refund', 'damaged', 'missing_quantity', 'missing_data', 'wasted', 'raw_material_shortage', 'wrong_customer_pin',
                     'wrong_customer_name', 'wrong_amount', 'wrong_quantity', 'wrong_items', 'wrong_tax_type', 'other'])
LETTERS = '\nA\nB\nC\nD\nE'


def fields():
    ro = {'read_only': 1, 'allow_on_submit': 1, 'no_copy': 1}
    return {
        'Sales Invoice': [
            dict(fieldname='beep_etims_section', fieldtype='Section Break', label='KRA eTIMS', insert_after='terms', collapsible=1),
            dict(fieldname='beep_etims_status', fieldtype='Select', label='eTIMS', options='\nPending\nWaiting for KRA\nSigned\nNeeds attention',
                 insert_after='beep_etims_section', in_standard_filter=1, **ro),
            dict(fieldname='beep_kra_invoice_no', fieldtype='Data', label='KRA invoice number', insert_after='beep_etims_status', **ro),
            dict(fieldname='beep_etims_test', fieldtype='Check', label='TEST receipt', insert_after='beep_kra_invoice_no', **ro),
            dict(fieldname='beep_etims_error', fieldtype='Small Text', label='eTIMS problem', insert_after='beep_etims_test',
                 depends_on='eval:doc.beep_etims_status=="Needs attention"', **ro),
            dict(fieldname='beep_credit_reason', fieldtype='Select', label='Credit note reason (KRA)', options=REASONS, default='refund',
                 insert_after='beep_etims_error', depends_on='eval:doc.is_return', no_copy=1),
        ],
        'Item': [dict(fieldname='beep_item_class', fieldtype='Data', label='KRA item class', insert_after='item_group', length=10,
                      description="KRA's classification code (8 digits). Empty: the item group's, else the default in Beep eTIMS Settings.")],
        'Item Group': [dict(fieldname='beep_item_class', fieldtype='Data', label='KRA item class', insert_after='parent_item_group', length=10)],
        'UOM': [dict(fieldname='beep_kra_unit', fieldtype='Data', label='KRA unit code', insert_after='uom_name', length=5,
                     description="KRA's quantity unit code (code list 10), e.g. U, KG, LTR.")],
        'Item Tax Template': [dict(fieldname='beep_tax_type', fieldtype='Select', label='eTIMS tax type', options=LETTERS, insert_after='company',
                                   description='Empty: chosen by the rate (16% B, 8% E, 0% as set in Beep eTIMS Settings).')],
        'Account': [dict(fieldname='beep_tax_type', fieldtype='Select', label='eTIMS tax type', options=LETTERS, insert_after='tax_rate',
                         depends_on='eval:doc.account_type=="Tax"')],
        'Customer': [dict(fieldname='beep_sms_consent', fieldtype='Check', label='Agrees to SMS about invoices', insert_after='mobile_no',
                          description='SMS go only to customers who agreed and have a mobile number.')],
    }


def after_install():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    create_custom_fields(fields(), update=True)


def before_uninstall():
    for dt, fs in fields().items():
        for f in fs:
            name = frappe.db.get_value('Custom Field', {'dt': dt, 'fieldname': f['fieldname']})
            if name:
                frappe.delete_doc('Custom Field', name, ignore_permissions=True)
