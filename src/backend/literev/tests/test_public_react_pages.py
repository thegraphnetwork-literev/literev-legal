from __future__ import annotations

import json
import tempfile

from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from literev.services.frontend import reset_frontend_asset_bundle_cache


class PublicReactPageRouteTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        """Create a temporary frontend manifest for route tests."""
        super().setUpClass()
        cls._temp_dir = tempfile.TemporaryDirectory()
        cls.manifest_path = Path(cls._temp_dir.name) / "asset-manifest.json"
        cls.manifest_path.write_text(
            json.dumps(
                {
                    "entrypoints": [
                        "static/css/main.test.css",
                        "static/js/main.test.js",
                    ]
                }
            )
        )

    @classmethod
    def tearDownClass(cls) -> None:
        """Clean up the temporary manifest."""
        cls._temp_dir.cleanup()
        super().tearDownClass()

    def setUp(self) -> None:
        """Reset the asset cache before each request."""
        super().setUp()
        reset_frontend_asset_bundle_cache()

    def test_home_route_renders_react_shell(self) -> None:
        """The home route should render the React shell template."""
        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "react_shell.html")
        self.assertEqual(response.context["react_page_props"]["page"], "home")
        self.assertContains(response, 'id="root"')
        self.assertContains(response, "css/main.test.css")
        self.assertContains(response, "js/main.test.js")

    def test_team_route_renders_react_shell(self) -> None:
        """The team route should render the React shell template."""
        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            response = self.client.get(reverse("team"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "react_shell.html")
        self.assertEqual(response.context["react_page_props"]["page"], "team")

    def test_placeholder_routes_render_react_shell(self) -> None:
        """Placeholder public routes should no longer depend on missing templates."""
        route_names = ["product", "company", "blog"]

        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            for route_name in route_names:
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "react_shell.html")
                self.assertEqual(
                    response.context["react_page_props"]["page"], route_name
                )

    def test_shell_exposes_missing_assets_state(self) -> None:
        """The shell should expose when the React bundle is unavailable."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_manifest_path = Path(tmp_dir) / "asset-manifest.json"
            with override_settings(
                FRONTEND_ASSET_MANIFEST_PATH=missing_manifest_path
            ):
                response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["frontend_assets_missing"])
        self.assertContains(response, "makim reactjs.build")
