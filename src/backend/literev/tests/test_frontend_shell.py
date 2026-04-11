from __future__ import annotations

import json
import tempfile

from pathlib import Path

from django.test import SimpleTestCase, override_settings

from literev.libs.frontend_shell import (
    FrontendAssetBundle,
    get_frontend_asset_bundle,
    reset_frontend_asset_bundle_cache,
)


class FrontendAssetBundleTests(SimpleTestCase):
    def tearDown(self) -> None:
        """Reset the asset cache after each test."""
        reset_frontend_asset_bundle_cache()
        super().tearDown()

    def test_returns_empty_bundle_when_manifest_is_missing(self) -> None:
        """Missing manifests should yield an unavailable asset bundle."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            manifest_path = Path(tmp_dir) / "asset-manifest.json"

            with override_settings(FRONTEND_ASSET_MANIFEST_PATH=manifest_path):
                bundle = get_frontend_asset_bundle()

        self.assertEqual(bundle, FrontendAssetBundle.empty())

    def test_normalizes_react_entrypoints_for_django_static(self) -> None:
        """CRA entrypoints should be normalized for Django's static tag."""
        manifest_data = {
            "entrypoints": [
                "static/css/main.1234.css",
                "static/js/main.5678.js",
            ]
        }

        with tempfile.TemporaryDirectory() as tmp_dir:
            manifest_path = Path(tmp_dir) / "asset-manifest.json"
            manifest_path.write_text(json.dumps(manifest_data))

            with override_settings(FRONTEND_ASSET_MANIFEST_PATH=manifest_path):
                bundle = get_frontend_asset_bundle()

        self.assertTrue(bundle.is_available)
        self.assertEqual(bundle.stylesheets, ("css/main.1234.css",))
        self.assertEqual(bundle.scripts, ("js/main.5678.js",))
