# SpriteFlow Studio · 2D 游戏动作素材 & 2D 骨骼绑定工作台

面向 **Godot 4 / Unity / Unreal Engine** 的本地 2D 游戏资产工作台，提供两条完整管线：
- **帧动画管线**：单张静态立绘 → Google Flow / Veo 绿幕视频 → 无独显 CPU 混合 AI 抠图 → 选帧与遮罩精修 → 导出 Godot `.tres` / 精灵图集 / MultiMesh / 序列帧
- **2D 骨骼管线（Tab 6）**：单图自动软蒙皮网格（`Polygon2D` + `Skeleton2D`）与 Google 拆件平铺切片（`Skeleton2D` + `Sprite2D`）双模式，内置实时 FK/LBS 动画试播（待机 / 行走 / 攻击）、方案存档管理并直接导出 Godot 4 `.tscn` 场景（含 `AnimationPlayer` 与挂点）

---

## 快速安装与启动

1. 首次使用创建虚拟环境并安装依赖（Windows PowerShell）：
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
2. 双击根目录下的 [run.bat](run.bat)，或在终端运行：
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8865
   ```
3. 浏览器访问：`http://127.0.0.1:8865`
4. 运行单元测试：
   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

---

## 功能模块一览（Tab 1 ~ Tab 7）

### 1. 立绘预处理 & Flow 提示词
- 生成规范立绘 / 关键帧 / 拆件表 / 场景概念图提示词（内置《失落城堡2 × 咩咩启示录》、手绘纸片、动漫赛璐璐等多种画风预设）。
- 自动提取主体并对齐到 `1024×1024` 绿幕（`#00FF00`）或品红幕（`#FF00FF`）画布，默认保留上方 2/3 空间防止跳跃与挥砍出画。
- 配合 Google Flow 网页端 **Frames to Video** 时，循环动作支持同时锁定首尾帧，或通过右上角设置对接预留 API。

### 2. 视频导入 & 绿幕 / 特效抠图（CPU 优化）
- 支持指定抽帧率、最大帧数、时间段裁剪与**自动首尾循环采样 (`auto_loop`)**。
- 提供 4 种抠图模式：
  - **AI (`isnet-anime` / `u2net`) + 绿幕联合 (`hybrid`，推荐)**：结合分割模型与色键抠净腿间/臂下残留，并自动去绿溢（Despill）。
  - **纯绿幕色键 (`chroma`)**：纯 OpenCV 毫秒级出图，适合快速微调灵敏度与羽化。
  - **纯 AI (`ai_only`)**：适合非纯色背景或角色本身含大量幕布色的素材。
  - **特效黑底提 Alpha (`vfx_luma`)**：用于火焰、毒烟、蒸汽等半透明发光特效，保留平滑渐隐边缘。
- *提示：首次使用 `isnet-anime` 等 AI 模型时，`rembg` 会自动下载约 176MB ONNX 权重到本地缓存。*

### 3. 选帧 · 遮罩精修 · 键盘试玩
- 剔除废帧或重复帧，支持对单帧使用橡皮擦 / 恢复笔直接编辑 Alpha 遮罩（保留原始 RGB 像素，不破坏原画）。
- 内置实时键盘试玩区（`A`/`D` 移动并翻转、`Space` 跳跃、`J` 攻击），检验待机/行走/跳跃/攻击切换与落地对齐效果。

### 4. 导出 & MultiMesh 合图
- 支持 **`bottom_center` 脚底居中对齐**，消除游戏内角色“滑步”。
- 支持单动作导出或全动作 MultiMesh 合并图集导出，生成：
  - `frames/*.png` 独立透明序列帧
  - `*_spritesheet.png` 精灵图集
  - `*.tres` **Godot 4 `SpriteFrames`**（含 `AtlasTexture` 切片与动画配置）
  - `metadata.json`（兼容 Godot / Unity `Multiple` 切片坐标 / Unreal Paper2D 参数）
- 支持**直写本地 Godot 工程**，一键同步到指定 `res://` 目录。

### 5. 立牌 / 图标批处理
- 批量导入静态图片，统一执行抠图、尺寸归一化（如 `128×128`）、安全边距与统一描边处理，直接打包导出或同步 Godot。

### 6. 2D 拆件骨骼绑定 & Godot 4 导出（双模式）
同时提供**单图软蒙皮网格**与**刚体分层拆件**两套工作流，支持一键切换对比与导出 Godot 4 `.tscn`：

- **模式 A：单图软蒙皮网格（`Polygon2D` + `Skeleton2D`）**
  - 无需预先切碎立绘：自动提取角色轮廓并执行 **Delaunay 三角剖分**，按多边形拓扑通过 **测地线最短路径（Geodesic Dijkstra）** 计算骨骼权重（防止左右腿、垂袖之间误串扰）。
  - 画布支持实时线性混合蒙皮（LBS）变形、网格线框显示、选中骨骼权重热力图、`Shift+拖拽` 调整关节点位置及一键重算权重。
  - 直接导出带 `Polygon2D`、`Skeleton2D`、`Bone2D` 与 `weights` 的 Godot 4 `.tscn` 场景。

- **模式 B：刚体拆件骨骼（`Skeleton2D` + `Sprite2D`）**
  - **一键生成 Google 拆件平铺图提示词**：支持 6 件 / 9 件 / 11 件骨骼规格（可选参考图直拆风与独立武器），解决单图挥砍手臂粘连躯干的问题。
  - **连通域严格隔离切片**：支持按平铺图连通域切片（像素级归属隔离，互不串像素）及整图分件，自动识别部件角色与 `_lower -> _upper` 父子链，支持**自动拼装站姿**。
  - **精细调校工具**：画布支持 `Shift+拖拽` 调 Pivot（不漂移）、单独部件实时测试旋转、**静止基准角 (`rest_rot_deg` / `设为基准角`)** 矫正带倾斜角度的原画肢体、单部件遮罩笔刷精修与拆开预览。

- **装配方案存档 & 防误触保护**
  - 支持对当前 2D 骨骼绑定创建多份**命名方案存档**（`另存新方案` / `加载方案` / `覆盖更新` / `删除`），重新切片时自动保留既有存档；重置排布与重新切片前自动弹出二次确认。

- **实时动画试播 & Godot 4 `.tscn` 动画库导出**
  - 画布支持 **姿态编辑** 与 **`idle`（呼吸待机）**、**`walk`（对称四相位步态 + 双肘滞后摆臂）**、**`attack`（7 帧过顶下劈 + 双肘鞭甩弹性 + 双腿贴地弓步，支持左/右朝向自动切换）** 实时试播。
  - 导出时自动按脚底中点归一化场景原点 `(0, 0)`，生成带 `AnimationPlayer` + `AnimationLibrary`（`RESET` / `idle` / `walk` / `attack`）与 `weapon_slot` / `flask_slot` 挂点（`Marker2D`）的完整 Godot 4 `.tscn`。

### 7. 游戏槽位筛选 & 一键导入
- 可连接本地 Godot 4 工程目录，联动项目资产槽位与 `asset_overrides.json`，按分类筛选待替换槽位，从工作台立绘或批处理产物一键导入替换并实时预览效果。

---

## 预留 API 接口说明

点击页面右上角 **⚙ API / 引擎设置**，按需启用自动化视频/图像生成：
- **`gemini_veo` / Gemini Image**：填入 Google Gemini API Key，即可在第 1 步直接调用官方接口生成立绘或 Veo 视频并自动进入拆帧抠图。
- **`custom_http`**：可配置本地 ComfyUI 桥接服务或透传隧道地址，用于自定义生视频服务接入。
