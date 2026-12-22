"""Inspect explicitly supplied offline provider roster pages for unmapped links."""
import argparse
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.current = (dict(attrs).get("href"), [])

    def handle_data(self, data):
        if self.current is not None:
            self.current[1].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            href, pieces = self.current
            if href:
                self.links.append((href, " ".join(" ".join(pieces).split())))
            self.current = None


def inspect_roster(catalog, source, roster_html):
    """Report unknown same-origin hero links without assuming cross-provider identity.

    Caller supplies a captured provider roster page. Results are mapping leads,
    never proof that a linked hero is supported by the game or another source.
    """
    index = {"ms": 2, "dp": 3}.get(source)
    if index is None:
        raise ValueError("unsupported roster provider")
    known = {entry[index].rstrip("/"): hero for hero, entry in catalog.items()}
    exemplar = urlsplit(next(iter(known)))
    prefix = exemplar.path.rsplit("/", 1)[0] + "/"
    parser = _Links()
    parser.feed(roster_html)
    recognized = set()
    pending = {}
    for href, label in parser.links:
        link = urlsplit(urljoin(f"{exemplar.scheme}://{exemplar.netloc}/", href))
        if ((link.scheme, link.netloc) != (exemplar.scheme, exemplar.netloc) or link.query or link.fragment
                or not link.path.startswith(prefix)):
            continue
        slug = link.path[len(prefix):].rstrip("/")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            continue
        url = f"{link.scheme}://{link.netloc}{prefix}{slug}"
        if url in known:
            recognized.add(known[url])
        elif label:
            pending.setdefault(url, dict(provider=source, url=url, labels=[]))
            if label not in pending[url]["labels"]:
                pending[url]["labels"].append(label)
    return dict(provider=source, recognized=sorted(recognized),
                pending=[pending[url] for url in sorted(pending)],
                catalog_not_seen=sorted(set(catalog) - recognized))


def main(argv=None):
    parser = argparse.ArgumentParser(description="从本地保存的站点名录检查未映射英雄链接")
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--source", choices=("ms", "dp"), required=True)
    parser.add_argument("--html", type=Path, required=True)
    args = parser.parse_args(argv)
    catalog = json.loads(args.catalog.read_text(encoding="utf8"))
    print(json.dumps(inspect_roster(catalog, args.source, args.html.read_text(encoding="utf8")), indent=2))


if __name__ == "__main__":
    main()
