"""Collect the immutable Wikimedia revisions used to construct a B12 trace."""
from collections import Counter
from datetime import UTC, datetime, timedelta
from gzip import BadGzipFile, decompress
from http.client import IncompleteRead
from inspect import getsource
from pathlib import Path
import re
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from ..wire import digest, read_json, require
from .data import file_hash, source, write_json
from .natural import timestamp


def revision_page(url, user_agent):
    request = Request(url, headers={"User-Agent": user_agent, "Accept-Encoding": "gzip"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=60) as response:
                payload = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    payload = decompress(payload)
            return read_json(payload)
        except (HTTPError, URLError, TimeoutError, IncompleteRead, BadGzipFile, EOFError) as exc:
            if attempt == 2 or isinstance(exc, HTTPError) and exc.code not in (429, 500, 502, 503, 504):
                raise
            retry_after = exc.headers.get("Retry-After", "") if isinstance(exc, HTTPError) else ""
            sleep(max(2**attempt, int(retry_after) if retry_after.isdecimal() else 0))


def revisions(project, page, user_agent, **bounds):
    api = f"https://{project}/w/api.php"
    params = dict(action="query", format="json", formatversion=2, prop="revisions", pageids=page,
                  rvprop="ids|timestamp|content|contentmodel|tags", rvslots="main", maxlag=5, **bounds)
    continuation = {}
    seen = set()
    while True:
        url = f"{api}?{urlencode(params | continuation)}"
        data = revision_page(url, user_agent)
        captured = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        require("error" not in data, f"MediaWiki revision request failed for page {page}: {data.get('error')}")
        result, = data["query"]["pages"]
        if result.get("missing") is True:
            return
        require(result["pageid"] == page, "MediaWiki returned a different page ID")
        for row in result.get("revisions", []):
            yield row, captured, result["title"]
        next_page = data.get("continue")
        if not next_page:
            return
        require(next_page.keys() == {"continue", "rvcontinue"} and next_page["rvcontinue"] not in seen,
                "invalid revision continuation")
        seen.add(next_page["rvcontinue"])
        continuation = next_page


def wikitext(row):
    slot = row.get("slots", {}).get("main", {})
    return slot.get("content") if slot.get("contentmodel") == "wikitext" else None


def collect(frame, out, user_agent):
    raw = Path(frame).read_bytes()
    design = read_json(raw)
    project = design["project"]
    require(re.fullmatch(r"[a-z0-9-]+\.(?:wikipedia|wiktionary|wikibooks|wikinews|wikiquote|wikisource|wikiversity|wikivoyage|wikimedia)\.org", project),
            "B12 collection requires a Wikimedia project hostname")
    require(user_agent.strip(), "MediaWiki requests require an identifying User-Agent with contact information")
    require(type(design["acceleration"]) is int and design["acceleration"] > 1, "invalid B12 replay acceleration")
    batch_size = design.get("revisions_per_request", 50)
    require(type(batch_size) is int and 1 <= batch_size <= 50, "invalid B12 API page size")
    require(design["blocks"], "B12 collection needs at least one sampling block")
    frames, page_ids = set(), set()
    for block in design["blocks"]:
        name = block["id"]
        pages = block["page_ids"]
        require(re.fullmatch(r"[a-z0-9]+", name) and name not in frames and pages
                and all(type(page) is int and page > 0 for page in pages)
                and len(set(pages)) == len(pages) and not page_ids.intersection(pages), "invalid or overlapping B12 sampling blocks")
        require(timestamp(block["origin_timestamp"]) < timestamp(block["end_timestamp"]) <= datetime.now(UTC), "invalid B12 observation window")
        page_ids.update(pages)
        frames.add(name)
    out = Path(out)
    if out.exists():
        receipt = read_json((out / "receipt.json").read_bytes())
        require(receipt["frame_sha256"] == digest(raw) and all(file_hash(out / name) == receipt[name]
                for name in ("source-manifest.json", "public-template.json")), "cached Wikimedia capture differs from its frame or sealed files")
        return receipt
    policy = dict(content="unexpanded main-slot wikitext, preserving exact text", bots="include", reverts="include",
                  unavailable="omit unrenderable revisions with a parent receipt; omit pages with no baseline or a broken chain",
                  same_second="retain the last renderable revision on each page, in provider parent order",
                  capture="historical API retrieval with UTC receipt times; original ingestion delays are unavailable")
    manifest = dict(project=project, frame_sha256=digest(raw), capture_policy=policy, pages={})
    public = dict(frame=design, provenance={"provider": f"https://{project}/w/api.php"}, capture_policy=policy,
                  renderer_sha256=digest(getsource(wikitext).encode()), acceleration=design["acceleration"],
                  excluded_revisions={}, trace_blocks=[])
    excluded = public["excluded_revisions"]
    census = Counter()
    observed_edits = 0
    for block in design["blocks"]:
        origin, end = block["origin_timestamp"], block["end_timestamp"]
        through = (timestamp(origin) - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
        until = (timestamp(end) - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
        captured = dict(id=block["id"], origin_timestamp=origin, end_timestamp=end, records=[], events=[], demands=[])
        for page in block["page_ids"]:
            print(f"Progress {len(manifest['pages']) + 1}/{len(page_ids)} page-{page}", flush=True)
            identifier = str(page)
            details = manifest["pages"][identifier] = dict(block=block["id"], revisions=[])
            baseline = next(revisions(project, page, user_agent, rvstart=through, rvlimit=1, rvdir="older"), None)
            if baseline is None:
                details["exclusion"] = "missing_baseline"
                census["missing_baseline"] += 1
                continue
            initial = baseline[0]
            require(initial["timestamp"] < origin, "invalid baseline revision")
            updates = list(revisions(project, page, user_agent, rvstart=origin, rvend=until, rvlimit=batch_size, rvdir="newer"))
            observed_edits += len(updates)
            rows = [baseline, *updates]
            require(all(origin <= row["timestamp"] < end for row, _, _ in updates), "revision outside its frozen observation window")
            prior = str(rows[0][0]["parentid"])
            ordered = True
            for row, observed, title in rows:
                identity, parent = str(row["revid"]), str(row["parentid"])
                ordered = ordered and parent == prior
                prior = identity
                text = wikitext(row)
                details["revisions"].append(dict(id=identity, parent_id=parent, timestamp=row["timestamp"], captured_at=observed,
                    href=f"https://{project}/w/index.php?oldid={identity}", page_title=title, tags=row.get("tags", []),
                    source_sha256=digest(text.encode("utf-8")) if text is not None else None))
            if wikitext(initial) is None or not ordered:
                details["exclusion"] = "unavailable_baseline" if ordered else "broken_parent_chain"
                census[details["exclusion"]] += 1
                continue
            captured["records"].append(source(identifier, str(initial["revid"]), wikitext(initial), initial["timestamp"]))
            kept = {row["timestamp"]: str(row["revid"]) for row, _, _ in updates if wikitext(row) is not None}
            for row, _, _ in updates:
                identity, parent = str(row["revid"]), str(row["parentid"])
                at, text = row["timestamp"], wikitext(row)
                if text is None or kept[at] != identity:
                    reason = "unavailable_wikitext" if text is None else "same_second"
                    excluded[identity] = dict(source_id=identifier, parent_id=parent, reason=reason)
                    census[reason] += 1
                    continue
                captured["events"].append(dict(id=identity, revision_id=identity, parent_id=parent, source_timestamp=at,
                                                record=source(identifier, identity, text, at)))
        captured["events"].sort(key=lambda event: event["source_timestamp"])
        public["trace_blocks"].append(captured)
    stage = out.with_name(f".{out.name}.{uuid4().hex}.partial")
    stage.mkdir(parents=True)
    try:
        write_json(stage / "source-manifest.json", manifest)
        public["provenance"]["source_manifest_sha256"] = file_hash(stage / "source-manifest.json")
        write_json(stage / "public-template.json", public)
        receipt = {name: file_hash(stage / name) for name in ("source-manifest.json", "public-template.json")}
        receipt.update(frame_sha256=digest(raw), sampled_pages=len(page_ids), observed_edits=observed_edits, exclusions=dict(census),
                       retained_pages=sum(len(block["records"]) for block in public["trace_blocks"]),
                       retained_edits=sum(len(block["events"]) for block in public["trace_blocks"]))
        write_json(stage / "receipt.json", receipt)
        stage.rename(out)
    finally:
        if stage.is_dir():
            for name in ("source-manifest.json", "public-template.json", "receipt.json"):
                (stage / name).unlink(missing_ok=True)
            stage.rmdir()
    return receipt
