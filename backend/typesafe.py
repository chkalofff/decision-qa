"""Облачный TypeSafe/JEV: SystemOne с изображениями через assets."""

from __future__ import annotations

import time
import uuid

import httpx

from backend import clef
from backend import model_manager as mm


_FORMATS = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg"}


def _image_asset(image: str) -> dict:
    if image.startswith("data:"):
        header, _, data = image.partition(",")
        mime = header[5:].split(";", 1)[0].lower()
        format_ = _FORMATS.get(mime)
    else:
        data = image
        if data.startswith("iVBORw0KGgo"):
            format_ = "png"
        elif data.startswith("/9j/"):
            format_ = "jpg"
        else:
            format_ = None
    if not format_ or not data:
        raise ValueError("JEV поддерживает только изображения PNG/JPEG")
    return {"type": "image", "format": format_, "data_base64": data}


def build_request(entry: mm.ModelEntry, req) -> dict:
    payload = {
        "model": clef.model_name(entry),
        "state": req.input,
        "questions": {q.id: clef.question_payload(q) for q in req.questions},
    }
    images = getattr(req, "images", None)
    if images:
        refs = [str(uuid.uuid4()) for _ in images]
        payload["state"] = {"input": req.input, "images": refs}
        payload["assets"] = {ref: _image_asset(image) for ref, image in zip(refs, images)}
    return payload


def _error_detail(resp) -> str:
    try:
        detail = resp.json()
        if isinstance(detail, dict):
            detail = detail.get("detail") or detail.get("error") or detail.get("message") or resp.text
    except Exception:
        detail = resp.text
    return str(detail)


async def run(entry: mm.ModelEntry, req, *, check_status: bool = True) -> dict:
    """Один результат /api/decide для официальной TypeSafe/JEV-модели."""
    if check_status:
        status = await mm.model_status(entry)
        if status["status"] != "running":
            return {"ok": False, "error": mm.not_running_message(entry, status["status"])}
    try:
        payload = build_request(entry, req)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    headers = mm._auth_headers(entry)
    if getattr(req, "images", None):
        headers["TypeSafe-Danger-Zone-Images"] = "true"
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=mm.REQUEST_TIMEOUT) as client:
            resp = await client.post(f"{entry.url}/v1/systemone", json=payload, headers=headers)
    except httpx.HTTPError as e:
        return {"ok": False, "error": f"Сервер недоступен по адресу {entry.url}: {e}"}
    duration_s = time.perf_counter() - t0
    if resp.status_code != 200:
        return {"ok": False, "error": _error_detail(resp)}

    data = resp.json()
    try:
        answers = clef.map_answers(data, req.questions)
    except (KeyError, ValueError) as e:
        return {"ok": False, "error": f"Не удалось разобрать ответ TypeSafe: {e}"}

    usage = data.get("usage") or {}
    prompt_tokens = usage.get("input_tokens") or usage.get("prompt_tokens")
    metrics = {
        "duration_s": round(duration_s, 2),
        "prompt_tokens": prompt_tokens,
        "prefill_tok_s": round(prompt_tokens / duration_s, 1) if prompt_tokens else None,
        "label_mass_min": None,
        "label_mass_avg": None,
        "rss_gb": None,
        "mode": "systemone",
    }
    return {
        "ok": True,
        "answers": answers,
        "usage": usage,
        "prompt_format_version": None,
        "metrics": metrics,
    }
