from datetime import UTC, datetime

from app.catalog import normalize as N
from app.db.models import DocumentType


def test_clean_text_strips_tags_entities_and_whitespace():
    assert N.clean_text("  <p>Maize &amp; beans</p>\n\n yields ") == "Maize & beans yields"
    assert N.clean_text("   ") is None
    assert N.clean_text(None) is None


def test_normalize_title_folds_case_accents_punctuation():
    assert N.normalize_title("Café: An Analysis — of Kenya's Coffee!") == "cafe an analysis of kenya s coffee"


def test_author_family_name_handles_both_orders():
    assert N.author_family_name("Kamau, John M.") == "kamau"
    assert N.author_family_name("John M. Kamau") == "kamau"
    assert N.author_family_name("") is None


def test_normalize_doi_variants():
    assert N.normalize_doi("https://doi.org/10.1234/ABC.def") == "10.1234/abc.def"
    assert N.normalize_doi("doi:10.1234/xyz.") == "10.1234/xyz"
    assert N.normalize_doi("http://dx.doi.org/10.5555%2Fenc") == "10.5555/enc"
    assert N.normalize_doi("no doi here") is None


def test_parse_year_prefers_earliest_plausible():
    now = datetime(2026, 12, 2, tzinfo=UTC)
    # DSpace accessioned/available dates are later than issued date.
    assert N.parse_year(["2024-06-02T09:15:33Z", "2022"], now=now) == 2022
    assert N.parse_year("May 2019", now=now) == 2019
    assert N.parse_year(["3020", "n.d."], now=now) is None
    assert N.parse_year(None) is None


def test_map_document_type():
    assert N.map_document_type(["Thesis"]) == DocumentType.thesis
    assert N.map_document_type("info:eu-repo/semantics/masterThesis") == DocumentType.thesis
    assert N.map_document_type("info:eu-repo/semantics/conferenceObject") == DocumentType.conference_paper
    assert N.map_document_type(["Journal Article"]) == DocumentType.journal_article
    assert N.map_document_type(["Dataset"]) == DocumentType.other
    assert N.map_document_type(None) == DocumentType.other


def test_normalize_language():
    assert N.normalize_language(["en_US"]) == "en"
    assert N.normalize_language("eng") == "en"
    assert N.normalize_language("Kiswahili") == "sw"
    assert N.normalize_language(["xx"]) is None


def test_pick_license_prefers_url():
    assert N.pick_license(["All rights reserved", "http://creativecommons.org/licenses/by/4.0/"]) == (
        "http://creativecommons.org/licenses/by/4.0/"
    )
    assert N.pick_license(["All rights reserved"]) == "All rights reserved"
    assert N.pick_license(None) is None


def test_parse_identifiers_dspace_mix():
    ids = N.parse_identifiers(
        [
            "http://hdl.handle.net/123456789/1001",
            "https://repo.example.ac.ke/bitstream/handle/123456789/1001/thesis.pdf?sequence=1",
            "Kamau, J. (2022). Some citation. https://doi.org/10.1234/abc",
        ]
    )
    assert ids.handle == "123456789/1001"
    assert ids.pdf_url.endswith("thesis.pdf?sequence=1")
    assert ids.landing_page_url == "http://hdl.handle.net/123456789/1001"
    assert ids.doi == "10.1234/abc"


def test_parse_identifiers_eprints_and_fallback_landing():
    ids = N.parse_identifiers(["https://eprints.example.ac.ke/4521/1/file.pdf", "https://eprints.example.ac.ke/4521/"])
    assert ids.pdf_url == "https://eprints.example.ac.ke/4521/1/file.pdf"
    assert ids.landing_page_url == "https://eprints.example.ac.ke/4521/"
    assert ids.doi is None

    only_handle = N.parse_identifiers(["hdl:11295/4242"])
    assert only_handle.handle == "11295/4242"
    assert only_handle.landing_page_url == "https://hdl.handle.net/11295/4242"


def test_parse_identifiers_doi_url_not_used_as_landing():
    ids = N.parse_identifiers(["https://doi.org/10.1234/x"])
    assert ids.doi == "10.1234/x"
    assert ids.landing_page_url is None


def test_normalize_institution_aliases(tmp_path):
    cfg = tmp_path / "inst.yaml"
    cfg.write_text("institutions:\n  - name: University of Nairobi\n    aliases: [UoN, Univ. of Nairobi]\n")
    assert N.normalize_institution("UON", str(cfg)) == "University of Nairobi"
    assert N.normalize_institution("Univ of Nairobi", str(cfg)) == "University of Nairobi"
    assert N.normalize_institution("University of Nairobi, Kenya", str(cfg)) == "University of Nairobi"
    assert N.normalize_institution("Some Other College", str(cfg)) == "Some Other College"
    assert N.normalize_institution("  ", str(cfg)) is None


def test_extract_department():
    text = "A thesis submitted ... Master of Science, Department of Agricultural Economics, Egerton University"
    assert N.extract_department([text]) == "Department of Agricultural Economics"
