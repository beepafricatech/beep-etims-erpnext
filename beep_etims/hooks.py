# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).
app_name = "beep_etims"
app_title = "Beep Tax"
app_publisher = "Beep Africa Technologies Limited"
app_description = "Every submitted Sales Invoice signed by KRA eTIMS through Beep Tax; invoice SMS through Beep SMS"
app_email = "support@beepafrica.com"
app_license = "GPL-3.0-or-later"
required_apps = ["erpnext"]

after_install = "beep_etims.install.after_install"
after_migrate = "beep_etims.install.after_install"
before_uninstall = "beep_etims.install.before_uninstall"

doc_events = {
    "Sales Invoice": {
        "validate": "beep_etims.events.keep_receipt",
        "before_update_after_submit": "beep_etims.events.keep_receipt",
        "on_submit": "beep_etims.events.sales_invoice_submitted",
        "before_cancel": "beep_etims.events.sales_invoice_before_cancel",
    },
    "Payment Entry": {"on_submit": "beep_etims.events.payment_entry_submitted"},
}

scheduler_events = {
    "cron": {"* * * * *": ["beep_etims.tasks.send_queue"]},
    "daily": ["beep_etims.tasks.forget_events"],
}

# ERPNext's own SMS (SMS Center, notifications by SMS, ...) through Beep SMS when "Send ERPNext's own SMS through
# Beep SMS" is on (Beep SMS Settings): sms_gateway.install patches SMS Settings' gateway call in every web request and
# background job.
before_request = ["beep_etims.sms_gateway.install"]
before_job = ["beep_etims.sms_gateway.install"]

jinja = {"methods": ["beep_etims.printing.beep_etims_block"]}

doctype_js = {"Sales Invoice": "public/js/sales_invoice.js"}
