# SpriteFlow Studio · 2D 游戏动作素材本地工作台

面向 **Godot / Unity / Unreal Engine** 的个人自用 2D 角色动作工作台：
**单张静态立绘 → Google Flow 绿幕视频（或预留 Veo API）→ 无独显 CPU 混合 AI 抠图 → 选帧与遮罩精修 → 导出 `.tres` / 精灵图集 / 序列帧**。

---

## 快速启动

1. 双击根目录下的 [run.bat](run.bat)（或在终端运行）：
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8865
   ```
2. 浏览器访问：`http://127.0.0.1:8865`

---

## 推荐工作流（路线 B：配合 Google Flow 网页端，零额外 API 费用）

### 1. 立绘预处理 & 生成 Flow 提示词
- 上传角色静态立绘，工具会自动提取主体并等比缩小（最长边 ≤ 512px），居中偏下摆放在 `1024×1024` 绿幕（`#00FF00`）画布上，**上方默认保留 2/3 空间**，防止跳跃或挥砍动作出画。
- 如果角色本身带大量绿色（如绿衣、绿发），可将幕布切换为 **品红幕 (`#FF00FF`)**。
- 选择动作预设（Idle / Walk / Run / Jump / Attack / Hit），一键复制英文提示词。
- 打开 **Google Flow** 选择 **Frames to Video（帧生视频）**：
  - 首帧上传下载好的预处理绿幕图；
  - 做 **待机 / 行走 / 奔跑** 等循环动作时，**强烈建议把同一张预处理图也设为尾帧**，首尾天然闭合。

### 2. 视频导入 & 绿幕 AI 抠图（无独显 CPU 优化）
- 将 Flow 下载的 `.mp4` 拖入「2. 视频导入 & 绿幕 AI 抠图」，设定动作名（如 `idle`、`walk`、`jump`）与抽帧参数（建议 `12 FPS`、最大 `16~24` 帧）。
- 提供 3 种抠图引擎：
  - **AI (`isnet-anime`) + 绿幕联合（推荐）**：结合动漫分割模型与绿幕色键，连双腿之间、武器缝隙里兜住的绿幕也能挖干净，并自动对边缘做去绿溢（Despill）。
  - **纯绿幕色键（零下载 · CPU 秒出）**：不依赖 AI 权重，纯 OpenCV 毫秒级出图，适合实时微调灵敏度与羽化参数。
  - **纯 AI (`isnet-anime`)**：适合非纯色背景视频或全身大面积绿色的角色。
- **注意**：首次使用 `isnet-anime` 时，`rembg` 会自动下载约 176MB 的 ONNX 模型到本地缓存（仅首次需要）。

### 3. 选帧 · 遮罩精修 · 键盘试玩
- 点击帧缩略图可剔除坏帧或重复尾帧；点击「修遮罩」可使用橡皮擦/恢复笔直接涂改 Alpha 遮罩（**保留原始 RGB 像素，不会破坏原画色彩**）。
- 开启右侧**键盘试玩区**（`A/D` 移动并水平翻转、`Space` 跳跃、`J` 攻击），直接检验待机/行走/跳跃/攻击切换手感。

### 4. 导出 Godot / Unity / UE 资产包
- 推荐开启 **脚底居中对齐 (`bottom_center`)**，避免 AI 生成轻微位移导致游戏里“滑步”。
- 导出的 `.zip` 包含：
  - `frames/<action>_000.png ...`：独立透明 PNG 序列帧。
  - `<action>_spritesheet.png`：统一网格精灵图集。
  - `<action>.tres`：**Godot 4 `SpriteFrames` 资源**（内含 `AtlasTexture` 切片）。
  - `metadata.json`：含 Godot / **Unity (`Multiple` 切片坐标与左下角 Pivot)** / **Unreal Paper2D** 参数。

#### Godot 4 快速导入
1. 将 `<action>_spritesheet.png` 与 `<action>.tres` 复制到 Godot 项目的 `res://assets/sprites/` 目录（可在导出面板修改路径前缀）。
2. 在场景中添加 `AnimatedSprite2D` 节点，将 `<action>.tres` 拖入右侧 `Sprite Frames` 属性即可播放。
3. 如使用脚底对齐，建议将 `AnimatedSprite2D.offset.y` 设为导出提示中的 `-cell_height / 2`。

---

## 预留 API 接口说明

点击右上角 **⚙ API / 引擎设置**，可随时开启全自动生视频：
- **`gemini_veo`**：填入 Google Gemini API Key 后，可在工作台第 1 步直接调用官方 Veo 图生视频接口（支持首尾帧锁定）并自动进入拆帧抠图。
- **`custom_http`**：可填写本地 ComfyUI 桥接服务或 Google Colab `ngrok` 隧道地址（接收 `{prompt, start_image_b64, end_image_b64}` POST 请求并返回 `.mp4`）。

---

## 后续扩展方向（二期 2D 骨骼）
- 后续可在现有工程基础上增加 `DWPose` 关节点提取模块，把 Flow 视频同时转为 2D 骨骼动画数据，或对接单图三角网格蒙皮与图层拆分，直接导出 Godot `Skeleton2D` 数据。
