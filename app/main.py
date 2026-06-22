from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
import uuid
import os
import fitz  # PyMuPDF
from typing import List

app = FastAPI()

origins = ["*"]  # tighten later
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = "data"
os.makedirs(BASE_DIR, exist_ok=True)

# In-memory "DB" for MVP
PROJECTS = {}          # project_id -> {"pdf_path": str, "pages": [...]}
TITLEBLOCK_REGION = {} # project_id -> {"x_rel":..., "y_rel":..., "w_rel":..., "h_rel":...}
FIELD_REGIONS = {}     # project_id -> {"drawing_number": {...}, ...}
EXPORTS = {}           # project_id -> [ {page, number, revision, title, path} ]


class PageInfo(BaseModel):
    index: int
    is_drawing: bool


class TitleBlockRegion(BaseModel):
    page_index: int
    x_rel: float
    y_rel: float
    w_rel: float
    h_rel: float


class FieldRegion(BaseModel):
    x_rel: float
    y_rel: float
    w_rel: float
    h_rel: float


class FieldRegionsPayload(BaseModel):
    drawing_number: FieldRegion
    drawing_title: FieldRegion
    revision: FieldRegion


@app.post("/projects")
async def create_project(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported")

    project_id = str(uuid.uuid4())
    project_dir = os.path.join(BASE_DIR, project_id)
    os.makedirs(project_dir, exist_ok=True)

    pdf_path = os.path.join(project_dir, "source.pdf")
    with open(pdf_path, "wb") as f:
        f.write(await file.read())

    doc = fitz.open(pdf_path)
    pages = []
    for i in range(len(doc)):
        # MVP: mark all pages as drawing; you can add real classification later
        pages.append({"index": i, "is_drawing": True})
    doc.close()

    PROJECTS[project_id] = {"pdf_path": pdf_path, "pages": pages}
    EXPORTS[project_id] = []

    return {"project_id": project_id, "pages": pages}


@app.get("/projects/{project_id}/pages")
def get_pages(project_id: str):
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404, detail="Project not found")
    return PROJECTS[project_id]["pages"]


@app.get("/projects/{project_id}/pages/{page_index}/preview")
def get_page_preview(project_id: str, page_index: int):
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404, detail="Project not found")

    pdf_path = PROJECTS[project_id]["pdf_path"]
    doc = fitz.open(pdf_path)
    if page_index < 0 or page_index >= len(doc):
        doc.close()
        raise HTTPException(status_code=400, detail="Invalid page index")

    page = doc[page_index]
    pix = page.get_pixmap(matrix=fitz.Matrix(0.5, 0.5))
    preview_path = os.path.join(os.path.dirname(pdf_path), f"preview_{page_index}.png")
    pix.save(preview_path)
    doc.close()

    return FileResponse(preview_path, media_type="image/png")


@app.get("/projects/{project_id}/titleblock/suggest")
def suggest_titleblock(project_id: str, page_index: int):
    # bottom-right 25% as default
    return {
        "page_index": page_index,
        "x_rel": 0.75,
        "y_rel": 0.75,
        "w_rel": 0.25,
        "h_rel": 0.25,
    }


@app.post("/projects/{project_id}/titleblock/region")
def save_titleblock_region(project_id: str, payload: TitleBlockRegion):
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404, detail="Project not found")
    TITLEBLOCK_REGION[project_id] = payload.dict()
    return {"status": "ok"}


@app.get("/projects/{project_id}/titleblock/ocr")
def ocr_titleblock(project_id: str, page_index: int):
    # MVP: fake OCR boxes; you can integrate real OCR later
    # Return a few dummy boxes so UI can be wired
    return [
        {"x": 100, "y": 50, "w": 120, "h": 30, "text": "A101"},
        {"x": 100, "y": 90, "w": 260, "h": 40, "text": "FLOOR PLAN LEVEL 1"},
        {"x": 400, "y": 50, "w": 80, "h": 30, "text": "REV 01"},
    ]


@app.post("/projects/{project_id}/titleblock/fields")
def save_field_regions(project_id: str, payload: FieldRegionsPayload):
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404, detail="Project not found")
    FIELD_REGIONS[project_id] = payload.dict()
    return {"status": "ok"}


@app.post("/projects/{project_id}/process")
def process_project(project_id: str):
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404, detail="Project not found")
    if project_id not in TITLEBLOCK_REGION or project_id not in FIELD_REGIONS:
        raise HTTPException(status_code=400, detail="Title block or fields not configured")

    pdf_path = PROJECTS[project_id]["pdf_path"]
    doc = fitz.open(pdf_path)
    exports = []

    for page_info in PROJECTS[project_id]["pages"]:
        if not page_info["is_drawing"]:
            continue
        idx = page_info["index"]
        page = doc[idx]

        # MVP: use dummy values; later you’ll use OCR + FIELD_REGIONS
        drawing_number = f"A{idx:03d}"
        revision = "01"
        title = f"SHEET {idx+1}"

        filename = f"{drawing_number}-{revision}-{title}.pdf".replace(" ", "_")
        out_path = os.path.join(os.path.dirname(pdf_path), filename)

        new_doc = fitz.open()
        new_doc.insert_pdf(doc, from_page=idx, to_page=idx)
        new_doc.save(out_path)
        new_doc.close()

        exports.append(
            {
                "page": idx,
                "number": drawing_number,
                "revision": revision,
                "title": title,
                "url": f"/projects/{project_id}/exports/file?name={filename}",
            }
        )

    doc.close()
    EXPORTS[project_id] = exports
    return exports


@app.get("/projects/{project_id}/exports")
def list_exports(project_id: str):
    if project_id not in EXPORTS:
        raise HTTPException(status_code=404, detail="Project not found")
    return EXPORTS[project_id]


@app.get("/projects/{project_id}/exports/file")
def get_export_file(project_id: str, name: str):
    if project_id not in PROJECTS:
        raise HTTPException(status_code=404, detail="Project not found")
    pdf_dir = os.path.dirname(PROJECTS[project_id]["pdf_path"])
    path = os.path.join(pdf_dir, name)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type="application/pdf", filename=name)
