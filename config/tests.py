from django.test import TestCase


class ForwardedPrefixTests(TestCase):
    def test_redirect_carries_prefix(self):
        res = self.client.get("/admin/", HTTP_X_FORWARDED_PREFIX="/rolling")
        self.assertEqual(res["Location"], "/rolling/admin/login/?next=/rolling/admin/")

    def test_no_prefix_left_over_from_an_earlier_request(self):
        self.client.get("/admin/", HTTP_X_FORWARDED_PREFIX="/rolling")
        self.assertEqual(self.client.get("/admin/")["Location"], "/admin/login/?next=/admin/")
