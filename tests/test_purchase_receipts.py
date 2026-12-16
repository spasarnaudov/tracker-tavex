import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FLASK_APP_DIRECTORY = PROJECT_ROOT / "apps" / "flask"
sys.path.insert(0, str(FLASK_APP_DIRECTORY))
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("APP_ENV", "test")

import app as application
import receipts as receipts_module


RECEIPT_URL = "/portfolio/purchases/1/receipt"


class PurchaseReceiptTests(unittest.TestCase):
    def setUp(self):
        application.app.config.update(TESTING=True, SECRET_KEY="test-secret-key")
        self.client = application.app.test_client()
        self.user = {
            "id": 7,
            "username": "receipt-user",
            "role": "user",
            "is_deleted": False,
            "active_session_token": "receipt-token",
            "active_session_expires_at": datetime.now() + timedelta(minutes=5),
        }

        with self.client.session_transaction() as session:
            session["user_id"] = self.user["id"]
            session["session_token"] = "receipt-token"

        self.tmp_dir = tempfile.TemporaryDirectory()
        self.uploads_dir = Path(self.tmp_dir.name)
        self._patches = (
            patch.object(application, "UPLOADS_DIR", self.uploads_dir),
            patch.object(receipts_module, "UPLOADS_DIR", self.uploads_dir),
            patch.object(application, "get_user_by_id", return_value=self.user),
            patch.object(application, "update_user_session"),
        )
        for active_patch in self._patches:
            active_patch.start()

    def tearDown(self):
        for active_patch in self._patches:
            active_patch.stop()
        self.tmp_dir.cleanup()

    def purchase(self, receipt_filename=None):
        return patch.object(
            application,
            "get_asset_purchase",
            return_value={"id": 1, "asset_id": 3, "receipt_filename": receipt_filename},
        )

    def upload(self, content, filename):
        return self.client.post(
            RECEIPT_URL,
            data={"asset_id": "3", "receipt": (io.BytesIO(content), filename)},
        )

    def test_upload_then_fetch_then_delete_round_trips_the_file(self):
        fake_image = b"\xff\xd8\xff fake jpeg bytes"

        with self.purchase(), \
                patch.object(application, "set_asset_purchase_receipt", return_value=True) as set_receipt:
            upload_response = self.upload(fake_image, "receipt.jpg")

        self.assertEqual(upload_response.status_code, 302)
        self.assertTrue(upload_response.location.endswith("/portfolio/holdings/3"))
        saved_files = list(self.uploads_dir.iterdir())
        self.assertEqual(len(saved_files), 1)
        self.assertTrue(saved_files[0].name.startswith("1-"))
        self.assertEqual(saved_files[0].read_bytes(), fake_image)
        saved_filename = saved_files[0].name
        set_receipt.assert_called_once_with(self.user["id"], 1, saved_filename)

        with self.purchase(saved_filename):
            fetch_response = self.client.get(RECEIPT_URL)

        self.assertEqual(fetch_response.status_code, 200)
        self.assertEqual(fetch_response.data, fake_image)
        fetch_response.close()

        with self.purchase(saved_filename), \
                patch.object(application, "clear_asset_purchase_receipt", return_value=True):
            delete_response = self.client.post(f"{RECEIPT_URL}/delete", data={"asset_id": "3"})

        self.assertEqual(delete_response.status_code, 302)
        self.assertEqual(list(self.uploads_dir.iterdir()), [])

    def test_upload_rejects_disallowed_extension(self):
        with self.purchase(), \
                patch.object(application, "set_asset_purchase_receipt") as set_receipt:
            response = self.upload(b"not an image", "receipt.txt")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(self.uploads_dir.iterdir()), [])
        set_receipt.assert_not_called()

    def test_upload_is_ignored_when_purchase_not_owned(self):
        with patch.object(application, "get_asset_purchase", return_value=None), \
                patch.object(application, "set_asset_purchase_receipt") as set_receipt:
            response = self.upload(b"bytes", "receipt.jpg")

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith("/portfolio"))
        self.assertEqual(list(self.uploads_dir.iterdir()), [])
        set_receipt.assert_not_called()

    def test_fetch_receipt_redirects_when_none_uploaded(self):
        with self.purchase():
            response = self.client.get(RECEIPT_URL)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith("/portfolio"))

    def test_upload_replaces_the_previous_file(self):
        old_file = self.uploads_dir / "1-old.jpg"
        old_file.write_bytes(b"old bytes")

        with self.purchase("1-old.jpg"), \
                patch.object(application, "set_asset_purchase_receipt", return_value=True):
            response = self.upload(b"new bytes", "receipt.png")

        self.assertEqual(response.status_code, 302)
        remaining_files = list(self.uploads_dir.iterdir())
        self.assertEqual(len(remaining_files), 1)
        self.assertFalse(old_file.exists())


if __name__ == "__main__":
    unittest.main()
