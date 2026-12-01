"""Markdown -> reMarkable-Notizbuch mit getipptem Text (.rmdoc).

Aufruf:
    .venv\\Scripts\\python md2rm.py notiz.md            -> notiz.rmdoc
    .venv\\Scripts\\python md2rm.py notiz.md -o x.rmdoc --name "Mein Titel"

    .venv\\Scripts\\python md2rm.py notiz.md --upload /Notes  -> direkt in die Cloud (Ordner Notes)

Ohne --upload: die .rmdoc-Datei in der Desktop-App importieren.
--upload nutzt rmapi (https://github.com/ddvk/rmapi, einmalig mit Code von my.remarkable.com verbinden).

Unterstuetzt:
    # Ueberschrift          -> Ueberschrift
    ## / ### Ueberschrift   -> Fett-Absatz (Zwischenueberschrift)
    - / * / + Punkt         -> Aufzaehlung (eingerueckt -> 2. Ebene)
    - [ ] / - [x]           -> Checkbox (leer / abgehakt)
    **fett**, *kursiv*, _kursiv_, ***beides***
    ---                     -> neue Seite
Alles andere (Tabellen, Code, Zitate, nummerierte Listen) wird als normaler Text uebernommen,
Links werden zu "Text (URL)", Bilder zu "[Bild: alt]".
"""
import argparse
import io
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
import zipfile

from rmscene import scene_items as si
from rmscene.crdt_sequence import CrdtSequence, CrdtSequenceItem
from rmscene.scene_stream import (
    AuthorIdsBlock, MigrationInfoBlock, PageInfoBlock, RootTextBlock,
    SceneGroupItemBlock, SceneTreeBlock, TreeNodeBlock, write_blocks,
)
from rmscene.tagged_block_common import CrdtId, LwwValue

PS = si.ParagraphStyle
BOLD_ON, BOLD_OFF, ITALIC_ON, ITALIC_OFF = 1, 2, 3, 4
END = CrdtId(0, 0)


# ---------------------------------------------------------------- Markdown

def clean_inline(s):
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", lambda m: f"[Bild: {m.group(1)}]" if m.group(1) else "[Bild]", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)[^)]*\)", lambda m: m.group(1) if m.group(1) == m.group(2) else f"{m.group(1)} ({m.group(2)})", s)
    s = re.sub(r"<(https?://[^>]+)>", r"\1", s)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = s.replace("\\*", "\0star").replace("\\_", "\0us")
    return s


def inline_runs(s):
    """Text -> Liste aus (text, bold, italic)."""
    s = clean_inline(s)
    runs, bold, italic, buf = [], False, False, ""
    i = 0
    while i < len(s):
        if s.startswith("***", i) or s.startswith("___", i):
            runs.append((buf, bold, italic)); buf = ""
            bold, italic = not bold, not italic; i += 3; continue
        if s.startswith("**", i) or s.startswith("__", i):
            runs.append((buf, bold, italic)); buf = ""
            bold = not bold; i += 2; continue
        c = s[i]
        if c == "*" or (c == "_" and (i == 0 or not s[i - 1].isalnum() or italic)):
            # einzelnes * / _ nur als Kursiv-Marker, wenn ein passendes Gegenstueck folgt
            if italic or s.find(c, i + 1) != -1:
                runs.append((buf, bold, italic)); buf = ""
                italic = not italic; i += 1; continue
        buf += c; i += 1
    runs.append((buf, bold, italic))
    out = []
    for t, b, it in runs:
        t = t.replace("\0star", "*").replace("\0us", "_")
        if t:
            out.append((t, b, it))
    return out


