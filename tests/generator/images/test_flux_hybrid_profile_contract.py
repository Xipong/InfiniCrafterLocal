from __future__ import annotations

import io
import json
import os
from pathlib import PureWindowsPath

from infini_local.desktop import settings_schema
from infini_local.services import sdcpp_backend
from tests.generator.images.test_image_attempt_contracts import Response, offline  # noqa: F401


def _cfg(*, root: str) -> sdcpp_backend.SdcppBackendConfig:
    return sdcpp_backend.SdcppBackendConfig(
        default_command_template=sdcpp_backend.DEFAULT_COMMAND_TEMPLATE,
        command_mode="safe_args",
        server_exe=r"C:\Games\sdcpp-hybrid-gfx1030\sd-server.exe",
        model=r"C:\Games\sdcpp\models\Flux 2 4B\flux-2-klein-4b-Q8_0.gguf",
        vae=r"C:\Games\sdcpp\models\Flux 2 4B\ae.safetensors",
        llm=r"C:\Games\sdcpp\models\Flux 2 4B\Qwen3-4B-UD-Q5_K_XL.gguf",
        lora_dir="",
        lora_prompt_tags="",
        host="127.0.0.1",
        port=7861,
        width=512,
        height=512,
        steps=4,
        cfg=1.0,
        sampler="euler",
        extra_args=settings_schema.SDCPP_EXTRA_PROFILES["flux2_klein4b_rx6800xt_hybrid"],
        server_url="http://127.0.0.1:7861",
        health_paths=["/v1/models"],
        zimage_prompt_contract="0",
        zimage_positive_only=True,
        rocm_compat_root=root,
    )


def test_flux2_klein4b_hybrid_profile_matches_measured_winner() -> None:
    profile = settings_schema.SDCPP_EXTRA_PROFILES["flux2_klein4b_rx6800xt_hybrid"]
    assert "--backend diffusion=rocm0,vae=vulkan0,te=rocm0" in profile
    assert "--params-backend te=cpu" in profile
    assert "--rng cuda" in profile
    assert "--flow-shift 3" in profile
    assert "--eager-load" in profile
    assert "--diffusion-conv-direct" in profile
    assert "--vae-conv-direct" in profile
    assert "--diffusion-fa" not in profile

    preset = settings_schema.PRESETS["Пример: RX 6800 XT / FLUX.2 Klein 4B (только аргументы)"]
    assert preset == {"INFINI_SDCPP_SERVER_COMMAND_MODE": "safe_args",
                      "INFINI_SDCPP_SERVER_EXTRA_ARGS": profile}



def test_rocm_compat_environment_is_scoped_to_sd_server_child() -> None:
    root = r"C:\Games\sdcpp-hybrid-gfx1030"
    base = {"PATH": r"C:\Windows\System32", "KEEP": "yes"}
    env = sdcpp_backend.server_process_environment(_cfg(root=root), base_env=base)

    expected_root = str(PureWindowsPath(root))
    assert env is not base
    assert env["KEEP"] == "yes"
    assert env["ROCM_COMPAT_ROOT"] == expected_root
    assert env["ROCM_PATH"] == expected_root
    assert env["HIP_PATH"] == expected_root
    assert env["ROCBLAS_TENSILE_LIBPATH"] == str(PureWindowsPath(root) / "rocblas" / "library")
    assert env["PATH"].startswith(expected_root + os.pathsep) or env["PATH"].startswith(expected_root + ";")
    assert "ROCM_COMPAT_ROOT" not in base


def test_no_rocm_root_returns_an_unmodified_environment_copy() -> None:
    base = {"PATH": "base", "KEEP": "yes"}
    env = sdcpp_backend.server_process_environment(_cfg(root=""), base_env=base)
    assert env == base
    assert env is not base


def test_klein_retries_keep_the_same_prompt_except_the_png_diagnosis(offline, monkeypatch):
    from PIL import Image
    from infini_local.core.images import config
    from infini_local.pipelines.images import backends, retry, stage
    from infini_local.pipelines.images.prompts import image_generation_prompt_suffix
    from tests.generator.images.test_image_display_budget import _accepted_visual_data, _framing

    profile = _cfg(root="")
    monkeypatch.setattr(config, "SDCPP_MODEL", profile.model)
    monkeypatch.setattr(config, "ZIMAGE_PROMPT_CONTRACT", profile.zimage_prompt_contract)
    monkeypatch.setattr(config, "ZIMAGE_POSITIVE_ONLY", profile.zimage_positive_only)
    monkeypatch.setattr(backends, "_sdcpp_config", lambda: profile)
    monkeypatch.setattr(stage, "SPRITE_RETRIES", 1)
    data = _accepted_visual_data(long_art=True)
    data["visual"]["negativePrompt"] = data["visualKit"]["item"]["negativePrompt"] = "text, blurry edges"
    sent = []

    def raw(bounds):
        image = Image.new("RGBA", (64, 64), (255, 0, 255, 255))
        image.paste((175, 70, 32, 255), bounds)
        encoded = io.BytesIO()
        image.save(encoded, format="PNG")
        return encoded.getvalue()

    tiny, valid = raw((31, 31, 33, 33)), raw((18, 4, 46, 60))

    def respond(request, **kwargs):
        sent.append(json.loads(request.data))
        return Response(tiny if len(sent) % 2 else valid)

    monkeypatch.setattr(backends, "urlopen_no_redirect", respond)
    result = stage.maybe_generate_visual_assets(data)
    assert len(sent) == 4
    for i, role in ((0, "item"), (2, "runtime:child_projectile")):
        first, corrected = sent[i:i+2]
        attempts = json.loads(result["debug"][role + "SpriteValidation"])
        assert not attempts[0]["validation"]["ok"] and attempts[1]["validation"]["ok"]
        notes = retry.validation_retry_notes(attempts[0]["validation"], role)
        assert notes and notes in corrected["prompt"]
        assert _framing(first["prompt"]) == _framing(corrected["prompt"])
        assert _framing(first["prompt"])["itemPaletteReference"] == data["visualKit"]["item"]["palette"]
        for payload in (first, corrected):
            assert (payload["steps"], payload["cfg_scale"], payload["sampler_name"]) == (4, 1, "euler")
            assert payload["negative_prompt"] == "text, blurry edges"
            assert payload["prompt"].endswith(image_generation_prompt_suffix())
            assert payload["prompt"].count("pixel-art canvas") == 1
        assert first | {"prompt": corrected["prompt"]} == corrected
        # The existing role, background, geometry and style need no second brief.
        assert len(corrected["prompt"]) - len(first["prompt"]) <= len(notes) + 40
