"""Optional workspace-only routing for original images. Never change system networking."""
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
from ipaddress import IPv4Address
import ssl
from urllib.request import HTTPSHandler, ProxyHandler, build_opener

from image_manager.yande_source import _NoRedirects
from work_catalog_yaml.layout import feature_config_path
from work_catalog_yaml.yaml_io import load_yaml_string
from . import ledger


def original_opener():
    path = ledger.plain(feature_config_path("site-collection").with_name("providers.local.yaml"))
    if not path.exists():
        return None
    try:
        with path.open("rb") as stream:
            data = stream.read(4097)
        if len(data) > 4096:
            raise ValueError
        cfg = load_yaml_string(data.decode("utf-8-sig"))
        if (set(cfg) != {"schema_version", "yande_originals"} or
                type(cfg["schema_version"]) is not int or cfg["schema_version"] != 1):
            raise ValueError
        row = cfg["yande_originals"]
        if set(row) != {"proxy_port", "address"}:
            raise ValueError
        port = row["proxy_port"]
        if type(port) is not int or not 1 <= port <= 65535 or not isinstance(row["address"], str):
            raise ValueError
        address = IPv4Address(row["address"])
        if not address.is_global or address.is_multicast:
            raise ValueError
    except Exception:
        raise ValueError("原图连接设置无效，请检查站点收集的 providers.local.yaml") from None

    class ImageConnection(HTTPSConnection):
        def connect(self):
            if self.host != "files.yande.re" or self.port != 443:
                raise ValueError("原图主机不匹配")
            # Connect to the configured local forwarder but validate the public
            # hostname and certificate, including SNI, exactly as in direct mode.
            with closing(HTTPConnection("127.0.0.1", port, timeout=self.timeout)) as tunnel:
                tunnel.set_tunnel(str(address), 443)
                tunnel.connect()
                self.sock = self._context.wrap_socket(tunnel.sock, server_hostname=self.host)

    class OriginalHandler(HTTPSHandler):
        def https_open(self, req):
            if req.host != "files.yande.re":
                raise ValueError("仅允许 yande.re 原图")
            return self.do_open(ImageConnection, req, context=ssl.create_default_context())

    return build_opener(ProxyHandler({}), OriginalHandler(), _NoRedirects())
