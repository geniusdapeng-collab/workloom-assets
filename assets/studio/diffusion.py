"""Optional isolated offline Stable Diffusion worker. Never falls back to a remote API."""

import io
import json
import os
import re
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path


def model_hash(root):
    digest = sha256()
    if not (root / "model_index.json").is_file():
        raise ValueError("模型目录缺少 model_index.json")
    for file in sorted(root.rglob("*")):
        if file.is_symlink() or (not file.is_file() and not file.is_dir()):
            raise ValueError("模型目录只能含受控普通文件")
        if file.is_dir():
            continue
        digest.update(file.relative_to(root).as_posix().encode() + b"\0")
        with file.open("rb") as handle:
            digest.update(sha256_stream(handle))
    return digest.hexdigest()


def sha256_stream(handle):
    digest = sha256()
    while block := handle.read(1024 * 1024):
        digest.update(block)
    return digest.digest()


def infer():
    # Optional packages only exist in the operator-provisioned inference environment.
    import torch
    from diffusers import StableDiffusionPipeline

    job = json.load(sys.stdin)
    if model_hash(Path(job["directory"])) != job["modelHash"]:
        raise ValueError("本地模型版本和预设摘要不一致")
    pipeline = StableDiffusionPipeline.from_pretrained(
        job["directory"], local_files_only=True, use_safetensors=True, trust_remote_code=False
    )
    pipeline.set_progress_bar_config(disable=True)
    pipeline.enable_attention_slicing()
    result = pipeline(
        prompt=job["prompt"],
        width=512,
        height=512,
        num_inference_steps=job["steps"],
        generator=torch.Generator(device="cpu").manual_seed(job["seed"]),
    )
    if result.nsfw_content_detected is not None and any(result.nsfw_content_detected):
        raise ValueError("本地生成内容未通过模型筛查")
    with io.BytesIO() as buf:
        result.images[0].convert("RGB").save(buf, "PNG")
        sys.stdout.buffer.write(buf.getvalue())


def generate(params):
    from .common import decode, ensure, fields, number, png

    fields(params, "prompt", "seed", "steps")
    prompt = params.get("prompt")
    ensure(type(prompt) is str and 0 < len(prompt.strip()) <= 600, "需要 1–600 字的创意说明")
    seed = number(params.get("seed", 7), 0, 2**31 - 1, "seed", True)
    steps = number(params.get("steps", 25), 4, 50, "steps", True)
    root = Path(os.environ.get("ASSETS_DIFFUSION_DIR", ""))
    interpreter = Path(os.environ.get("ASSETS_DIFFUSION_PYTHON", sys.executable))
    expected = os.environ.get("ASSETS_DIFFUSION_SHA256", "")
    ensure(
        root.is_absolute()
        and root.is_dir()
        and interpreter.is_absolute()
        and interpreter.is_file()
        and re.fullmatch(r"[a-f0-9]{64}", expected),
        "本地模型未配置，不能改投外部服务",
    )
    job = {
        "prompt": prompt,
        "seed": seed,
        "steps": steps,
        "directory": str(root),
        "modelHash": expected,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="assets-infer-") as tmp:
            env = {
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
                "HOME": tmp,
                "TMPDIR": tmp,
                "PATH": os.defpath,
                "OMP_NUM_THREADS": "2",
            }
            proc = subprocess.run(
                [str(interpreter), "-I", str(Path(__file__).resolve())],
                check=False,
                cwd=tmp,
                env=env,
                input=json.dumps(job).encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=300,
            )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("本地扩散模型超过 300 秒限制，已终止") from exc
    except OSError as exc:
        raise ValueError("本地推理环境不可用") from exc
    ensure(proc.returncode == 0, "本地推理失败，请检查模型版本、推理依赖和内容筛查")
    img = decode(proc.stdout, 512**2)
    ensure(img.size == (512, 512), "模型输出尺寸不符")
    return [png(img, "concept", modelHash=expected, seed=seed, steps=steps)]


if __name__ == "__main__":
    infer()
