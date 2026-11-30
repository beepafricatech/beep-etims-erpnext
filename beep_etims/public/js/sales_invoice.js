// Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).
// "Send to eTIMS again" on a Sales Invoice whose eTIMS document needs attention (never a new document: the same one,
// with a new key only after a refusal that left nothing at Beep).
frappe.ui.form.on('Sales Invoice', {
	refresh(frm) {
		if (frm.doc.docstatus === 1 && frm.doc.beep_etims_status === 'Needs attention') {
			frm.add_custom_button(__('Send to eTIMS again'), () => {
				frappe.call({ method: 'beep_etims.api.retry', args: { invoice: frm.doc.name }, freeze: true })
					.then(() => frm.reload_doc());
			});
		}
	},
});
