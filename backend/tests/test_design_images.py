import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.api.routes import design_asset, design_image
from app.collectors.design import card_html
from app.services import design_images


class DesignImagesTests(unittest.TestCase):
    def test_save_once_and_serve_cover_from_disk(self):
        url = "https://cdn.dribbble.com/cover.png?w=800&v=1"
        body = card_html(url, "作品介绍")
        image = io.BytesIO()
        Image.new("RGB", (2000, 1000), "teal").save(image, "PNG")
        requests = []

        def upstream(request):
            requests.append(str(request.url))
            return httpx.Response(200, headers={"Content-Type": "image/png"}, content=image.getvalue())

        with tempfile.TemporaryDirectory() as directory, patch.object(design_images.settings, "data_dir", Path(directory)):
            with patch.object(design_images, "http_client", return_value=httpx.Client(transport=httpx.MockTransport(upstream))):
                self.assertNotIn("<img", design_images.local_html(body))
                self.assertEqual(design_images.cache_covers([body, body]), 1)
                self.assertEqual(design_images.cache_covers([body]), 0)
            self.assertEqual(requests, [url])
            key = design_images.key_for(url)
            local = f"/api/design/assets/{key}.webp"
            self.assertIn(local, design_images.local_html(body))
            self.assertNotIn("cdn.dribbble.com", design_images.local_html(body))

            app = FastAPI()
            app.get("/api/design/assets/{key}.webp")(design_asset)
            app.get("/api/design/image")(design_image)
            with TestClient(app) as client, patch.object(design_images, "http_client") as network:
                result = client.get(local)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers["content-type"], "image/webp")
                with Image.open(io.BytesIO(result.content)) as cover:
                    self.assertEqual(cover.size, (1600, 800))
                self.assertEqual(client.get("/api/design/image", params={"url": url}).content, result.content)
                self.assertEqual(client.get("/api/design/assets/missing.webp").status_code, 404)
                network.assert_not_called()

    def test_redirect_to_an_unapproved_host_is_skipped(self):
        url = "https://www.awwwards.com/cover.png"
        requests = []

        def upstream(request):
            requests.append(str(request.url))
            return httpx.Response(302, headers={"Location": "https://example.invalid/cover.png"})

        with tempfile.TemporaryDirectory() as directory, patch.object(design_images.settings, "data_dir", Path(directory)):
            with patch.object(design_images, "http_client", return_value=httpx.Client(transport=httpx.MockTransport(upstream))):
                self.assertEqual(design_images.cache_covers([card_html(url, "正文")]), 0)
            self.assertEqual(requests, [url])
            self.assertEqual(list(Path(directory).iterdir()), [])
