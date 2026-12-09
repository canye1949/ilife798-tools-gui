# -*- coding: utf-8 -*-
"""Offline wallet exchange regression: fake transport, no real credentials or requests."""
import json
import os
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from ilife798_gui_exchange import BatchExchangeDialog, ExchangeDialog, ExchangeWorker, exchange_amount, wallet_options
from ilife798_pc import APP_TYPE_DEVICE, Client


def wait_for_idle(dialog):
    deadline = time.monotonic() + 3
    while dialog.active and time.monotonic() < deadline:
        QTest.qWait(10)
    return not dialog.active


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.client = Client("https://example.invalid", "", "")
        self.client._call = Mock()

    def test_request_and_exact_bill(self):
        call = self.client._call
        call.side_effect = map(json.dumps, [
            {"code": 0, "data": {"sn": "B 1"}},
            {"code": 0, "data": {"bill": {"id": "wrong", "status": 3}}},
            {"code": 0, "data": {"bill": {"id": "B 1", "status": 2}}},
            {"code": 0, "data": {"bill": {"id": "B 1", "status": 3}}},
        ])
        result = self.client.exchange_score("fake", "endpoint", 100)
        self.assertEqual(result, {"state": "pending", "bill_id": "B 1"})
        method, path, headers, body = call.call_args.args
        self.assertEqual((method, path), ("POST", "acc/score/score-use"))
        self.assertEqual(body, {"ep": {"id": "endpoint"}, "score": 100, "type": 1})
        self.assertEqual(headers["ApplicationType"], APP_TYPE_DEVICE)
        self.assertFalse(self.client.exchange_bill_completed("fake", "B 1"))
        self.assertFalse(self.client.exchange_bill_completed("fake", "B 1"))
        self.assertTrue(self.client.exchange_bill_completed("fake", "B 1"))
        self.assertEqual(call.call_args.args[:2], ("GET", "bill/view-full?id=B+1"))

    def test_ambiguous_submit_is_not_retried(self):
        self.client._call.side_effect = TimeoutError
        self.assertEqual(self.client.exchange_score("fake", "endpoint", 100),
                         {"state": "pending", "bill_id": ""})
        self.client._call.assert_called_once()

    def test_preflight_and_read_only_recheck(self):
        client = Mock()
        client.points_raw.return_value = {"valid": 50}
        client.wallet_owner.return_value = {"active": {"eid": "e1"}}
        worker = ExchangeWorker(lambda: client, "fake", "submit", None, eid="e1", score=100)
        worker.run()
        self.assertEqual(worker.result["state"], "insufficient")
        worker = ExchangeWorker(lambda: client, "fake", "check", None, bill_id="bill")
        client.exchange_bill_completed.return_value = False
        worker.run()
        self.assertEqual(worker.result, {"state": "pending", "bill_id": "bill"})
        client.exchange_score.assert_not_called()

    def test_whole_yuan_and_all_rounding(self):
        for mode, quantity, available, expected in [
            ("whole", 3, 3478, 3000), ("whole", 4, 3478, 0),
            ("whole", 0, 3478, 0), ("all", 1, 3478, 3400),
            ("all", 1, 100, 100), ("all", 1, 99, 0), ("all", 1, None, 0),
            ("small", 1, 100, 100),
        ]:
            with self.subTest(mode=mode, quantity=quantity, available=available):
                self.assertEqual(exchange_amount(mode, quantity, available), expected)

    def test_all_rechecks_changed_amount_without_writing(self):
        client = Mock()
        client.points_raw.return_value = {"valid": 3500}
        client.wallet_owner.return_value = {"active": {"eid": "e1"}}
        worker = ExchangeWorker(lambda: client, "fake", "submit", None, eid="e1", score=3400, all_points=True)
        worker.run()
        self.assertEqual(worker.result["state"], "changed")
        client.exchange_score.assert_not_called()

    def test_whole_and_all_preview_exact_total(self):
        with patch.object(ExchangeDialog, "load"):
            dialog = ExchangeDialog("Test", "fake")
        dialog._show_snapshot({"available": 3478, "wallets": [{"eid": "e1"}]})
        dialog.wallet.setCurrentIndex(0)
        dialog.amount.setCurrentIndex(1)
        dialog.quantity.setValue(3)
        self.assertTrue(dialog.submit.isEnabled())
        self.assertIn("预计剩余 478", dialog.details.text())
        dialog.quantity.setValue(4)
        self.assertFalse(dialog.submit.isEnabled())
        dialog.amount.setCurrentIndex(2)
        self.assertTrue(dialog.submit.isEnabled())
        self.assertIn("预计剩余 78", dialog.details.text())
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes), patch.object(dialog, "_start") as start:
            dialog.confirm()
        self.assertEqual(start.call_args.kwargs, {"eid": "e1", "score": 3400, "all_points": True})
        dialog.close()

    def test_success_submits_once_and_refreshes(self):
        client = Mock()
        client.points_raw.side_effect = [{"valid": 1000}, {"valid": 900}]
        client.wallet_owner.return_value = {"active": {"eid": "e1"}}
        client.exchange_score.return_value = {"state": "pending", "bill_id": "bill"}
        client.exchange_bill_completed.return_value = True
        worker = ExchangeWorker(lambda: client, "fake", "submit", None, eid="e1", score=100)
        worker.run()
        client.exchange_score.assert_called_once_with("fake", "e1", 100)
        client.exchange_bill_completed.assert_called_once_with("fake", "bill")
        self.assertEqual(worker.result["state"], "completed")
        self.assertEqual(worker.result["snapshot"]["available"], 900)

    def test_ambiguous_wallet_endpoint_not_offered(self):
        active = {"id": "w1", "eid": "e1", "owner_id": "a"}
        self.assertEqual(wallet_options({"active": active, "wallets": [active]}), [active])
        self.assertEqual(wallet_options({"active": active, "wallets": [dict(active, id="w2")]}), [])

    def test_cancel_confirmation_does_not_submit(self):
        with patch.object(ExchangeDialog, "load"):
            dialog = ExchangeDialog("Test", "fake")
        dialog._show_snapshot({"available": 1000, "wallets": [{"eid": "e1"}]})
        dialog.wallet.setCurrentIndex(0)
        dialog.amount.setCurrentIndex(0)
        self.assertTrue(dialog.submit.isEnabled())
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.No), patch.object(dialog, "_start") as start:
            dialog.confirm()
        start.assert_not_called()
        self.assertFalse(dialog.pending)
        dialog.close()

    def test_batch_preview_and_pending_stop(self):
        accounts = [{"uid": str(i), "token": "token%d" % i, "label": "Account %d" % i}
                    for i in range(1, 5)]
        client = Mock()
        client.points_raw.return_value = {"valid": 3478}
        client.wallet_owner.return_value = {"active": {"eid": "e1", "name": "Wallet"}}
        client.exchange_score.side_effect = [
            {"state": "pending", "bill_id": "completed-bill"},
            {"state": "pending", "bill_id": "pending-bill"},
        ]
        client.exchange_bill_completed.side_effect = [True, False]
        records = {"4": {"eid": "e1", "bill_id": "older-bill"}}

        def pending_for(uid):
            def save(record):
                records[uid] = dict(record)
                return True
            return records.get(uid, {}), save

        dialog = BatchExchangeDialog(accounts, pending_for, factory=lambda: client)
        try:
            self.assertTrue(wait_for_idle(dialog))
            self.assertEqual(dialog.ready(), [0, 1, 2])
            self.assertEqual(dialog.table.item(0, 2).text(), "3400")
            self.assertEqual(dialog.table.item(0, 4).text(), "78")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                dialog.confirm()
            client.exchange_score.assert_not_called()
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                dialog.confirm()
            self.assertTrue(wait_for_idle(dialog))
            self.assertEqual([call.args for call in client.exchange_score.call_args_list],
                             [("token1", "e1", 3400), ("token2", "e1", 3400)])
            self.assertEqual([row["state"] for row in dialog.rows],
                             ["completed", "pending", "not_run", "skip"])
            self.assertFalse(records["1"])
            self.assertEqual(records["2"]["bill_id"], "pending-bill")
            self.assertNotIn("3", records)
        finally:
            dialog.request_stop()
            wait_for_idle(dialog)
            dialog.close()

    def test_batch_skips_when_current_wallet_changes(self):
        client = Mock()
        client.points_raw.return_value = {"valid": 1000}
        client.wallet_owner.return_value = {
            "active": {"eid": "new"}, "wallets": [{"eid": "old"}],
        }
        worker = ExchangeWorker(lambda: client, "fake", "submit", None, eid="old", score=1000,
                                all_points=True, expected_active=("old", "", ""))
        worker.run()
        self.assertEqual(worker.result["state"], "unavailable")
        client.exchange_score.assert_not_called()

    def test_remembered_pending_blocks_resubmission(self):
        dialog = ExchangeDialog("Test", "fake", pending={"eid": "e1", "bill_id": "bill"})
        self.assertFalse(dialog.submit.isEnabled())
        self.assertTrue(dialog.check.isEnabled())
        dialog.close()


if __name__ == "__main__":
    app = QApplication([])
    unittest.main()
