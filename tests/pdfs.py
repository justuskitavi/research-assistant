"""Generate small test PDFs with PyMuPDF (no binary fixtures in the repo)."""

import pymupdf

BODY = {
    "Introduction": [
        "Maize is the staple food crop for most households in Kenya.",
        "Rainfall variability strongly affects smallholder maize yields in Nakuru County.",
        "This study examines how farmers adapt planting dates to erratic rainfall.",
    ],
    "Methods": [
        "We surveyed 400 smallholder households across four sub-counties in 2021.",
        "Yield data were collected at harvest and matched with CHIRPS rainfall estimates.",
        "A fixed-effects regression model related seasonal rainfall to yield per hectare.",
    ],
    "Results": [
        "A one standard deviation fall in seasonal rainfall reduced maize yields by 12 percent.",
        "Farmers who planted early recovered most of the losses in dry seasons.",
        "Access to drought tolerant seed was associated with 8 percent higher yields.",
    ],
}


def _write_lines(page, y, lines, size=10, font="helv"):
    for line in lines:
        page.insert_text((60, y), line, fontsize=size, fontname=font)
        y += size * 1.6
    return y


def make_paper_pdf(title="Rainfall Variability and Maize Yields in Nakuru County", repeat=6) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    y = _write_lines(page, 80, [title], size=18, font="hebo")
    y = _write_lines(page, y + 10, ["Abstract"], size=12, font="hebo")
    y = _write_lines(
        page,
        y,
        [
            "We study how rainfall variability affects maize yields among smallholders.",
            "Results show strong yield losses in dry seasons.",
        ],
    )
    for heading, sentences in BODY.items():
        page = doc.new_page()
        page.insert_text((60, 30), "Journal of Test Agronomy", fontsize=8, fontname="helv")  # running header
        page.insert_text((300, 820), str(doc.page_count), fontsize=8, fontname="helv")  # page number
        y = _write_lines(page, 80, [f"{list(BODY).index(heading) + 1}. {heading}"], size=13, font="hebo")
        _write_lines(page, y, sentences * repeat)
    page = doc.new_page()
    page.insert_text((60, 30), "Journal of Test Agronomy", fontsize=8, fontname="helv")
    y = _write_lines(page, 80, ["References"], size=13, font="hebo")
    _write_lines(
        page,
        y,
        [
            "Kamau, J. (2020). Maize and rain. Journal X. https://doi.org/10.1234/maize.2020.1",
            "Otieno, P. (2019). Seeds of change. Agronomy Y.",
        ],
    )
    out = doc.tobytes()
    doc.close()
    return out


def make_scanned_pdf() -> bytes:
    """A PDF whose pages are only images (no text layer)."""
    text_pdf = pymupdf.open(stream=make_paper_pdf(), filetype="pdf")
    out = pymupdf.open()
    for page in text_pdf:
        pix = page.get_pixmap(dpi=50)
        new = out.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, pixmap=pix)
    data = out.tobytes()
    out.close()
    text_pdf.close()
    return data
