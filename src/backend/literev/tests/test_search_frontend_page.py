from __future__ import annotations

import json
import tempfile

from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import resolve, reverse

from literev.views_public import (
    AuthenticatedFrontendView,
    authenticated_frontend_app,
)


class AuthenticatedFrontendRouteTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._temp_dir = tempfile.TemporaryDirectory()
        cls.manifest_path = Path(cls._temp_dir.name) / "asset-manifest.json"
        cls.manifest_path.write_text(
            json.dumps(
                {
                    "files": {
                        "main.css": "/static/css/main.test.css",
                        "main.js": "/static/js/main.test.js",
                    }
                }
            )
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temp_dir.cleanup()
        super().tearDownClass()

    def setUp(self) -> None:
        self.user = get_user_model().objects.create_user(
            username="search-view-user",
            email="search-view@example.com",
            password="secure-password",
        )

    def test_authenticated_routes_share_the_same_frontend_entry_view(
        self,
    ) -> None:
        for route_name in ["search", "running", "historicalpage"]:
            match = resolve(reverse(route_name))
            self.assertIs(match.func, authenticated_frontend_app)
            self.assertIs(match.func.view_class, AuthenticatedFrontendView)

    def test_authenticated_routes_redirect_guests_to_login(self) -> None:
        for route_name, next_path in [
            ("search", "/search/"),
            ("running", "/running/"),
            ("historicalpage", "/historicalpage/"),
        ]:
            response = self.client.get(reverse(route_name))
            self.assertEqual(response.status_code, 302)
            self.assertIn("/accounts/login/", response["Location"])
            self.assertIn(f"next={next_path}", response["Location"])

    def test_authenticated_search_route_renders_generic_frontend_template(
        self,
    ) -> None:
        self.client.force_login(self.user)

        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            response = self.client.get(reverse("search"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "generic.html")
        self.assertContains(response, 'id="root"')
        self.assertContains(response, "/static/css/main.test.css")
        self.assertContains(response, "/static/js/main.test.js")
        self.assertEqual(
            response.context["context"]["api"]["searchPreview"],
            "/api/project/search/preview/",
        )
        self.assertEqual(
            response.context["context"]["search"]["sources"][0]["value"],
            "chambre_administrative",
        )

    def test_running_route_exposes_running_and_delete_apis(self) -> None:
        self.client.force_login(self.user)

        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            response = self.client.get(reverse("running"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["context"]["api"]["runningProjects"],
            "/api/project/running/",
        )
        self.assertEqual(
            response.context["context"]["api"]["projectDeleteBase"],
            "/api/project/projects/",
        )

    def test_historical_route_exposes_historical_apis(self) -> None:
        self.client.force_login(self.user)

        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            response = self.client.get(reverse("historicalpage"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["context"]["api"]["historicalProjects"],
            "/api/project/historical/",
        )
        self.assertEqual(
            response.context["context"]["api"]["historicalDeleteAll"],
            "/api/project/historical/delete-all/",
        )
