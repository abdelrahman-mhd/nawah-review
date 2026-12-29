"""Personal data: encrypted at rest, searchable by blind index, masked on screen."""
import base64
import os

from django.test import SimpleTestCase, TestCase

from apps.core.crypto import PIIKeyMissing, blind_index, decrypt, encrypt, mask
from apps.parties.models import Party

from .factories import make_company


def setUpModule():
    os.environ.setdefault("NAWAH_PII_KEY", base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("="))
    os.environ.setdefault("NAWAH_PII_INDEX_KEY",
                          base64.urlsafe_b64encode(b"i" * 32).decode().rstrip("="))


class CryptoTests(SimpleTestCase):
    def test_round_trip(self):
        token = encrypt("01012345678")
        self.assertNotIn("01012345678", token)
        self.assertEqual(decrypt(token), "01012345678")

    def test_blind_index_is_deterministic_and_searchable(self):
        self.assertEqual(blind_index("0101 234 5678"), blind_index("01012345678"))
        self.assertNotEqual(blind_index("01012345678"), blind_index("01012345679"))

    def test_mask_hides_the_middle(self):
        self.assertEqual(mask("01012345678"), "010*****678")
        self.assertEqual(mask("123"), "***")


class PartyPIITests(TestCase):
    def test_phone_is_encrypted_at_rest(self):
        company, _ = make_company()
        party = Party.objects.create(company=company, name="عميل خاص")
        party.set_phone("01012345678")
        party.save()

        raw = Party.objects.filter(pk=party.pk).values("phone_encrypted", "phone_hash").first()
        self.assertNotIn("01012345678", raw["phone_encrypted"])
        self.assertEqual(raw["phone_hash"], blind_index("01012345678"))
        self.assertEqual(Party.objects.get(phone_hash=blind_index("01012345678")).pk, party.pk)
        self.assertEqual(Party.objects.get(pk=party.pk).phone, "01012345678")

    def test_missing_key_fails_loudly(self):
        saved = os.environ.pop("NAWAH_PII_KEY", None)
        try:
            with self.assertRaises(PIIKeyMissing):
                encrypt("x")
        finally:
            if saved:
                os.environ["NAWAH_PII_KEY"] = saved
