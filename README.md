# Beep eTIMS for ERPNext

A Frappe app (`beep_etims`) for ERPNext 15: every submitted **Sales Invoice** is signed by KRA eTIMS through the
**Beep eTIMS API**, returns (credit notes) become eTIMS credit notes, and the KRA invoice number, receipt numbers,
signature and QR code are printed on the invoice. A queue with retries means ERPNext never waits for Beep or KRA.
**Beep SMS**: an SMS to the customer when an invoice is submitted or paid (only customers who agreed), and ERPNext's
own SMS (SMS Center, notifications) sent through Beep SMS.

Install: `bench get-app <this repository or the release zip>`, `bench --site <site> install-app beep_etims`.
Set up: **Beep eTIMS Settings** (one per company) and **Beep SMS Settings**. Help: beepafrica.com knowledge base,
"Beep eTIMS for ERPNext". Licence: GPL-3.0-or-later. © 2026 Beep Africa Technologies Limited.
