import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import urljoin, urlsplit

import pymupdf
from bs4 import BeautifulSoup


class IncompleteDocument(Exception):
    pass


@dataclass(frozen=True)
class Section:
    locator: str
    headings: tuple[str, ...]
    excerpt: str
    kind: str
    links: tuple[tuple[str, str], ...] = ()
    headers: tuple[str, ...] = ()
    cells: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedDocument:
    title: str
    sections: list[Section]
    effective_date: date | None = None


def clean(value: str) -> str:
    return " ".join(value.split())


def explicit_date(value: str | None) -> date | None:
    if value and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def parse_html(payload: bytes, url: str) -> ParsedDocument:
    soup = BeautifulSoup(payload, "html.parser", from_encoding="utf-8")
    for junk in soup.find_all(["script", "style", "nav", "aside", "footer", "template", "noscript"]):
        junk.decompose()
    title = clean(soup.title.get_text(" ")) if soup.title else ""
    meta = soup.find("meta", attrs={"name": "effective-date"})
    effective = explicit_date(meta.get("content")) if meta else None
    body = soup.find("main") or soup.body or soup
    headings: list[tuple[int, str]] = []
    sections: list[Section] = []
    counters: dict[str, int] = {}
    texts: list[str] = []
    links: list[tuple[str, str]] = []
    current_kind = "section"

    def add(excerpt, kind, source_links=(), headers=(), cells=(), label=None):
        hierarchy = tuple(value for _, value in headings)
        base = " / ".join((*hierarchy, label)) if label else " / ".join(hierarchy) or "Document"
        counters[base] = counters.get(base, 0) + 1
        locator = f"{base} [{counters[base]}]"
        if len(excerpt) > 7500:
            raise IncompleteDocument("section exceeds evidence size limit")
        sections.append(
            Section(locator, hierarchy, excerpt, kind, tuple(source_links), tuple(headers), tuple(cells))
        )

    def flush():
        if texts:
            add("\n".join(texts), current_kind, links)
            texts.clear()
            links.clear()

    block_names = {"p", "li", "dt", "dd", "summary", "blockquote", "table", "details"}
    for node in body.find_all([*block_names, "h1", "h2", "h3", "h4", "h5", "h6"]):
        if any(parent.name in block_names for parent in node.parents if parent is not body):
            continue
        if node.name.startswith("h"):
            flush()
            level = int(node.name[1:])
            heading = clean(node.get_text(" "))
            headings = [(previous, value) for previous, value in headings if previous < level]
            if heading:
                headings.append((level, heading))
                title = title or heading
            current_kind = "section"
            continue
        node_links = [
            (clean(a.get_text(" ")), target)
            for a in node.find_all("a", href=True)
            if urlsplit(target := urljoin(url, a["href"])).scheme in {"https", "http"}
        ]
        if node.name == "table":
            flush()
            if node.find("table") or any(
                cell.get("rowspan", "1") != "1" or cell.get("colspan", "1") != "1"
                for cell in node.find_all(["th", "td"])
            ):
                raise IncompleteDocument("table requires merged-cell extraction")
            rows = [
                [clean(cell.get_text(" ")) for cell in row.find_all(["th", "td"], recursive=False)]
                for row in node.find_all("tr")
            ]
            heading_row = node.find("tr")
            if (
                len(rows) < 2
                or not heading_row
                or not heading_row.find("th")
                or not rows[0]
                or len(set(rows[0])) != len(rows[0])
                or not all(rows[0])
                or any(len(row) != len(rows[0]) for row in rows)
            ):
                raise IncompleteDocument("table header or column relationships are ambiguous")
            label = clean(node.caption.get_text(" ")) if node.caption else "Table"
            for row in rows[1:]:
                excerpt = " | ".join(f"{header}: {cell}" for header, cell in zip(rows[0], row, strict=True))
                add(excerpt, "table-row", node_links, rows[0], row, label)
            continue
        if node.name in {"dt", "details"} or node.get("role") == "doc-footnote":
            flush()
            current_kind = "footnote" if node.get("role") == "doc-footnote" else "faq"
        value = clean(node.get_text(" "))
        if value:
            texts.append(value)
            links.extend(node_links)
        if node.name == "details" or current_kind == "footnote":
            flush()
            current_kind = "section"
    flush()
    if not title or not sections:
        raise IncompleteDocument("missing extractable title or sections")
    return ParsedDocument(title, sections, effective)


def parse_pdf(payload: bytes) -> ParsedDocument:
    try:
        pdf = pymupdf.open(stream=payload, filetype="pdf")
    except (RuntimeError, ValueError):
        raise IncompleteDocument("invalid PDF") from None
    with pdf:
        if pdf.needs_pass or not 1 <= pdf.page_count <= 200:
            raise IncompleteDocument("encrypted or oversized PDF")
        title = clean((pdf.metadata or {}).get("title") or "")
        sections = []
        effective = None
        for number, page in enumerate(pdf, 1):
            tables = page.find_tables().tables
            regions = [pymupdf.Rect(table.bbox) for table in tables]
            blocks = [
                clean(block[4])
                for block in page.get_text("blocks", sort=True)
                if block[6] == 0 and not any(region.intersects(pymupdf.Rect(block[:4])) for region in regions)
            ]
            blocks = [block for block in blocks if block]
            if not blocks and not tables:
                raise IncompleteDocument("PDF page requires OCR")
            title = title or (blocks[0] if blocks else "PDF document")
            excerpt = "\n".join(blocks)
            if len(excerpt) > 7500:
                raise IncompleteDocument("PDF page exceeds evidence size limit")
            matches = re.findall(r"(?im)^Effective date:\s*(\d{4}-\d{2}-\d{2})\s*$", page.get_text())
            if matches:
                stated_date = explicit_date(matches[0])
                if len(set(matches)) > 1 or (effective and effective != stated_date):
                    raise IncompleteDocument("conflicting explicit effective dates")
                effective = stated_date or effective
            hyperlinks = tuple(
                ("", link["uri"])
                for link in page.get_links()
                if urlsplit(link.get("uri", "")).scheme in {"http", "https"}
            )
            if excerpt:
                sections.append(Section(f"PDF page {number}", (), excerpt, "pdf-page", hyperlinks))
            for serial, table in enumerate(tables, 1):
                rows = table.extract()
                if (
                    len(rows) < 2
                    or table.header.external
                    or any(cell is None for cell in table.cells)
                    or any(len(row) != len(rows[0]) or not all(row) for row in rows)
                ):
                    raise IncompleteDocument("PDF table requires reviewed header or merged-cell mapping")
                headers = [clean(cell) for cell in rows[0]]
                if (
                    len(set(headers)) != len(headers)
                    or not all(headers)
                    or not any(re.search(r"[A-Za-z]", cell) for cell in headers)
                ):
                    raise IncompleteDocument("PDF table headers are ambiguous")
                for index, row in enumerate(rows[1:], 1):
                    cells = [clean(cell) for cell in row]
                    rendered = " | ".join(
                        f"{header}: {cell}" for header, cell in zip(headers, cells, strict=True)
                    )
                    if len(rendered) > 7500:
                        raise IncompleteDocument("PDF table row exceeds evidence size limit")
                    sections.append(
                        Section(
                            f"PDF page {number} / Table {serial} / Row {index}",
                            (),
                            rendered,
                            "table-row",
                            headers=tuple(headers),
                            cells=tuple(cells),
                        )
                    )
        return ParsedDocument(title, sections, effective)
