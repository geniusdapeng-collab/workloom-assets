"""Explainable bilingual concepts and a small trainable text-to-image retrieval model."""

import hashlib
import re
import unicodedata

import numpy as np

from .documents import quantities
from .media import VERSION

# Vocabulary units are alternatives, not assertions about any particular place.
_TERMS = (
    "night 夜景 夜间 夜晚 夜色 华灯 灯火 晚上 nocturnal",
    "day 日景 日间 白天 白昼 daytime",
    "sunrise 日出 拂晓 清晨 朝阳 黎明 dawn",
    "sunset 黄昏 傍晚 日落 夕阳 晚霞 dusk",
    "bridge 桥梁 大桥 桥面",
    "panorama 全景 远景 大远景 广角 广景 wide",
    "detail 近景 特写 局部 细节 微距 macro",
    "aerial 鸟瞰 航拍 俯视 俯拍 无人机 drone",
    "empty 空镜 无人 无人物",
    "landmark 地标 城市名片 标志性建筑 天际线 skyline",
    "city 都市 城市 城区 urban",
    "river 江景 江面 河流 河面 溪流 江畔",
    "opposite 对岸 江对岸 隔江 河对岸",
    "mountain 山峰 山峦 山顶 山脉 主峰 登山 peak mountains",
    "lake 湖水 湖泊 湖面 湿地 湖畔 lakeside",
    "peakview 景区 名胜 景点 风景区",
    "village 乡村 田园 村庄 农村 村落 rural countryside",
    "harvest 丰收 秋收 采收 收获 收割",
    "planting 插秧 播种 播种期 种植",
    "rain 雨天 雨后 小雨 细雨 rainy",
    "fog 迷雾 雾景 浓雾 薄雾 mist",
    "festival 节庆 庆典 节日 庙会",
    "custom 民俗 习俗 人文 风土人情 传统文化",
    "craft 工艺 手工 手艺 技艺 匠人",
    "scifi 科幻 未来主义 未来感 星际 赛博 太空",
    "spacecraft 飞船 航天器 星舰 载具 spaceship",
    "station 空间站 基地 航天站",
    "portrait 人像 肖像 人物 角色 character",
    "smile 微笑 笑容 开心 happy",
    "clothes 衣着 服饰 穿搭 服装 outfit",
    "product 商品 产品 实物",
    "bottle 水瓶 水壶 手冲壶 茶壶 壶身 kettle",
    "packaging 包装 装帧 外包装 包装盒",
    "label 标签 铭牌 商标 贴纸",
    "front 正面 正视 正脸 主视图 frontal",
    "side 侧面 侧视 侧脸 profile",
    "back 背面 背部 背视 后视 rear",
    "photo 实景 实拍 原片 照片 photograph",
    "illustration 插画 绘画 手绘",
    "vertical 竖版 竖屏 竖幅",
    "horizontal 横版 横屏 横幅",
    "white 白色 象牙白 乳白 雪白 ivory",
    "black 黑色 墨黑",
    "red 红色 朱红 大红",
    "blue 蓝色 湛蓝 深蓝 浅蓝",
    "green 绿色 翠绿 青绿",
    "yellow 黄色 亮黄 金黄",
    "orange 橙色 橘色",
    "purple 紫色 紫罗兰",
    "warm 暖色 暖调 暖光",
    "cool 冷色 冷调 冷光",
    "bright 明亮 高调 高亮",
    "dark 暗调 昏暗 暗色 低调",
    "coffee 咖啡 咖啡馆 咖啡店 cafe",
)
_VOCABULARY = {entry.split()[0]: entry.split() for entry in _TERMS}
_SEPARATORS = re.compile(r"[a-z0-9][a-z0-9._-]*|[\u3400-\u9fff]+")


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def terms(text):
    """Combine product identifiers, Chinese bigrams, unit equivalents and aliases."""
    normalized = normalize(text)
    tokens, concepts = set(), set()
    pieces = _SEPARATORS.findall(normalized)
    for part in pieces:
        if part[0].isascii() or len(part) == 1:
            tokens.add(part)
        else:
            tokens.update(part[i : i + 2] for i in range(len(part) - 1))
    for key, words in _VOCABULARY.items():
        if any(token in tokens if token.isascii() else token in normalized for token in words):
            concepts.add(key)
    for value in quantities(normalized):
        concepts.add(f"{value['value']}:{value['unit']}")
    return tokens, concepts


def appearance(features, width, height):
    concepts = set()
    if height and width and height != width:
        concepts.add("vertical" if height > width else "horizontal")
    if not features.get("meanRGB"):
        return concepts
    red, green, blue = features["meanRGB"]
    if features["luma"] > 185:
        concepts.add("bright")
    elif features["luma"] < 70:
        concepts.add("dark")
    if max(red, green, blue) - min(red, green, blue) <= 20:
        if features["luma"] > 200:
            concepts.add("white")
        elif features["luma"] < 45:
            concepts.add("black")
    elif red == max(red, green, blue):
        concepts.add("warm")
        concepts.add(
            "purple"
            if blue > red * 0.72 and blue > green
            else "yellow"
            if green > red * 0.82
            else "orange"
            if green > red * 0.45
            else "red"
        )
    else:
        concepts.update(("cool", "blue" if blue > green else "green"))
    return concepts


def _embedding(text):
    tokens, concepts = terms(text)
    v = np.zeros(512, np.float32)
    for term, weight in [(token, 1) for token in tokens] + [(":" + x, 3) for x in concepts]:
        code = int.from_bytes(hashlib.sha256(term.encode()).digest()[:4], "big")
        v[code % len(v)] += weight if code >> 31 else -weight
    return v / max(float(np.linalg.norm(v)), 1)


class DomainModel:
    """Ridge regression from sparse language to the shared visual feature space."""

    def __init__(self, weights):
        if (
            weights.shape != (512, 284)
            or not np.isfinite(weights).all()
            or np.max(np.abs(weights)) > 1000
        ):
            raise ValueError("invalid model")
        self.weights = weights.astype("<f4")
        self.version = hashlib.sha256(VERSION.encode() + self.weights.tobytes()).hexdigest()

    @classmethod
    def train(cls, samples: list[tuple[str, dict]]):
        if not 2 <= len(samples) <= 4096:
            raise ValueError("provide between 2 and 4096 labeled images")
        if not all(text.strip() and f["version"] == VERSION for text, f in samples):
            raise ValueError("empty labels or inconsistent visual encoders")
        x = np.stack([_embedding(label) for label, _ in samples])
        y = np.asarray([f["vector"] for _, f in samples], np.float32)
        if len(samples) < 512:
            weights = x.T @ np.linalg.solve(x @ x.T + 0.1 * np.eye(len(x)), y)
        else:
            weights = np.linalg.solve(x.T @ x + 0.1 * np.eye(512), x.T @ y)
        return cls(weights)

    def encode(self, text):
        vector = _embedding(text) @ self.weights
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm > 0.05 else None

    def save(self, stream):
        """Fixed-size numeric weights. No pickle or executable model metadata."""
        stream.write(self.weights.tobytes())

    @classmethod
    def load(cls, stream, sha256):
        raw = stream.read(512 * 284 * 4 + 1)
        model = cls(np.frombuffer(raw, "<f4").reshape((512, 284)))
        if model.version != sha256:
            raise ValueError("model digest mismatch")
        return model
