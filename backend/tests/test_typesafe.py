"""Контрактные тесты отдельного TypeSafe/JEV-адаптера."""

from __future__ import annotations

import importlib

import httpx
import pytest

from backend import model_manager as mm
from backend.schemas import DecideRequest, Question


PNG = ("data:image/png;base64,"
       "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
JPEG = "data:image/jpeg;base64,/9j/4AAQSkZJRg=="


def make_entry(base_url="https://api.typesafe.ai/", api_model="jev-latest"):
    return mm.ModelEntry(
        "jev-latest", "Jev", "", 0, type="remote", api="systemone",
        base_url=base_url, api_model=api_model, vision=False,
    )


def make_request(images=None):
    return DecideRequest(
        input="Текст материала",
        questions=[Question(id="q1", question="Есть объект?", type="yes_no")],
        models=["jev-latest"], images=images,
    )


def adapter():
    return importlib.import_module("backend.typesafe")


class FakeResponse:
    status_code = 200
    text = ""

    def json(self):
        return {
            "answers": {"q1": {"type": "noul", "noul": 0.7}},
            "usage": {"input_tokens": 42, "output_tokens": 0},
        }


class FakeAsyncClient:
    calls: list[dict] = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, json=None, headers=None, **kwargs):
        self.calls.append({"url": url, "json": json, "headers": headers})
        return FakeResponse()


@pytest.fixture(autouse=True)
def mock_http(monkeypatch):
    FakeAsyncClient.calls = []
    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)


def test_official_jev_vision_and_text_request():
    entry = make_entry()
    assert entry.vision is True
    assert make_entry(base_url="https://jev.example").vision is False

    payload = adapter().build_request(entry, make_request())
    assert payload["model"] == "jev-latest"
    assert payload["state"] == "Текст материала"
    assert payload["questions"]["q1"]["type"] == "noul"
    assert "assets" not in payload
    assert "images" not in payload


@pytest.mark.asyncio
async def test_images_request_assets_headers_and_response():
    result = await adapter().run(make_entry(), make_request([PNG, JPEG]), check_status=False)
    assert result["ok"] is True
    assert result["answers"]["q1"]["probabilities"] == {"yes": 0.7, "no": pytest.approx(0.3)}
    assert result["metrics"]["mode"] == "systemone"

    call = FakeAsyncClient.calls[0]
    assert call["url"] == "https://api.typesafe.ai/v1/systemone"
    assert call["headers"]["TypeSafe-Danger-Zone-Images"] == "true"
    payload = call["json"]
    assert payload["state"]["input"] == "Текст материала"
    refs = payload["state"]["images"]
    assert len(refs) == len(set(refs)) == 2
    assert "images" not in payload
    assert payload["assets"][refs[0]] == {
        "type": "image", "format": "png", "data_base64": PNG.split(",", 1)[1],
    }
    assert payload["assets"][refs[1]] == {
        "type": "image", "format": "jpg", "data_base64": JPEG.split(",", 1)[1],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("mime", ["image/webp", "image/gif"])
async def test_unsupported_image_format_returns_model_error(mime):
    req = make_request([f"data:{mime};base64,AAAA"])
    result = await adapter().run(make_entry(), req, check_status=False)
    assert result["ok"] is False
    assert "PNG/JPEG" in result["error"]
    assert FakeAsyncClient.calls == []
