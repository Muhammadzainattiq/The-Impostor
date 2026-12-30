"""The gate's own page: it shows everything to this computer, and nothing to anybody else."""

import asyncio

import httpx
import pytest

from impostor.page import Page

NOW = {"events": [{"kind": "start"}], "rows": [], "name": "Payer"}


@pytest.fixture
async def page():
    it = Page(lambda: NOW)
    async with httpx.AsyncClient(base_url=await it.open(4600)) as client:
        yield client
    await it.close()


async def test_it_shows_the_page_and_everything_the_page_asks_for(page):
    start = await page.get("/")
    assert start.status_code == 200 and "<body data-live " in start.text
    for name in ("gate.js", "gate.css", "calls.js", "report.js", "style.css", "check.css", "icon.svg", "fonts/geist-normal.woff2"):
        assert (await page.get(f"/{name}")).status_code == 200, name


async def test_it_only_sends_news(page):
    assert (await page.get("/now", params={"after": 0})).json() == NOW
    assert (await page.get("/now", params={"after": 1})).status_code == 204
    assert (await page.get("/now")).json() == NOW


@pytest.mark.parametrize("host", ["evil.example", "evil.example:4600", "127.0.0.1", "localhost:1"])
async def test_a_website_with_another_name_gets_nothing(page, host):
    answer = await page.get("/now", headers={"Host": host})
    assert answer.status_code == 403 and "Payer" not in answer.text


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "OPTIONS"])
async def test_nobody_can_change_anything(page, method):
    assert (await page.request(method, "/now")).status_code == 405


@pytest.mark.parametrize("path", ["/../.env", "/..%2f.env", "/%2e%2e/.env", "/.env", "//etc/passwd", "/fonts", "/checked/", "/now/", "/recorded/../../.env"])
async def test_there_is_nothing_but_the_page(page, path):
    answer = await page.send(httpx.Request("GET", f"{page.base_url}{path}", headers={"Host": page.base_url.netloc.decode()}))
    assert answer.status_code == 404


async def test_no_other_website_may_read_it_or_put_it_in_a_frame(page):
    answer = await page.get("/now")
    assert "access-control-allow-origin" not in answer.headers and answer.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in answer.headers["content-security-policy"]


async def test_a_second_gate_has_a_page_of_its_own(page):
    other = Page(lambda: {**NOW, "name": "Buyer"})
    address = await other.open(page.base_url.port)
    assert address != str(page.base_url).rstrip("/")
    async with httpx.AsyncClient() as client:
        assert (await client.get(f"{address}/now")).json()["name"] == "Buyer"
    await other.close()


async def test_nonsense_doesnt_hurt_it(page):
    for nonsense in (b"\r\n\r\n", b"GET\r\n\r\n", b"\x00\xff" * 50 + b"\r\n\r\n", b"GET / HTTP/1.1\r\n"):
        reader, writer = await asyncio.open_connection("127.0.0.1", page.base_url.port)
        writer.write(nonsense)
        writer.write_eof()
        await reader.read()
        writer.close()
    assert (await page.get("/now")).status_code == 200


async def test_an_installation_without_the_page_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr("impostor.page.FILES", tmp_path)
    with pytest.raises(OSError, match="aren't in this installation"):
        await Page(lambda: NOW).open()
