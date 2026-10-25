"""Generuje dokumenty testowe: PDF z obrazem, PDF bez obrazów, DOCX."""
import io
import sys
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

HR_TEXT = (
    "Regulamin urlopów w firmie. Każdy pracownik zatrudniony na pełen etat ma prawo do dwudziestu sześciu dni "
    "urlopu wypoczynkowego w roku kalendarzowym, jeżeli jego staż pracy wynosi co najmniej dziesięć lat. "
    "Pracownik ze stażem krótszym niż dziesięć lat ma prawo do dwudziestu dni urlopu. Wniosek urlopowy "
    "składa się w systemie kadrowym najpóźniej siedem dni przed planowanym terminem, a zatwierdza go "
    "bezpośredni przełożony. Urlop na żądanie przysługuje w wymiarze czterech dni w roku."
)
FIN_TEXT = (
    "Budżet działu marketingu na rok dwa tysiące dwudziesty siódmy wynosi czterysta tysięcy złotych. "
    "Największa pozycja budżetu to kampanie reklamowe w internecie, na które przeznaczono dwieście tysięcy "
    "złotych. Pozostałe środki budżetu obejmują targi branżowe, materiały drukowane oraz wynagrodzenia "
    "agencji zewnętrznych. Zmiany budżetu wymagają zgody dyrektora finansowego i zarządu spółki."
)


def wrap(c, text, x, y, width_chars=90):
    words, line = text.split(), ""
    for w in words:
        if len(line) + len(w) + 1 > width_chars:
            c.drawString(x, y, line)
            y -= 14
            line = w
        else:
            line = f"{line} {w}".strip()
    if line:
        c.drawString(x, y, line)
    return y - 20


def chart_png() -> bytes:
    img = Image.new("RGB", (320, 200), "white")
    d = ImageDraw.Draw(img)
    for i, h in enumerate([60, 90, 120, 150]):
        d.rectangle([30 + i * 70, 180 - h, 80 + i * 70, 180], fill=(40, 90, 200))
    d.text((10, 5), "Dni urlopu", fill="black")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _font() -> str:
    """Font z polskimi znakami (Helvetica w reportlab ich nie ma)."""
    import os
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if os.path.exists(FONT):
        pdfmetrics.registerFont(TTFont("DejaVu", FONT))
        return "DejaVu"
    return "Helvetica"


def make_pdf(path: Path, title: str, text: str, with_image: bool):
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont(_font(), 11)
    y = wrap(c, title, 50, 800)
    y = wrap(c, text, 50, y)
    if with_image:
        c.drawImage(ImageReader(io.BytesIO(chart_png())), 50, y - 220, width=320, height=200)
    c.showPage()
    c.save()


def make_docx(path: Path):
    # Minimalny DOCX zbudowany ręcznie (bez python-docx)
    import zipfile
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in [
        "Procedura onboardingu nowych pracowników.",
        "Nowy pracownik otrzymuje laptop i dostęp do systemów pierwszego dnia pracy. "
        "Szkolenie z bezpieczeństwa informacji odbywa się w pierwszym tygodniu zatrudnienia, "
        "a opiekun wdrożenia jest przydzielany przez kierownika zespołu przed rozpoczęciem pracy.",
    ])
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f'<w:body>{body}</w:body></w:document>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                   '</Relationships>')
        z.writestr("word/document.xml", doc)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    make_pdf(out / "regulamin_urlopow.pdf", "Regulamin urlopow", HR_TEXT, with_image=True)
    make_pdf(out / "budzet_marketingu.pdf", "Budzet marketingu", FIN_TEXT, with_image=False)
    make_docx(out / "onboarding.docx")
    print("ok")
