"""PDFs of fictional technical standards, written byte by byte (no PDF library), for the tests that run the real Docling.

Every heading, requirement, term, table and number is invented for these tests."""

import io

WIDTH, HEIGHT = 595, 842
LEFT = 70
STYLES = {"title": ("F2", 20), "h1": ("F2", 14), "h2": ("F2", 12), "text": ("F1", 10), "small": ("F1", 8)}

# one list per page; an entry is (style, text), ("formula", text) on a grey band, ("table", rows) or ("figure", None)
GERMAN = (
    [("title", "Quirlophone für Gedankenspiele"), ("text", "Ein vollständig erfundenes Blatt für Softwaretests.")],
    [("h1", "Inhalt"), ("table", [["1 Anwendungsbereich ........", "3"], ["2 Normative Verweisungen ....", "3"],
                              ["3 Begriffe ........", "4"], ["4 Spielregeln ........", "5"]])],
    [("h1", "Vorwort"), ("text", "Die erfundene Quirlrunde hat dieses Blatt für ihre Gedankenspiele geschrieben."),
     ("h1", "1 Anwendungsbereich"), ("text", "Dieses erfundene Blatt gilt für Quirlophone mit einem Glimmrad."),
     ("h1", "2 Normative Verweisungen"), ("text", "Für dieses Spiel wird kein weiteres Blatt gebraucht.")],
    [("h1", "3 Begriffe"), ("text", "Für dieses Spiel gelten die folgenden erfundenen Wörter."),
     ("h2", "3.1 Quirlophon"), ("text", "Erdachtes Instrument mit einem Glimmrad und einer Summkapsel."),
     ("text", "ANMERKUNG 1 Auch blaue Modelle zählen dazu."),
     ("h2", "3.2 Fehlton"), ("text", "Ausgedachter Ton, der die gemeinsame Melodie stört.")],
    [("h1", "4 Spielregeln"), ("h2", "4.1 Glimmrad"), ("h2", "4.1.1 Radbreite"),
     ("text", "Das Glimmrad muss mindestens 37 mm breit sein."),
     ("text", "Die Begriffe nach 3.1 bis 3.2 gelten; die Probe nach Abschnitt 99.7 entfällt."),
     ("text", "Tabelle 1 - Mindestbreiten"),
     ("table", [["Bauteil", "Breite in mm", "Farbe"], ["Summkapsel", "12", "blau"], ["Deckel", "58", "gelb"], ["Griff", "23", "grün"]])],
    [("h1", "Anhang A"), ("text", "(informativ)"), ("h1", "Bastelideen"), ("h2", "A.1 Vorschlag"),
     ("text", "Das Glimmrad sollte bei Mondschein langsam gedreht werden."), ("figure", None), ("text", "Bild A.1 - Skizze der Summkapsel")],
    [("h1", "Anhang B"), ("text", "(normativ)"), ("h1", "Klangprobe"), ("h2", "B.1 Probelauf"),
     ("text", "Der Probelauf muss einmal in jeder Spielrunde erfolgen."),
     ("h1", "Literaturhinweise"), ("text", "[1] DIN EN ISO 9900014-1, Lieder für Quirlophone")],
)  # fmt: skip

ENGLISH = (
    [("title", "Lantern folding for imaginary evenings"), ("text", "An entirely invented leaflet for software tests.")],
    [("h1", "Foreword"), ("text", "The imaginary lantern circle wrote this leaflet for its own games."),
     ("h1", "1 Scope"), ("text", "This invented leaflet applies to paper lanterns that hum."),
     ("h1", "2 Normative references"), ("text", "No other leaflet is needed for this game."),
     ("h1", "3 Terms and definitions"), ("h2", "3.1 humming lantern"), ("text", "Imaginary lantern that hums while it is folded.")],
    [("h1", "4 Folding rules"), ("h2", "4.1 Paper"), ("text", "The paper shall be folded exactly seven times."),
     ("text", "NOTE The colour of the paper does not matter."),
     ("h1", "Annex A (informative)"), ("h2", "A.1 Suggestion"), ("text", "A lantern should be named before it is folded.")],
)  # fmt: skip


# Two specifications outside the standard families, each with its own cover, contents list, formula and figure layout.
GUIDELINE = (
    [("title", "Richtlinie für Klangbeete"), ("h2", "Töne, Beete und Gießkannen"),
     ("table", [["Merkmal", "Angabe"], ["Dokumentnummer", "KLGB-RL 9970"], ["Ausgabedatum", "12. April 2087"], ["Sprache", "Deutsch"]])],
    [("h1", "Inhalt"), ("table", [["Nr.", "Titel", "Seite"], ["1", "Anwendungsbereich", "3"], ["2", "Normative Verweisungen", "3"],
                              ["3", "Gießplan", "4"]])],
    [("h1", "1 Anwendungsbereich"), ("text", "Dieses erfundene Blatt gilt für Beete, die beim Gießen klingen."),
     ("h1", "2 Normative Verweisungen"), ("text", "2.1 Die folgende Liste nennt die erfundenen Verweise dieses Blattes."),
     ("table", [["Ziel", "Inhalt"], ["Abschnitt 3", "Gießen"], ["Abschnitt 1", "Beete"]]),
     ("text", "2.2 Jeder Verweis muss vor dem ersten Gießen gelesen werden.")],
    [("h1", "3 Gießplan"), ("h2", "3.1 Wassermenge"), ("text", "3.1.1 Jede Kanne muss die folgende Gleichung erfüllen."),
     ("formula", "120 ml <= 4 × t + k <= 180 ml (7)"), ("text", "3.1.2 Zwei Kannen dürfen nicht gleichzeitig klingen."),
     ("figure", None), ("small", "Bild 1 - Anordnung der Kannen"), ("h2", "3.2 Pausen"),
     ("text", "Zwischen zwei Güssen muss eine stille Pause liegen.")],
)  # fmt: skip

COMPANY = (
    [("title", "Wind Chime Care"), ("text", "Document number: ZEPHYR/SP-0093"), ("text", "Issue date: November 3, 2085"),
     ("text", "Language: English")],
    [("h1", "1 Scope"), ("text", "This invented sheet covers chimes made of imaginary glass."),
     ("h1", "2 Normative references"), ("text", "No other sheet is needed for this game.")],
    [("h1", "3 Hanging"), ("h2", "3.1 Points"), ("text", "3.1.1 The chime shall satisfy the equation below."),
     ("formula", "F = m × g + r (A.4)"), ("text", "3.1.2 Two chimes shall not touch each other."),
     ("small", "Figure 2 - Hanging points"), ("figure", None), ("h2", "3.2 Ropes"), ("text", "Ropes shall be checked every evening.")],
)  # fmt: skip


def _text(font: str, size: int, x: float, y: float, text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"BT /{font} {size} Tf {x} {y} Td ({escaped}) Tj ET\n"


def _page(header: str, number: int, entries: list) -> bytes:
    out = _text("F1", 9, LEFT, HEIGHT - 40, header) + _text("F1", 9, WIDTH / 2, 30, str(number))
    y = HEIGHT - 100
    for kind, value in entries:
        if kind == "table":
            widths, row_height = (180, 130, 110), 22
            top = y + 8
            for r, row in enumerate(value):
                x = LEFT
                for width, cell in zip(widths, row):
                    out += f"0.7 w {x} {top - (r + 1) * row_height} {width} {row_height} re S\n"
                    out += _text("F2" if r == 0 else "F1", 10, x + 6, top - (r + 1) * row_height + 7, cell)
                    x += width
            y = top - len(value) * row_height - 34
        elif kind == "formula":
            out += f"0.92 g {LEFT - 8} {y - 12} 470 32 re f\n0 g\n" + _text("F2", 12, LEFT, y, value)
            y -= 44
        elif kind == "figure":
            base = y - 170
            out += f"1.5 w {LEFT + 40} {base} 340 160 re S\n"
            out += f"0.3 0.5 0.8 rg {LEFT + 70} {base + 30} 100 100 re f\n0.9 0.7 0.2 rg {LEFT + 230} {base + 45} 120 70 re f\n0 g\n"
            out += f"3 w {LEFT + 170} {base + 80} m {LEFT + 230} {base + 80} l S\n"
            y = base - 24
        else:
            font, size = STYLES[kind]
            out += _text(font, size, LEFT, y, value)
            y -= size + (22 if kind != "text" else 18)
    return out.encode("cp1252")


def standard_pdf(header: str, pages: tuple) -> bytes:
    """A PDF whose every page carries `header` (the identifier of the standard) and a page number."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
    kids = []
    for number, entries in enumerate(pages, 1):
        content = _page(header, number, entries)
        kids.append(f"{len(objects) + 1} 0 R")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                       f"/Contents {len(objects) + 2} 0 R >>".encode())
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    out.write(b"".join(b"%010d 00000 n \n" % offset for offset in offsets))
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()
