"""Fetch the raw files for one approved paper into raw/. Standard library only.

Usage:
  litwik fetch_paper <citekey> --doi <doi> [--preprint] [--pmcid PMC123] [--dry-run] [--no-images] [--force]

Sources, in order (all routes meant for programmatic access):
  1. NCBI's PMC article dataset on AWS (pmc-oa-opendata): the article PDF when
     one was deposited, JATS XML (full text with figure legends), figure images,
     and supplements deposited as PDF or Word files (<citekey>-supp-N.<ext>).
     Images are saved under their figure labels (figures.py), e.g.
     raw/assets/<citekey>/<citekey>-fig2.jpg.
     When PMC gives no PDF, a PDF kept for the search (<kb dir>/fulltext/<citekey>.pdf, ahead.py) is copied
     before 2 and 3 are tried.
  2. Open-access PDF locations listed by OpenAlex. Only genuine PDFs are kept;
     a preprint-only copy is saved as <citekey>-preprint.pdf.
  3. The PDF link the publisher's article page declares for indexers (its
     citation_pdf_url meta tag), for the version of record only, when 1 and 2
     gave no PDF. The page and the PDF are asked for under litwik's own name;
     a site that refuses is left alone (the PDF goes on the checklist).

Versions (CLAUDE.md section 3). Without --preprint the DOI is the version of
record and files take the plain names above. With --preprint every file carries
-preprint after the citekey: <citekey>-preprint.pdf, -preprint.xml,
-preprint-supp-N.<ext>, images <citekey>-preprint-fig2.jpg. A work's two versions
can then sit side by side under one citekey. Names in raw/ are permanent, so:
  - The script stops before writing anything when OpenAlex disagrees: the DOI is
    typed 'preprint' without --preprint (or the reverse), OpenAlex files the DOI
    under another work (merged versions), or OpenAlex does not answer.
  - A PMC record is the article its own XML names and declares. It is filed
    only if the XML names the requested DOI (an eLife version DOI matches its
    umbrella DOI) and its declared state fits the mode: in preprint mode it must
    say 'status: preprint' and be neither an author manuscript nor a version of
    record; for a version-of-record DOI it must not call itself a preprint.
    A contradiction means its files are never saved under this DOI's names, and
    the run stops.
  - In preprint mode an open-access PDF is saved only when it is identifiably the
    preprint: a preprint server, a submitted version, or a URL naming the DOI.
  - When OpenAlex files the DOI under another work, that work's PDF locations
    are not used.
--force overrides the stops once you have checked the version. It never files a
PMC record whose XML contradicts the DOI or the mode.

The script identifies itself honestly. It does not impersonate a browser, solve
CAPTCHAs, rotate proxies or use shadow libraries: a blocked source is reported,
not worked around. Files already in raw/ are never overwritten.

Exit codes: 0 = PDF of the requested version present, 2 = XML text but no PDF,
3 = only a preprint copy of a version of record (<citekey>-preprint.pdf),
1 = nothing obtained, or stopped because the version could not be confirmed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from . import figures
from .config import active

ROOT = active().root
PAPERS = ROOT / "raw" / "papers"
ASSETS = ROOT / "raw" / "assets"
S3 = "https://pmc-oa-opendata.s3.amazonaws.com"
OPENALEX = "https://api.openalex.org/works/doi:"
UA = "litwik-fetch/0.1 (personal research wiki; Python urllib)"
IMAGE_EXT = (".jpg", ".jpeg", ".gif", ".png", ".tif", ".tiff")
# Supplements deposited as Word files (often the supplementary figures and methods).
SUPP_DOC_EXT = (".doc", ".docx")
# Prefer the version of record; a preprint is a different document.
VERSION_RANK = {"publishedVersion": 0, "acceptedVersion": 1, "submittedVersion": 2}
# OpenAlex sometimes labels preprint-server copies "acceptedVersion"; trust the host instead.
PREPRINT_HOSTS = re.compile(r"(bio|med|chem)rxiv\.org|arxiv\.org|preprints\.org|ssrn\.com|osf\.io|researchsquare\.com|"
                            r"authorea\.com", re.I)
TIMEOUT = 60
ADVICE = ("Check which version this DOI is (CLAUDE.md, Ingest step 3), then rerun with the right DOI and flag, "
          "or with --force once checked.")


def request(url: str, method: str = "GET") -> tuple[int, bytes]:
    """(status, body) for an http(s) URL; (0, b'') for any other. urllib opens file: and ftp: URLs too, and an OpenAlex
    record (or whatever answers in its place) that named file:///dev/zero would hang a Linux builder reading it, or
    copy a local file into raw/. Every fetch goes through here, so the check sits here as well as in pdf_link."""
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return 0, b""
    req = urllib.request.Request(url, headers={"User-Agent": UA}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read() if method == "GET" else b""
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b""


def norm_pmcid(value: str | None) -> str | None:
    digits = re.sub(r"\D", "", value or "")
    return f"PMC{digits}" if digits else None


def norm_doi(doi: str | None) -> str:
    """'https://doi.org/10.1/X', 'https://dx.doi.org/10.1/X', 'doi:10.1/X' or '10.1/X' -> '10.1/x'."""
    return re.sub(r"^\s*(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi or "", flags=re.I).strip().lower()


def openalex_work(doi: str) -> dict:
    status, body = request(OPENALEX + urllib.parse.quote(doi, safe="/"))
    return json.loads(body) if status == 200 and body else {}


def pmc_files(pmcid: str) -> dict[str, int]:
    """Files of the newest article version in the PMC dataset, as {key: bytes}."""
    status, body = request(f"{S3}/?list-type=2&prefix={pmcid}.")
    if status != 200:
        return {}
    text = body.decode("utf-8", "replace")
    files = dict(zip(re.findall(r"<Key>([^<]+)</Key>", text),
                     (int(s) for s in re.findall(r"<Size>(\d+)</Size>", text))))
    versions = sorted({key.split("/")[0] for key in files}, key=lambda v: int(v.rsplit(".", 1)[1]))
    if not versions:
        return {}
    return {key: size for key, size in files.items() if key.startswith(versions[-1] + "/")}


def plan_pmc(citekey: str, pmcid: str, images: bool, stem: str | None = None) -> list[dict]:
    """stem: '<citekey>' for the version of record, '<citekey>-preprint' for a preprint (figures.stem)."""
    stem = stem or citekey
    items = []
    supp: dict[str, int] = {}  # numbered per extension, so adding a type never renumbers files already filed
    for key, size in sorted(pmc_files(pmcid).items()):
        version, name = key.split("/", 1)
        lower = name.lower()
        ext = Path(lower).suffix
        if lower.endswith(".pdf"):
            if name == f"{version}.pdf":
                dest = PAPERS / f"{stem}.pdf"
            else:
                supp[ext] = supp.get(ext, 0) + 1
                dest = PAPERS / f"{stem}-supp-{supp[ext]}.pdf"
            kind = "pdf"
        elif ext in SUPP_DOC_EXT:
            supp[ext] = supp.get(ext, 0) + 1
            dest, kind = PAPERS / f"{stem}-supp-{supp[ext]}{ext}", "supp"
        elif name == f"{version}.xml":
            dest, kind = PAPERS / f"{stem}.xml", "xml"
        elif images and lower.endswith(IMAGE_EXT):
            dest, kind = ASSETS / citekey / name, "image"  # both versions share the folder; final name set in main
        else:
            continue
        items.append({"kind": kind, "url": f"{S3}/{key}", "dest": dest, "size": size,
                      "source": "PMC dataset (AWS)"})
    return items


def plan_openalex(citekey: str, work: dict, preprint_mode: bool = False,
                  doi: str = "") -> tuple[list[dict], list[str]]:
    """PDF locations to try, and (in preprint mode) locations left alone because they are not identifiably the
    preprint: not on a preprint server, not a submitted version, and no URL naming the DOI. They may be the version of
    record, which filed as -preprint would be wrong forever."""
    def is_preprint(loc: dict) -> bool:
        return (loc.get("version") == "submittedVersion"
                or bool(PREPRINT_HOSTS.search(loc.get("pdf_url") or "")))

    suffix = doi.split("/", 1)[1] if "/" in doi else ""

    def names_doi(loc: dict) -> bool:  # e.g. nature.com/articles/npre.2008.2355.1.pdf for 10.1038/npre.2008.2355
        return len(suffix) >= 6 and any(suffix in (loc.get(k) or "").lower() for k in ("pdf_url", "landing_page_url"))

    seen, items, skipped = set(), [], []
    locations = sorted(work.get("locations") or [],
                       key=lambda loc: 2 if is_preprint(loc) else VERSION_RANK.get(loc.get("version") or "", 3))
    for loc in locations:
        url = loc.get("pdf_url")
        if not url or url in seen:
            continue
        seen.add(url)
        preprint = is_preprint(loc)
        if preprint_mode and not (preprint or names_doi(loc)):
            skipped.append(url)
            continue
        dest = PAPERS / (f"{citekey}-preprint.pdf" if preprint or preprint_mode else f"{citekey}.pdf")
        label = "preprint" if preprint else (loc.get("version") or "version unknown")
        items.append({"kind": "pdf", "url": url, "dest": dest, "size": None,
                      "source": f"OpenAlex OA location ({label})"})
    return items, skipped


META_PDF = re.compile(r"<meta\b[^>]*>", re.I)


def publisher_pdf(doi: str) -> tuple[str | None, str]:
    """The PDF link the publisher's own article page declares (the `citation_pdf_url` meta tag most publishers set for
    indexers), and a note on how it went. The page is the one the DOI resolves to, fetched with litwik's own honest
    User-Agent; a site that refuses it is left alone."""
    req = urllib.request.Request("https://doi.org/" + urllib.parse.quote(doi, safe="/"), headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            final, html = resp.geturl(), resp.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return None, f"publisher page refused (HTTP {exc.code})"
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, "publisher page: no response"
    url = pdf_link(html, final)
    return (url, f"declared on {final}") if url else (None, f"publisher page names no PDF ({final})")


def pdf_link(html: str, base: str) -> str | None:
    """The citation_pdf_url a page's meta tags declare, made absolute against the page's URL; None without one, or when
    the link is not http(s): a hostile page could declare file:///dev/zero (which would hang a Linux builder reading
    it), a local file, data:, ftp: or javascript:, and urllib would open the first few."""
    for tag in META_PDF.findall(html):
        if re.search(r"""name\s*=\s*["']citation_pdf_url["']""", tag, re.I):
            m = re.search(r"""content\s*=\s*["']([^"']+)["']""", tag, re.I)
            if m:
                url = urllib.parse.urljoin(base, m.group(1).replace("&amp;", "&").strip())
                parts = urllib.parse.urlsplit(url)
                return url if parts.scheme.lower() in ("http", "https") and parts.netloc else None
    return None


def version_problem(work: dict, doi: str, preprint: bool) -> str:
    """Why the requested version can't be confirmed from OpenAlex, or '' when it can. doi is normalised (norm_doi)."""
    if not work:
        return f"OpenAlex has no answer for {doi}, so its version can't be checked"
    got = norm_doi(work.get("doi"))
    if got and got != doi:
        return (f"OpenAlex files {doi} under the work {got}: it has merged this DOI with another version, so find the "
                "work's kept record before fetching")
    kind = work.get("type") or "unknown"
    if preprint and kind != "preprint":
        return f"--preprint was given, but OpenAlex types {doi} as '{kind}'"
    if not preprint and kind == "preprint":
        return (f"OpenAlex types {doi} as a preprint: add --preprint if it is one; for an eLife umbrella DOI or another "
                "version, use that version's DOI")
    return ""


def elife_stem(doi: str) -> str:
    """eLife's version DOIs (10.7554/elife.95398.4) share the umbrella DOI (10.7554/elife.95398)."""
    return re.sub(r"^(10\.7554/elife\.\d+)\.\d+$", r"\1", doi)


def pmc_identity(items: list[dict]) -> dict | None:
    """What a PMC record's own XML says it is: DOIs, author-manuscript IDs, and its declared state (PMC marks preprints
    'status: preprint', eLife marks 'publication-state: version of record'). None without a readable XML. The XML is
    downloaded once: fetch() saves the same bytes."""
    xml = next((item for item in items if item["kind"] == "xml"), None)
    if xml is None:
        return None
    status, body = request(xml["url"])
    if status != 200 or not body:
        return None
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    xml["body"] = body
    meta = root.find(".//article-meta")
    ids = [(e.get("pub-id-type") or "", e.get("specific-use") or "", (e.text or "").strip())
           for e in (meta.iter("article-id") if meta is not None else [])]
    states = {e.get("article-version-type"): (e.text or "").strip().lower() for e in root.iter("article-version")
              if e.get("article-version-type") in ("status", "publication-state")}
    return {"dois": [norm_doi(t) for k, use, t in ids if k == "doi" and use != "version"],
            "version_dois": [norm_doi(t) for k, use, t in ids if k == "doi" and use == "version"],
            "manuscripts": [t for k, _, t in ids if k == "manuscript-id"],
            "preprint": states.get("status") == "preprint",
            "version_of_record": "version of record" in states.get("publication-state", "")}


def pmc_problem(identity: dict | None, doi: str, preprint: bool, pmcid: str) -> tuple[str, bool]:
    """(why this PMC record must not be filed under the requested DOI's names, hard). '' when it may be. A record is
    the article its own XML names, whatever OpenAlex attached it to. A hard problem is a contradiction: the record's
    files are never filed under this DOI. A soft one is a doubt that --force may override once checked."""
    if preprint:
        if identity is None:
            return f"{pmcid}'s XML is missing or unreadable, so the record can't be confirmed as the preprint {doi}", False
        named = identity["version_dois"] or identity["dois"]  # eLife: the umbrella DOI alone does not make a preprint
        if not named:
            return f"{pmcid} names no DOI, so it can't be confirmed as the preprint {doi}", False
        if doi not in named:
            return (f"{pmcid} is {', '.join(named)}, not the preprint {doi}: if that is its version of record, "
                    "ingest that instead (CLAUDE.md, Ingest step 3)"), True
        if identity["manuscripts"]:
            return (f"{pmcid} is an author manuscript ({identity['manuscripts'][0]}) of a published paper, not the "
                    "preprint: ingest the published version instead (CLAUDE.md, Ingest step 3)"), True
        if identity["version_of_record"]:
            return (f"{pmcid} calls itself the version of record, not a preprint: ingest it as the version of record "
                    "(for eLife, with its version DOI and --pmcid)"), True
        if not identity["preprint"]:
            return f"{pmcid} does not call itself a preprint (PMC marks preprints 'status: preprint')", False
        return "", False
    if identity is None:
        return "", False  # not checked, as before (main prints a note)
    named = identity["version_dois"] + identity["dois"]
    if named and doi not in named and elife_stem(doi) not in {elife_stem(n) for n in named}:
        return f"{pmcid} is {', '.join(named)}, not {doi}", True
    if identity["preprint"]:
        return f"{pmcid} calls itself a preprint: if {doi} is that preprint, rerun with --preprint", True
    return "", False


def fetch(item: dict) -> str:
    dest: Path = item["dest"]
    if dest.exists():
        return "already in raw/, kept"
    body = item.pop("body", None)
    status = 200
    if body is None:
        status, body = request(item["url"])
    if status != 200 or not body:
        return f"failed (HTTP {status or 'no response'})"
    if item["kind"] == "pdf" and not body.startswith(b"%PDF"):
        return "rejected: response is not a PDF"
    dest.parent.mkdir(parents=True, exist_ok=True)
    # The whole body goes to a temp file first, then is linked to its permanent name: a cut-off write never leaves a
    # partial file under that name, and link refuses a name that exists, so a file made since the check is kept.
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.link(tmp, dest)
        except FileExistsError:
            return "already in raw/, kept"
    finally:
        os.unlink(tmp)
    return f"saved ({len(body) / 1e6:.1f} MB)"


def describe(item: dict) -> str:
    size = f"{item['size'] / 1e6:.1f} MB" if item["size"] is not None else "size unknown"
    return f"{item['dest'].relative_to(ROOT).as_posix()}  [{item['source']}, {size}]"


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch raw files for one approved paper.")
    parser.add_argument("citekey")
    parser.add_argument("--doi", required=True)
    parser.add_argument("--preprint", action="store_true",
                        help="the DOI is a preprint: every file is named <citekey>-preprint...")
    parser.add_argument("--pmcid", help="PMC ID; looked up in OpenAlex when omitted")
    parser.add_argument("--dry-run", action="store_true",
                        help="list what would be fetched, with sizes, without downloading")
    parser.add_argument("--no-images", action="store_true", help="skip figure images")
    parser.add_argument("--force", action="store_true",
                        help="fetch although OpenAlex can't confirm the version (check it first: names are permanent)")
    args = parser.parse_args()

    doi = norm_doi(args.doi)
    stem = figures.stem(args.citekey, args.preprint)
    work = openalex_work(doi)
    merged = bool(work.get("doi")) and norm_doi(work["doi"]) != doi
    pmcid = norm_pmcid(args.pmcid or (work.get("ids") or {}).get("pmcid"))
    print(f"{args.citekey}  doi:{doi}  {pmcid or 'no PMCID'}  "
          f"({'preprint' if args.preprint else 'version of record'})")
    problems = [p for p in [version_problem(work, doi, args.preprint)] if p]
    pmc_items = plan_pmc(args.citekey, pmcid, not args.no_images, stem) if pmcid else []
    if pmc_items:
        identity = pmc_identity(pmc_items)
        bad, hard = pmc_problem(identity, doi, args.preprint, pmcid)
        if bad:
            problems.append(bad)
            if hard:
                pmc_items = []  # never filed under this DOI's names, not even with --force
        elif identity is None or not (identity["dois"] or identity["version_dois"]):
            print(f"  note: {pmcid} {'has no readable XML' if identity is None else 'names no DOI'}, "
                  f"so it was not checked against {doi}")
    if merged:  # the work's locations may be the other version's
        oa_items, skipped = [], []
        print("  not using OpenAlex's PDF locations: they belong to the work OpenAlex returned")
    else:
        oa_items, skipped = plan_openalex(args.citekey, work, args.preprint, doi)
    for url in skipped:
        print(f"  not fetched  {url}  [not identifiable as this preprint: it may be the version of record]")
    if problems and not args.force and not args.dry_run:
        for problem in problems:
            print(f"  stopped: {problem}")
        print(f"  Nothing was fetched, because names in raw/ are permanent. {ADVICE}")
        return 1
    for problem in problems:
        print(f"  {'warning' if args.force else 'would stop'}: {problem}")
    pmc_has_pdf = any(item["kind"] == "pdf" and item["dest"].name == f"{stem}.pdf" for item in pmc_items)
    kept = active().fulltext_dir / f"{stem}.pdf"  # a PDF saved for the search (ahead.py), copied before any download

    if args.dry_run:
        for item in pmc_items:
            if item["kind"] != "image":
                print(f"  would fetch  {describe(item)}")
        n_images = sum(item["kind"] == "image" for item in pmc_items)
        if n_images:
            mb = sum(item["size"] for item in pmc_items if item["kind"] == "image") / 1e6
            print(f"  would fetch  {n_images} figure images to raw/assets/{args.citekey}/  [{mb:.1f} MB]")
        if not pmc_has_pdf and kept.is_file() and kept.open("rb").read(4) == b"%PDF":
            print(f"  would copy   fulltext/{stem}.pdf  [kept for the search]")
        elif not pmc_has_pdf:
            for item in oa_items:
                status, _ = request(item["url"], method="HEAD")
                verdict = "reachable" if status == 200 else f"blocked (HTTP {status or 'no response'})"
                print(f"  would try    {describe(item)}  -> {verdict}")
            if not oa_items:
                print("  no open-access PDF location listed")
            if not args.preprint and not merged:
                url, note = publisher_pdf(doi)
                if url:
                    status, _ = request(url, method="HEAD")
                    verdict = "reachable" if status == 200 else f"blocked (HTTP {status or 'no response'})"
                    print(f"  would try    {url}  [publisher page's PDF link, {note}]  -> {verdict}")
                else:
                    print(f"  {note}")
        return 1 if problems and not args.force else 0

    # Fetch the XML before the images, so the images can be saved under their figure labels.
    pmc_items.sort(key=lambda item: item["kind"] == "image")
    names: dict[str, str] | None = None
    have_pdf = have_xml = False
    for item in pmc_items:
        if item["kind"] == "image":
            if names is None:
                names = {fig["file"]: fig["name"] for fig in figures.figures(args.citekey, args.preprint)}
            original = item["dest"].name
            item["dest"] = item["dest"].with_name(names.get(original, f"{stem}-{original}"))
        result = fetch(item)
        if item["kind"] != "image" or not result.startswith("saved"):
            print(f"  {item['kind']:5}  {describe(item)}  -> {result}")
        ok = result.startswith(("saved", "already"))
        if item["kind"] == "pdf" and item["dest"].name == f"{stem}.pdf":
            have_pdf |= ok
        have_xml |= item["kind"] == "xml" and ok
    n_images = sum(item["kind"] == "image" and item["dest"].exists() for item in pmc_items)
    if n_images:
        print(f"  image  {n_images} figures in raw/assets/{args.citekey}/")
        figures.link_after(args.citekey)
    if not have_pdf and kept.is_file():  # fetch() refuses a body that is not a PDF and never writes over a file
        result = fetch({"kind": "pdf", "url": "", "dest": PAPERS / f"{stem}.pdf", "size": None,
                        "source": "kept for the search", "body": kept.read_bytes()})
        print(f"  pdf    fulltext/{stem}.pdf  [kept for the search]  -> {result}")
        have_pdf = result.startswith(("saved", "already"))
    preprint_copy = False  # version-of-record mode: a preprint server's copy, filed as <citekey>-preprint.pdf
    if not have_pdf:
        for item in oa_items:
            result = fetch(item)
            print(f"  pdf    {describe(item)}  -> {result}")
            ok = result.startswith(("saved", "already"))
            if ok and item["dest"].name == f"{stem}.pdf":
                have_pdf = True
                break
            preprint_copy |= ok and not args.preprint and item["dest"].name == f"{args.citekey}-preprint.pdf"
    if not have_pdf and not args.preprint and not merged:  # the DOI's own page is the version of record
        url, note = publisher_pdf(doi)
        if url:
            result = fetch({"kind": "pdf", "url": url, "dest": PAPERS / f"{stem}.pdf", "size": None,
                            "source": "publisher page's PDF link"})
            print(f"  pdf    {url}  [publisher page's PDF link, {note}]  -> {result}")
            have_pdf = result.startswith(("saved", "already"))
        else:
            print(f"  pdf    {note}")
    if have_pdf:
        print(f"  result: PDF in raw/papers/ ({stem}.pdf)")
        return 0
    if have_xml:
        print("  result: XML text only; add to wiki/pdf-checklist.md if the figures matter")
        return 2
    if preprint_copy:
        print(f"  result: only a preprint copy ({args.citekey}-preprint.pdf); the version of record was not obtained. "
              "A page read from it is a fallback page (CLAUDE.md section 3); put the published PDF on "
              "wiki/pdf-checklist.md")
        return 3
    print("  result: nothing fetched; needs a manual download")
    return 1


if __name__ == "__main__":
    sys.exit(main())
