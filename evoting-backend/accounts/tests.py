
from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import Admin, AdminOTP


class AdminLoginTests(APITestCase):

    def setUp(self):
        self.admin = Admin.objects.create_user(
            username="testadmin",
            email="testadmin@example.com",
            password="TestPassword123",
            role="election_admin",
        )

    def login_with_valid_password(self):
        with patch("accounts.views.send_mail"), \
             patch("accounts.views.secrets.randbelow", return_value=123456):
            response = self.client.post(
                "/api/admin/login",
                {
                    "username": "testadmin",
                    "password": "TestPassword123",
                },
                format="json",
            )
        return response

    def test_login_with_wrong_password(self):
        response = self.client.post(
            "/api/admin/login",
            {
                "username": "testadmin",
                "password": "WrongPassword123",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_valid_password_generates_otp(self):
        response = self.login_with_valid_password()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["otp_required"])
        self.assertIn("otp_session", response.data)

        self.assertTrue(
            AdminOTP.objects.filter(admin=self.admin, used=False).exists()
        )

    def test_new_login_invalidates_previous_otp(self):
        self.login_with_valid_password()
        first_otp = AdminOTP.objects.get(admin=self.admin)

        self.login_with_valid_password()
        first_otp.refresh_from_db()

        self.assertTrue(first_otp.used)
        self.assertEqual(
            AdminOTP.objects.filter(admin=self.admin, used=False).count(),
            1,
        )

    def test_wrong_otp_increments_attempt_count(self):
        login_response = self.login_with_valid_password()

        response = self.client.post(
            "/api/admin/verify-otp",
            {
                "otp_session": login_response.data["otp_session"],
                "otp": "000000",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        otp_record = AdminOTP.objects.get(admin=self.admin)
        self.assertEqual(otp_record.attempts, 1)

    def test_expired_otp_is_rejected(self):
        login_response = self.login_with_valid_password()

        otp_record = AdminOTP.objects.get(admin=self.admin)
        otp_record.expires_at = timezone.now() - timedelta(minutes=1)
        otp_record.save()

        response = self.client.post(
            "/api/admin/verify-otp",
            {
                "otp_session": login_response.data["otp_session"],
                "otp": "123456",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_otp_locked_after_maximum_attempts(self):
        login_response = self.login_with_valid_password()

        otp_record = AdminOTP.objects.get(admin=self.admin)
        otp_record.attempts = 5
        otp_record.save()

        response = self.client.post(
            "/api/admin/verify-otp",
            {
                "otp_session": login_response.data["otp_session"],
                "otp": "123456",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_correct_otp_returns_jwt_tokens(self):
        login_response = self.login_with_valid_password()

        response = self.client.post(
            "/api/admin/verify-otp",
            {
                "otp_session": login_response.data["otp_session"],
                "otp": "123456",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)
        self.assertEqual(response.data["role"], "election_admin")

    def test_otp_cannot_be_reused(self):
        login_response = self.login_with_valid_password()

        payload = {
            "otp_session": login_response.data["otp_session"],
            "otp": "123456",
        }

        first_response = self.client.post(
            "/api/admin/verify-otp", payload, format="json"
        )
        second_response = self.client.post(
            "/api/admin/verify-otp", payload, format="json"
        )

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            second_response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_logout_blacklists_refresh_token(self):
        refresh = RefreshToken.for_user(self.admin)

        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            "/api/admin/logout",
            {"refresh": str(refresh)},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )
