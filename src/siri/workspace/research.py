"""Single, explicit research requests. No cookies, redirects or automatic follow-up."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from siri.identity.records import Data, Denied
from siri.node.network import service_access
from siri.workspace.documents import html_text

ENGINES = {
    "web": "https://html.duckduckgo.com/html/",
    "papers": "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
    "food": "https://api.nal.usda.gov/fdc/v1/foods/search",
}


def _fetch(url: str, food: bool) -> bytes:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or not re.fullmatch(r"[a-z0-9.-]+", host)
        or parts.netloc.lower() != host
        or "." not in host
        or parts.fragment
        or host.endswith((".local", ".localhost", ".internal", "."))
        or any(c.isspace() or ord(c) < 32 for c in url)
    ):
        raise Denied("Use a public HTTPS URL without credentials, port or fragment.")
    try:
        service_access("https://" + host)
    except httpx.HTTPError as exc:
        raise Denied("This research provider needs an approved service session.") from exc
    addresses = [str(i[4][0]) for i in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
    if not addresses or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved
        for ip in map(ipaddress.ip_address, addresses)
    ):
        raise Denied("Only public services can be queried.")
    # Pin the actual connection to a validated address while checking the original TLS name.
    target = httpx.URL(url)
    if target.host != host:
        raise Denied("Ambiguous host.")
    headers = {"Host": host, "Accept-Encoding": "identity", "User-Agent": "SIRI-research/1"}
    if food:
        headers["X-Api-Key"] = os.environ.get("SIRI_FDC_KEY", "DEMO_KEY")
    data = bytearray()
    deadline = time.monotonic() + 20
    with (
        httpx.Client(trust_env=False, timeout=8) as client,
        client.stream(
            "GET",
            target.copy_with(host=addresses[0]),
            headers=headers,
            extensions={"sni_hostname": host},
            follow_redirects=False,
            timeout=8,
        ) as response,
    ):
        response.raise_for_status()
        if response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError("Unexpected compression")
        if response.headers.get("content-type", "").split(";")[0].strip().lower() not in {
            "text/html",
            "text/plain",
            "application/xhtml+xml",
            "application/json",
        }:
            raise ValueError("Unsupported response")
        for chunk in response.iter_raw(32768):
            data.extend(chunk)
            if len(data) > 2_000_000 or time.monotonic() > deadline:
                raise ValueError("Response exceeds budget")
    return bytes(data)


def _entry(title: Any, url: str, body: Any, date: Any = None, origin: Any = "") -> Data:
    return dict(
        title=str(title or url)[:300],
        url=url[:2048],
        text=str(body or "")[:12000],
        published=str(date or "")[:60],
        original=str(origin or "")[:2048],
    )


def parse(kind: str, url: str, data: bytes) -> list[Data]:
    rows = []
    if kind == "food":
        for food in json.loads(data)["foods"][:5]:
            items = [
                f"{v['nutrientName']} {v['value']} {v['unitName']}"
                for v in food.get("foodNutrients", [])
                if v.get("value") is not None
            ]
            link = "https://fdc.nal.usda.gov/food-details/" + str(int(food["fdcId"])) + "/nutrients"
            rows.append(
                _entry(
                    food["description"],
                    link,
                    f"{food.get('dataType', '')} · Verify serving basis before comparing.\n"
                    + "\n".join(items),
                    food.get("publishedDate"),
                )
            )
    elif kind == "papers":
        for paper in json.loads(data)["resultList"]["result"][:5]:
            doi = paper.get("doi")
            link = "https://europepmc.org/article/" + paper["source"] + "/" + paper["id"]
            rows.append(
                _entry(
                    paper["title"],
                    link,
                    paper.get("abstractText")
                    or "No abstract returned. Read the paper before relying on its findings.",
                    paper.get("firstPublicationDate") or paper.get("pubYear"),
                    "https://doi.org/" + doi if doi else "",
                )
            )
    elif kind == "web":
        for result in BeautifulSoup(data, "html.parser").select(".result")[:5]:
            a = result.select_one("a.result__a[href]")
            snippet = result.select_one(".result__snippet")
            if not a:
                continue
            href = urljoin(url, str(a["href"]))
            link = parse_qs(urlsplit(href).query).get("uddg", [href])[0]
            if link.startswith("https://"):
                rows.append(
                    _entry(
                        a.get_text(strip=True),
                        link,
                        snippet.get_text(" ", strip=True) if snippet else "",
                    )
                )
    else:
        soup = BeautifulSoup(data, "html.parser")
        stamp = soup.select_one(
            'meta[property="article:published_time"],meta[name="citation_publication_date"],meta[itemprop=datePublished],time[itemprop=datePublished]'
        )
        canonical = soup.select_one("link[rel=canonical]")
        doi_tag = soup.select_one('meta[name="citation_doi"]')
        source = urljoin(url, str(canonical.get("href", ""))) if canonical else ""
        if doi_tag:
            source = "https://doi.org/" + str(doi_tag.get("content", ""))
        rows.append(
            _entry(
                soup.title.get_text() if soup.title else url,
                url,
                html_text(data),
                (stamp.get("content") or stamp.get("datetime")) if stamp else "",
                source,
            )
        )
    return rows


def investigate(kind: str, query: str) -> Data:
    if not isinstance(kind, str) or kind not in {*ENGINES, "url"} or not isinstance(query, str):
        raise Denied("Unknown research method.")
    if not query.strip() or len(query) > 1800:
        raise Denied("Enter a shorter, nonempty public query.")
    params: Data = {
        "web": {"q": query},
        "papers": {"query": query, "format": "json", "resultType": "core", "pageSize": 5},
        "food": {"query": query, "pageSize": 5},
    }
    url = query if kind == "url" else ENGINES[kind] + "?" + urlencode(params[kind])
    try:
        results = parse(kind, url, _fetch(url, kind == "food"))
    except Denied:
        raise
    except (
        httpx.HTTPError,
        OSError,
        ValueError,
        KeyError,
        AttributeError,
        TypeError,
        IndexError,
        RecursionError,
    ) as exc:
        raise Denied("Research failed. Check the source, service availability or query.") from exc
    if not results:
        raise Denied("No usable results. Try another query or source.")
    return {"results": results, "retrieved": datetime.now(UTC).isoformat()}