def parse_markdown(text):
    """Markdown -> Seiten, jede Seite = Liste aus (stil, runs)."""
    pages, cur = [], []
    in_code = False
    for raw in text.replace("\t", "    ").splitlines():
        line = raw.rstrip()
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            cur.append((PS.PLAIN, [(line, False, False)] if line else []))
            continue
        if re.fullmatch(r"\s*([-*_])(\s*\1){2,}\s*", line):
            if cur:
                pages.append(cur); cur = []
            continue
        if not line.strip():
            continue
        if re.fullmatch(r"\s*\|?[\s:|-]+\|?\s*", line) and "-" in line and "|" in line:
            continue  # Trennzeile einer Tabelle
        indent = len(line) - len(line.lstrip())
        s = line.strip()
        m = re.match(r"(#{1,6})\s+(.*)", s)
        if m:
            style = PS.HEADING if len(m.group(1)) == 1 else PS.BOLD
            cur.append((style, inline_runs(m.group(2).rstrip("# "))))
            continue
        m = re.match(r"[-*+]\s+\[([ xX])\]\s+(.*)", s)
        if m:
            style = PS.CHECKBOX if m.group(1) == " " else PS.CHECKBOX_CHECKED
            cur.append((style, inline_runs(m.group(2))))
            continue
        m = re.match(r"[-*+]\s+(.*)", s)
        if m:
            cur.append((PS.BULLET2 if indent >= 2 else PS.BULLET, inline_runs(m.group(1))))
            continue
        if s.startswith(">"):
            s = s.lstrip("> ").strip()
            if not s:
                continue
        if s.startswith("|"):
            s = " | ".join(c.strip() for c in s.strip("|").split("|"))
        cur.append((PS.PLAIN, inline_runs(s)))
    if cur or not pages:
        pages.append(cur)
    return pages


# ---------------------------------------------------------------- .rm-Seite

def page_blocks(paragraphs, author_uuid):
    items, styles = [], {}
    counter = 16
    last = END
    n_chars = 0

    def add(value, length):
        nonlocal counter, last
        item_id = CrdtId(1, counter)
        items.append(CrdtSequenceItem(item_id=item_id, left_id=last, right_id=END,
                                      deleted_length=0, value=value))
        counter += length
        last = CrdtId(1, counter - 1)
        return item_id

    pending_styles = []
    if not paragraphs:
        paragraphs = [(PS.PLAIN, [])]
    for n, (style, runs) in enumerate(paragraphs):
        if n == 0:
            pending_styles.append((END, style))
        else:
            pending_styles.append((add("\n", 1), style))
            n_chars += 1
        for t, bold, italic in runs:
            if bold:
                add(BOLD_ON, 1)
            if italic:
                add(ITALIC_ON, 1)
            add(t, len(t))
            n_chars += len(t)
            if italic:
                add(ITALIC_OFF, 1)
            if bold:
                add(BOLD_OFF, 1)
    for char_id, style in pending_styles:
        styles[char_id] = LwwValue(timestamp=CrdtId(1, counter), value=style)
        counter += 1

    yield AuthorIdsBlock(author_uuids={1: author_uuid})
    yield MigrationInfoBlock(migration_id=CrdtId(1, 1), is_device=True)
    yield PageInfoBlock(loads_count=1, merges_count=0,
                        text_chars_count=n_chars + 1, text_lines_count=len(paragraphs))
    yield SceneTreeBlock(tree_id=CrdtId(0, 11), node_id=CrdtId(0, 0), is_update=True,
                         parent_id=CrdtId(0, 1))
    yield RootTextBlock(block_id=CrdtId(0, 0), value=si.Text(
        items=CrdtSequence(items), styles=styles, pos_x=-468.0, pos_y=234.0, width=936.0))
    yield TreeNodeBlock(si.Group(node_id=CrdtId(0, 1)))
    yield TreeNodeBlock(si.Group(node_id=CrdtId(0, 11),
                                 label=LwwValue(timestamp=CrdtId(0, 12), value="Layer 1")))
    yield SceneGroupItemBlock(parent_id=CrdtId(0, 1), item=CrdtSequenceItem(
        item_id=CrdtId(0, 13), left_id=END, right_id=END, deleted_length=0, value=CrdtId(0, 11)))


def page_idx(n):
    """Sortierschluessel der Seiten wie in echten Notizbuechern: ba, bb, ..., bz, bza, ..."""
    s = "b"
    while n >= 25:
        s += "z"; n -= 25
    return s + chr(ord("a") + n)


# ---------------------------------------------------------------- .rmdoc

