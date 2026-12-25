#!/usr/bin/env python3
"""`den run`, end to end, over the committed fixture corpus in `pipeline/fixture-corpus/` — offline.

Every stage has its own suite; this is the one that runs them in ORDER, so the seams between them are
tested too: what one stage writes is what the next one reads, with nothing hand-built in between except
the seeds named below. It is oxyc/den-dataset#27's acceptance item 1.

**Nothing leaves the machine.** `lib/http.request` is replaced by `Upstreams`, which answers Wikipedia
and Wikidata out of `pipeline/fixture-corpus/upstream/` and refuses any request it has no answer for —
TMDB above all, which an `export` run asks nothing (oxyc/den-dataset#53). den-embed is a stand-in on a local port, reached over a real socket, with a canary made
for it. A socket guard refuses every non-loopback connection this process opens, so a client that stopped
going through `lib/http` fails here rather than reaching the internet.

The upstream answers are hand-written in each service's wire shape. The titles, people and plots are
invented: there is no Wikipedia prose (CC BY-SA) and no credential. With no TMDB count on an export
row, the fixture's Wikipedia sitelinks are what admit its titles.

**What is seeded, and why.** Two kinds of input are copied into the out-dir before the run, each in its
own directory under `seeds/` so the kind is visible from the path:

  * `seeds/unproduced/` — the five inputs NO stage produces (`UNPRODUCED`). The audit in #27 found that
    `./den run` cannot run unattended because of exactly these. `UnproducedSeeds` fails the moment a stage
    starts producing one, so the seed is deleted rather than left to shadow the real producer.
  * `seeds/unbought/` — the classify and critique passes' shards. Their stages exist but buy from a paid
    provider, and `den run` leaves them out without `--spend`; CI can never buy. `TheClassifyPassStillBuys`
    fails if that stops being true. The genres & moods stage's answer shard is the same kind of input — what its ask
    would buy — and the test WRITES it (`write_genres_moods_answer`), because one answer is 78 questions'
    worth of probabilities and would not review.

Nothing else is seeded: no stage reads what a later one writes (`NoStageReadsWhatALaterOneWrites`), so the
out-dir starts empty of every other artifact. The genres & moods stage reads two committed files instead of
an out-dir, and the test stands in for both, as it does for den-embed: `fixture-corpus/genres-moods-curated.json`
for `data/genres-moods-curated.json`, whose 47,539 real titles no fixture upstream could answer for, and a
passing quality gate, which needs ten golden titles per label to score anything and has its own suite
(`pipeline/genres_moods_test.py`). The store stage reads `data/premise-tags-v2.json`, and
`fixture-corpus/premise-tags-v2.json` stands in for it the same way: the store refuses a tag set for a title
it does not hold, and none of the real file's titles are the fixture's.

**What `den run` does.** Every stage but the two that buy or publish, unattended, in one command: the
fetch drain over a universe holding a title below every floor, and the stages from `facts` on under the
version `finalize` derived, since it is given none (`test_den_run_runs_every_stage_it_is_allowed_to`). A
version given by hand is only checked against that one (`test_a_given_version_is_only_a_check`).
"""
import base64
import contextlib
import csv
import fnmatch
import gzip
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import pipeline  # noqa: E402
from lib import denembed, http, tmdb as tmdb_api, wikipedia  # noqa: E402
from pipeline import (artifacts, audit_combined, enrich, genres_moods, maturity_italy,
                      maturity_italy_historical, maturity_norway,
                      maturity_public, maturity_quebec, maturity_singapore, maturity_taiwan,
                      store)  # noqa: E402
from pipeline.contract import bind  # noqa: E402
from pipeline.maturity_test import (italy_csv as maturity_italy_csv,
                                    italy_historical_payload as maturity_italy_historical_payload,
                                    payload as maturity_payload, quebec_payload as maturity_quebec_payload,
                                    source_row as maturity_source_row)  # noqa: E402
from store import vector_blob  # noqa: E402

FIXTURE = os.path.join(HERE, "pipeline", "fixture-corpus")
UPSTREAM = os.path.join(FIXTURE, "upstream")
SEEDS = os.path.join(FIXTURE, "seeds")

#: The five inputs no stage produces, and the seed file(s) standing in for each. oxyc/den-dataset#27.
UNPRODUCED = {
    "export_movie": ("movie_ids.json",),
    "export_tv": ("tv_series_ids.json",),
    "delta_ids": ("facts-delta-ids.txt",),
    "premise_labels": ("labels-premise.json",),
    # A binary blob does not review, so the seed is its key list and `setUpClass` writes the blob.
    "premise_vectors": ("vectors-premise.json",),
}

#: A version given by hand. It cannot be the one `finalize` derives, so a stage that names its files by the
#: version must refuse it rather than obey it.
GIVEN_VERSION = "fixture"
DIMS = 1024
BELOW_FLOOR = "movie:900004"
CURATED = os.path.join(FIXTURE, "genres-moods-curated.json")
PREMISE_TAGS = os.path.join(FIXTURE, "premise-tags-v2.json")
#: The title whose genres & moods come from a Jev answer rather than the curated file, and that answer's
#: strong labels: everything else it is asked is answered 0.05, under every threshold in the rule.
DERIVED = "tv:900005"
DERIVED_PRIMARY = "Mystery"
DERIVED_STRONG = {"Whodunit/Murder Mystery": 0.95, "Tense/Edge-of-seat": 0.9}


#: The sidecars of the two seeded Jev shards, which the corpus stage audits before it joins.
SEEDED_MANIFESTS = ("combined-v1-r2.jsonl.manifest.json", "delta-v2.jsonl.manifest.json")


def stamp_implementation(path):
    """Record, in a seeded shard's manifest, this tree's digests of the files the pass hashes.

    The seed stands in for a shard bought on the pass as this tree holds it, which is what these digests
    say. They are written at copy time rather than committed: committed, every edit to the pass would fail
    this test with the audit's advice — record a lineage entry — which is meant for shards someone paid for.
    """
    manifest = read_json(path)
    manifest["config"]["implementationSha256"] = {name: sha256(path)
                                                  for name, path in audit_combined.SOURCES.items()}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)


