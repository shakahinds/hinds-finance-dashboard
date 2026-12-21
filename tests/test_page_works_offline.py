"""The dashboard is offline-first: the page must load every script and
stylesheet from this app, never from another host."""

import re

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def signed_out_client(test_db):
    """The page and its scripts load before anyone signs in."""
    from backend.main import app

    with TestClient(app) as c:
        yield c


def test_page_loads_nothing_from_another_host(signed_out_client):
    page = signed_out_client.get("/").text

    urls = re.findall(r"""<(?:script|link|img)\b[^>]*?\b(?:src|href)=["']([^"']+)["']""", page)
    external = [u for u in urls if re.match(r"(?:[a-z][a-z0-9+.-]*:)?//", u, re.I)]

    assert urls, "expected the page to load at least one script"
    assert external == []


def test_every_script_the_page_names_is_served(signed_out_client):
    page = signed_out_client.get("/").text
    scripts = re.findall(r"""<script\b[^>]*?\bsrc=["']([^"']+)["']""", page)

    assert "/vendor/chart.umd.min.js" in scripts
    for src in scripts:
        resp = signed_out_client.get(src)
        assert resp.status_code == 200, src
        assert "javascript" in resp.headers["content-type"], src

    chart_js = signed_out_client.get("/vendor/chart.umd.min.js").text
    assert "Chart.js v4.6.3" in chart_js[:200]
    assert "window.Chart=" in chart_js
