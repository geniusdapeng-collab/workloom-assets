"""In-process deterministic media tools. Identity, grants and scheduling live upstream."""

import json
import os
from copy import deepcopy

from .common import digest, ensure
from .continuity import check_continuity as check_continuity
from .render import render


def catalog() -> dict:
    def item(title, description, example, min_inputs=0, max_inputs=0):
        return {
            "title": title,
            "description": description,
            "example": example,
            "minInputs": min_inputs,
            "maxInputs": max_inputs,
        }

    return {
        "scene": item(
            "空间多机位",
            "同一三维场景的昼夜与机位。主题可选 sci-fi、rural、mountain、city、festival。",
            {
                "theme": "sci-fi",
                "seed": 7,
                "views": ["three-quarter", "reverse"],
                "times": ["day", "night"],
            },
        ),
        "character": item(
            "角色定妆",
            "原创角色的视角、表情与动作。透明底可设 transparent 为 true。",
            {
                "outfit": "#2667aa",
                "seed": 7,
                "views": ["front", "three-quarter", "side", "back"],
                "expressions": ["smile"],
                "poses": ["stand"],
            },
        ),
        "pose": item(
            "交互角色",
            "调节手臂、口型、表情与水平转角，输出关键姿态。",
            {
                "expression": "smile",
                "leftArm": 135,
                "rightArm": 18,
                "mouth": 0.3,
                "yaw": 0,
                "outfit": "#2667aa",
            },
        ),
        "turntable": item(
            "转台序列",
            "固定几何和曝光，按等角度环绕原创模型。可选 kettle、station、character。",
            {"model": "kettle", "frames": 12, "outfit": "#387a82"},
        ),
        "model3d": item(
            "导出三维模型",
            "与转台同源的模型，含顶点颜色、法线和锚点。",
            {"model": "station", "theme": "rural", "seed": 7},
        ),
        "derive": item(
            "保护区加工",
            "裁切、细节、标注、比例、透明底或白底。坐标为归一化的左、上、宽、高。",
            {"mode": "crop", "box": [0.1, 0.1, 0.8, 0.8], "protect": [[0.4, 0.4, 0.2, 0.2]]},
            1,
            1,
        ),
        "composite": item(
            "分层合成",
            "先选底片，再选前景。每个前景按底片宽度设置缩放。可锁定底片或单层。",
            {"layers": [{"x": 0.25, "y": 0.1, "scale": 0.4}], "protect": []},
            2,
            6,
        ),
        "inspect": item(
            "套图质检",
            "对照视角、近重复、清晰度与机位变化。返回拼版图和逐项数据。",
            {"views": ["front", "side"], "requiredViews": ["front", "side"]},
            1,
            24,
        ),
        "motion": item(
            "动作轨迹",
            "按时间顺序选择等尺寸连续帧，跟踪第一帧中归一化标记点。",
            {"markers": [[0.3, 0.4], [0.6, 0.4]], "fps": 24},
            2,
            48,
        ),
        "retarget": item(
            "动作重放",
            "使用连续帧或一张轨迹图。依次绑定角色自身左肩、肘、腕和右肩、肘、腕。",
            {
                "markers": [
                    [0.66, 0.38],
                    [0.73, 0.55],
                    [0.75, 0.68],
                    [0.34, 0.38],
                    [0.27, 0.55],
                    [0.25, 0.68],
                ],
                "fps": 24,
                "outfit": "#2667aa",
                "transparent": True,
            },
            1,
            24,
        ),
        "sound": item(
            "声音制作",
            "选一条或两条 16 位 PCM WAV。均衡、动态压缩、混音、淡入淡出和峰值保护。",
            {"gainDb": 0, "fadeMs": 80, "lowDb": -2, "highDb": 1, "thresholdDb": -12, "ratio": 2},
            1,
            2,
        ),
        "diffusion": dict(
            item(
                "本地扩散模型",
                "仅使用运维配置的本机离线模型，未配置时拒绝执行。",
                {"prompt": "An alpine observatory above terraces at dawn", "seed": 7},
            ),
            configured=bool(
                os.environ.get("ASSETS_DIFFUSION_DIR") and os.environ.get("ASSETS_DIFFUSION_SHA256")
            ),
        ),
    }


def run(operation: str, params: dict, inputs: list[bytes]) -> list[dict]:
    """No filesystem paths or callback URLs are accepted from the caller."""
    spec = catalog().get(operation) if type(operation) is str else None
    ensure(spec and type(params) is dict, "工序或参数无效")
    ensure(
        type(inputs) is list and spec["minInputs"] <= len(inputs) <= spec["maxInputs"],
        "工序输入数量与要求不符",
    )
    ensure(
        all(type(v) is bytes and 0 < len(v) <= 32 * 1024 * 1024 for v in inputs)
        and sum(map(len, inputs)) <= 64 * 1024 * 1024,
        "请拆分过大的输入批次",
    )
    try:
        recipe = json.dumps([operation, params], sort_keys=True, allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("工序参数必须可序列化") from exc
    ensure(len(recipe) <= 65536, "单个工序的配方过长")
    if operation == "diffusion":
        from .diffusion import generate

        output = generate(params)
    elif operation == "sound":
        from .audio import mix

        output = mix(params, inputs)
    elif operation in {"motion", "derive", "composite", "inspect", "retarget"}:
        from .imaging import process

        output = process(operation, params, inputs)
    else:
        output = render(operation, params)
    hashes = [digest(data) for data in inputs]
    for ordinal, obj in enumerate(output):
        # Each output must have its own camera/anchor snapshot before a reviewer edits it.
        obj["meta"] = deepcopy(obj["meta"])
        obj["meta"].update(
            engine="workloom.studio/1",
            operation=operation,
            recipeHash=digest(recipe),
            inputHashes=hashes.copy(),
            ordinal=ordinal,
        )
    return output
