"""
Verificación de activos estáticos, accesibilidad y resiliencia del frontend de Eón AI.
"""

from html.parser import HTMLParser
import importlib.util
import os
import pytest

_current_dir = os.path.dirname(os.path.abspath(__file__))
_web_dir = os.path.dirname(_current_dir)
_static_dir = os.path.join(_web_dir, "static")
_server_path = os.path.join(_web_dir, "server.py")

_spec = importlib.util.spec_from_file_location("web_server_frontend", _server_path)
_server_mod = importlib.util.module_from_spec(_spec)
try:
    _spec.loader.exec_module(_server_mod)
except Exception:
    _server_mod = None


class _HtmlValidator(HTMLParser):
    VOID_TAGS = {
        "meta", "link", "input", "br", "hr", "img",
        "source", "area", "base", "col", "embed", "param", "track", "wbr",
    }

    def __init__(self):
        super().__init__()
        self.stack = []
        self.errors = []
        self.inputs = {}
        self.icon_hrefs = []
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if tag == "link" and "icon" in (attr_map.get("rel") or ""):
            self.icon_hrefs.append(attr_map.get("href", ""))
        if tag == "input" and attr_map.get("id"):
            self.inputs[attr_map["id"]] = attr_map
        if tag == "script" and attr_map.get("src"):
            self.scripts.append(attr_map["src"])
        if tag not in self.VOID_TAGS:
            self.stack.append((tag, self.getpos()[0]))

    def handle_endtag(self, tag):
        if tag in self.VOID_TAGS:
            return
        if not self.stack or self.stack[-1][0] != tag:
            self.errors.append((tag, self.getpos()[0], self.stack[-1] if self.stack else None))
        else:
            self.stack.pop()


def test_index_html_structure_favicon_and_autocomplete():
    index_path = os.path.join(_static_dir, "index.html")
    with open(index_path, "r", encoding="utf-8") as fh:
        html = fh.read()

    parser = _HtmlValidator()
    parser.feed(html)

    assert not parser.errors, f"Etiquetas HTML desbalanceadas: {parser.errors}"
    assert not parser.stack, f"Etiquetas HTML sin cerrar: {parser.stack}"
    assert "/favicon.svg" in parser.icon_hrefs
    assert "/favicon.ico" in parser.icon_hrefs

    assert parser.inputs["sso-email"].get("autocomplete") == "email"
    assert parser.inputs["sso-password"].get("autocomplete") == "current-password"
    assert parser.inputs["sso-mfa-code"].get("autocomplete") == "one-time-code"

    assert parser.scripts[0] == "js/api.js", "js/api.js debe cargarse primero"
    assert "js/app.js" in parser.scripts
    assert "js/alchemy.js" in parser.scripts


def test_dashboard_html_no_duplicate_class_and_has_favicon():
    dash_path = os.path.join(_static_dir, "dashboard.html")
    with open(dash_path, "r", encoding="utf-8") as fh:
        html = fh.read()

    parser = _HtmlValidator()
    parser.feed(html)

    assert not parser.errors
    assert not parser.stack
    assert "/favicon.svg" in parser.icon_hrefs
    assert "/favicon.ico" in parser.icon_hrefs
    assert "class EonDashboard" not in html, "dashboard.html no debe redeclarar EonDashboard inline"


def test_flask_serves_all_frontend_assets_and_favicon():
    if _server_mod is None:
        pytest.skip("No se pudo importar web/server.py")

    _server_mod.app.config["TESTING"] = True
    with _server_mod.app.test_client() as client:
        for route in [
            "/",
            "/dashboard",
            "/favicon.ico",
            "/favicon.svg",
            "/css/style.css",
            "/js/api.js",
            "/js/aeon.js",
            "/js/dream.js",
            "/js/alchemy.js",
            "/js/app.js",
            "/js/dashboard_v2.js",
        ]:
            resp = client.get(route)
            assert resp.status_code == 200, f"Ruta {route} devolvió HTTP {resp.status_code}"
