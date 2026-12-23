# project/ncop_internal/management/commands/ingest_chat_knowledge.py
# ---------------------------------------------------------------------------
# NCOP Assistant (Phase 1) — builds the RAG knowledge base: chunks the root
# docs + graphify's code-graph report + the sidebar layer catalog, embeds
# them (chat_engine.get_embedding_function(), Chroma's bundled ONNX
# MiniLM-L6-v2 — no torch), and upserts into the persistent Chroma
# collection (chat_engine.get_collection()).
#
# Run manually / occasionally (whenever the source docs or map-layers.js
# change) — never automatically on server start, since ingestion is a
# one-time cost (chunking + embedding a few hundred records), not a
# per-request one. Deterministic chunk ids mean reruns upsert cleanly
# rather than duplicating vectors, so this is always safe to re-run.
#
#   python manage.py ingest_chat_knowledge [--rebuild]
# ---------------------------------------------------------------------------

import re
from html.parser import HTMLParser

from django.conf import settings
from django.core.management.base import BaseCommand

from ncop_internal import chat_engine
from ncop_internal.controls_catalog import RAIL_CONTROLS
from ncop_internal.layer_catalog_parser import parse_layer_catalog

# Root-level docs actually worth embedding for the assistant's own Q&A —
# CONTEXT.md (dense whole-codebase map) and the temporal-layer behavior
# guide. The GCOP integration guides and the Tailscale API guide are
# real docs but scoped to internal integration/ops details an end user
# asking the assistant questions has no reason to see — deliberately
# excluded from the knowledge base (not deleted, just not ingested).
# NOTE (15 Dec 2026): "TEMPORAL_LAYERS_GUIDE.md" sat in this list for months as a bare
# root path and was silently skipped on every run - the file had been moved into
# Functionality_documentation/. The whole `doc` bucket was therefore CONTEXT.md alone.
# Paths here are repo-root-relative and a missing one only prints "Skipping missing doc",
# so check that line in the output after editing this list.
#
# What is deliberately NOT ingested, and why:
#   - PLAN and RESEARCH documents (NCOP_BOARD_REPORTING_PLAN.md, MULTI_HAZARD_EXPANSION_PLAN.md,
#     NCOP_DSS_UPGRADE_RESEARCH.md). These describe work that is proposed or still being
#     studied. An assistant that has read them will describe unbuilt features as if they
#     exist, which for an NDMA-facing tool is worse than not answering.
#   - GCOP/CCOP integration guides, the Tailscale guide, PMD scraping methodology, machine
#     setup - internal integration and ops detail an end user has no reason to see (the
#     original policy for this list; kept).
#   - folder_tree_updated.txt, commit summaries, logs, the thesis and the overview PDF -
#     either noise, or not text this pipeline reads.
DOC_FILES = [
    "CONTEXT.md",
    "Functionality_documentation/TEMPORAL_LAYERS_GUIDE.md",
    "Functionality_documentation/TEMPORAL_SLIDER_OPACITY_ANIMATION.md",
    # The two deep hazard methodologies: the subject matter the assistant is asked about most,
    # and the only places the full early-warning reasoning is written down.
    "Functionality_documentation/FLASH_FLOOD_EARLY_WARNING_METHODOLOGY.md",
    "Functionality_documentation/LANDSLIDE_EARLY_WARNING_METHODOLOGY.md",
    "Functionality_documentation/story-mode-export-report-guide.md",
]
GRAPH_REPORT_FILE = "graphify-out/GRAPH_REPORT.md"
MAP_LAYERS_FILE = "frontend/src/modules/map-layers.js"
# Earth Engine sidebar layers (heat index, the ECMWF parameters, fires, NO2, aerosol, drought,
# exposure) are defined here and spread into map-layers.js at runtime with `...withThumbs(...)`.
# The static parser above therefore never saw a single one of them, so the assistant had no
# description for any ews_ layer. They are collected separately below.
EWS_LAYERS_FILE = "frontend/src/modules/ews-data-layers.js"
DOCS_PAGE_URL = "/docs/"  # rendered in-process via Django's test Client — see _collect_docs_page


