// Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).
frappe.ui.form.on('Beep SMS Settings', {
	refresh(frm) {
		frm.add_custom_button(__('Test the connection'), () => {
			frappe.call({ method: 'beep_etims.api.test_sms', freeze: true }).then(() => frm.reload_doc());
		});
	},
});