def load_den():
    """The `den` entry point as a module — its file has no `.py`."""
    loader = importlib.machinery.SourceFileLoader("den_entry", os.path.join(HERE, "den"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("den_entry", loader))
    loader.exec_module(module)
    return module


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def embedding(text):
    """A deterministic int8 vector for any text — the stand-in's whole model."""
    raw, counter = b"", 0
    while len(raw) < DIMS:
        raw += hashlib.sha256(f"{counter}:{text}".encode()).digest()
        counter += 1
    return [b - 256 if b > 127 else b for b in raw[:DIMS]]


class EmbedStandIn:
    """den-embed on a local port: bge-m3's identity at the serving box's token cap, `embedding` as the model."""

    HEALTH = {"model": "bge-m3", "dims": DIMS, "vector_epoch": 1, "runtime": "fixture-stand-in",
              "max_tokens": 1024}

    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.reply(EmbedStandIn.HEALTH)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.reply({"vectors": [embedding(text) for text in body["texts"]]})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def canary(self, path):
        """A known-answer canary whose answers are this stand-in's — so the embed stage's gate runs for
        real, against a space that is honestly named as the fixture's rather than borrowing production's."""
        cases = [{"id": case, "why": "fixture", "text": text,
                  "v": base64.b64encode(bytes(x & 0xFF for x in embedding(text))).decode()}
                 for case, text in (("plot", "A keeper finds a ledger of ships."), ("cjk", "深夜のタクシー"))]
        doc = {"canarySet": "den-run-fixture-v1", "dims": DIMS, "cases": cases,
               "textsSha256": denembed.texts_sha256(cases), "spaceId": denembed.space_id("den-run-fixture-v1", cases),
               "embedder": {"max_tokens": self.HEALTH["max_tokens"]}}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return doc

    def close(self):
        self.server.shutdown()
        self.server.server_close()


ENTITY = "http://www.wikidata.org/entity/"


def wiki_url(language, title):
    return f"https://{language}.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"


class Wikidata:
    """The query service, over the statements in `upstream/wikidata.json`.

    Each query the pipeline sends is recognised by its SELECT clause and answered from the items the ids
    in its VALUES name, in the result shape WDQS returns. A query it does not recognise is a failure, not
    an empty result: an empty result is an ANSWER to every parser here, and would hide a new query.
    """

    def __init__(self, items):
        self.items = items
        self.by_tmdb = {(media, tmdb_id): qid for qid, item in items.items()
                        for media, tmdb_id in (item.get("tmdb") or {}).items()}

    def claims(self, qid, prop):
        return ((self.items.get(qid) or {}).get("claims") or {}).get(prop, [])

    def label(self, qid):
        return (self.items.get(qid) or {}).get("label") or qid

    def enwiki(self, qid):
        title = (self.items.get(qid) or {}).get("enwiki")
        return wiki_url("en", title) if title else None

    @staticmethod
    def value(v):
        return ENTITY + v if re.fullmatch(r"Q\d+", str(v)) else v

    def answer(self, query):
        head = query.split(" WHERE", 1)[0]
        items = re.search(r"VALUES \?item \{([^}]*)\}", query)
        if items:
            rows = []
            for qid in re.findall(r"wd:(Q\d+)", items.group(1)):
                rows += [dict(row, item=ENTITY + qid) for row in self.about_item(head, query, qid)]
        else:
            media = "movie" if "wdt:P4947 ?tmdb" in query else "tv" if "wdt:P4983 ?tmdb" in query else None
            ids = re.findall(r'"(\d+)"', re.search(r"VALUES \?tmdb \{([^}]*)\}", query).group(1))
            rows = []
            for tmdb_id in ids:
                qid = self.by_tmdb.get((media, int(tmdb_id)))
                if qid:
                    rows += [dict(row, tmdb=tmdb_id) for row in self.about_title(head, query, qid)]
        return {"head": {"vars": []},
                "results": {"bindings": [{name: {"type": "literal", "value": value}
                                          for name, value in row.items() if value is not None}
                                         for row in rows]}}

    def about_title(self, head, query, qid):
        def prop(pattern):
            return re.search(pattern, query).group(1)

        if "?sourceArticle" in head:
            source = next((self.enwiki(work) for work in self.claims(qid, "P144") if self.enwiki(work)), None)
            rows = [{"article": self.enwiki(qid), "sourceArticle": source,
                     "imdb": next(iter(self.claims(qid, "P345")), None)}]
            rows += [{"runtime": minutes} for minutes in self.claims(qid, "P2047")]
            rows += [{"creatorLabel": self.label(person)} for person in self.claims(qid, "P170")]
            for language, title in ((self.items[qid].get("sitelinks") or {}).items()):
                site = f"https://{language}.wikipedia.org/"
                if f"<{site}>" in query:
                    rows.append({"anyArticle": wiki_url(language, title), "anySite": site})
            return rows
        if head == "SELECT ?tmdb ?film":
            # One item per id here, so nothing is contested and the evidence query is never asked.
            return [{"film": ENTITY + qid}]
        if head == "SELECT ?tmdb (COUNT(DISTINCT ?article) AS ?wikis)":
            wikis = bool(self.items[qid].get("enwiki")) + len(self.items[qid].get("sitelinks") or {})
            return [{"wikis": str(wikis)}]
        if head == "SELECT ?tmdb ?code":
            through, via = prop(r"\?film wdt:(P\d+) \?v"), prop(r"\?v wdt:(P\d+) \?code")
            return [{"code": code} for item in self.claims(qid, through) for code in self.claims(item, via)]
        if "?filmLabel" in head:
            rows = [{"filmLabel": self.label(qid)}]
            rows += [{"released": stated["time"]} for stated in self.claims(qid, "P577")]
            if "wdt:P580 ?start" in query:
                rows += [{"start": stated["time"]} for stated in self.claims(qid, "P580")]
            return rows
        if head == "SELECT ?tmdb ?vLabel" and "UNION" not in query:
            return [{"vLabel": self.label(item)} for item in self.claims(qid, prop(r"\?film wdt:(P\d+) \?v \."))]
        if head == "SELECT ?tmdb ?vLabel":
            # `kind_query`: the labels of every genre and type, one UNION branch each.
            return [{"vLabel": self.label(item)} for p in re.findall(r"\?film wdt:(P\d+) \?v \.", query)
                    for item in self.claims(qid, p)]
        if head == "SELECT ?tmdb ?v ?prec":
            return [{"v": stated["time"], "prec": str(stated["precision"])}
                    for stated in self.claims(qid, prop(r"p:(P\d+) \?st"))]
        if head == "SELECT ?tmdb ?v" and re.search(r"\?v wdt:P\d+ \?film \.", query):
            # An inverse property (`derivedFrom`): the items stating it that name this title.
            through = prop(r"\?v wdt:(P\d+) \?film \.")
            return [{"v": ENTITY + other} for other in sorted(self.items) if qid in self.claims(other, through)]
        if head == "SELECT ?tmdb ?v":
            return [{"v": self.value(v)} for v in self.claims(qid, prop(r"\?film wdt:(P\d+) \?v \."))]
        if "?orig" in head:
            rows = [{"article": self.enwiki(qid)}] if self.enwiki(qid) else []
            rows += [{"label": self.label(qid), "labelLang": "en"}] if self.items[qid].get("label") else []
            rows += [{"orig": title["text"], "origLang": title["lang"]} for title in self.claims(qid, "P1476")]
            return rows
        if head == "SELECT ?tmdb ?alias":
            return [{"alias": alias} for alias in self.items[qid].get("aliases") or []]
        raise AssertionError(f"the fixture's Wikidata does not know this query:\n{query}")

    def kinds(self, qid):
        """Every class `qid` is an instance of, through P279, over the fixture's own statements."""
        seen, frontier = set(), list(self.claims(qid, "P31"))
        while frontier:
            kind = frontier.pop()
            if kind not in seen:
                seen.add(kind)
                frontier += self.claims(kind, "P279")
        return seen

    def about_item(self, head, query, qid):
        if head in ("SELECT ?item ?parent", "SELECT ?item ?series"):
            # The franchise stage's series parents and source book series, filtered by class like WDQS.
            classes = set(re.findall(r"wd:(Q\d+)", re.search(r"VALUES \?class \{([^}]*)\}", query).group(1)))
            props = ("P179", "P361", "P8345") if head.endswith("?parent") else ("P179",)
            name = head.rpartition("?")[2]
            return [{name: ENTITY + target} for prop in props for target in self.claims(qid, prop)
                    if self.kinds(target) & classes]
        if head == "SELECT ?item ?movie ?tv":
            tmdb = (self.items.get(qid) or {}).get("tmdb") or {}
            return [{media: str(tmdb[media]) for media in ("movie", "tv") if media in tmdb}]
        if "?members" in head:
            # `?item wdt:P31/wdt:P279* ?class`, walked over the fixture's own statements.
            classes = set(re.findall(r"wd:(Q\d+)", re.search(r"VALUES \?class \{([^}]*)\}", query).group(1)))
            seen, frontier = set(), list(self.claims(qid, "P31"))
            while frontier:
                kind = frontier.pop()
                if kind not in seen:
                    seen.add(kind)
                    frontier += self.claims(kind, "P279")
            members = sum(1 for item in self.items if qid in self.claims(item, "P179"))
            return [{"members": str(members)}] if seen & classes and members else []
        if "?itemLabel ?pid" in head:
            return [{"itemLabel": self.label(qid), "pid": next(iter(self.claims(qid, "P4985")), None)}]
        if head == "SELECT ?item ?alias":
            return [{"alias": alias} for alias in (self.items.get(qid) or {}).get("aliases") or []]
        if "?typeLabel" in head:
            return [{"type": ENTITY + kind, "typeLabel": self.label(kind)} for kind in self.claims(qid, "P31")]
        if head == "SELECT ?item ?id":
            return [{"id": imdb_id} for imdb_id in self.claims(qid, "P345")]
        if head == "SELECT ?item ?p ?v ?prec":
            # `people_query`: the traits that name an item through `wdt:`, the dates with their precision.
            rows = [{"p": prop, "v": ENTITY + target}
                    for prop in re.findall(r"\?item wdt:(P\d+) \?v", query) for target in self.claims(qid, prop)]
            rows += [{"p": prop, "v": stated["time"], "prec": str(stated["precision"])}
                     for prop in re.findall(r"psv:(P\d+) \?node", query) for stated in self.claims(qid, prop)]
            return rows
        if head == "SELECT ?item ?place ?country":
            # `birthplace_query`: each place of birth, with the country it is in when Wikidata says.
            return [{"place": ENTITY + place, "country": ENTITY + country if country else None}
                    for place in self.claims(qid, "P19") for country in (self.claims(place, "P17") or [None])]
        if head == "SELECT ?item ?iso":
            return [{"iso": code} for code in self.claims(qid, "P297")]
        if head == "SELECT ?item ?author":
            return [{"author": ENTITY + author} for author in self.claims(qid, "P50")]
        if head == "SELECT ?item ?p ?t ?group":
            group = re.search(r"wdt:P279\* wd:(Q\d+)", query).group(1)

            def is_group(item):
                seen, frontier = set(), list(self.claims(item, "P31"))
                while frontier:
                    kind = frontier.pop()
                    if kind not in seen:
                        seen.add(kind)
                        frontier += self.claims(kind, "P279")
                return group in seen

            rows = [{"p": f"http://www.wikidata.org/prop/direct/{prop}", "t": ENTITY + target,
                     "group": "true" if is_group(target) else "false"}
                    for prop in re.findall(r"wdt:(P\d+)", re.search(r"VALUES \?p \{([^}]*)\}", query).group(1))
                    for target in self.claims(qid, prop)]
            if is_group(qid):
                rows.append({"p": "self", "t": ENTITY + qid, "group": "true"})
            return rows
        raise AssertionError(f"the fixture's Wikidata does not know this item query: {head}")


#: The committed award ceremony merges, and the fixture series nominated once at each one's `from` body.
AWARD_MERGES = os.path.join(HERE, "data", "award-ceremony-merges.json")
NOMINEE_AT_MERGED_BODIES = "Q90000002"  # tv:900001


def with_merged_award_bodies(items):
    """The fixture's items, plus one prize conferred by each `from` body in `data/award-ceremony-merges.json`
    and a nomination for it on one fixture series.

    The merge list is data about the real corpus, and the publish refuses a store in which a `from` is named
    by no title (`check_award_merges.py --gate`): a merge nothing needs any more is stale. An invented corpus
    names none of those bodies, so without this the run could not pass that gate — and the gate is not
    changed to let it. Read from the committed file rather than copied into `upstream/`, so a merge added
    there is exercised here the same day: the store build files each `from` under its `into`, for real.
    """
    items = dict(items)
    nominee = dict(items[NOMINEE_AT_MERGED_BODIES])
    claims = dict(nominee["claims"])
    nominated = list(claims.get("P1411") or [])
    for number, merge in enumerate(read_json(AWARD_MERGES)["merges"], start=1):
        prize = f"Q991{number:05d}"
        items[prize] = {"label": f"Fixture prize {number}", "claims": {"P1027": [merge["from"]]}}
        nominated.append(prize)
    nominee["claims"] = dict(claims, P1411=nominated)
    items[NOMINEE_AT_MERGED_BODIES] = nominee
    return items


class Upstreams:
    """`lib/http.request`, answered from the fixture. A request it has no answer for FAILS the test."""

    def __init__(self, local_request):
        self.local = local_request
        self.pages = read_json(os.path.join(UPSTREAM, "wikipedia.json"))
        self.wikidata = Wikidata(with_merged_award_bodies(read_json(os.path.join(UPSTREAM, "wikidata.json"))))
        self.hosts = set()

    def request(self, host, path, params=None, method="GET", body=None, headers=None, scheme="https",
                **_transport):
        if host.startswith("127.0.0.1:"):
            return self.local(host, path, params, method=method, body=body, headers=headers, scheme=scheme,
                              **_transport)
        self.hosts.add(host)
        params = params or {}
        if host.endswith(".wikipedia.org") and path == wikipedia.API_PATH and params.get("action") == "query":
            # `fetch --refresh`'s survey: the current revision of each page asked, as `prop=info` answers it.
            assert {k: v for k, v in params.items() if k != "titles"} == wikipedia.REVISION_QUERY, params
            known = self.pages.get(host.split(".")[0], {})
            return json.dumps({"query": {"pages": [
                {"title": title, "lastrevid": known[title]["revid"]} if title in known
                else {"title": title, "missing": True} for title in params["titles"].split("|")]}}).encode()
        if host.endswith(".wikipedia.org") and path == wikipedia.API_PATH:
            assert {k: v for k, v in params.items() if k != "page"} == wikipedia.PARSE_QUERY, params
            page = self.pages.get(host.split(".")[0], {}).get(params["page"])
            if page is None:
                return json.dumps({"error": {"code": "missingtitle"}}).encode()
            return json.dumps({"parse": {"title": params["page"], "revid": page["revid"],
                                         "wikitext": page["wikitext"]}}).encode("utf-8")
        if host == "query.wikidata.org":
            return json.dumps(self.wikidata.answer(body.decode("utf-8")), ensure_ascii=False).encode("utf-8")
        if host == maturity_norway.HOST and path == maturity_norway.PATH:
            return maturity_payload(maturity_source_row(title="No fixture title",
                                                         director="No fixture director"))
        if host == "www.data.gouv.fr" and path == f"/api/1/datasets/{maturity_public.CNC_DATASET}/":
            assert not params, params
            return json.dumps({"resources": [{"id": maturity_public.CNC_RESOURCE,
                "url": "https://static.data.gouv.fr/fixture-cnc.csv"}]}).encode()
        if host == "static.data.gouv.fr" and path == "/fixture-cnc.csv":
            return ("Titre;Réalisation;Production;Format;Date;Nationalité;N° de visa;Décision;Localisation\n"
                    "No fixture title;No fixture director;;;2020;;1;Tout public;\n").encode()
        if host == "dados.mj.gov.br" and path == "/api/3/action/package_show":
            assert params == {"id": maturity_public.BRAZIL_DATASET}, params
            return json.dumps({"result": {"resources": [{"id": maturity_public.BRAZIL_RESOURCE,
                "url": "https://dados.mj.gov.br/fixture-classind.csv"}]}}).encode()
        if host == "dados.mj.gov.br" and path == "/fixture-classind.csv":
            return ("Código;Titulo no Brasil;Titulo original;Ano de produção;Diretores;"
                    "Classificação Atribuída\n1;No fixture title;;2020;No fixture director;Livre\n").encode()
        if host == maturity_taiwan.INDEX_HOST and path == maturity_taiwan.INDEX_PATH:
            assert params == maturity_taiwan.INDEX_PARAMS, params
            attachments = " ".join(
                f"{year}年(https://file.moc.gov.tw/fixture-bamid-{year}.csv)" for year in range(104, 114))
            return json.dumps([{"相關檔案": attachments}]).encode()
        if host == maturity_taiwan.FILE_HOST and re.fullmatch(r"/fixture-bamid-\d+\.csv", path):
            return (",".join(maturity_taiwan.HEADERS) + "\n"
                    "113,fixture-1,普,無相符測試片,NO FIXTURE TITLE,台灣,國語,Studio,90 分\n").encode()
        if host == maturity_singapore.API_HOST and path == maturity_singapore.API_PATH:
            url = (f"https://{maturity_singapore.DOWNLOAD_HOST}"
                   f"{maturity_singapore.DOWNLOAD_PREFIX}fixture.csv")
            return json.dumps({"code": 0, "data": {"url": url}}).encode()
        if (host == maturity_singapore.DOWNLOAD_HOST
                and path == maturity_singapore.DOWNLOAD_PREFIX + "fixture.csv"):
            row = {name: "" for name in maturity_singapore.HEADERS}
            row.update({"Year": "2025", "Title": "No fixture title", "Rating": "G - General",
                        "Decision": "Passed Clean", "Decision_Date": "1/2/2025",
                        "Classified_By": "IMDA"})
            target = io.StringIO()
            writer = csv.DictWriter(target, fieldnames=maturity_singapore.HEADERS)
            writer.writeheader()
            writer.writerows([row] * maturity_singapore.MIN_ROWS)
            return target.getvalue().encode()
        if host == maturity_quebec.HOST and path == maturity_quebec.API_PATH:
            assert params == {"id": maturity_quebec.DATASET}, params
            url = f"https://{maturity_quebec.HOST}{maturity_quebec.DOWNLOAD_PREFIX}fixture.csv"
            return json.dumps({"success": True, "result": {"resources": [
                {"id": maturity_quebec.RESOURCE, "url": url}]}}).encode()
        if (host == maturity_quebec.HOST
                and path == maturity_quebec.DOWNLOAD_PREFIX + "fixture.csv"):
            return maturity_quebec_payload()
        if host == maturity_italy.HOST and path == maturity_italy.INDEX_PATH:
            return b"".join(f'<a data-anno="{year}">'.encode() for year in range(2021, 2027))
        if host == maturity_italy.HOST and path.startswith(maturity_italy.DOWNLOAD_PREFIX):
            year = int(path.removeprefix(maturity_italy.DOWNLOAD_PREFIX).removesuffix(".csv"))
            if year != 2021:
                return maturity_italy_csv()
            rows = [{"ID": str(number), "TITOLO": f"No fixture title {number}",
                     "REGIA": "No fixture director", "MINUTAGGIO": "90",
                     "CLASSIFICAZIONE": "Opera per tutti. Adatta a qualsiasi pubblico.",
                     "NUMERO_CLASSIFICAZIONE": f"C{number:014d}", "SIGLA_SETTORE": "CLOP",
                     "DATA_CLASSIFICAZIONE": "2026-01-01"}
                    for number in range(1, maturity_italy.MIN_ROWS + 1)]
            return maturity_italy_csv(rows)
        if host == maturity_italy_historical.HOST and path == maturity_italy_historical.API_PATH:
            assert params == maturity_italy_historical.PARAMS, params
            return json.dumps({"recordsTotal": maturity_italy_historical.MIN_ROWS,
                "filename": (f"https://{maturity_italy_historical.HOST}"
                             f"{maturity_italy_historical.DOWNLOAD_PREFIX}fixture.csv")}).encode()
        if (host == maturity_italy_historical.HOST
                and path == maturity_italy_historical.DOWNLOAD_PREFIX + "fixture.csv"):
            return maturity_italy_historical_payload()
        raise AssertionError(f"an upstream the fixture does not record was asked: {method} {host}{path}")


def offline_connect(real):
    """`socket.connect` for loopback only. A client that bypasses `lib/http` dies here, loudly."""
    def connect(sock, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"the end-to-end run tried to reach {address}; it must stay offline")
        return real(sock, address)
    return connect


class Store:
    """The four sections these asserts read, and the header. den-core and den-atlas are the readers; this
    parses only what it asserts on."""

    def __init__(self, path):
        with open(path, "rb") as fh:
            self.blob = fh.read()
        magic, _format, _endian, _digest, count, self.rows, version, _ = struct.unpack(
            "<8sIIQII16s16s", self.blob[:64])
        assert magic == b"DENSTOR1", magic
        self.version = version.rstrip(b"\0").decode()
        self.table = {}
        for i in range(count):
            name, off, length, _width = struct.unpack("<16sQII", self.blob[64 + i * 32:96 + i * 32])
            self.table[name.rstrip(b"\0").decode()] = (off, length)

    def column(self, name, fmt, width):
        off, length = self.table[name]
        return list(struct.unpack(f"<{length // width}{fmt}", self.blob[off:off + length]))

    def keys(self):
        return [vector_blob.unpack_key(k) for k in self.column("keys", "Q", 8)]

    def text(self, ident):
        off, length = self.table["strings"]
        starts = self.column("str_off", "I", 4)
        return self.blob[off + starts[ident]:off + starts[ident + 1]].decode("utf-8")

    def span(self, name, at):
        offsets, values = self.column(f"{name}_o", "I", 4), self.column(f"{name}_v", "I", 4)
        return values[offsets[at]:offsets[at + 1]]

    def flags(self, name):
        return dict(zip(self.keys(), self.column(name, "B", 1)))


def keys_of(records):
    return {f"{r['mediaType']}:{r['tmdbId']}" for r in records}


def write_genres_moods_answer(out, key):
    """The answer shard the genres & moods ask would buy for `key`, beside its manifest, in the shape
    `run_combined` writes: one Choice per pick, one Noul per label."""
    questions, mapping, _ = genres_moods.questions()
    answers = {}
    for qid, question in questions.items():
        if question["type"] == "noul":
            answers[qid] = {"type": "noul", "noul": DERIVED_STRONG.get(mapping[qid]["label"], 0.05)}
            continue
        choice = DERIVED_PRIMARY if qid == "gm__primary_genre" else "none-fits"
        rest = 0.1 / (len(question["criteria"]) - 1)
        answers[qid] = {"type": "choice", "choice": choice, "confidence": 0.9,
                        "probabilities": {c: 0.9 if c == choice else rest for c in question["criteria"]}}
    run = {"runId": "den-run-fixture", "configSha256": "den-run-fixture"}
    media, tmdb_id = key.split(":")
    shard = os.path.join(out, artifacts.GENRES_MOODS_ANSWERS.filename.replace("*", "-fixture"))
    with open(shard, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({**run, "mediaType": media, "tmdbId": int(tmdb_id), "answers": answers}) + "\n")
    config = {"labelQuestionMapping": mapping, "requestedModel": genres_moods.PINNED_MODEL,
              "globalQuestionsSha256": genres_moods.rc.sha256_text(genres_moods.rc.canonical(questions)),
              "taxonomyVersion": genres_moods.gm.vocabulary()["version"]}
    with open(shard + ".manifest.json", "w", encoding="utf-8") as fh:
        json.dump({**run, "config": config}, fh)


def gate_passes(candidate, golden, floors, flag):
    """The quality gate's stand-in: the verdict `pipeline/eval_taxonomy.py --gate` gives a pass."""
    return subprocess.CompletedProcess([candidate, golden, floors, flag], 0, "", "")


class DenRun(unittest.TestCase):
    """One run of the whole pipeline over the fixture, and what its published-shape outputs must agree on."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="den-run-")
        cls.out = os.path.join(cls.tmp, "out")
        cls.meta = os.path.join(cls.out, artifacts.MANIFEST.filename)
        os.makedirs(cls.out)
        for kind in ("unproduced", "unbought"):
            for name in os.listdir(os.path.join(SEEDS, kind)):
                shutil.copy(os.path.join(SEEDS, kind, name), cls.out)
        for name in SEEDED_MANIFESTS:
            stamp_implementation(os.path.join(cls.out, name))
        write_genres_moods_answer(cls.out, DERIVED)
        spec = read_json(os.path.join(cls.out, "vectors-premise.json"))
        os.unlink(os.path.join(cls.out, "vectors-premise.json"))
        vector_blob.write(os.path.join(cls.out, artifacts.PREMISE_VECTORS.filename), spec["keys"],
                          bytes(x & 0xFF for key in spec["keys"] for x in embedding(f"premise {key}")),
                          spec["dims"])

        cls.embed = EmbedStandIn()
        canary = os.path.join(cls.tmp, "canary.json")
        cls.canary = cls.embed.canary(canary)
        env = {k: v for k, v in os.environ.items() if not k.startswith("WIKIMEDIA_ENTERPRISE")}
        env.update({"DEN_CACHE_DIR": os.path.join(cls.tmp, "cache"),
                    "DEN_EMBED_URL": cls.embed.url, "DEN_EMBED_CANARY": canary})
        cls.upstreams = Upstreams(http.request)
        den = load_den()
        cls.transcript = []
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(http, "request", cls.upstreams.request), \
                mock.patch.object(socket.socket, "connect", offline_connect(socket.socket.connect)), \
                mock.patch("time.sleep"), \
                mock.patch.object(genres_moods, "CURATED", CURATED), \
                mock.patch.dict(store.COMMITTED, {artifacts.PREMISE_TAGS.name: PREMISE_TAGS}), \
                mock.patch.object(genres_moods.gmm, "run_eval", gate_passes):
            cls.drive(den)

    @classmethod
    def tearDownClass(cls):
        cls.embed.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def den(cls, den, *argv):
        """`den <argv>` in this process; `(exit code, what it said)`."""
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
            code = den.main(list(argv))
        cls.transcript.append((argv, code, said.getvalue()))
        return code, said.getvalue()

    @classmethod
    def expect(cls, code, said, argv):
        if code != 0:
            raise AssertionError(f"`den {' '.join(argv)}` refused:\n{said[-3000:]}")

    @classmethod
    def drive(cls, den):
        common = ("--out-dir", cls.out, "--stamp-meta", cls.meta)
        cls.run_code, cls.run_said = cls.den(den, "run", *common, "--mode", "export")
        #: The stages `den run` began, in the order it began them, read off its `==> <stage>` headers.
        cls.began = re.findall(r"^==> (\w+)$", cls.run_said, re.M)
        cls.facts_refusal = cls.den(den, "stage", "facts", *common, "--dataset-version", GIVEN_VERSION)

    # ---- how far `den run` gets -------------------------------------------------------------------------

    def test_den_run_runs_every_stage_it_is_allowed_to(self):
        """Unattended, given no version: the stages from `facts` on take the one `finalize` derived."""
        self.assertEqual(self.run_code, 0, f"den run refused:\n{self.run_said[-3000:]}")
        self.assertEqual(self.began, [m.NAME for m in pipeline.stages()
                                      if m.NAME not in ("classify", "critique", "publish")])

    def test_a_given_version_is_only_a_check(self):
        """One given by hand that disagrees with the manifest is refused rather than obeyed: the facts would
        be written under a name the corpus join and the store would not look for."""
        code, said = self.facts_refusal
        self.assertEqual(code, 1)
        self.assertIn(f"--dataset-version {GIVEN_VERSION} is not this out-dir's generation", said)
        self.assertTrue(os.path.exists(self.path(artifacts.STORE)), "the stages after it ran on the derived one")

    def test_den_run_drains_fetch_over_a_title_below_the_floor(self):
        """`enrich` once left a below-floor title pending for good, so `remaining` never reached 0 and the
        drain refused its second batch as "every title below the vote floor", leaving the other media
        undrained. The fixture's universe holds one, and `den run` goes on past fetch to finalize."""
        self.assertLess(self.began.index("fetch"), self.began.index("finalize"))
        self.assertIn(f"==> fetch: {os.path.join(self.out, artifacts.ENRICHED.filename)} "
                      f"(1 movie batch(es), 1 tv batch(es))", self.run_said)

    def test_fetch_writes_no_empty_batch(self):
        """Each attempt that admitted nothing wrote a `batch-N.json` holding `[]`."""
        enriched = os.path.join(self.out, artifacts.ENRICHED.filename)
        for name in os.listdir(enriched):
            self.assertTrue(read_json(os.path.join(enriched, name)), f"{name} holds no title")

    def test_den_run_leaves_out_exactly_the_stages_that_buy_or_publish(self):
        order = [m.NAME for m in pipeline.stages()]
        self.assertEqual([name for name in order if name not in self.began], ["classify", "critique", "publish"])

    # ---- the published shapes agree with each other ---------------------------------------------------

    def path(self, artifact):
        return os.path.join(self.out, artifact.filename.format(version=self.version))

    @property
    def version(self):
        return read_json(self.meta)["datasetVersion"]

    def labels(self):
        return keys_of(read_json(self.path(artifacts.VECTOR_LABELS))["records"])

    def facts(self):
        return read_json(self.path(artifacts.FACTS))

    def corpus(self):
        with gzip.open(self.path(artifacts.CORPUS), "rt", encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def test_the_manifest_describes_the_labels_and_the_vectors_it_ships_beside(self):
        meta = read_json(self.meta)
        _count, dims, blob_keys, _blob, _base = vector_blob.read(self.path(artifacts.VECTORS))
        self.assertEqual(set(blob_keys), self.labels(), "every labelled title has exactly one plot vector")
        self.assertEqual(meta["count"], len(self.labels()))
        self.assertEqual(meta["dims"], dims)
        self.assertEqual(meta["labelsSha256"], sha256(self.path(artifacts.VECTOR_LABELS)))
        self.assertEqual(meta["vectorsSha256"], sha256(self.path(artifacts.VECTORS)))
        self.assertEqual(meta["embeddingSpace"], self.canary["spaceId"], "the space the canary verified")
        self.assertEqual(meta["embedderMaxTokens"], EmbedStandIn.HEALTH["max_tokens"])

    def test_the_facts_hold_both_passes_under_the_manifests_version(self):
        facts = self.facts()
        self.assertEqual(facts["datasetVersion"], self.version)
        with_vector = keys_of(r for r in facts["records"] if r["hasVector"])
        without = keys_of(r for r in facts["records"] if not r["hasVector"])
        self.assertEqual(with_vector, self.labels(), "the corpus pass covers exactly the labelled titles")
        with open(os.path.join(self.out, artifacts.DELTA_IDS.filename), encoding="utf-8") as fh:
            self.assertEqual(without, set(fh.read().split()), "the delta pass covers exactly the delta ids")

    def genres_moods(self):
        return read_json(self.path(artifacts.GENRES_MOODS))["titles"]

    def test_the_corpus_is_the_facts_joined_with_the_passes(self):
        facts, corpus = keys_of(self.facts()["records"]), self.corpus()
        self.assertEqual({row["key"] for row in corpus}, facts)
        self.assertEqual(len(corpus), len(facts), "one row per title")
        self.assertEqual({r["key"]: r["labels"] for r in corpus if r["labels"]}, self.genres_moods())
        self.assertEqual(set(self.genres_moods()), self.labels(), "every title with genres & moods was embedded")
        self.assertFalse([r["key"] for r in corpus if "premiseLabels" in r], "the premise copy is not joined")

    def test_the_genres_and_moods_jev_derived_reach_every_reader(self):
        """The reason for the switch: a title the curated file lacks gets its genres & moods from the
        genres & moods stage, and every stage after it reads them there — the embedded document, the
        labels `finalize` ships beside the vectors, the corpus and the store."""
        self.assertNotIn(DERIVED, read_json(CURATED)["titles"], "the fixture must not curate it")
        derived = self.genres_moods()[DERIVED]
        self.assertEqual((derived["source"], derived["primaryGenre"]), ("jev-v3", DERIVED_PRIMARY))
        self.assertEqual([s["label"] for s in derived["subgenres"]], ["Whodunit/Murder Mystery"])
        self.assertEqual([m["label"] for m in derived["moods"]], ["Tense/Edge-of-seat"])
        shipped = {f"{r['mediaType']}:{r['tmdbId']}": r
                   for r in read_json(self.path(artifacts.VECTOR_LABELS))["records"]}
        self.assertEqual({k: shipped[DERIVED][k] for k in ("primaryGenre", "subgenres", "moods")},
                         {k: derived[k] for k in ("primaryGenre", "subgenres", "moods")})
        with open(self.path(artifacts.EMBED_LABELS), encoding="utf-8") as fh:
            embedded = [json.loads(line) for line in fh if f'"tmdbId":{DERIVED.split(":")[1]}' in line]
        self.assertEqual([r["primaryGenre"] for r in embedded if r["mediaType"] == "tv"], [DERIVED_PRIMARY])
        row = next(r for r in self.corpus() if r["key"] == DERIVED)
        self.assertEqual(row["labels"], derived)

    def test_a_title_only_the_premise_labels_named_has_no_genres_and_moods(self):
        """tv:900006's genres & moods were only ever the premise pass's copy, which is no longer a source."""
        premise = keys_of(read_json(self.path(artifacts.PREMISE_LABELS))["records"])
        self.assertIn("tv:900006", premise)
        self.assertNotIn("tv:900006", self.genres_moods())
        self.assertIsNone(next(r for r in self.corpus() if r["key"] == "tv:900006")["labels"])

    def test_the_store_is_the_corpus_and_the_manifest_names_it(self):
        store_path = self.path(artifacts.STORE)
        store, meta = Store(store_path), read_json(self.meta)
        corpus = sorted(self.corpus(), key=lambda r: (r["mediaType"] != "movie", r["tmdbId"]))
        self.assertEqual(store.keys(), [row["key"] for row in corpus])
        self.assertEqual(store.rows, len(self.facts()["records"]))
        self.assertEqual(store.version, self.version)
        self.assertEqual(meta["storeFile"], os.path.basename(store_path))
        self.assertEqual(meta["storeSha256"], sha256(store_path))
        self.assertEqual(meta["storeBytes"], os.path.getsize(store_path))
        for entry in meta["storeInputs"]:
            self.assertEqual(entry["sha256"], sha256(entry["path"]), f"storeInputs {entry['arg']}")

    def test_a_critics_list_filed_under_p179_is_not_the_franchise(self):
        """movie:900001 is filed under a Wikimedia list article (Q98000000, the least Q-id) and a film
        trilogy. The series reaches the store; the list is named nowhere."""
        record = next(r for r in self.facts()["records"] if r["mediaType"] == "movie" and r["tmdbId"] == 900001)
        self.assertEqual(record["franchise"], ["Q98000001"])
        self.assertNotIn("Q98000000", self.facts()["entities"])
        store = Store(self.path(artifacts.STORE))
        offsets, values = store.column("franchise_o", "I", 4), store.column("franchise_v", "I", 4)
        row = store.keys().index("movie:900001")
        self.assertEqual(values[offsets[row]:offsets[row + 1]], [98000001])

    def test_awards_reach_the_store_by_ceremony(self):
        """movie:900001 won a category of the Harbour Film Awards (P361), was nominated for another (P31)
        and for a festival prize that names only its festival (P1027). Won at the Harbour Film Awards,
        nominated at the Skerry Film Festival, and the ceremonies are named in the store."""
        record = next(r for r in self.facts()["records"] if r["mediaType"] == "movie" and r["tmdbId"] == 900001)
        self.assertEqual(record["awardsWonAt"], ["Q99000010"])
        self.assertEqual(record["awardsNominatedAt"], ["Q99000020"])
        self.assertNotIn("Q99000001", self.facts()["entities"], "a category is not named")
        store = Store(self.path(artifacts.STORE))
        ceremonies = store.column("ceremony_qid", "I", 4)
        offsets = store.column("award_o", "I", 4)
        values, won = store.column("award_v", "I", 4), store.column("award_w", "B", 1)
        row = store.keys().index("movie:900001")
        self.assertEqual([(ceremonies[v], w) for v, w in zip(values[offsets[row]:offsets[row + 1]],
                                                             won[offsets[row]:offsets[row + 1]])],
                         [(99000010, 1), (99000020, 0)])
        # The series nominated at every merged body (`with_merged_award_bodies`) is filed under each `into`,
        # and no `from` reaches the table.
        merges = read_json(AWARD_MERGES)["merges"]
        row = store.keys().index("tv:900001")
        self.assertEqual(sorted(ceremonies[v] for v in values[offsets[row]:offsets[row + 1]]),
                         sorted(int(m["into"][1:]) for m in merges))
        self.assertFalse({int(m["from"][1:]) for m in merges} & set(ceremonies))
        self.assertEqual(self.facts()["entities"]["Q91000001"]["imdbId"], "nm9000001")

    def test_a_persons_traits_reach_the_store(self):
        """Mara Voss directs movie:900001: her gender, birth, citizenship and occupation come from the
        fixture Wikidata, ship on her entity, and land in the store as entity ids and a day count."""
        entity = self.facts()["entities"]["Q91000001"]
        self.assertEqual({k: entity[k] for k in ("gender", "born", "citizenship", "occupation")},
                         {"gender": ["Q6581072"], "born": {"date": "1971-04-02", "precision": "day"},
                          "citizenship": ["Q96000001"], "occupation": ["Q2526255"]})
        self.assertEqual(self.facts()["entities"]["Q6581072"]["en"], "female")
        store = Store(self.path(artifacts.STORE))
        qids = store.column("ent_qid", "I", 4)
        at = qids.index(91000001)
        offsets, genders = store.column("ent_gender_o", "I", 4), store.column("ent_gender_v", "I", 4)
        self.assertEqual([qids[e] for e in genders[offsets[at]:offsets[at + 1]]], [6581072])
        self.assertEqual(store.column("ent_born", "i", 4)[at], 456, "1971-04-02")
        self.assertEqual(store.column("ent_born_prec", "B", 1)[at], 0)

    def test_a_birthplace_and_its_country_reach_the_store(self):
        """Mara Voss was born in Portland, which Wikidata puts in the United States; Juno Park, who acts in
        movie:900001, in a place it puts in no country. Both places are named, and the country ships its
        ISO code."""
        entities = self.facts()["entities"]
        self.assertEqual({k: entities["Q91000001"][k] for k in ("birthplace", "birthcountry")},
                         {"birthplace": ["Q96000101"], "birthcountry": ["Q96000001"]})
        self.assertEqual(entities["Q91000003"]["birthplace"], ["Q96000102"])
        self.assertNotIn("birthcountry", entities["Q91000003"])
        self.assertEqual((entities["Q96000101"]["en"], entities["Q96000001"]["iso"]), ("Portland", "US"))
        store = Store(self.path(artifacts.STORE))
        qids = store.column("ent_qid", "I", 4)
        mara, juno, usa = qids.index(91000001), qids.index(91000003), qids.index(96000001)
        self.assertEqual([qids[e] for e in store.span("ent_bplace", mara)], [96000101])
        self.assertEqual([qids[e] for e in store.span("ent_bcountry", mara)], [96000001])
        self.assertEqual([qids[e] for e in store.span("ent_bplace", juno)], [96000102])
        self.assertEqual(store.span("ent_bcountry", juno), [])
        self.assertEqual(store.text(store.column("ent_iso", "I", 4)[usa]), "US")
        self.assertEqual(store.column("ent_iso", "I", 4)[mara], 0xFFFFFFFF)

    def test_the_source_works_authors_reach_the_store(self):
        """movie:900001 is based on The Keeper's Book, which Hollis Crane and Idris Thale wrote. The authors
        are named like any entity, aliases and all, though nothing credits Hollis Crane."""
        record = next(r for r in self.facts()["records"] if (r["mediaType"], r["tmdbId"]) == ("movie", 900001))
        self.assertEqual(record["sourceAuthors"], ["Q91000002", "Q91000017"])
        self.assertEqual(self.facts()["entities"]["Q91000017"], {"en": "Hollis Crane", "aliases": ["H. Crane"]})
        store = Store(self.path(artifacts.STORE))
        qids = store.column("ent_qid", "I", 4)
        row = store.keys().index("movie:900001")
        self.assertEqual([qids[e] for e in store.span("src_authors", row)], [91000002, 91000017])

    def test_the_premise_tags_reach_the_store(self):
        """The seeded tag sets land on their titles in the file's order; every other title owns none."""
        store = Store(self.path(artifacts.STORE))
        tags = read_json(PREMISE_TAGS)["tags"]
        for row, key in enumerate(store.keys()):
            self.assertEqual([store.text(i) for i in store.span("premise_tag", row)], tags.get(key, []), key)

    def test_every_shipped_title_has_a_vector_and_says_which(self):
        store = Store(self.path(artifacts.STORE))
        plot, premise = store.flags("vec_plot_has"), store.flags("vec_premise_has")
        premise_keys = keys_of(read_json(self.path(artifacts.PREMISE_LABELS))["records"])
        for key in store.keys():
            self.assertTrue(plot[key] or premise[key], f"{key} ships with no vector at all")
            self.assertEqual(bool(plot[key]), key in self.labels(), f"{key}: plot vector vs the plot labels")
            self.assertEqual(bool(premise[key]), key in premise_keys, f"{key}: premise vector vs its labels")
        self.assertEqual(store.flags("facts_has_vec"), plot, "the facts' hasVector stamp agrees with the blob")

    def test_nothing_below_the_floor_ships(self):
        """The title was offered — it is in the universe — and the gate kept it out of everything after."""
        universe = read_json(os.path.join(self.out, artifacts.UNIVERSE_MOVIE.filename))
        self.assertIn(BELOW_FLOOR, keys_of(universe), "the fixture must offer the title for this to prove anything")
        enriched = os.path.join(self.out, artifacts.ENRICHED.filename)
        batches = [row for name in sorted(os.listdir(enriched))
                   for row in read_json(os.path.join(enriched, name))]
        with open(os.path.join(self.out, artifacts.ARTICLES.filename), encoding="utf-8") as fh:
            dumped = [json.loads(line) for line in fh]
        with open(os.path.join(self.out, artifacts.EMBED_LABELS.filename), encoding="utf-8") as fh:
            embedded = [json.loads(line) for line in fh]
        for what, keys in (("the enriched batches", keys_of(batches)), ("the article dump", keys_of(dumped)),
                           ("the embed store", keys_of(embedded)), ("the labels", self.labels()),
                           ("the facts", keys_of(self.facts()["records"])),
                           ("the corpus", {r["key"] for r in self.corpus()}),
                           ("the store", set(Store(self.path(artifacts.STORE)).keys()))):
            self.assertNotIn(BELOW_FLOOR, keys, f"a title below every floor reached {what}")

    # ---- the pathologies the fixture was built to carry --------------------------------------------------

    def enriched(self, key):
        enriched = os.path.join(self.out, artifacts.ENRICHED.filename)
        rows = [row for name in sorted(os.listdir(enriched)) for row in read_json(os.path.join(enriched, name))]
        return next(row for row in rows if f"{row['mediaType']}:{row['tmdbId']}" == key)

    def test_each_title_took_the_path_it_is_in_the_fixture_for(self):
        store_keys = set(Store(self.path(artifacts.STORE)).keys())
        facts = {f"{r['mediaType']}:{r['tmdbId']}": r for r in self.facts()["records"]}
        # A film and a series sharing tmdbId 900001 are two titles all the way through.
        self.assertTrue({"movie:900001", "tv:900001"} <= store_keys)
        # Below TMDB's regional floor, admitted on its three Wikipedias, grounded on the French one.
        jardin = self.enriched("movie:900002")
        self.assertEqual((jardin["plotLanguage"], jardin["plotArticleRole"]), ("fr", "own-other-language"))
        # An English article with no describing section: ships plotless, never dumped for the classifier.
        harbour = self.enriched("movie:900003")
        self.assertEqual((harbour["hasWikiPlot"], harbour["noPlotReason"]), (False, "noSection"))
        with open(os.path.join(self.out, artifacts.ARTICLES.filename), encoding="utf-8") as fh:
            self.assertNotIn("movie:900003", keys_of(json.loads(line) for line in fh))
        self.assertIn("movie:900003", self.labels())
        # The disambiguator comes off the display title; the non-Latin original title survives.
        self.assertEqual(facts["movie:900003"]["titles"]["en"], "Quiet Harbour")
        self.assertEqual(facts["tv:900005"]["titles"]["orig"], "東京ナイトリレー")
        # A premise vector and no plot vector, so a vectorless facts record.
        self.assertEqual(facts["tv:900006"]["hasVector"], False)
        self.assertIn("tv:900006", store_keys)

    def test_the_overview_is_wikipedias_or_nothing(self):
        """`overview` is the plot the Wikipedia fetch read, or empty."""
        self.assertTrue(self.enriched("movie:900001")["overview"].startswith("On a storm-bound island"))
        self.assertEqual(self.enriched("movie:900003")["overview"], "")

    def test_an_export_run_asks_tmdb_nothing_and_writes_no_tmdb_field(self):
        """oxyc/den-dataset#53: every field a batch row carries is Wikidata's or Wikipedia's. `animated` is
        read off the fixture's genres and types — the Tokyo series is typed an anime television series."""
        self.assertNotIn(tmdb_api.HOST, self.upstreams.hosts)
        enriched = os.path.join(self.out, artifacts.ENRICHED.filename)
        rows = [row for name in sorted(os.listdir(enriched)) for row in read_json(os.path.join(enriched, name))]
        self.assertEqual({field for row in rows for field in row} & set(enrich.NOT_WRITTEN), set())
        self.assertEqual({f"{r['mediaType']}:{r['tmdbId']}": r["animated"] for r in rows},
                         {"movie:900001": False, "movie:900002": False, "movie:900003": False,
                          "tv:900001": False, "tv:900005": True})

    def test_only_the_recorded_upstreams_were_asked(self):
        self.assertEqual(self.upstreams.hosts, {"query.wikidata.org",
                                                maturity_norway.HOST,
                                                "www.data.gouv.fr", "static.data.gouv.fr", "dados.mj.gov.br",
                                                maturity_taiwan.INDEX_HOST, "file.moc.gov.tw",
                                                maturity_singapore.API_HOST,
                                                maturity_singapore.DOWNLOAD_HOST,
                                                maturity_quebec.HOST,
                                                maturity_italy.HOST,
                                                "en.wikipedia.org", "fr.wikipedia.org", "ja.wikipedia.org"})


class UnproducedSeeds(unittest.TestCase):
    """The six inputs `pipeline/fixture-corpus/seeds/unproduced/` stands in for have no producing stage."""

    def test_no_stage_produces_a_seeded_input(self):
        owners = {bind(entry).artifact.name: module.NAME for module in pipeline.stages() for entry in module.OUTPUTS}
        for name, files in UNPRODUCED.items():
            self.assertNotIn(
                name, owners,
                f"stage `{owners.get(name)}` now produces `{name}`. Delete "
                f"{', '.join(os.path.join('pipeline/fixture-corpus/seeds/unproduced', f) for f in files)} "
                f"and its entry in UNPRODUCED, so the run builds it rather than reading a hand-made copy "
                f"(oxyc/den-dataset#27).")

    def test_each_seed_carries_the_name_its_artifact_is_read_under(self):
        catalogue = {artifact.name: artifact for artifact in artifacts.CATALOGUE}
        for name, files in UNPRODUCED.items():
            written = files[0].replace("vectors-premise.json", artifacts.PREMISE_VECTORS.filename)
            self.assertTrue(fnmatch.fnmatch(written, catalogue[name].filename),
                            f"{files[0]} would not be found as `{name}` ({catalogue[name].filename})")
            for seed in files:
                self.assertTrue(os.path.isfile(os.path.join(SEEDS, "unproduced", seed)), seed)
        self.assertEqual(sorted(os.listdir(os.path.join(SEEDS, "unproduced"))),
                         sorted(f for files in UNPRODUCED.values() for f in files),
                         "a file in seeds/unproduced/ that UNPRODUCED does not name")


class SeededManifests(unittest.TestCase):
    def test_a_seed_manifest_as_committed_is_refused_by_the_audit(self):
        """The seeds record no implementation digests of their own, and the audit refuses a manifest that
        records none — so the run's audit passes only on what `stamp_implementation` wrote."""
        for name in SEEDED_MANIFESTS:
            path = next(os.path.join(SEEDS, kind, name) for kind in ("unbought", "unproduced")
                        if os.path.isfile(os.path.join(SEEDS, kind, name)))
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "records no implementation"):
                audit_combined.validate_implementation(name, read_json(path)["config"])


class NoStageReadsWhatALaterOneWrites(unittest.TestCase):
    def test_a_fresh_out_dir_can_start(self):
        """`docfacts` and `embed` read `labels-t02.json`, which `finalize` writes after them, so a fresh
        out-dir could only start from a previous run's copy — the fixture seeded one. The one read of a
        later stage's output left is by design: a delta skips what the previous run's genres & moods name,
        because a delta extends an out-dir rather than starting one, and an export universe reads nothing."""
        stages = pipeline.stages()
        for i, module in enumerate(stages):
            later = {bind(e).artifact.name: m.NAME for m in stages[i + 1:] for e in m.OUTPUTS}
            reads = {bind(e).artifact.name for e in module.INPUTS} & set(later)
            if module.NAME == "worklist":
                reads -= {artifacts.GENRES_MOODS.name}
            self.assertEqual({name: later[name] for name in reads}, {},
                             f"{module.NAME} reads what a later stage writes")


class TheClassifyPassStillBuys(unittest.TestCase):
    def test_classify_and_critique_are_left_out_of_an_unpaid_run(self):
        """`seeds/unbought/` stands in for the passes CI cannot buy. If either stops spending, `den run` runs
        it and the seed shadows its output: delete that pass's seed."""
        for name in ("classify", "critique"):
            stage = pipeline.stage(name)
            self.assertTrue(stage.SPENDS and not getattr(stage, "FREE_WITHOUT_SPEND", False),
                            f"{name} runs without --spend now: delete its seed in "
                            f"pipeline/fixture-corpus/seeds/unbought/")


if __name__ == "__main__":
    unittest.main()
