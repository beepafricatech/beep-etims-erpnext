// Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).
frappe.ui.form.on('Beep eTIMS Settings', {
	refresh(frm) {
		if (frm.is_new()) return;
		frappe.call({ method: 'beep_etims.api.problem', args: { company: frm.doc.company } })
			.then((r) => r.message && frm.set_intro(frappe.utils.escape_html(r.message), 'orange'));
		frm.add_custom_button(__('Test the connection'), () => {
			frappe.call({ method: 'beep_etims.api.test_connection', args: { company: frm.doc.company }, freeze: true })
				.then(() => frm.reload_doc());
		});
		frm.add_custom_button(__('Send waiting documents now'), () => {
			frappe.call({ method: 'beep_etims.api.send_now', freeze: true }).then((r) => frappe.show_alert(JSON.stringify(r.message || {})));
		});
	},
});
