"""Load the knowledge corpus into citable chunks.

Sources:
  data/corpus/sops/*.md      Standard operating procedures (split per "## " section)
  data/corpus/manuals/*.md   OEM-style manual excerpts (split per "## " section)
  data/corpus/tickets.jsonl  Past maintenance tickets (one chunk each)
  data/corpus/captured.jsonl Fixes captured by voice and APPROVED by a supervisor

Every chunk carries a short human citation label, e.g. "SOP-14 §3" or "Ticket #4471".
"""
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n", re.S)


@dataclass
class Chunk:
    id: str
    doc_id: str
    cite: str                    # what Saathi says out loud / shows as a chip
    title: str
    text: str
    kind: str                    # sop | manual | ticket | captured
    machine: str = ""            # e.g. AC-30 (Line 3 compressor)
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _front_matter(raw: str) -> tuple[dict, str]:
    m = FRONT_MATTER.match(raw)
    if not m:
        return {}, raw
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, raw[m.end():]


def _cite_label(prefix: str, heading: str) -> str:
    """Speakable citation: 'SOP-14 step 4', 'AC-30 manual A-105', 'LOTO-01 · Emergencies'."""
    m = re.match(r"step\s+(\d+)", heading, re.I)
    if m:
        return f"{prefix} step {m.group(1)}"
    m = re.match(r"([A-Z]{1,3}-\d{2,4})\b", heading)
    if m:
        return f"{prefix} {m.group(1)}"
    short = re.split(r"[:(]", heading)[0].strip()
    return f"{prefix} · {short[:32]}"


def _split_sections(doc_id: str, cite_prefix: str, title: str, body: str, kind: str, machine: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    parts = re.split(r"^## ", body, flags=re.M)
    intro = parts[0].strip()
    for i, part in enumerate(parts[1:], start=1):
        heading, _, text = part.partition("\n")
        text = text.strip()
        if intro and i == 1:
            text = intro + "\n\n" + text
        chunks.append(Chunk(
            id=f"{doc_id}#s{i}",
            doc_id=doc_id,
            cite=_cite_label(cite_prefix, heading.strip()),
            title=f"{title}: {heading.strip()}",
            text=text,
            kind=kind,
            machine=machine,
        ))
    if not chunks and body.strip():
        chunks.append(Chunk(id=f"{doc_id}#s1", doc_id=doc_id, cite=cite_prefix, title=title,
                            text=body.strip(), kind=kind, machine=machine))
    return chunks


def load_corpus(corpus_dir: str | Path) -> list[Chunk]:
    root = Path(corpus_dir)
    chunks: list[Chunk] = []
    for sub, kind in (("sops", "sop"), ("manuals", "manual")):
        for path in sorted((root / sub).glob("*.md")):
            meta, body = _front_matter(path.read_text(encoding="utf-8"))
            doc_id = meta.get("id", path.stem)
            chunks += _split_sections(
                doc_id=doc_id,
                cite_prefix=meta.get("cite", doc_id),
                title=meta.get("title", path.stem),
                body=body,
                kind=kind,
                machine=meta.get("machine", ""),
            )
    for name, kind in (("tickets.jsonl", "ticket"), ("captured.jsonl", "captured")):
        p = root / name
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            t = json.loads(line)
            if kind == "captured" and t.get("status") != "approved":
                continue
            label = f"Ticket #{t['id']}" if kind == "ticket" else f"Field fix {t['id']}"
            text = (f"Machine: {t.get('machine','')}. Symptom: {t.get('symptom','')}. "
                    f"Root cause: {t.get('cause','unknown')}. Fix: {t.get('fix','')}. "
                    f"Downtime: {t.get('downtime_min','?')} min. Date: {t.get('date','')}.")
            chunks.append(Chunk(id=f"{kind}-{t['id']}", doc_id=f"{kind}-{t['id']}", cite=label,
                                title=f"{label}: {t.get('symptom','')}", text=text, kind=kind,
                                machine=t.get("machine", ""), tags=t.get("tags", [])))
    return chunks
