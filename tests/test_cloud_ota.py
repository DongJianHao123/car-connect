"""云端最新 OTA 包：响应解析、查询、下载/复用（不访问真实云端）。"""
import io
import os
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests

import cloud_ota


def make_fake_package(directory, version="0.7.6",
                      filename="chenlong-ota-v0.7.6.bin"):
    """最小合法升级包（sh 头 + gzip tar(含 ./VERSION)），与 test_ota 同构。"""
    version_bytes = f"{version}@1795500000\n".encode("utf-8")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("./VERSION")
        info.size = len(version_bytes)
        tf.addfile(info, io.BytesIO(version_bytes))
    payload = buf.getvalue()
    template = b"#!/bin/sh\n# fake ota installer\nPAYLOAD_OFFSET=%07d\n"
    head_len = len(template % 0)
    path = os.path.join(directory, filename)
    with open(path, "wb") as f:
        f.write((template % (head_len + 1)) + payload)
    return path


def featured(version="v0.7.6", url="https://oss.example.com/pkg.bin",
             date="2026-11-23", notes="修复中文 WiFi"):
    return {"code": 200, "message": "success",
            "data": {"versionNumber": version, "imageUrl": url,
                     "releaseDate": date, "softwareDesc": notes}}


class _Resp:
    def __init__(self, status_code=200, payload=None, json_error=False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("no json")
        return self._payload


class ParseFeaturedResponseTest(unittest.TestCase):
    def test_ok(self):
        release = cloud_ota.parse_featured_response(featured())
        self.assertEqual(release["version"], "v0.7.6")
        self.assertEqual(release["url"], "https://oss.example.com/pkg.bin")
        self.assertEqual(release["release_date"], "2026-11-23")
        self.assertEqual(release["notes"], "修复中文 WiFi")

    def test_code_not_200(self):
        payload = {"code": 500, "message": "server error"}
        with self.assertRaises(RuntimeError) as ctx:
            cloud_ota.parse_featured_response(payload)
        self.assertIn("server error", str(ctx.exception))

    def test_missing_data(self):
        with self.assertRaises(RuntimeError):
            cloud_ota.parse_featured_response({"code": 200})

    def test_missing_version(self):
        payload = featured(version="")
        with self.assertRaises(RuntimeError):
            cloud_ota.parse_featured_response(payload)

    def test_missing_url(self):
        payload = featured(url="")
        with self.assertRaises(RuntimeError):
            cloud_ota.parse_featured_response(payload)

    def test_url_must_be_http(self):
        payload = featured(url="ftp://oss.example.com/pkg.bin")
        with self.assertRaises(RuntimeError):
            cloud_ota.parse_featured_response(payload)


class FetchLatestReleaseTest(unittest.TestCase):
    def _fetch(self, response=None, exc=None):
        def fake_get(url, timeout=None):
            if exc is not None:
                raise exc
            return response

        with mock.patch.object(cloud_ota.requests, "get", fake_get):
            return cloud_ota.fetch_latest_release()

    def test_ok(self):
        release = self._fetch(_Resp(payload=featured()))
        self.assertEqual(release["version"], "v0.7.6")

    def test_http_error(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._fetch(_Resp(status_code=500))
        self.assertIn("HTTP 500", str(ctx.exception))

    def test_non_json(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._fetch(_Resp(json_error=True))
        self.assertIn("不是 JSON", str(ctx.exception))

    def test_network_error(self):
        with self.assertRaises(RuntimeError) as ctx:
            self._fetch(exc=requests.exceptions.ConnectionError("boom"))
        self.assertIn("查询云端版本失败", str(ctx.exception))


class DownloadReleaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_reuses_same_version_package(self):
        path = make_fake_package(self.dir, "0.7.6")
        with mock.patch.object(cloud_ota.ota_package, "download_package",
                               side_effect=AssertionError("不应下载")):
            got, reused = cloud_ota.download_release(
                {"version": "v0.7.6", "url": "https://x/y"}, dest_dir=self.dir)
        self.assertEqual(got, path)
        self.assertTrue(reused)

    def test_downloads_and_renames_to_package_version(self):
        def fake_download(url, dest_dir=None, progress_callback=None):
            return make_fake_package(dest_dir, "0.7.6", "20261123_174267")

        with mock.patch.object(cloud_ota.ota_package, "download_package",
                               side_effect=fake_download):
            got, reused = cloud_ota.download_release(
                {"version": "v0.7.6", "url": "https://x/y"}, dest_dir=self.dir)
        self.assertFalse(reused)
        self.assertEqual(os.path.basename(got), "chenlong-ota-v0.7.6.bin")
        self.assertTrue(os.path.isfile(got))

    def test_package_version_wins_over_cloud_version(self):
        def fake_download(url, dest_dir=None, progress_callback=None):
            return make_fake_package(dest_dir, "0.7.5", "cloud-v0.8.0")

        with mock.patch.object(cloud_ota.ota_package, "download_package",
                               side_effect=fake_download):
            got, _ = cloud_ota.download_release(
                {"version": "v0.8.0", "url": "https://x/y"}, dest_dir=self.dir)
        self.assertEqual(os.path.basename(got), "chenlong-ota-v0.7.5.bin")

    def test_download_error_propagates(self):
        with mock.patch.object(cloud_ota.ota_package, "download_package",
                               side_effect=RuntimeError("下载失败: 403")):
            with self.assertRaises(RuntimeError) as ctx:
                cloud_ota.download_release(
                    {"version": "v0.7.6", "url": "https://x/y"},
                    dest_dir=self.dir)
        self.assertIn("下载失败", str(ctx.exception))
