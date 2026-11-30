# The scheduler (every minute) and the background job after each submit: send what is due, oldest first.
# Copyright (C) 2026 Beep Africa Technologies Limited. GPL-3.0-or-later (see license.txt).

import time

import frappe

from beep_etims import platform as pf
from beep_etims.beep_core.worker import Worker


def send_queue(seconds=45, limit=500):
    if not frappe.db.exists('DocType', 'Beep eTIMS Job'):
        return {}
    p = pf.FrappePlatform()
    done = Worker(pf.store(), p).run('', limit, seconds)
    p.commit()
    return done


def forget_events():
    pf.store().forget_events(int(time.time()) - 35 * 86400)
    frappe.db.commit()  # nosemgrep
