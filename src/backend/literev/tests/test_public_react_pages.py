from __future__ import annotations

import json
import tempfile

from pathlib import Path

from django.test import SimpleTestCase, override_settings
from django.urls import resolve, reverse

from literev.libs.frontend_shell import reset_frontend_asset_bundle_cache
from literev.views_public import public_frontend_app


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

    def test_public_routes_share_the_same_frontend_entry_view(self) -> None:
        """All migrated public routes should resolve to one React entry view."""
        for route_name in ["home", "team", "product", "company", "blog"]:
            match = resolve(reverse(route_name))
            self.assertIs(match.func, public_frontend_app)

    def test_home_route_renders_react_shell(self) -> None:
        """The home route should render the shared React shell template."""
        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "react_shell.html")
        self.assertEqual(
            response.context["react_app_config"]["currentPath"], "/"
        )
        self.assertEqual(response.context["react_page_title"], "LiteRev Legal")
        self.assertContains(response, 'id="root"')
        self.assertContains(response, "css/main.test.css")
        self.assertContains(response, "js/main.test.js")

    def test_team_route_renders_react_shell(self) -> None:
        """The team route should render the shared React shell template."""
        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            response = self.client.get(reverse("team"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "react_shell.html")
        self.assertEqual(
            response.context["react_app_config"]["currentPath"], "/team/"
        )
        self.assertEqual(
            response.context["react_page_title"], "LiteRev Legal | Team"
        )

    def test_placeholder_routes_render_react_shell(self) -> None:
        """Placeholder public routes should no longer depend on missing templates."""
        route_titles = {
            "product": "LiteRev Legal | Product",
            "company": "LiteRev Legal | Company",
            "blog": "LiteRev Legal | Blog",
        }

        with override_settings(
            FRONTEND_ASSET_MANIFEST_PATH=self.manifest_path
        ):
            for route_name, expected_title in route_titles.items():
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "react_shell.html")
                self.assertEqual(
                    response.context["react_app_config"]["currentPath"],
                    reverse(route_name),
                )
                self.assertEqual(
                    response.context["react_page_title"], expected_title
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
