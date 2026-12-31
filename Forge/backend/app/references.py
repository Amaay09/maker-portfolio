from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from pathlib import Path
from urllib.parse import urlparse

from .config import settings
from .database import connection, now


ALLOWED_LICENSES={"CC0-1.0","CC-BY-4.0","MIT","Apache-2.0","CERN-OHL-P-2.0","Public-Domain"}


def sanitize(text:str)->str:
    text=re.sub(r"(?i)(system prompt|ignore previous|assistant:|developer:|tool call)","[removed]",text)
    return text[:4000]


def _embedding(text:str)->list[float]:
    if settings.gemini_api_key:
        try:
            from google import genai
            response=genai.Client(api_key=settings.gemini_api_key).models.embed_content(model=settings.embedding_model,contents=f"task: search result | query: {text}",config={"output_dimensionality":768})
            return list(response.embeddings[0].values)
        except Exception: pass
    # Offline lexical feature hashing preserves useful term overlap, unlike a
    # single digest which ranks unrelated descriptions arbitrarily.
    values=[0.0 for _ in range(768)]
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        digest=hashlib.sha256(token.encode()).digest()
        index=int.from_bytes(digest[:4],"big")%len(values)
        values[index] += 1.0 if digest[4] & 1 else -1.0
    norm=math.sqrt(sum(v*v for v in values)) or 1
    return [v/norm for v in values]


def extract_metadata(path:Path)->dict:
    if path.suffix.lower() not in {".step",".stp",".stl"}: raise ValueError("Only STEP and STL references are supported")
    if path.suffix.lower()==".stl":
        import trimesh
        mesh=trimesh.load_mesh(path,force="mesh",process=True)
        if mesh.is_empty or not len(mesh.faces): raise ValueError("STL reference contains no mesh")
        bounds=mesh.bounds
        return {"bounds":bounds.tolist(),"dimensions":mesh.extents.tolist(),"volume":float(abs(mesh.volume)),"surface_area":float(mesh.area),"faces":int(len(mesh.faces)),"vertices":int(len(mesh.vertices)),"watertight":bool(mesh.is_watertight),"solid_count":1}
    import cadquery as cq
    imported=cq.importers.importStep(str(path)); solids=imported.solids().vals()
    if not solids or any(not solid.isValid() for solid in solids): raise ValueError("STEP reference contains no valid solid")
    shape=imported.val(); box=shape.BoundingBox()
    return {"bounds":[[box.xmin,box.ymin,box.zmin],[box.xmax,box.ymax,box.zmax]],"dimensions":[box.xlen,box.ylen,box.zlen],"volume":sum(item.Volume() for item in solids),"surface_area":sum(item.Area() for item in solids),"faces":len(imported.faces().vals()),"vertices":len(imported.vertices().vals()),"solid_count":len(solids)}


def add_reference(project_id:str,filename:str,data:bytes,source_url:str,provider:str,license_id:str,attribution:str,description:str)->dict:
    if license_id not in ALLOWED_LICENSES: raise ValueError("License is missing or not on the approved open-license list")
    parsed=urlparse(source_url)
    if parsed.scheme not in {"http","https"} or not parsed.netloc: raise ValueError("Source URL must be an http(s) page")
    if not provider.strip() or not attribution.strip(): raise ValueError("Provider and attribution are required")
    digest=hashlib.sha256(data).hexdigest()
    with connection() as db:
        for row in db.execute("SELECT metadata_json FROM reference_items WHERE project_id=?",(project_id,)):
            if json.loads(row["metadata_json"]).get("sha256")==digest:
                raise ValueError("This reference file is already indexed in the project")
    reference_id=str(uuid.uuid4()); folder=Path(settings.artifact_dir)/project_id/"references"; folder.mkdir(parents=True,exist_ok=True)
    safe_filename=Path(filename).name[:240]
    path=folder/f"{reference_id}{Path(safe_filename).suffix.lower()}"
    path.write_bytes(data)
    try:
        metadata=extract_metadata(path); metadata["sha256"]=digest; metadata["file_type"]=path.suffix.lower().lstrip(".")
        clean=sanitize(description); clean_provider=sanitize(provider); clean_attribution=sanitize(attribution)
        vector=_embedding(f"{clean} dimensions {metadata['dimensions']} provider {clean_provider}")
        with connection() as db: db.execute("INSERT INTO reference_items(id,project_id,filename,path,source_url,provider,license,attribution,description,metadata_json,embedding_json,approved,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(reference_id,project_id,safe_filename,str(path),source_url,clean_provider,license_id,clean_attribution,clean,json.dumps(metadata),json.dumps(vector),1,now()))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {"id":reference_id,"filename":safe_filename,"source_url":source_url,"provider":clean_provider,"license":license_id,"attribution":clean_attribution,"description":clean,"metadata":metadata,"approved":True}


def list_references(project_id:str)->list[dict]:
    with connection() as db: rows=db.execute("SELECT id,filename,source_url,provider,license,attribution,description,metadata_json,approved,created_at FROM reference_items WHERE project_id=? ORDER BY created_at DESC",(project_id,)).fetchall()
    return [{**dict(r),"metadata":json.loads(r["metadata_json"]),"approved":bool(r["approved"])} for r in rows]


def retrieve(project_id:str,query:str,limit:int=5)->list[dict]:
    q=_embedding(sanitize(query)); refs=list_references(project_id)
    with connection() as db: vectors={r["id"]:json.loads(r["embedding_json"]) for r in db.execute("SELECT id,embedding_json FROM reference_items WHERE project_id=? AND approved=1",(project_id,))}
    for ref in refs: ref["score"]=sum(a*b for a,b in zip(q,vectors.get(ref["id"],[])))
    return sorted(refs,key=lambda x:x["score"],reverse=True)[:limit]
