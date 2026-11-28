"""Cover letter as a PDF for forms that want a file."""
import pytest

from jobhunter import coverfile, formfill, tailor


def test_text_can_never_become_latex_commands():
    tex = coverfile.to_tex("Hi {company} & co,\n\\input{/etc/passwd} ^^5c 100% $5 #1 a_b ~x\n\nThanks\nMe")
    body = tex.split("\\begin{document}", 1)[1]
    assert "\\input" not in body.replace("\\textbackslash{}input", "")
    assert "\\{company\\} \\& co" in body and "100\\% \\$5 \\#1 a\\_b \\textasciitilde{}x" in body
    assert "\\textasciicircum{}\\textasciicircum{}5c" in body
    assert "Thanks\\newline\nMe" in body                 # line breaks kept inside a paragraph
    assert coverfile.escape("it’s ₹12 LPA — ok \U0001F600") == "it's Rs. 12 LPA - ok "


def test_file_name():
    assert coverfile.file_name("Ravi Kumar Verma") == "Ravi_Kumar_Verma_Cover_Letter.pdf"
    assert coverfile.file_name("") == "Cover_Letter.pdf"


def test_cover_file_goes_in_cover_box_and_resume_in_resume_box():
    fields = [{"id": "r", "kind": "file", "label": "Apply With Resume * uploadFile"},
              {"id": "c", "kind": "file", "label": "Attach a file < 2 MB uploadCoverLetter"}]
    actions, _, _ = formfill.plan(fields, {}, [], "", "A", "B", 0.6, True, "/x/resume.pdf", "/x/cover.pdf")
    assert {a["id"]: a["value"] for a in actions} == {"r": "/x/resume.pdf", "c": "/x/cover.pdf"}
    actions, _, _ = formfill.plan(fields, {}, [], "", "A", "B", 0.6, True, "/x/resume.pdf", None)
    assert [a["id"] for a in actions] == ["r"]           # no letter: the cover box is left alone


@pytest.mark.skipif(tailor.compiler() is None, reason="LaTeX not installed")
def test_make_builds_a_private_pdf():
    path = coverfile.make(7, "Hi team,\n\nI'd like the {role} role & more: 100%.\n\nThanks\nRavi", "Ravi Verma")
    assert path.name == "Ravi_Verma_Cover_Letter.pdf" and path.read_bytes().startswith(b"%PDF")
    assert oct(path.stat().st_mode)[-3:] == "600" and oct(path.parent.stat().st_mode)[-3:] == "700"
    again = coverfile.make(7, "Short.", "Ravi K Verma")      # new name: the old file goes
    assert [p.name for p in again.parent.iterdir()] == ["Ravi_K_Verma_Cover_Letter.pdf"]
    with pytest.raises(tailor.TailorError):
        coverfile.make(8, "  ", "Ravi")


def test_upload_names():
    assert formfill.upload_name("Ravi Kumar Verma", "Resume") == "Ravi_Kumar_Verma_Resume.pdf"
    assert formfill.upload_name("", "Cover_Letter") == "Cover_Letter.pdf"


def test_apply_page_says_which_files_go(logged_in, app, tmp_path, monkeypatch):
    from test_tailor import _job

    from jobhunter import cover, profile_store
    from jobhunter.db import get_db
    main = tmp_path / "main.pdf"
    main.write_bytes(b"%PDF main")
    monkeypatch.setattr("jobhunter.config.RESUME_PATH", main)
    job_id = _job(app)
    html = logged_in.get(f"/job/{job_id}/apply").get_data(as_text=True)
    assert "your main resume (uploaded" in html and "Cover letter:</strong>\n      none." in html
    with app.app_context():
        db = get_db()
        profile_store.put(db, "full_name", "Ravi Verma")
        profile_store.put(db, "cover_letter", "Hi {company} team.")
        db.commit()
    assert "your usual cover letter from the Profile" in logged_in.get(f"/job/{job_id}/apply").get_data(as_text=True)
    r = logged_in.get(f"/job/{job_id}/upload/resume.pdf")
    assert r.data == b"%PDF main" and "Ravi_Verma_Resume.pdf" in r.headers["Content-Disposition"]
    with app.app_context():
        cover.put(get_db(), job_id, "My own note for this job.")
    assert "this job&#39;s own cover note" in logged_in.get(f"/job/{job_id}/apply").get_data(as_text=True)
    if tailor.compiler() is not None:
        r = logged_in.get(f"/job/{job_id}/upload/cover.pdf")
        assert r.data.startswith(b"%PDF") and "Ravi_Verma_Cover_Letter.pdf" in r.headers["Content-Disposition"]
    tailor.OUT_DIR.mkdir(parents=True, exist_ok=True)
    tailor.pdf_path(job_id).write_bytes(b"%PDF tailored")
    assert "the version tailored for this job" in logged_in.get(f"/job/{job_id}/apply").get_data(as_text=True)
    assert logged_in.get(f"/job/{job_id}/upload/resume.pdf").data == b"%PDF tailored"
    assert logged_in.get(f"/job/{job_id}/upload/other.pdf").status_code == 302
