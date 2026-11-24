"""升级包元信息：sha256、包内版本解析、版本比较、URL 下载。"""
import hashlib
import os
import re
import tarfile
import time

import requests

import config

_PAYLOAD_OFFSET_RE = re.compile(rb"PAYLOAD_OFFSET=(\d+)")
_FILENAME_VERSION_RE = re.compile(r"v?(\d+\.\d+(?:\.\d+)?)")
_HEAD_BYTES = 12 * 1024


def sha256_file(path, chunk_size=1024 * 1024):
    """返回文件 sha256 的小写 hex。"""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tar_version(path):
    """从头部的 PAYLOAD_OFFSET 定位 tar.gz，流式找 ./VERSION；失败返回 None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(_HEAD_BYTES)
            match = _PAYLOAD_OFFSET_RE.search(head)
            if not match:
                return None
            offset = int(match.group(1))
            if offset < 2 or offset > os.path.getsize(path):
                return None
            # PAYLOAD_OFFSET 是 1-based，gzip 从 offset-1 开始
            f.seek(offset - 1)
            with tarfile.open(fileobj=f, mode="r:gz") as tf:
                for member in tf:
                    name = member.name[2:] if member.name.startswith("./") else member.name
                    if name != "VERSION":
                        continue
                    handle = tf.extractfile(member)
                    if handle is None:
                        continue
                    text = handle.read(4096).decode("utf-8", "replace")
                    version = text.splitlines()[0].split("@")[0].strip() if text.strip() else ""
                    return version or None
    except (OSError, tarfile.TarError, EOFError, ValueError):
        return None
    return None


def parse_package_version(path):
    """包内 ./VERSION 的版本号（'0.7.5@1794985457' → '0.7.5'）；失败用文件名兜底，再失败 None。"""
    version = _tar_version(path)
    if version:
        return version
    match = _FILENAME_VERSION_RE.search(os.path.basename(path or ""))
    return match.group(1) if match else None


def normalize_version(value):
    """去 v 前缀、取 @ 之前、去空白。"""
    if not value:
        return ""
    text = str(value).strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    return text.split("@")[0].strip()


def _version_tuple(value):
    parts = normalize_version(value).split(".")
    if not parts or any(not p.isdigit() for p in parts):
        return None
    nums = [int(p) for p in parts]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


def compare_versions(a, b):
    """
    比较两个版本号。

    Returns:
        1 = a 更高, -1 = a 更低, 0 = 相等, None = 无法判断方向
        （只有能解析成数字元组时才给方向；否则只认完全相等）
    """
    ta, tb = _version_tuple(a), _version_tuple(b)
    if ta is not None and tb is not None:
        if ta > tb:
            return 1
        if ta < tb:
            return -1
        return 0
    na, nb = normalize_version(a), normalize_version(b)
    if na and nb and na == nb:
        return 0
    return None


def download_package(url, dest_dir=None, progress_callback=None):
    """
    把远程升级包下载到本地（只下载一次，供批量分发）。

    Args:
        url: 升级包地址（http/https）
        dest_dir: 落盘目录，默认 config.PACKAGES_DIR
        progress_callback(received, total): total 未知时传 0
    Returns:
        str: 本地文件路径
    Raises:
        RuntimeError: 网络失败、写入失败或内容不是合法升级包
    """
    dest_dir = dest_dir or config.PACKAGES_DIR
    os.makedirs(dest_dir, exist_ok=True)

    name = os.path.basename(url.split("?")[0].rstrip("/"))
    name = name.replace("\\", "_")
    if not name:
        name = time.strftime("ota-%Y%m%d-%H%M%S.pkg")
    path = os.path.join(dest_dir, name)
    tmp_path = path + ".part"

    try:
        response = requests.get(url, stream=True, timeout=(10, 60))
        response.raise_for_status()
        total = int(response.headers.get("Content-Length") or 0)
        received = 0
        with open(tmp_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if not chunk:
                    continue
                f.write(chunk)
                received += len(chunk)
                if progress_callback:
                    progress_callback(received, total)
    except requests.exceptions.RequestException as e:
        _remove_quietly(tmp_path)
        raise RuntimeError(f"下载失败: {e}")
    except OSError as e:
        _remove_quietly(tmp_path)
        raise RuntimeError(f"写入文件失败: {e}")

    if parse_package_version(tmp_path) is None:
        _remove_quietly(tmp_path)
        raise RuntimeError("下载的文件不是有效的升级包")

    os.replace(tmp_path, path)
    return path


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass
