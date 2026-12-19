from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("SPRITEFLOW_DATA_DIR", str(BASE_DIR / "workspace_data")))
PROJECTS_DIR = DATA_DIR / "projects"
EXPORTS_DIR = DATA_DIR / "exports"
SETTINGS_FILE = DATA_DIR / "settings.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
EXPORTS_DIR.mkdir(parents=True, exist_ok=True)

BACKDROP_PRESETS = {
    "green": {"name": "绿幕 (推荐)", "hex": "#00FF00", "prompt_desc": "solid uniform flat bright chroma-key green (#00FF00) background"},
    "magenta": {"name": "品红幕 (绿色角色用)", "hex": "#FF00FF", "prompt_desc": "solid uniform flat bright chroma-key magenta (#FF00FF) background"},
    "blue": {"name": "蓝幕", "hex": "#0047FF", "prompt_desc": "solid uniform flat bright chroma-key blue (#0047FF) background"},
    "white": {"name": "纯白底", "hex": "#FFFFFF", "prompt_desc": "solid uniform pure white (#FFFFFF) background"},
    "black": {"name": "纯黑底 (VFX 特效发光用)", "hex": "#000000", "prompt_desc": "solid uniform pure pitch black (#000000) background"},
}

ACTION_PRESETS = {
    "idle": {
        "label": "待机 (Idle)",
        "loop": True,
        "default_fps": 8,
        "en": "subtle breathing idle stance, gentle chest rise and fall, slight cloth or hair sway, feet planted firmly on the ground",
    },
    "walk": {
        "label": "行走 (Walk)",
        "loop": True,
        "default_fps": 10,
        "en": "smooth looping 2D side-view walking cycle in place or steady stride, natural arm swing and leg step rhythm, consistent footstep cadence",
    },
    "paper_walk": {
        "label": "纸片人摇摆走路 (饥荒风 · 正面推荐)",
        "loop": True,
        "default_fps": 8,
        "en": "playful Don't Starve style 2D paper-cutout front-facing walk cycle facing straight toward the camera, flat paper standee look with rhythmic left-right waddle tilt, bouncy vertical hop, and alternating short footsteps in place, snappy limited-frame cartoon motion, not overly realistic",
    },
    "run": {
        "label": "奔跑 (Run)",
        "loop": True,
        "default_fps": 12,
        "en": "energetic looping 2D game running cycle, forward lean, rhythmic arm pump and rapid leg stride",
    },
    "jump": {
        "label": "跳跃 (Jump)",
        "loop": False,
        "default_fps": 12,
        "en": "anticipation crouch, spring upward into an airborne jump pose with arms raised, then descend cleanly to land back in standing pose",
    },
    "attack": {
        "label": "攻击 (Attack)",
        "loop": False,
        "default_fps": 14,
        "en": "crisp wind-up preparation, fast expressive strike/slash follow-through, and clean recovery back toward combat stance",
    },
    "hit": {
        "label": "受击 (Hit)",
        "loop": False,
        "default_fps": 12,
        "en": "brief recoil backward from impact, slight flinch expression, quick recovery back to balanced stance",
    },
    "vfx_fire_burst": {
        "label": "特效 · 酒精爆燃蘑菇云 (VFX)",
        "loop": False,
        "default_fps": 14,
        "is_vfx": True,
        "en": "fiery amber-orange alcoholic explosion mushroom cloud bursting outward from center then dissipating cleanly",
    },
    "vfx_ice_shatter": {
        "label": "特效 · 冰霜碎冰炸裂 (VFX)",
        "loop": False,
        "default_fps": 14,
        "is_vfx": True,
        "en": "translucent mint-cyan ice crystal bursting into sharp flying shards outward from center then fading out",
    },
    "vfx_poison_bubble": {
        "label": "特效 · 发酵毒烟气泡 (VFX)",
        "loop": True,
        "default_fps": 10,
        "is_vfx": True,
        "en": "emerald green toxic fermentation bubbles rising and popping in a loop with paper-cutout cartoon smoke puffs",
    },
    "vfx_steam": {
        "label": "特效 · 高温蒸汽团 (VFX)",
        "loop": False,
        "default_fps": 12,
        "is_vfx": True,
        "en": "bright stylized hot steam puff expanding rapidly outward and dissolving cleanly",
    },
}

DEFAULT_AI_MODEL = "isnet-anime"
AVAILABLE_AI_MODELS = ["isnet-anime", "u2net", "u2net_human_seg"]
GEMINI_IMAGE_MODELS = ["gemini-2.5-flash-image", "gemini-3-pro-image-preview"]

ART_STYLE_PRESETS = {
    "anime_cel": {
        "label": "日系赛璐璐 / 动漫手绘",
        "en": "2D anime cel-shaded game character art, clean crisp dark outlines, vibrant flat shading",
    },
    "hand_painted": {
        "label": "2D 厚涂插画风",
        "en": "2D hand-painted stylized game character illustration, crisp silhouette, clean edges",
    },
    "chibi_2d": {
        "label": "Q 版二头身萌系",
        "en": "cute 2D chibi game character sprite, 2.5-head proportions, clean bold outlines",
    },
    "dark_fantasy": {
        "label": "暗黑哥特 / 银河城风",
        "en": "2D dark fantasy metroidvania character art, sharp ink outlines, high-contrast silhouette",
    },
    "dont_starve_paper": {
        "label": "《饥荒》手绘纸片 / 墨线剪纸风",
        "en": "2D Don't Starve inspired gothic hand-drawn paper-cutout character art, bold sketchy ink outlines, flat paper standee look, muted earthy tones with subtle crosshatch shading",
    },
    "brewland_paper": {
        "label": "《酒的世界》暖色纸片墨线风",
        "en": "2D Don't Starve inspired warm hand-drawn paper-cutout game art, bold uniform dark brown ink outlines (#3A2A1E), warm amber and malt gold palette, flat paper standee look, 40-degree top-down readability",
    },
    "lost_castle_lamb": {
        "label": "《失落城堡2 × 咩咩启示录》暗黑萌系粗墨线风",
        "en": "Cult of the Lamb x Lost Castle 2 inspired 2.5D dark-cute fantasy game art, bold expressive thick dark ink outlines (#1A1214), adorable-creepy 2-head chibi proportions with expressive eyes, rich painterly medieval wood and iron shading, flat paper-standee silhouette readability with dramatic warm rim light",
    },
}

CAMERA_VIEW_PRESETS = {
    "front_facing": {
        "label": "正对屏幕 · 纸片人正面 (饥荒/2.5D 推荐)",
        "en": "full-body 2D front-facing view looking directly straight toward the camera like a flat paper standee",
    },
    "back_facing": {
        "label": "正背面 · 纸片人背面 (Back / Up · 三视图)",
        "en": "full-body 2D back-facing rear view looking away from the camera like a flat paper standee",
    },
    "side_right": {
        "label": "横版侧面 · 朝右 (平台/动作推荐)",
        "en": "full-body 2D orthographic side-profile view facing right",
    },
    "side_left": {
        "label": "横版侧面 · 朝左",
        "en": "full-body 2D orthographic side-profile view facing left",
    },
    "isometric": {
        "label": "45° 斜视角 (2.5D)",
        "en": "full-body 2D three-quarter isometric RPG game character view facing front-right",
    },
    "top_down": {
        "label": "俯视角 (Top-Down)",
        "en": "full-body 2D top-down RPG game character view",
    },
}