# ---- /docs/ HTML -> plain text (stdlib only, no bs4/lxml) -----------------
# The public documentation page (ncop_internal.views.documentation_view,
# templates/documentation.html) is a real, hand-written ~2,600-line page —
# genuinely worth ingesting — but it's full HTML with a large inline
# <style> block, not markdown. This walks it with Python's built-in
# html.parser (zero new dependency, matching this ingestion command's own
# established "hand-roll it with stdlib rather than add a library"
# convention — see split_into_char_budget_chunks above), skipping
# <script>/<style>/<svg> content and turning heading tags into "#"-prefixed
# lines so the OUTPUT can be fed straight through the same
# split_markdown_into_sections()/split_into_char_budget_chunks() pipeline
# every other doc already uses — no separate chunking path needed.
_SKIP_CONTENT_TAGS = {"script", "style", "head", "noscript", "svg"}
_BLOCK_TAGS = {"p", "div", "section", "article", "li", "tr", "table", "ul", "ol", "br", "hr"}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


class _DocPageTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip_depth = 0
        self._parts = []

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in _HEADING_TAGS:
            level = min(int(tag[1]), 4)  # split_markdown_into_sections only recognizes up to ####
            self._parts.append("\n" + "#" * level + " ")
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP_CONTENT_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in _HEADING_TAGS or tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        if self._skip_depth:
            return
        text = data.strip()
        if text:
            self._parts.append(text + " ")

    def get_text(self):
        raw = "".join(self._parts)
        raw = re.sub(r"[ \t]+", " ", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def html_to_text(html):
    parser = _DocPageTextExtractor()
    parser.feed(html)
    return parser.get_text()

CHUNK_CHAR_BUDGET = 1000
CHUNK_OVERLAP = 100

_HEADER_RE = re.compile(r"^(#{1,4})\s+(.*)$", re.MULTILINE)


def split_markdown_into_sections(text):
    """Splits `text` on markdown headers (#, ##, ###, ####) so a chunk never
    straddles two unrelated sections. Returns [(heading, section_text), ...]
    — heading is "" for any content before the first header."""
    matches = list(_HEADER_RE.finditer(text))
    if not matches:
        return [("", text)]
    sections = []
    if matches[0].start() > 0:
        sections.append(("", text[: matches[0].start()]))
    for i, m in enumerate(matches):
        heading = m.group(2).strip()
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections.append((heading, text[start:end]))
    return sections


def split_into_char_budget_chunks(text, budget=CHUNK_CHAR_BUDGET, overlap=CHUNK_OVERLAP):
    """Sliding-window character splitter with overlap, breaking on paragraph
    boundaries where possible so a chunk doesn't cut a sentence in half more
    than necessary. Pure stdlib — langchain_text_splitters isn't actually
    installed (verified: unbundled from core langchain as of 1.0), and this
    codebase's own "optimized, low-memory" constraint doesn't justify adding
    a new dependency for ~30 lines of splitting logic."""
    text = text.strip()
    if len(text) <= budget:
        return [text] if text else []

    paragraphs = re.split(r"\n\s*\n", text)
    chunks = []
    current = ""
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= budget:
            current = candidate
            continue
        if current:
            chunks.append(current)
            # Carry the tail of the previous chunk forward as overlap.
            current = current[-overlap:] + "\n\n" + para if overlap else para
        else:
            current = para
        # A single paragraph longer than the whole budget still needs a
        # hard cut, character-wise.
        while len(current) > budget:
            chunks.append(current[:budget])
            current = current[budget - overlap:]
    if current:
        chunks.append(current)
    return chunks


class Command(BaseCommand):
    help = "Builds/updates the NCOP Assistant's RAG knowledge base (Chroma persistent collection)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--rebuild", action="store_true",
            help="Drop and recreate the collection instead of upserting into the existing one.",
        )

    def handle(self, *args, **options):
        collection = chat_engine.get_collection()

        if options["rebuild"]:
            self.stdout.write("Rebuilding collection from scratch...")
            # Reuses the SAME client get_collection() above already built
            # (telemetry-disabled, see chat_engine.get_collection's own
            # comment) rather than constructing a second PersistentClient
            # just for this one call.
            chat_engine._client.delete_collection(chat_engine.COLLECTION_NAME)
            chat_engine._collection = None  # force re-creation on next get_collection()
            collection = chat_engine.get_collection()

        ids, documents, metadatas = [], [], []

        doc_count = self._collect_docs(ids, documents, metadatas)
        docs_page_count = self._collect_docs_page(ids, documents, metadatas)
        graph_count = self._collect_graph_report(ids, documents, metadatas)
        layer_count = self._collect_layer_catalog(ids, documents, metadatas)
        layer_count += self._collect_ews_layers(ids, documents, metadatas)
        control_count = self._collect_controls(ids, documents, metadatas)
        code_count = self._collect_code(ids, documents, metadatas)
        route_count = self._collect_routes(ids, documents, metadatas)

        if not ids:
            self.stderr.write(self.style.ERROR("Nothing to ingest — no chunks produced."))
            return

        # Chroma's add() upserts cleanly on matching ids (Chroma>=0.5 treats
        # add() as upsert-if-exists for this client), but batch through
        # upsert() explicitly so a rerun after editing a doc always reflects
        # the latest text rather than silently keeping stale content.
        BATCH = 200
        for i in range(0, len(ids), BATCH):
            collection.upsert(
                ids=ids[i:i + BATCH],
                documents=documents[i:i + BATCH],
                metadatas=metadatas[i:i + BATCH],
            )

        # PRUNE WHAT THIS RUN NO LONGER PRODUCES.
        # upsert() updates and inserts; it never deletes. Every other source here
        # has a stable id per item (one per doc heading, one per layer), so a
        # rerunoverwrites cleanly. The DERIVED sources do not: their ids are
        # positional (code:<module>:<n>, route:<n>), so when the code shrinks -
        # the chunker going from 728 chunks to 719 after one fix, which really
        # happened on 23 December 2026 - the last nine ids are simply orphaned and
        # keep being retrieved, forever, describing code that no longer exists.
        # Same lesson as the report snapshots' own prune.
        stale = self._prune_derived(collection, ids)

        self.stdout.write(self.style.SUCCESS(
            f"Ingested {len(ids)} chunks total "
            f"({doc_count} doc, {docs_page_count} docs-page, {graph_count} graph-report, "
            f"{layer_count} layer-catalog, {control_count} rail-control, {code_count} code, "
            f"{route_count} route-catalogue) "
            f"into '{chat_engine.COLLECTION_NAME}' at {chat_engine.CHROMA_DB_DIR}"
            + (f"; pruned {stale} stale derived chunks" if stale else "")
        ))

    # Sources whose ids are POSITIONAL and therefore go stale when the thing they
    # were derived from shrinks. Keyed by source_type, valued by id prefix.
    DERIVED_SOURCES = {"code": "code:", "route_catalogue": "route:"}

    def _prune_derived(self, collection, fresh_ids):
        """Delete derived chunks this run did not produce. See the call site."""
        fresh = set(fresh_ids)
        removed = 0
        for source_type in self.DERIVED_SOURCES:
            try:
                existing = collection.get(where={"source_type": source_type},
                                          include=[])
            except Exception as exc:                     # noqa: BLE001
                self.stderr.write(self.style.WARNING(
                    f"Could not list {source_type} chunks to prune: {exc}"))
                continue
            orphans = [i for i in (existing.get("ids") or []) if i not in fresh]
            if orphans:
                collection.delete(ids=orphans)
                removed += len(orphans)
        return removed

    def _collect_docs_page(self, ids, documents, metadatas):
        """Renders the app's own /docs/ documentation page in-process via
        Django's test Client (same pattern used throughout this project for
        live verification) and ingests it — environment-generic by
        construction: it always renders THIS app's own /docs/ route, so the
        exact same code path is correct whether that's served at
        127.0.0.1:8000/docs/ in dev or /docs/ behind a real host in
        staging/prod. Never a hardcoded absolute URL."""
        from django.test import Client
        try:
            client = Client(SERVER_NAME="127.0.0.1")
            response = client.get(DOCS_PAGE_URL)
            if response.status_code != 200:
                self.stderr.write(self.style.WARNING(
                    f"{DOCS_PAGE_URL} returned {response.status_code} — skipping docs page ingestion"
                ))
                return 0
            html = response.content.decode("utf-8", errors="replace")
        except Exception as e:
            self.stderr.write(self.style.WARNING(f"Could not render {DOCS_PAGE_URL}: {e}"))
            return 0

        text = html_to_text(html)
        if not text:
            self.stderr.write(self.style.WARNING(f"{DOCS_PAGE_URL} produced no extractable text — skipping"))
            return 0

        count = 0
        for section_idx, (heading, section_text) in enumerate(split_markdown_into_sections(text)):
            for chunk_idx, chunk in enumerate(split_into_char_budget_chunks(section_text)):
                ids.append(f"docs_page:{section_idx}:{chunk_idx}")
                documents.append(chunk)
                meta = {"source_type": "doc", "source_file": "documentation.html", "chunk_index": chunk_idx}
                if heading:
                    meta["section_heading"] = heading
                metadatas.append(meta)
                count += 1
        return count

    def _collect_docs(self, ids, documents, metadatas):
        count = 0
        for filename in DOC_FILES:
            path = settings.REPO_ROOT / filename
            if not path.exists():
                self.stderr.write(self.style.WARNING(f"Skipping missing doc: {filename}"))
                continue
            text = path.read_text(encoding="utf-8")
            for section_idx, (heading, section_text) in enumerate(split_markdown_into_sections(text)):
                for chunk_idx, chunk in enumerate(split_into_char_budget_chunks(section_text)):
                    ids.append(f"doc:{filename}:{section_idx}:{chunk_idx}")
                    documents.append(chunk)
                    meta = {"source_type": "doc", "source_file": filename, "chunk_index": chunk_idx}
                    if heading:
                        meta["section_heading"] = heading
                    metadatas.append(meta)
                    count += 1
        return count

    def _collect_graph_report(self, ids, documents, metadatas):
        path = settings.REPO_ROOT / GRAPH_REPORT_FILE
        if not path.exists():
            self.stderr.write(self.style.WARNING(f"Skipping missing graph report: {GRAPH_REPORT_FILE}"))
            return 0
        text = path.read_text(encoding="utf-8")
        count = 0
        for section_idx, (heading, section_text) in enumerate(split_markdown_into_sections(text)):
            for chunk_idx, chunk in enumerate(split_into_char_budget_chunks(section_text)):
                ids.append(f"graph_report:{section_idx}:{chunk_idx}")
                documents.append(chunk)
                meta = {"source_type": "graph_report", "source_file": "GRAPH_REPORT.md", "chunk_index": chunk_idx}
                if heading:
                    meta["section_heading"] = heading
                metadatas.append(meta)
                count += 1
        return count

    def _collect_ews_layers(self, ids, documents, metadatas):
        """Earth Engine sidebar layers, which live in ews-data-layers.js as flat `key: {...}` maps
        inside `export const ews<Name>Items = {...}` and are spread into map-layers.js at runtime.
        Parsed with a small brace walk rather than a regex over the whole file, so a description
        containing braces or nested quotes cannot swallow the next layer."""
        path = settings.REPO_ROOT / EWS_LAYERS_FILE
        if not path.exists():
            self.stderr.write(self.style.WARNING(f"Skipping missing ews layer source: {EWS_LAYERS_FILE}"))
            return 0
        src = path.read_text(encoding="utf-8")
        count = 0
        for m in re.finditer(r"export const (ews\w+Items) = \{", src):
            group, start = m.group(1), m.end()
            depth, i = 1, start
            while i < len(src) and depth:
                depth += (src[i] == "{") - (src[i] == "}")
                i += 1
            block = src[start:i - 1]
            for im in re.finditer(r"^  (\w+): \{$", block, re.M):
                key, s0 = im.group(1), im.end()
                d, j = 1, s0
                while j < len(block) and d:
                    d += (block[j] == "{") - (block[j] == "}")
                    j += 1
                item = block[s0:j - 1]
                # The value may sit on the next line, and may contain escaped quotes.
                def field(name, _item=item):
                    hit = re.search(name + r':\s*"((?:[^"\\]|\\.)*)"', _item)
                    return hit.group(1) if hit else ""
                label, info, title = field("label"), field("information"), field("title")
                if not label:
                    continue
                text = f"Layer: {label}."
                if title:
                    text += f" Shows: {title}."
                if info:
                    text += " " + info.replace('\\"', '"')
                text += f" (sidebar group: {group}, key: {key})"
                ids.append(f"layer:ews:{key}")
                documents.append(text)
                metadatas.append({"source_type": "layer_catalog", "source_file": "ews-data-layers.js",
                                  "item_key": key, "category_key": "ews", "subcategory_key": group})
                count += 1
        return count

    def _collect_layer_catalog(self, ids, documents, metadatas):
        path = settings.REPO_ROOT / MAP_LAYERS_FILE
        if not path.exists():
            self.stderr.write(self.style.WARNING(f"Skipping missing layer catalog source: {MAP_LAYERS_FILE}"))
            return 0
        source = path.read_text(encoding="utf-8")
        records = parse_layer_catalog(source)
        count = 0
        for record in records:
            item_key = record["itemKey"]
            # Trailing period is deliberate — chatbot.py's _fallback_description
            # (used when the model itself returns no content alongside a
            # navigate_to call) shows this raw chunk text directly, and a
            # clean sentence break after the label reads far better than
            # "Layer: Dust The Dust layer displays..." running together.
            text_parts = [f"Layer: {record['label']}."]
            if record["information"]:
                text_parts.append(record["information"])
            text_parts.append(
                f"(category: {record['categoryKey']}, subcategory: {record['subcategoryKey']}, "
                f"type: {record['itemType']})"
            )
            documents.append(" ".join(text_parts))
            # itemKey alone isn't guaranteed globally unique (e.g.
            # "major_rivers" is legitimately defined twice, under both
            # gis_layers and flood, with different descriptions) —
            # category_key makes the Chroma id unique while item_key stays
            # in the metadata as-is for Phase 2's navigation lookups.
            ids.append(f"layer:{record['categoryKey']}:{item_key}")
            metadatas.append({
                "source_type": "layer_catalog",
                "source_file": "map-layers.js",
                "item_key": item_key,
                "category_key": record["categoryKey"],
                "subcategory_key": record["subcategoryKey"],
                "item_type": record["itemType"],
            })
            count += 1
        if count == 0:
            self.stderr.write(self.style.WARNING(
                "Layer catalog parser returned 0 entries — check layer_catalog_parser.py "
                "against the current shape of ncop_menu_items."
            ))
        return count

    def _collect_routes(self, ids, documents, metadatas):
        """NCOP's route table, derived from urls.py (Phase 7).

        The code index already carries these views' docstrings, but a view
        docstring does not know its own URL and the graph report knows the class
        name but not the path. The mapping from path to view exists only in
        urls.py, so this is the only source that can answer "which endpoint serves
        the tehsil profiles".
        """
        from ncop_internal.assistant_route_tools import catalogue

        count = 0
        try:
            chunks = catalogue()
        except Exception as exc:                         # noqa: BLE001
            self.stderr.write(self.style.WARNING(f"Route catalogue failed, skipping: {exc}"))
            return 0
        for chunk in chunks:
            ids.append(chunk["id"])
            documents.append(chunk["text"])
            metadatas.append(chunk["metadata"])
            count += 1
        return count

    def _collect_code(self, ids, documents, metadatas):
        """NCOP's own documented code, chunked at AST boundaries (Phase 7).

        The graph report already in this ingest says WHICH functions exist and how
        they connect; this says what they are for and why they work the way they
        do, with a file and a line number so the assistant can cite it rather than
        paraphrase it. See assistant_code_index for what is indexed and - more to
        the point - what deliberately is not: indexing every function BODY would
        have added ~2,198 chunks of numpy and Earth Engine plumbing to a 2,377-chunk
        collection and made it compete with the layer descriptions for the same
        eight retrieval slots.
        """
        from ncop_internal.assistant_code_index import build as build_code_chunks

        count = 0
        try:
            chunks = build_code_chunks()
        except Exception as exc:                         # noqa: BLE001
            # A broken code index must not cost the ingest its docs and layers.
            self.stderr.write(self.style.WARNING(f"Code index failed, skipping: {exc}"))
            return 0
        for chunk in chunks:
            ids.append(chunk["id"])
            documents.append(chunk["text"])
            metadatas.append(chunk["metadata"])
            count += 1
        if count == 0:
            self.stderr.write(self.style.WARNING(
                "Code index returned 0 chunks - check assistant_code_index.modules()."
            ))
        return count

    def _collect_controls(self, ids, documents, metadatas):
        count = 0
        for control in RAIL_CONTROLS:
            documents.append(f"Control: {control['label']}. {control['description']}")
            ids.append(f"control:{control['frontend_id']}")
            metadatas.append({
                "source_type": "control",
                "source_file": "controls_catalog.py",
                "frontend_id": control["frontend_id"],
                "control_category": control["category"],
            })
            count += 1
        return count
