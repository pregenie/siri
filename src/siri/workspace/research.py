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
    "wiby": "https://wiby.me/json/",
    "wiki": "https://en.wikipedia.org/w/api.php",
    "brave": "https://api.search.brave.com/res/v1/web/search",
    "web": "https://html.duckduckgo.com/html/",
    "crossref": "https://api.crossref.org/works",
    "papers": "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
    "food": "https://api.nal.usda.gov/fdc/v1/foods/search",
}


def _fetch(url: str, kind: str) -> bytes:
    if kind != "url" and not url.startswith(ENGINES[kind] + "?"):
        raise Denied("Destination differs from selected provider.")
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
    if kind == "brave":
        token = os.environ.get("SIRI_BRAVE_KEY")
        if not token:
            raise Denied("Brave Search needs a configured subscription key.")
        headers["X-Subscription-Token"] = token
    if kind == "food":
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
    if kind == "wiby":
        for result in json.loads(data)[:20]:
            if result.get("URL", "").startswith("https://"):
                wiby_text = html_text(result.get("Snippet", "").encode())
                rows.append(_entry(result["Title"], result["URL"], wiby_text))
                if len(rows) == 5:
                    break
    elif kind == "wiki":
        for article in json.loads(data)["query"]["search"][:5]:
            rows.append(
                _entry(
                    article["title"],
                    "https://en.wikipedia.org/?curid=" + str(int(article["pageid"])),
                    html_text(article.get("snippet", "").encode()),
                )
            )
    elif kind == "brave":
        for result in json.loads(data).get("web", {}).get("results", [])[:5]:
            if result.get("url", "").startswith("https://"):
                rows.append(
                    _entry(
                        result["title"],
                        result["url"],
                        html_text(result.get("description", "").encode()),
                    )
                )
    elif kind == "food":
        for food in json.loads(data)["foods"][:5]:
            items = [
                f"{v['nutrientName']} {v['value']} {v['unitName']}"
                for v in food.get("foodNutrients", [])
                if v.get("value") is not None
            ]
            link = "https://fdc.nal.usda.gov/food-details/" + str(int(food["fdcId"])) + "/nutrients"
            brand = food.get("brandName") or food.get("brandOwner")
            title = food["description"] + (" · " + str(brand) if brand else "")
            serving = "Label portion unknown."
            if food.get("servingSize") and food.get("servingSizeUnit"):
                serving = f"Label portion {food['servingSize']} {food['servingSizeUnit']}."
            rows.append(
                _entry(
                    title,
                    link,
                    f"FDC {food['fdcId']} · {food.get('dataType', '')} · {serving} "
                    "Confirm nutrient basis in the original before using a portion.\n"
                    + "\n".join(items),
                    food.get("publishedDate"),
                )
            )
    elif kind == "crossref":
        for paper in json.loads(data)["message"]["items"][:5]:
            doi = str(paper["DOI"])
            title = (paper.get("title") or [doi])[0]
            published = paper.get("published") or paper.get("published-online") or {}
            parts = (published.get("date-parts") or [[]])[0]
            date = "-".join(str(v).zfill(2) for v in parts if v)
            abstract = paper.get("abstract")
            link = "https://doi.org/" + doi
            rows.append(
                _entry(
                    title,
                    link,
                    html_text(abstract.encode())
                    if abstract
                    else "Metadata only. Review the original paper for results.",
                    date,
                    link,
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
        date_from_json = ""
        for script in soup.select('script[type="application/ld+json"]')[:15]:
            try:
                metadata = json.loads(script.get_text())
            except (ValueError, RecursionError):
                continue
            records = metadata if isinstance(metadata, list) else [metadata]
            for obj in records:
                if not isinstance(obj, dict):
                    continue
                graph = obj.get("@graph", [])
                for entry in [obj] + (graph if isinstance(graph, list) else []):
                    if isinstance(entry, dict) and isinstance(entry.get("datePublished"), str):
                        date_from_json = entry["datePublished"]
                        break
                if date_from_json:
                    break
            if date_from_json:
                break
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
                (stamp.get("content") or stamp.get("datetime")) if stamp else date_from_json,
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
        "wiby": {"q": query},
        "wiki": {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": 5,
            "format": "json",
        },
        "brave": {"q": query, "count": 5},
        "crossref": {"query": query, "rows": 5, "filter": "type:journal-article"},
        "papers": {"query": query, "format": "json", "resultType": "core", "pageSize": 5},
        "food": {"query": query, "pageSize": 5},
    }
    url = query if kind == "url" else ENGINES[kind] + "?" + urlencode(params[kind])
    try:
        results = parse(kind, url, _fetch(url, kind))
    except Denied:
        raise
    except httpx.HTTPStatusError as exc:
        raise Denied(
            f"Provider returned HTTP {exc.response.status_code}. "
            "Try another source or retry later. No second provider was contacted."
        ) from exc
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
    if not results and kind == "web":
        raise Denied("No usable web results. Choose an alternate search provider or a website.")
    if not results:
        raise Denied("No usable results. Try another query or source.")
    return {"results": results, "retrieved": datetime.now(UTC).isoformat()}
