"""云端最新 OTA 包：查询 featured 版本、下载并按包内版本落盘/复用。"""
import os

import requests

import config
import ota_package


def parse_featured_response(payload):
    """
    解析 featured 接口响应。

    Returns:
        dict: {"version", "url", "release_date", "notes"}
    Raises:
        RuntimeError: 格式/字段不合法（中文原因）
    """
    if not isinstance(payload, dict):
        raise RuntimeError("云端返回格式异常（不是 JSON 对象）")
    code = payload.get("code")
    if code != 200:
        message = (payload.get("message") or payload.get("msg") or "").strip()
        raise RuntimeError(f"云端返回错误: {message or f'code={code}'}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("云端返回缺少 data 字段")
    version = (data.get("versionNumber") or "").strip()
    if not version:
        raise RuntimeError("云端未返回版本号")
    url = (data.get("imageUrl") or data.get("url") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        raise RuntimeError("云端未返回有效的升级包地址")
    return {
        "version": version,
        "url": url,
        "release_date": (data.get("releaseDate") or "").strip(),
        "notes": (data.get("softwareDesc") or "").strip(),
    }


def fetch_latest_release(url=None, timeout=None):
    """查询云端最新版本；任何失败抛 RuntimeError（中文原因）。"""
    url = url or config.CLOUD_OTA_CHECK_URL
    if timeout is None:
        timeout = config.CLOUD_OTA_TIMEOUT
    try:
        response = requests.get(url, timeout=timeout)
    except requests.exceptions.RequestException as e:
        raise RuntimeError(f"查询云端版本失败: {e}")
    if response.status_code != 200:
        raise RuntimeError(f"查询云端版本失败: HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("查询云端版本失败: 返回内容不是 JSON")
    return parse_featured_response(payload)


def download_release(release, dest_dir=None, progress_callback=None):
    """
    下载云端升级包到 packages/chenlong-ota-v<版本>.bin。

    同版本文件已存在且可解析时直接复用（不重新下载）；下载后以包内 VERSION
    为准命名（云端版本号与包内不一致时以包内为准）。

    Returns:
        (path, reused: bool)
    Raises:
        RuntimeError: 版本信息不完整、下载失败或内容不是合法升级包
    """
    version = (release.get("version") or "").strip()
    url = (release.get("url") or "").strip()
    if not version or not url:
        raise RuntimeError("云端版本信息不完整（缺少版本号或下载地址）")
    dest_dir = dest_dir or config.PACKAGES_DIR
    os.makedirs(dest_dir, exist_ok=True)

    target = _target_path(dest_dir, version)
    if os.path.isfile(target):
        existing = ota_package.parse_package_version(target)
        if existing and ota_package.compare_versions(existing, version) == 0:
            return target, True

    path = ota_package.download_package(url, dest_dir, progress_callback)
    actual = ota_package.parse_package_version(path)
    if not actual:
        _remove_quietly(path)
        raise RuntimeError("下载的文件不是有效的升级包")
    target = _target_path(dest_dir, actual)
    if os.path.abspath(path) != os.path.abspath(target):
        try:
            os.replace(path, target)
        except OSError as e:
            raise RuntimeError(f"保存升级包失败: {e}")
    return target, False


def _target_path(dest_dir, version):
    safe = version[1:] if version[:1] in ("v", "V") else version
    return os.path.join(dest_dir, f"chenlong-ota-v{safe}.bin")


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass
