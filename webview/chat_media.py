"""Recognize model image data and retrieve public images on a user's action."""

import ipaddress
import re
import socket
import ssl
from urllib.parse import urljoin, urlsplit

import urllib3

from search_bridge import BridgeError, valid_url


IMAGE_DATA = re.compile(r"data:(image/[a-z0-9.+-]{1,48});base64,([A-Za-z0-9+/_-]+={0,2})", re.IGNORECASE)
DOWNLOAD_LIMIT = 12 * 1024 * 1024


def fetch_public_image(url):
    """Fetch a bounded payload from a pinned public address without credentials."""
    for _ in range(4):
        if not isinstance(url, str) or len(url) > 4000 or not valid_url(url):
            break
        target = urlsplit(url)
        try:
            port = target.port or (443 if target.scheme == "https" else 80)
            host = target.hostname.encode("idna").decode("ascii")
            addresses = sorted({entry[4][0] for entry in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
            networks = [ipaddress.ip_address(address) for address in addresses]
        except (OSError, UnicodeError, ValueError):
            break
        if not addresses or any(not address.is_global or address.is_multicast for address in networks):
            break

        if target.scheme == "https":
            pool = urllib3.HTTPSConnectionPool(addresses[0], port, ssl_context=ssl.create_default_context(),
                                               assert_hostname=host, server_hostname=host)
        else:
            pool = urllib3.HTTPConnectionPool(addresses[0], port)
        authority = f"[{host}]" if ":" in host else host
        if target.port:
            authority += ":" + str(port)
        resource = target.path or "/"
        if target.query:
            resource += "?" + target.query
        try:
            with pool.request("GET", resource, headers={"Host": authority, "Accept": "image/*",
                                                        "Accept-Encoding": "identity"},
                              timeout=urllib3.Timeout(connect=3, read=4, total=7),
                              redirect=False, retries=False, preload_content=False) as response:
                if response.status in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                    url = urljoin(url, response.headers["Location"])
                    continue
                content_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
                if response.status != 200 or not (content_type.startswith("image/")
                                                  or content_type == "application/octet-stream"):
                    break
                data = bytearray()
                for chunk in response.stream(65536, decode_content=False):
                    data.extend(chunk)
                    if len(data) > DOWNLOAD_LIMIT:
                        raise BridgeError(400, "图片超出下载大小限制。")
                if data:
                    return bytes(data), content_type
        except (OSError, ValueError, urllib3.exceptions.HTTPError):
            break
        finally:
            pool.close()
    raise BridgeError(400, "无法从该网址读取可复制的图片。")