def build_rmdoc(pages, name, out_path):
    doc_id = str(uuid.uuid4())
    author = uuid.uuid4()
    now = str(int(time.time() * 1000))
    page_ids = [str(uuid.uuid4()) for _ in pages]

    content = {
        "cPages": {
            "lastOpened": {"timestamp": "1:1", "value": page_ids[0]},
            "original": {"timestamp": "0:0", "value": -1},
            "pages": [{"id": pid, "idx": {"timestamp": "1:2", "value": page_idx(i)},
                       "template": {"timestamp": "1:1", "value": "Blank"}}
                      for i, pid in enumerate(page_ids)],
            "uuids": [{"first": str(author), "second": 1}],
        },
        "coverPageNumber": 0,
        "documentMetadata": {},
        "extraMetadata": {},
        "fileType": "notebook",
        "fontName": "",
        "formatVersion": 2,
        "lineHeight": -1,
        "orientation": "portrait",
        "pageCount": len(pages),
        "pageTags": [],
        "tags": [],
        "textAlignment": "justify",
        "textScale": 1,
        "zoomMode": "bestFit",
    }
    metadata = {
        "createdTime": now, "lastModified": now, "lastOpened": "", "lastOpenedPage": 0,
        "parent": "", "pinned": False, "type": "DocumentType", "visibleName": name,
    }
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{doc_id}.content", json.dumps(content, indent=4))
        z.writestr(f"{doc_id}.metadata", json.dumps(metadata, indent=4))
        for pid, paras in zip(page_ids, pages):
            buf = io.BytesIO()
            write_blocks(buf, page_blocks(paras, author), options={"version": "3.1"})
            z.writestr(f"{doc_id}/{pid}.rm", buf.getvalue())
    return doc_id


def find_rmapi():
    """rmapi aus config (RM_RMAPI), sonst tools/rmapi/, sonst PATH."""
    import shutil
    from config import RMAPI
    exe = "rmapi.exe" if os.name == "nt" else "rmapi"
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools", "rmapi", exe)
    for cand in (RMAPI, local, shutil.which("rmapi")):
        if cand and os.path.exists(cand):
            return cand
    raise SystemExit("rmapi nicht gefunden: in tools/rmapi/ ablegen oder rmapi in config.toml setzen "
                     "(https://github.com/ddvk/rmapi)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("markdown")
    ap.add_argument("-o", "--out", help="Zieldatei (.rmdoc), Standard: neben der .md")
    ap.add_argument("--name", help="Name auf dem reMarkable, Standard: Dateiname")
    ap.add_argument("--upload", nargs="?", const="/", metavar="ORDNER",
                    help="direkt per rmapi in die Cloud laden, optional in ORDNER (z. B. /Notes)")
    a = ap.parse_args()
    with open(a.markdown, encoding="utf-8-sig") as f:
        pages = parse_markdown(f.read())
    base = os.path.splitext(a.markdown)[0]
    name = a.name or os.path.basename(base)
    if a.upload and not a.out:
        # rmapi nimmt den Dateinamen als Namen -> temporaer unter dem Wunschnamen ablegen
        tmpdir = tempfile.mkdtemp()
        out = os.path.join(tmpdir, re.sub(r'[\\/:*?"<>|]', "_", name) + ".rmdoc")
    else:
        out = a.out or base + ".rmdoc"
    build_rmdoc(pages, name, out)
    print(f"{out}  ({len(pages)} Seite(n), {sum(len(p) for p in pages)} Absaetze)")
    if a.upload:
        rmapi = find_rmapi()
        # rmapi uebernimmt unter Windows sonst den ganzen Pfad als Namen -> nur Dateiname, cwd = Ordner
        r = subprocess.run([rmapi, "put", os.path.basename(out), a.upload], capture_output=True,
                           text=True, cwd=os.path.dirname(os.path.abspath(out)))
        print((r.stdout + r.stderr).strip())
        if r.returncode:
            raise SystemExit("Upload fehlgeschlagen (Name schon vorhanden? Ordner richtig?)")


if __name__ == "__main__":
    main()
