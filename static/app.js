(() => {
  const state = {
    bootstrap: null,
    projects: [],
    currentProject: null,
    currentAction: "idle",
    activeTab: "step1",
    featurePalette: { open: false, matches: [], selected: 0, previousFocus: null },
    frameImages: new Map(), // key: "projectId:action:idx" -> HTMLImageElement
    playing: true,
    playFrameCursor: 0,
    lastTick: 0,
    playtest: {
      enabled: false,
      x: 210,
      y: 300,
      vy: 0,
      facing: 1,
      keys: new Set(),
      attacking: false,
      attackTimer: 0,
      activeAction: "idle",
    },
    maskEditor: {
      open: false,
      actionName: null,
      seqIdx: null,
      srcImg: null,
      maskCanvas: null, // offscreen grayscale mask
      brushMode: "erase",
      drawing: false,
    },
    rigEditor: {
      selectedId: null,
      selectedKind: "part", // "part" | "bone" | "slot"
      dragging: false,
      dragMode: "pos", // "pos" | "pivot" | "tip" | "joint_only" | "slot" | "pan"
      dragViewport: null,
      movedMeshBone: false,
      lastX: 0,
      lastY: 0,
      zoom: 1.0,
      panX: 0,
      panY: 0,
      partImgs: new Map(),
      meshImg: null,
      meshImgKey: "",
      animMode: "pose",
      animPlaying: true,
      animTime: 0,
      lastFrameTs: 0,
      animSpeed: 1.0,
      testRotations: {},
      selectedPresetId: "",
      flipPreview: false,
      showGhost: true,
      buildImgs: new Map(),
      playtest: {
        enabled: false,
        x: 0,
        y: 0,
        keys: new Set(),
        attackTimer: 0,
        attackKind: "attack",
      },
      maskEdit: {
        open: false,
        partId: null,
        srcImg: null,
        maskCanvas: null,
        brushMode: "erase",
        drawing: false,
        undoStack: [],
      },
    },
    gameAssets: {
      loaded: false,
      projectDir: "",
      categories: [],
      slots: [],
      overrides: {},
      activeCategory: "all",
      search: "",
      selectedSlotId: null,
      previewResPath: "",
      bgMode: "dark",
      zoom: 1.0,
    },
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  }

  function toast(msg, isErr = false) {
    const el = $("toast");
    el.textContent = msg;
    el.style.borderColor = isErr ? "#f87171" : "#4cc2ff";
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 3400);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text }; }
    if (!res.ok) {
      throw new Error(data.detail || `请求失败 (${res.status})`);
    }
    return data;
  }

  function fileUrl(projectId, relPath) {
    return `/api/projects/${encodeURIComponent(projectId)}/files/${relPath}?t=${Date.now()}`;
  }

  const TAB_META = {
    step1: {
      stepLabel: "01 / 04 · 序列帧主流程",
      short: "立绘与提示词",
      title: "立绘准备与提示词",
      desc: "先生成或上传角色立绘，完成留白预处理，再复制提示词到 Google Flow 生成动作视频。",
      nextLabel: "下一步：导入视频并抠图 →",
      next: { tab: "step2" },
    },
    step2: {
      stepLabel: "02 / 04 · 序列帧主流程",
      short: "视频抠图拆帧",
      title: "导入视频并拆帧抠图",
      desc: "上传 Flow / Veo 视频，选择抠图模式与抽帧方式；处理完成后，预览帧会自动同步到下一步。",
      nextLabel: "下一步：选帧与精修 →",
      next: { tab: "step3" },
    },
    step3: {
      stepLabel: "03 / 04 · 序列帧主流程",
      short: "选帧与试玩",
      title: "筛选序列帧、精修遮罩与试玩",
      desc: "留下最干净的循环帧；点帧卡片上的「修遮罩」擦边，在右侧直接看动画并测试待机、移动、跳跃、攻击。",
      nextLabel: "下一步：导出动作素材 →",
      next: { tab: "step4" },
    },
    step4: {
      stepLabel: "04 / 04 · 序列帧主流程",
      short: "动作导出",
      title: "导出动作资产包",
      desc: "导出 PNG 序列帧、精灵图集、Godot SpriteFrames 和 MultiMesh 元数据，或继续用骨骼绑定驱动动作。",
      nextLabel: "可选：继续 2D 骨骼绑定 →",
      next: { tab: "step6" },
    },
    step5: {
      stepLabel: "素材工具 · 独立功能",
      short: "图标批处理",
      title: "立牌与图标批量处理",
      desc: "批量导入静态图片，统一去背、规格、描边与内边距；不需要先制作序列帧。",
      nextLabel: "返回序列帧主流程 →",
      next: { tab: "step1" },
    },
    step6: {
      stepLabel: "骨骼与发布 · 独立工作流",
      short: "2D 骨骼绑定",
      title: "2D 拆件骨骼绑定",
      desc: "按 1 准备素材 → 2 拼装与试玩 → 3 调整部件层级、权重与方案 → 导出 Godot 4 场景。",
      nextLabel: "跳到保存与导出设置 ↓",
      next: { scroll: "#rigExportPanel" },
    },
    step7: {
      stepLabel: "骨骼与发布 · 游戏接入",
      short: "游戏槽位导入",
      title: "筛选游戏槽位并一键替换",
      desc: "连接本地 Godot 4 工程，按分类筛选槽位，对比候选版本后把工作台资产直接导入并启用。",
      nextLabel: "返回动作导出 →",
      next: { tab: "step4" },
    },
  };

  const FEATURES = [
    { label: "立绘预处理（绿幕留白）", desc: "上传立绘、去背并生成 1024×1024 防出画参考图", tab: "step1", target: "#preprocessCard", keywords: "上传 原图 预处理 绿幕 留白 画布 去背" },
    { label: "Banana 3 角色立绘出图", desc: "生成基准立绘、动作关键帧或拆件平铺图提示词", tab: "step1", target: "#charPromptCard", keywords: "Banana Flow 提示词 生图 立绘 出图 Gemini" },
    { label: "Google Flow 动作提示词", desc: "按动作、循环模式和幕布颜色生成英文视频提示词", tab: "step1", target: "#flowPromptCard", keywords: "Flow Veo 动作 待机 行走 攻击 提示词" },
    { label: "API 出图 / 视频生成", desc: "进入预留的 Gemini 图像与 Veo 视频调用区", tab: "step1", target: "#flowPromptCard", keywords: "API Gemini Veo 自动生成 视频" },
    { label: "导入视频并抠图拆帧", desc: "上传 MP4、选择 AI / 绿幕模式、抽帧与时间段裁剪", tab: "step2", target: "#videoImportCard", keywords: "视频 导入 拆帧 抠图 绿幕 特效 ai_only vfx" },
    { label: "用新参数重新抠当前视频", desc: "调整灵敏度、羽化、去绿溢或抽帧方式后重跑", tab: "step2", target: "#btnRematte", fallback: "#videoImportCard", keywords: "重新抠图 参数 灵敏度 羽化 保留视频" },
    { label: "当前视频与抠图速览", desc: "查看当前导入视频和最近一次拆出的帧", tab: "step2", target: "#videoPreviewCard", keywords: "视频预览 帧 缩略图" },
    { label: "选帧 / 全选 / 隔帧抽选 / 去重尾帧", desc: "管理当前动作的序列帧，剔除废帧后保存选择", tab: "step3", target: "#frameSelectCard", keywords: "序列帧 筛选 抽帧 删除 尾帧 选择" },
    { label: "遮罩画笔精修", desc: "在帧卡片点「修遮罩」，擦除或恢复单帧透明遮罩", tab: "step3", target: "#frameSelectCard", keywords: "遮罩 修边 橡皮擦 恢复 画笔 透明" },
    { label: "键盘试玩与动作绑定", desc: "A/D 移动、Space 跳跃、J 攻击，并绑定待机 / 行走动作", tab: "step3", target: "#previewPlaytestCard", keywords: "试玩 键盘 操作 跳跃 攻击 绑定 FPS 洋葱皮" },
    { label: "导出单动作 ZIP", desc: "设置导出帧率、四周留白、列数和资源路径", tab: "step4", target: "#exportCard", keywords: "导出 zip tres Godot Unity UE SpriteFrames" },
    { label: "MultiMesh 全动作合图", desc: "把整角色多个动作合并导出图集与元数据", tab: "step4", target: "#btnExportAllBundle", fallback: "#exportCard", keywords: "MultiMesh 合图 多动作 图集 批量 导出" },
    { label: "导出结果与引擎接入信息", desc: "查看导出规格、下载链接和引擎接入说明", tab: "step4", target: "#exportResultCard", keywords: "导出 结果 下载 接入 路径" },
    { label: "批量立牌 / 图标去背", desc: "多图批量去背、描边、尺寸归一与 ZIP 打包", tab: "step5", target: "#batchCard", keywords: "图标 立牌 批量 去背 描边 128 256 512" },
    { label: "生成拆件平铺图提示词", desc: "让 Flow / Gemini 把角色拆成可绑定的部件平铺图", tab: "step6", target: "#rigPromptCard", keywords: "拆件 平铺图 提示词 方案一 Google 换装" },
    { label: "上传拆件图 / 用当前立绘生成", desc: "准备骨骼素材：平铺切片或单图软蒙皮网格", tab: "step6", target: "#rigImportCard", keywords: "骨骼 生成 上传 导入 立绘 切片 网格 三视图" },
    { label: "软蒙皮 / 刚体拆件模式切换", desc: "在软蒙皮网格与换装纸片两种绑定方式间切换", tab: "step6", target: "#rigModeSection", keywords: "骨骼 模式 软蒙皮 刚体 换装 纸片 Polygon2D" },
    { label: "自动拼装站姿 / 套用层级", desc: "刚体拆件模式下自动摆正部件并套用侧面或正面父子层级", tab: "step6", target: "#btnRigAutoAssemble", fallback: "#rigPartsPanel", keywords: "骨骼 自动 拼装 站姿 层级 刚体" },
    { label: "添加骨骼 / 重算网格权重", desc: "软蒙皮模式下添加或删除骨骼，并用测地线重算权重", tab: "step6", target: "#rigPartsPanel", keywords: "骨骼 添加 删除 权重 蒙皮 测地线 重算" },
    { label: "部件遮罩精修（骨骼）", desc: "选中部件后点「修遮罩」，擦掉多余边缘并保存", tab: "step6", target: "#rigPartsPanel", keywords: "骨骼 部件 遮罩 擦除 恢复 修边" },
    { label: "保存 / 加载绑定方案", desc: "管理命名方案、朝向、绑定模式和覆盖更新", tab: "step6", target: "#rigModeSection", keywords: "骨骼 方案 预设 保存 加载 覆盖 删除" },
    { label: "换装皮肤包 Builds", desc: "为身体、帽子、背饰、武器等上传替换贴图与对齐参数", tab: "step6", target: "#rigBuildsPanel", keywords: "骨骼 换装 皮肤 swap_body swap_hat 贴图 对齐 Builds" },
    { label: "三视图切入 / W-A-S-D 试玩", desc: "上传正侧背三视图，或进入骨骼动作试玩", tab: "step6", target: "#btnRigPlaytest", fallback: "#rigCanvas", keywords: "骨骼 三视图 试玩 朝向 镜像 叠影" },
    { label: "导出 Godot 4 骨骼场景", desc: "保存骨骼配置，导出 .tscn、动画、挂点和多朝向包", tab: "step6", target: "#rigExportPanel", keywords: "骨骼 导出 Godot tscn 场景 动画 rig" },
    { label: "连接本地 Godot 工程", desc: "读取 manifest 与 asset_overrides.json，刷新游戏槽位", tab: "step7", target: "#gameConnectCard", keywords: "游戏 工程 连接 槽位 刷新 Godot manifest" },
    { label: "筛选游戏槽位", desc: "按分类和关键词查找画风、UI、角色、武器、场景槽位", tab: "step7", target: "#gaSlotPanel", keywords: "游戏 槽位 筛选 搜索 分类 资产" },
    { label: "直接导入并替换槽位", desc: "上传本地文件或选用工作台资产，设为当前启用版本", tab: "step7", target: "#gaStagePanel", keywords: "游戏 槽位 导入 替换 上传 启用" },
    { label: "候选版本对比", desc: "并排查看多个候选版本并启用选中版本", tab: "step7", target: "#gaCandidatePanel", keywords: "游戏 槽位 候选 对比 选择 版本" },
    { label: "API / 引擎设置", desc: "配置 Gemini、Veo、自定义视频服务和本地 Godot 工程路径", action: "open-settings", keywords: "设置 API 引擎 Gemini Veo Key 路径 Godot" },
    { label: "新建角色项目", desc: "创建一个新的角色工作区", action: "new-project", keywords: "新建 项目 角色 创建" },
  ];

  function getWorkflowState() {
    const p = state.currentProject;
    const actions = Object.values((p && p.actions) || {});
    const totalFrames = actions.reduce((n, a) => n + ((a.frames || []).length), 0);
    const selectedFrames = actions.reduce((n, a) => n + ((a.frames || []).filter((f) => f.selected).length), 0);
    const rig = p && p.rig ? p.rig : null;
    const rigMode = getActiveRigMode(rig);
    return {
      project: p,
      actions,
      totalActions: actions.length,
      totalFrames,
      selectedFrames,
      rig,
      rigMode,
      partCount: (rig && rig.parts) ? rig.parts.length : 0,
      boneCount: (rig && rig.skinned_mesh && rig.skinned_mesh.bones) ? rig.skinned_mesh.bones.length : 0,
      presetCount: (rig && rig.presets) ? rig.presets.length : 0,
      ga: state.gameAssets,
    };
  }

  function renderWorkflowChrome(tabKey = state.activeTab) {
    const meta = TAB_META[tabKey] || TAB_META.step1;
    const info = getWorkflowState();
    const p = info.project;
    if ($("guideStep")) $("guideStep").textContent = meta.stepLabel;
    if ($("guideTitle")) $("guideTitle").textContent = meta.title;
    if ($("guideDesc")) $("guideDesc").textContent = meta.desc;
    if ($("btnGuideNext")) {
      $("btnGuideNext").textContent = meta.nextLabel;
      $("btnGuideNext").classList.toggle("hidden", !meta.nextLabel);
    }

    const chips = [];
    const push = (stateName, text) => chips.push(`<span class="guide-chip ${stateName}">${escapeHtml(text)}</span>`);
    if (tabKey === "step1") {
      push(p && (p.raw_reference || p.preprocessed_reference) ? "ok" : "warn", p && (p.raw_reference || p.preprocessed_reference) ? "已有角色立绘" : "等待上传立绘");
      push(p && p.preprocessed_reference ? "ok" : "warn", p && p.preprocessed_reference ? "预处理已完成" : "尚未预处理");
      push("info", `${info.totalActions} 个动作`);
    } else if (tabKey === "step2") {
      push(info.totalFrames > 0 ? "ok" : "warn", info.totalFrames > 0 ? `${info.totalFrames} 帧可用` : "尚无序列帧");
      push("info", `${info.totalActions} 个动作`);
      push("info", `当前：${state.currentAction || "idle"}`);
    } else if (tabKey === "step3") {
      push(info.selectedFrames > 0 ? "ok" : "warn", info.selectedFrames > 0 ? `${info.selectedFrames} 帧已选` : "尚未选帧");
      if (info.totalFrames > info.selectedFrames) push("info", `${info.totalFrames - info.selectedFrames} 帧已剔除`);
      push("info", `当前动作：${state.currentAction || "idle"}`);
    } else if (tabKey === "step4") {
      push(info.selectedFrames > 0 ? "ok" : "warn", info.selectedFrames > 0 ? "动作素材可导出" : "先完成选帧");
      push("info", `${info.selectedFrames} 帧 · ${info.totalActions} 个动作`);
    } else if (tabKey === "step5") {
      push("info", "支持 PNG / JPG 多选");
      push("info", "导出 ZIP 或直写 Godot");
    } else if (tabKey === "step6") {
      const hasRig = Boolean(info.partCount || info.boneCount);
      push(hasRig ? "ok" : "warn", hasRig ? `当前：${info.rigMode === "skinned_mesh" ? `软蒙皮 ${info.boneCount} 骨` : `刚体 ${info.partCount} 件`}` : "尚未生成绑定");
      push("info", `${info.presetCount} 个绑定方案`);
      if (info.partCount && info.boneCount) push("info", `拆件 ${info.partCount} 件 · 蒙皮 ${info.boneCount} 骨`);
    } else if (tabKey === "step7") {
      push(info.ga.loaded ? "ok" : "warn", info.ga.loaded ? `${info.ga.slots.length} 个槽位已连接` : "尚未连接 Godot 工程");
      const ovCount = Object.keys(info.ga.overrides || {}).length;
      if (info.ga.loaded) push("info", `${ovCount} 个已替换槽位`);
    }
    if ($("guideStatus")) $("guideStatus").innerHTML = chips.join("");

    const badges = {};
    if (p) {
      badges.step1 = p.preprocessed_reference ? ["已就绪", "ok"] : [p.raw_reference ? "待处理" : "待开始", "warn"];
      badges.step2 = info.totalFrames ? [`${info.totalFrames} 帧`, "ok"] : ["待导入", ""];
      badges.step3 = info.selectedFrames ? [`${info.selectedFrames} 帧`, "ok"] : ["待选帧", ""];
      badges.step4 = info.selectedFrames ? ["可导出", "ok"] : ["待选帧", ""];
      badges.step6 = (info.partCount || info.boneCount)
        ? [info.rigMode === "skinned_mesh" ? `${info.boneCount} 骨` : `${info.partCount} 件`, "ok"]
        : ["待生成", ""];
      badges.step7 = info.ga.loaded ? [`${info.ga.slots.length} 槽位`, "ok"] : ["未连接", ""];
    }
    document.querySelectorAll("[data-nav-badge]").forEach((el) => {
      const entry = badges[el.dataset.navBadge];
      el.textContent = entry ? entry[0] : "";
      el.className = `nav-badge ${entry && entry[1] ? entry[1] : ""}`.trim();
    });
  }

  function getFeatureMatches(query) {
    const q = query.trim().toLowerCase();
    if (!q) return FEATURES.slice();
    const tokens = q.split(/\s+/).filter(Boolean);
    return FEATURES.map((feature, index) => {
      const tabTitle = feature.tab && TAB_META[feature.tab] ? TAB_META[feature.tab].title : "";
      const hay = `${feature.label} ${feature.desc} ${feature.keywords || ""} ${tabTitle}`.toLowerCase();
      if (!tokens.every((token) => hay.includes(token))) return null;
      let score = 0;
      if (feature.label.toLowerCase().includes(q)) score += 24;
      if ((feature.keywords || "").toLowerCase().includes(q)) score += 9;
      return { feature, score: score - index * 0.01 };
    }).filter(Boolean).sort((a, b) => b.score - a.score).map((item) => item.feature);
  }

  function renderFeatureResults() {
    const box = $("featureResults");
    if (!box) return;
    const matches = state.featurePalette.matches;
    if (matches.length === 0) {
      box.innerHTML = `<div class="palette-empty">没有找到匹配功能。<br />试试「骨骼」「遮罩」「导出」「换装」或「槽位」。</div>`;
      return;
    }
    state.featurePalette.selected = Math.max(0, Math.min(state.featurePalette.selected, matches.length - 1));
    box.innerHTML = matches.map((feature, index) => {
      const tag = feature.tab && TAB_META[feature.tab] ? TAB_META[feature.tab].short : "全局";
      return `<button type="button" class="palette-item ${index === state.featurePalette.selected ? "active" : ""}" data-feature-index="${index}" role="option" aria-selected="${index === state.featurePalette.selected}">
        <span class="palette-item-index">${String(index + 1).padStart(2, "0")}</span>
        <span class="palette-item-copy"><strong>${feature.label}</strong><small>${feature.desc}</small></span>
        <span class="palette-item-tab">${tag}</span>
      </button>`;
    }).join("");
    box.querySelectorAll(".palette-item").forEach((el) => {
      el.onmouseenter = () => setFeatureSelection(Number(el.dataset.featureIndex));
      el.onclick = () => activateFeature(state.featurePalette.matches[Number(el.dataset.featureIndex)]);
    });
  }

  function setFeatureSelection(index) {
    const matches = state.featurePalette.matches;
    if (!matches.length) return;
    state.featurePalette.selected = (index + matches.length) % matches.length;
    const box = $("featureResults");
    box.querySelectorAll(".palette-item").forEach((el, i) => {
      const active = i === state.featurePalette.selected;
      el.classList.toggle("active", active);
      el.setAttribute("aria-selected", active ? "true" : "false");
      if (active) el.scrollIntoView({ block: "nearest" });
    });
  }

  function openFeaturePalette(initialQuery = "") {
    const palette = $("featurePalette");
    const input = $("featureSearchInput");
    if (!palette || !input) return;
    state.featurePalette.open = true;
    state.featurePalette.previousFocus = document.activeElement;
    state.featurePalette.selected = 0;
    palette.classList.remove("hidden");
    input.value = initialQuery;
    state.featurePalette.matches = getFeatureMatches(initialQuery);
    renderFeatureResults();
    setTimeout(() => { input.focus(); input.select(); }, 20);
  }

  function closeFeaturePalette() {
    const palette = $("featurePalette");
    if (!palette || !state.featurePalette.open) return;
    state.featurePalette.open = false;
    palette.classList.add("hidden");
    if (state.featurePalette.previousFocus && state.featurePalette.previousFocus.focus) {
      state.featurePalette.previousFocus.focus();
    }
  }

  function activateFeature(feature) {
    if (!feature) return;
    const previousTab = state.activeTab;
    closeFeaturePalette();
    if (feature.action === "open-settings") {
      if ($("settingsModal")) $("settingsModal").classList.remove("hidden");
      return;
    }
    if (feature.action === "new-project") {
      createNewProject();
      return;
    }
    if (feature.tab && state.activeTab !== feature.tab) switchTab(feature.tab);
    const run = () => {
      let target = feature.target ? document.querySelector(feature.target) : null;
      if (!target && feature.fallback) target = document.querySelector(feature.fallback);
      if (!target && feature.tab) target = document.querySelector(`#tab-${feature.tab}`);
      if (!target) return;
      const parentDetails = target.closest("details");
      if (parentDetails) parentDetails.open = true;
      if (target.tagName === "DETAILS") target.open = true;
      requestAnimationFrame(() => {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.classList.remove("spotlight");
        void target.offsetWidth;
        target.classList.add("spotlight");
        setTimeout(() => target.classList.remove("spotlight"), 1900);
      });
    };
    if (feature.tab && previousTab !== feature.tab) setTimeout(run, 60);
    else run();
  }

  // ---- Tabs ----
  function switchTab(tabKey) {
    if (!TAB_META[tabKey]) tabKey = "step1";
    state.activeTab = tabKey;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabKey);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabKey}`);
    });
    renderWorkflowChrome(tabKey);
    try {
      history.replaceState(null, "", `#${tabKey}`);
      localStorage.setItem("sf.activeTab", tabKey);
    } catch (_) {}
    if (tabKey === "step3") {
      renderStep3();
    } else if (tabKey === "step4") {
      syncExportActionDropdown();
    } else if (tabKey === "step6") {
      renderRigEditor();
      if ($("rigPromptOutput") && !$("rigPromptOutput").value.trim()) {
        refreshRigPartsPrompt(false).catch(() => {});
      }
    } else if (tabKey === "step7") {
      populateStudioAssetsDropdown();
      if (!state.gameAssets.loaded) {
        loadGameAssetsCatalog().catch((err) => toast(err.message, true));
      } else {
        renderGameAssets();
      }
    }
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  // ---- Projects ----
  function renderProjectSelect() {
    const sel = $("projectSelect");
    sel.innerHTML = "";
    state.projects.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.name;
      if (state.currentProject && state.currentProject.id === p.id) opt.selected = true;
      sel.appendChild(opt);
    });
  }

  function resetRigEditorState() {
    state.rigEditor.selectedId = null;
    state.rigEditor.selectedKind = "part";
    state.rigEditor.testRotations = {};
    state.rigEditor.meshImg = null;
    state.rigEditor.meshImgKey = "";
    state.rigEditor.animTime = 0;
    state.rigEditor.zoom = 1.0;
    state.rigEditor.panX = 0;
    state.rigEditor.panY = 0;
    state.rigEditor.buildImgs.clear();
    if (state.rigEditor.playtest) {
      state.rigEditor.playtest.enabled = false;
      state.rigEditor.playtest.x = 0;
      state.rigEditor.playtest.y = 0;
      state.rigEditor.playtest.keys.clear();
      state.rigEditor.playtest.attackTimer = 0;
    }
    if (typeof closeRigPartMaskEditor === "function") closeRigPartMaskEditor();
  }

  async function selectProject(projectId) {
    const data = await api(`/api/projects/${encodeURIComponent(projectId)}`);
    state.currentProject = data.project;
    const actions = Object.keys(state.currentProject.actions || {});
    state.currentAction = actions.length > 0 ? actions[0] : "idle";
    resetRigEditorState();
    renderProjectSelect();
    renderAllViews();
  }

  async function createNewProject(defaultName = null) {
    const name = defaultName || prompt("请输入新角色项目名称：", "Hero_01");
    if (!name) return;
    const data = await api("/api/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    state.projects.unshift(data.project);
    state.currentProject = data.project;
    state.currentAction = "idle";
    resetRigEditorState();
    renderProjectSelect();
    renderAllViews();
    toast(`已创建项目：${data.project.name}`);
  }

  // ---- Render Views ----
  function renderAllViews() {
    const p = state.currentProject;
    if (!p) return;

    if (p.raw_reference) {
      $("imgRawRef").src = fileUrl(p.id, p.raw_reference);
    } else {
      $("imgRawRef").removeAttribute("src");
    }
    if (p.preprocessed_reference) {
      const prepUrl = fileUrl(p.id, p.preprocessed_reference);
      $("imgPrepRef").src = prepUrl;
      $("btnDownloadPreprocessed").href = prepUrl;
      $("btnDownloadPreprocessed").classList.remove("disabled");
    } else {
      $("imgPrepRef").removeAttribute("src");
      $("btnDownloadPreprocessed").classList.add("disabled");
    }
    if (p.preprocess_meta) {
      const m = p.preprocess_meta;
      $("prepMetaInfo").textContent =
        `画布 ${m.canvas_size}×${m.canvas_size} · 角色尺寸 ${m.char_placed_size.join("×")} (缩放 ${m.scale}x) · 背景 ${m.backdrop_hex} · 去背: ${m.matting_used}`;
    } else {
      $("prepMetaInfo").textContent = "";
    }

    renderActionChips();
    renderStep2Preview();
    renderStep3();
    syncExportActionDropdown();
    renderRigEditor();
    populateStudioAssetsDropdown();
    renderWorkflowChrome(state.activeTab);
  }

  function renderActionChips() {
    const p = state.currentProject;
    const wrap = $("actionChips");
    wrap.innerHTML = "";
    const actions = Object.keys((p && p.actions) || {});
    if (actions.length === 0) {
      wrap.innerHTML = `<span class="hint" style="margin:0;">暂无动作，上传视频后自动创建</span>`;
      return;
    }
    actions.forEach((act) => {
      const chip = document.createElement("button");
      chip.className = `chip ${act === state.currentAction ? "active" : ""}`;
      const cnt = (p.actions[act].frames || []).filter((f) => f.selected).length;
      chip.textContent = `${act} (${cnt}帧)`;
      chip.onclick = () => {
        state.currentAction = act;
        $("vidActionName").value = act;
        renderActionChips();
        renderStep2Preview();
        renderStep3();
        syncExportActionDropdown();
      };
      wrap.appendChild(chip);
    });
  }

  function renderStep2Preview() {
    const p = state.currentProject;
    const act = p && p.actions ? p.actions[state.currentAction] : null;
    const vid = $("videoPreview");
    const strip = $("quickFrameStrip");
    strip.innerHTML = "";

    if (!act) {
      vid.removeAttribute("src");
      vid.load();
      $("videoProcessMeta").textContent = "";
      return;
    }

    $("vidActionName").value = act.name;
    if (act.matting_params && act.matting_params.sampling_mode) {
      $("vidSamplingMode").value = act.matting_params.sampling_mode;
    }
    if (act.video_file) {
      vid.src = fileUrl(p.id, act.video_file);
    }
    const vi = act.video_info || {};
    const seamTxt = (act.loop_seam_score !== undefined && act.loop_seam_score !== null)
      ? ` · 首尾接缝误差 ${act.loop_seam_score}`
      : "";
    const spanInfo = (act.sampled_end_sec !== undefined && act.sampled_start_sec !== undefined)
      ? ` | 截取 ${act.sampled_start_sec}s~${act.sampled_end_sec}s (~${act.actual_fps || "?"}fps${act.detected_loop_sec ? ` · 周期 ${act.detected_loop_sec}s` : ""}${seamTxt})`
      : "";
    $("videoProcessMeta").textContent =
      `源视频 ${vi.width || "?"}×${vi.height || "?"} · ${vi.fps || "?"}fps · ${vi.duration || "?"}s | 已提取 ${act.frames.length} 帧${spanInfo} | 抠图引擎: ${act.matting_mode_used || "-"}`;

    act.frames.forEach((f) => {
      const img = document.createElement("img");
      img.className = "checkerboard";
      img.src = fileUrl(p.id, `actions/${act.name}/frames/${f.output_file}`);
      img.title = `第 ${f.index} 帧 (${f.timestamp}s)`;
      strip.appendChild(img);
    });
  }

  function preloadActionImages(projectId, actionObj) {
    if (!actionObj) return;
    actionObj.frames.forEach((f) => {
      const key = `${projectId}:${actionObj.name}:${f.index}`;
      const img = new Image();
      img.src = fileUrl(projectId, `actions/${actionObj.name}/frames/${f.output_file}`);
      state.frameImages.set(key, img);
    });
  }

  function renderStep3() {
    const p = state.currentProject;
    const act = p && p.actions ? p.actions[state.currentAction] : null;
    $("lblCurrentAction").textContent = act ? act.name : "-";

    const allActions = Object.keys((p && p.actions) || {});
    ["bindIdle", "bindWalk", "bindJump", "bindAttack"].forEach((id, idx) => {
      const sel = $(id);
      const prev = sel.value;
      sel.innerHTML = `<option value="">(未绑定)</option>`;
      allActions.forEach((a) => {
        const opt = document.createElement("option");
        opt.value = a;
        opt.textContent = a;
        sel.appendChild(opt);
      });
      if (prev && allActions.includes(prev)) {
        sel.value = prev;
      } else {
        const guesses = ["idle", "walk", "jump", "attack"];
        if (allActions.includes(guesses[idx])) sel.value = guesses[idx];
        else if (idx === 0 && allActions.length > 0) sel.value = allActions[0];
      }
    });

    if (p && p.actions) {
      Object.values(p.actions).forEach((a) => preloadActionImages(p.id, a));
    }

    const grid = $("frameGrid");
    grid.innerHTML = "";
    if (!act) {
      grid.innerHTML = `<p class="hint">请先在步骤 2 导入绿幕视频并完成拆帧。</p>`;
      return;
    }

    $("playFps").value = act.fps || 10;
    $("playLoop").checked = act.loop !== false;

    act.frames.forEach((f) => {
      const card = document.createElement("div");
      card.className = `frame-card ${f.selected ? "selected" : "unselected"}`;

      const thumb = document.createElement("div");
      thumb.className = "frame-thumb checkerboard";
      const img = document.createElement("img");
      img.src = fileUrl(p.id, `actions/${act.name}/frames/${f.output_file}`);
      thumb.appendChild(img);
      thumb.onclick = () => {
        f.selected = !f.selected;
        card.className = `frame-card ${f.selected ? "selected" : "unselected"}`;
        renderActionChips();
      };

      const foot = document.createElement("div");
      foot.className = "frame-foot";
      foot.innerHTML = `<span>#${f.index} · ${f.timestamp}s</span>`;
      const btnEdit = document.createElement("button");
      btnEdit.className = "btn btn-sm btn-outline";
      btnEdit.style.padding = "2px 6px";
      btnEdit.textContent = "修遮罩";
      btnEdit.onclick = (e) => {
        e.stopPropagation();
        openMaskEditor(act.name, f.index);
      };
      foot.appendChild(btnEdit);

      card.appendChild(thumb);
      card.appendChild(foot);
      grid.appendChild(card);
    });
  }

  function syncExportActionDropdown() {
    const p = state.currentProject;
    const sel = $("exportActionSelect");
    const actions = Object.keys((p && p.actions) || {});
    sel.innerHTML = "";
    actions.forEach((a) => {
      const opt = document.createElement("option");
      opt.value = a;
      opt.textContent = a;
      if (a === state.currentAction) opt.selected = true;
      sel.appendChild(opt);
    });
    const act = p && p.actions ? p.actions[sel.value] : null;
    if (act) {
      $("exportFps").value = act.fps || 10;
      $("exportLoop").checked = act.loop !== false;
    }
  }

  // ---- Mask Brush Editor ----
  function openMaskEditor(actionName, seqIdx) {
    const p = state.currentProject;
    const act = p.actions[actionName];
    const frame = act.frames.find((x) => x.index === seqIdx);
    if (!frame) return;

    state.maskEditor.open = true;
    state.maskEditor.actionName = actionName;
    state.maskEditor.seqIdx = seqIdx;
    $("maskFrameIdx").textContent = seqIdx;
    $("maskEditorCard").classList.remove("hidden");

    const srcImg = new Image();
    const maskImg = new Image();
    let loaded = 0;
    const onBothLoaded = () => {
      loaded++;
      if (loaded < 2) return;
      state.maskEditor.srcImg = srcImg;

      const off = document.createElement("canvas");
      off.width = srcImg.naturalWidth;
      off.height = srcImg.naturalHeight;
      const octx = off.getContext("2d");
      octx.drawImage(maskImg, 0, 0, off.width, off.height);
      state.maskEditor.maskCanvas = off;

      const view = $("maskCanvas");
      view.width = srcImg.naturalWidth;
      view.height = srcImg.naturalHeight;
      redrawMaskEditor();
      $("maskEditorCard").scrollIntoView({ behavior: "smooth", block: "nearest" });
    };
    srcImg.onload = onBothLoaded;
    maskImg.onload = onBothLoaded;
    srcImg.src = fileUrl(p.id, `actions/${actionName}/frames/${frame.source_file}`);
    maskImg.src = fileUrl(p.id, `actions/${actionName}/frames/${frame.mask_file}`);
  }

  function redrawMaskEditor() {
    const { srcImg, maskCanvas } = state.maskEditor;
    if (!srcImg || !maskCanvas) return;
    const view = $("maskCanvas");
    const ctx = view.getContext("2d");
    const w = view.width, h = view.height;

    const sq = 16;
    for (let y = 0; y < h; y += sq) {
      for (let x = 0; x < w; x += sq) {
        ctx.fillStyle = ((x / sq + y / sq) % 2 === 0) ? "#232a38" : "#2f384a";
        ctx.fillRect(x, y, sq, sq);
      }
    }

    const tmp = document.createElement("canvas");
    tmp.width = w; tmp.height = h;
    const tctx = tmp.getContext("2d");
    tctx.drawImage(srcImg, 0, 0, w, h);
    const srcData = tctx.getImageData(0, 0, w, h);
    const maskData = maskCanvas.getContext("2d").getImageData(0, 0, w, h);
    for (let i = 0; i < srcData.data.length; i += 4) {
      srcData.data[i + 3] = maskData.data[i];
    }
    tctx.putImageData(srcData, 0, 0);
    ctx.drawImage(tmp, 0, 0);
  }

  function paintMaskAt(clientX, clientY) {
    const view = $("maskCanvas");
    const { maskCanvas, brushMode } = state.maskEditor;
    if (!maskCanvas) return;
    const rect = view.getBoundingClientRect();
    const x = ((clientX - rect.left) / rect.width) * view.width;
    const y = ((clientY - rect.top) / rect.height) * view.height;
    const r = Number($("brushSize").value) * (view.width / Math.max(1, rect.width));

    const mctx = maskCanvas.getContext("2d");
    mctx.fillStyle = brushMode === "erase" ? "#000000" : "#ffffff";
    mctx.beginPath();
    mctx.arc(x, y, r / 2, 0, Math.PI * 2);
    mctx.fill();
    redrawMaskEditor();
  }

  // ---- Animation & Keyboard Playtest Loop ----
  function getSelectedFramesForAction(actionName) {
    const p = state.currentProject;
    const act = p && p.actions ? p.actions[actionName] : null;
    if (!act) return { act: null, frames: [] };
    return { act, frames: act.frames.filter((f) => f.selected) };
  }

  function animationTick(ts) {
    requestAnimationFrame(animationTick);

    const rigTab = $("tab-step6");
    if (rigTab && rigTab.classList.contains("active") && state.rigEditor.playtest.enabled) {
      const dt = state.rigEditor.lastFrameTs ? Math.min(0.05, (ts - state.rigEditor.lastFrameTs) / 1000) : 0.016;
      state.rigEditor.lastFrameTs = ts;
      const pt = state.rigEditor.playtest;
      let vx = 0, vy = 0;
      if (pt.keys.has("KeyA") || pt.keys.has("ArrowLeft")) vx -= 1;
      if (pt.keys.has("KeyD") || pt.keys.has("ArrowRight")) vx += 1;
      if (pt.keys.has("KeyW") || pt.keys.has("ArrowUp")) vy -= 1;
      if (pt.keys.has("KeyS") || pt.keys.has("ArrowDown")) vy += 1;
      const moving = vx !== 0 || vy !== 0;
      if (moving) {
        const inv = 1 / Math.hypot(vx, vy);
        pt.x = Math.max(-140, Math.min(140, pt.x + vx * inv * 130 * dt));
        pt.y = Math.max(-90, Math.min(90, pt.y + vy * inv * 100 * dt));
        if (Math.abs(vy) > Math.abs(vx) * 1.15) {
          switchLocalRigView(vy < 0 ? "back" : "front", false);
        } else {
          switchLocalRigView("side", vx < 0);
        }
      }
      if (pt.attackTimer > 0) {
        pt.attackTimer = Math.max(0, pt.attackTimer - dt);
        state.rigEditor.animMode = pt.attackKind || "attack";
      } else {
        state.rigEditor.animMode = moving ? "walk" : "idle";
      }
      state.rigEditor.animTime += dt * (state.rigEditor.animSpeed || 1.0);
      drawRigCanvas();
    } else if (rigTab && rigTab.classList.contains("active") && state.rigEditor.animMode !== "pose" && state.rigEditor.animPlaying) {
      const dt = state.rigEditor.lastFrameTs ? Math.min(0.05, (ts - state.rigEditor.lastFrameTs) / 1000) : 0.016;
      state.rigEditor.animTime += dt * (state.rigEditor.animSpeed || 1.0);
      state.rigEditor.lastFrameTs = ts;
      drawRigCanvas();
    } else {
      state.rigEditor.lastFrameTs = ts;
    }

    const canvas = $("previewCanvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height;

    const bgMode = $("playBg").value;
    if (bgMode === "checker") {
      const sq = 16;
      for (let y = 0; y < h; y += sq) {
        for (let x = 0; x < w; x += sq) {
          ctx.fillStyle = ((x / sq + y / sq) % 2 === 0) ? "#202632" : "#2a3242";
          ctx.fillRect(x, y, sq, sq);
        }
      }
    } else if (bgMode === "godot") {
      ctx.fillStyle = "#363d4a";
      ctx.fillRect(0, 0, w, h);
    } else if (bgMode === "dark") {
      ctx.fillStyle = "#0b0d12";
      ctx.fillRect(0, 0, w, h);
    } else {
      ctx.fillStyle = "#d9dee8";
      ctx.fillRect(0, 0, w, h);
    }

    const p = state.currentProject;
    if (!p) return;

    const pt = state.playtest;
    let activeAction = state.currentAction;
    if (pt.enabled) {
      ctx.strokeStyle = "rgba(255,255,255,0.22)";
      ctx.beginPath();
      ctx.moveTo(0, 300);
      ctx.lineTo(w, 300);
      ctx.stroke();

      const speed = 2.8;
      let moving = false;
      if (pt.keys.has("KeyA") || pt.keys.has("ArrowLeft")) { pt.x -= speed; pt.facing = -1; moving = true; }
      if (pt.keys.has("KeyD") || pt.keys.has("ArrowRight")) { pt.x += speed; pt.facing = 1; moving = true; }
      pt.x = Math.max(40, Math.min(w - 40, pt.x));

      pt.vy += 0.55;
      pt.y += pt.vy;
      if (pt.y >= 300) { pt.y = 300; pt.vy = 0; }

      if (pt.attackTimer > 0) {
        pt.attackTimer--;
      } else {
        pt.attacking = false;
      }

      const airborne = pt.y < 299;
      if (pt.attacking && $("bindAttack").value) activeAction = $("bindAttack").value;
      else if (airborne && $("bindJump").value) activeAction = $("bindJump").value;
      else if (moving && $("bindWalk").value) activeAction = $("bindWalk").value;
      else if ($("bindIdle").value) activeAction = $("bindIdle").value;

      if (activeAction !== pt.activeAction) {
        pt.activeAction = activeAction;
        state.playFrameCursor = 0;
      }
    }

    const { act, frames } = getSelectedFramesForAction(activeAction);
    if (!act || frames.length === 0) return;

    const fps = pt.enabled ? (act.fps || 10) : Math.max(1, Number($("playFps").value) || 10);
    const loop = pt.enabled ? (act.loop !== false) : $("playLoop").checked;
    const interval = 1000 / fps;

    if (state.playing && ts - state.lastTick >= interval) {
      state.lastTick = ts;
      if (state.playFrameCursor + 1 < frames.length) {
        state.playFrameCursor++;
      } else if (loop) {
        state.playFrameCursor = 0;
      }
    }

    const idx = Math.min(state.playFrameCursor, frames.length - 1);
    const curFrame = frames[idx];
    const curImg = state.frameImages.get(`${p.id}:${act.name}:${curFrame.index}`);
    if (!curImg || !curImg.complete || !curImg.naturalWidth) return;

    const scale = Math.min((w * 0.72) / curImg.naturalWidth, (h * 0.72) / curImg.naturalHeight);
    const dw = curImg.naturalWidth * scale;
    const dh = curImg.naturalHeight * scale;

    if (pt.enabled) {
      ctx.save();
      ctx.translate(pt.x, pt.y - dh * 0.45);
      ctx.scale(pt.facing, 1);
      ctx.drawImage(curImg, -dw / 2, -dh / 2, dw, dh);
      ctx.restore();
    } else {
      if ($("playOnion").checked && idx > 0) {
        const prevFrame = frames[idx - 1];
        const prevImg = state.frameImages.get(`${p.id}:${act.name}:${prevFrame.index}`);
        if (prevImg && prevImg.complete) {
          ctx.save();
          ctx.globalAlpha = 0.28;
          ctx.drawImage(prevImg, (w - dw) / 2, (h - dh) / 2, dw, dh);
          ctx.restore();
        }
      }
      ctx.drawImage(curImg, (w - dw) / 2, (h - dh) / 2, dw, dh);
    }

    ctx.fillStyle = "rgba(0,0,0,0.55)";
    ctx.fillRect(8, 8, 170, 22);
    ctx.fillStyle = "#e6edf7";
    ctx.font = "12px monospace";
    ctx.fillText(`${act.name}  [${idx + 1}/${frames.length}]  ${fps}fps`, 14, 23);
  }

  async function refreshCharPrompt() {
    const mode = $("charPromptMode").value;
    $("charPoseRow").classList.toggle("hidden", mode !== "keyframe_pose");
    const data = await api("/api/prompts/character", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        character_desc: $("charDescInput").value,
        art_style: $("charArtStyle").value,
        camera_view: $("charCameraView").value,
        backdrop_key: $("prepBackdrop").value,
        mode,
        pose_desc: $("charPoseDesc").value,
      }),
    });
    $("charPromptOutput").value = data.banana_prompt;
    const ul = $("charPromptTips");
    ul.innerHTML = "";
    data.tips.forEach((t) => {
      const li = document.createElement("li");
      li.textContent = t;
      ul.appendChild(li);
    });
  }

  // ---- Prompts ----
  async function refreshPrompt() {
    const data = await api("/api/prompts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action_type: $("promptActionType").value,
        custom_desc: $("promptCustomDesc").value,
        backdrop_key: $("prepBackdrop").value,
        loop_mode: $("promptLoopMode").value,
      }),
    });
    $("promptOutput").value = data.flow_prompt;
    $("apiActionName").value = data.action_type;
    $("apiUseEndFrame").checked = data.is_loop;
    const ul = $("promptTips");
    ul.innerHTML = "";
    data.tips.forEach((t) => {
      const li = document.createElement("li");
      li.textContent = t;
      ul.appendChild(li);
    });
  }

  // ---- Settings ----
  function populateSettingsForm(settings, providers) {
    const provSel = $("setDefaultProvider");
    const apiSel = $("apiProviderSelect");
    provSel.innerHTML = "";
    apiSel.innerHTML = "";
    providers.forEach((pr) => {
      const o1 = document.createElement("option");
      o1.value = pr.provider_id;
      o1.textContent = pr.display_name;
      provSel.appendChild(o1);

      if (pr.provider_id !== "manual_flow") {
        const o2 = document.createElement("option");
        o2.value = pr.provider_id;
        o2.textContent = pr.display_name;
        apiSel.appendChild(o2);
      }
    });
    provSel.value = settings.default_provider || "manual_flow";
    $("setGeminiKey").value = settings.gemini_api_key || "";
    $("setGeminiBaseUrl").value = settings.gemini_base_url || "https://generativelanguage.googleapis.com/v1beta";
    $("setGeminiImageModel").value = settings.gemini_image_model || "gemini-2.5-flash-image";
    $("setVeoModel").value = settings.veo_model || "veo-3.0-generate-preview";
    $("setCustomUrl").value = settings.custom_http_url || "";
    $("setCustomKey").value = settings.custom_http_key || "";
    $("setGodotResDir").value = settings.godot_res_dir || "res://assets/sprites";
    $("setGodotProjectDir").value = settings.godot_project_dir || "";
    $("exportGodotResDir").value = settings.godot_res_dir || "res://assets/sprites";
  }

  // ---- Wire Events ----
  function wireEvents() {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.onclick = () => switchTab(b.dataset.tab);
    });
    window.addEventListener("hashchange", () => {
      const hashTab = (window.location.hash || "").replace(/^#/, "");
      if (TAB_META[hashTab] && hashTab !== state.activeTab) switchTab(hashTab);
    });

    if ($("btnGuideNext")) {
      $("btnGuideNext").onclick = () => {
        const next = TAB_META[state.activeTab] && TAB_META[state.activeTab].next;
        if (!next) return;
        if (next.tab) {
          switchTab(next.tab);
          return;
        }
        if (next.scroll) {
          const target = document.querySelector(next.scroll);
          if (!target) return;
          const parentDetails = target.closest("details");
          if (parentDetails) parentDetails.open = true;
          target.scrollIntoView({ behavior: "smooth", block: "start" });
          target.classList.remove("spotlight");
          void target.offsetWidth;
          target.classList.add("spotlight");
          setTimeout(() => target.classList.remove("spotlight"), 1900);
        }
      };
    }

    document.querySelectorAll("[data-jump]").forEach((btn) => {
      btn.onclick = () => {
        const target = document.querySelector(btn.dataset.jump);
        if (!target) return;
        const parentDetails = target.closest("details");
        if (parentDetails) parentDetails.open = true;
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        target.classList.remove("spotlight");
        void target.offsetWidth;
        target.classList.add("spotlight");
        setTimeout(() => target.classList.remove("spotlight"), 1900);
      };
    });

    ["btnFeatureSearch", "btnFeatureSearchSide"].forEach((id) => {
      if ($(id)) $(id).onclick = () => openFeaturePalette();
    });
    if ($("featureSearchInput")) {
      $("featureSearchInput").oninput = (e) => {
        state.featurePalette.selected = 0;
        state.featurePalette.matches = getFeatureMatches(e.target.value);
        renderFeatureResults();
      };
    }
    document.querySelectorAll("[data-close-palette]").forEach((el) => {
      el.onclick = () => closeFeaturePalette();
    });
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (state.featurePalette.open) closeFeaturePalette();
        else openFeaturePalette();
        return;
      }
      if (!state.featurePalette.open) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closeFeaturePalette();
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        setFeatureSelection(state.featurePalette.selected + 1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setFeatureSelection(state.featurePalette.selected - 1);
      } else if (e.key === "Enter") {
        const match = state.featurePalette.matches[state.featurePalette.selected];
        if (match) {
          e.preventDefault();
          activateFeature(match);
        }
      }
    });

    $("projectSelect").onchange = (e) => selectProject(e.target.value);
    $("btnNewProject").onclick = () => createNewProject();
    $("btnDeleteProject").onclick = async () => {
      if (!state.currentProject) return;
      if (!confirm(`确定删除角色项目「${state.currentProject.name}」吗？`)) return;
      await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}`, { method: "DELETE" });
      state.projects = state.projects.filter((x) => x.id !== state.currentProject.id);
      if (state.projects.length === 0) {
        await createNewProject("Hero_01");
      } else {
        await selectProject(state.projects[0].id);
      }
      toast("已删除项目");
    };

    $("prepTopRatio").oninput = (e) => {
      $("prepTopRatioVal").textContent = `${Math.round(Number(e.target.value) * 100)}%`;
    };
    $("prepBackdrop").onchange = () => {
      refreshPrompt();
      refreshCharPrompt();
    };
    $("charPromptMode").onchange = () => refreshCharPrompt();
    $("charArtStyle").onchange = () => refreshCharPrompt();
    $("charCameraView").onchange = () => refreshCharPrompt();
    $("charDescInput").oninput = () => refreshCharPrompt();
    $("charPoseDesc").oninput = () => refreshCharPrompt();
    $("btnBuildCharPrompt").onclick = () => refreshCharPrompt();
    $("btnCopyCharPrompt").onclick = async () => {
      await navigator.clipboard.writeText($("charPromptOutput").value);
      toast("已复制 Banana 3 出图提示词！");
    };
    $("btnApiGenerateChar").onclick = async () => {
      if (!state.currentProject) return;
      $("btnApiGenerateChar").disabled = true;
      $("charApiStatus").textContent = "正在调用 Gemini 图像接口…";
      try {
        const res = await api(
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/generate-character`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              prompt: $("charPromptOutput").value,
              use_existing_ref: $("charPromptMode").value === "keyframe_pose",
              auto_preprocess: true,
              backdrop_key: $("prepBackdrop").value,
              canvas_size: Number($("prepCanvasSize").value),
              max_char_size: Number($("prepMaxChar").value),
              top_ratio: Number($("prepTopRatio").value),
            }),
          }
        );
        state.currentProject = res.project;
        renderAllViews();
        $("charApiStatus").textContent = "出图并预处理完成！";
        toast("角色立绘已生成并自动完成留白预处理！");
      } catch (err) {
        $("charApiStatus").textContent = "";
        toast(err.message, true);
      } finally {
        $("btnApiGenerateChar").disabled = false;
      }
    };
    $("promptActionType").onchange = () => refreshPrompt();
    $("promptLoopMode").onchange = () => refreshPrompt();
    $("btnBuildPrompt").onclick = () => refreshPrompt();
    $("btnCopyPrompt").onclick = async () => {
      await navigator.clipboard.writeText($("promptOutput").value);
      toast("已复制 Google Flow 英文提示词！");
    };

    $("btnRunPreprocess").onclick = async () => {
      if (!state.currentProject) return;
      const fd = new FormData();
      const f = $("refFileInput").files[0];
      if (f) fd.append("image", f);
      fd.append("canvas_size", $("prepCanvasSize").value);
      fd.append("max_char_size", $("prepMaxChar").value);
      fd.append("top_ratio", $("prepTopRatio").value);
      fd.append("backdrop_key", $("prepBackdrop").value);
      const mm = $("prepMattingMode").value;
      fd.append("auto_remove_bg", mm !== "off" ? "true" : "false");
      fd.append("matting_mode", mm === "off" ? "ai_only" : mm);

      $("btnRunPreprocess").disabled = true;
      toast("正在预处理角色立绘…");
      try {
        const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/preprocess`, {
          method: "POST",
          body: fd,
        });
        state.currentProject = res.project;
        renderAllViews();
        toast("预处理完成！可下载绿幕参考图上传至 Google Flow。");
      } catch (err) {
        toast(err.message, true);
      } finally {
        $("btnRunPreprocess").disabled = false;
      }
    };

    $("btnApiGenerate").onclick = async () => {
      if (!state.currentProject) return;
      const actionName = $("apiActionName").value.trim() || "idle";
      const providerId = $("apiProviderSelect").value;
      $("apiJobStatus").textContent = "正在提交至视频 API…";
      try {
        const res = await api(
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/actions/${encodeURIComponent(actionName)}/generate-video`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              provider_id: providerId,
              prompt: $("promptOutput").value,
              use_end_frame_loop: $("apiUseEndFrame").checked,
            }),
          }
        );
        if (res.project) {
          state.currentProject = res.project;
          state.currentAction = actionName;
          renderAllViews();
          $("apiJobStatus").textContent = "视频生成并拆帧完成！";
          toast("API 视频生成并抠图完成！");
          return;
        }
        const job = res.job;
        $("apiJobStatus").textContent = job.message || `任务已提交: ${job.job_id}`;
        if (job.status === "running" && job.job_id) {
          pollApiJob(state.currentProject.id, actionName, providerId, job.job_id);
        }
      } catch (err) {
        $("apiJobStatus").textContent = "";
        toast(err.message, true);
      }
    };

    $("mattingSensitivity").oninput = (e) => ($("valChromaSens").textContent = e.target.value);
    $("mattingSoftness").oninput = (e) => ($("valChromaSoft").textContent = e.target.value);
    $("mattingDespill").oninput = (e) => ($("valDespill").textContent = e.target.value);

    $("btnUploadVideo").onclick = async () => {
      if (!state.currentProject) return;
      const file = $("vidFileInput").files[0];
      if (!file) { toast("请先选择从 Google Flow 下载的 MP4 视频", true); return; }
      const actionName = $("vidActionName").value.trim() || "idle";
      const fd = new FormData();
      fd.append("video", file);
      fd.append("target_fps", $("vidTargetFps").value);
      fd.append("max_frames", $("vidMaxFrames").value);
      fd.append("start_sec", $("vidStartSec").value || "0");
      fd.append("end_sec", $("vidEndSec").value || "0");
      fd.append("mode", $("mattingMode").value);
      fd.append("ai_model", $("mattingAiModel").value);
      fd.append("key_color", $("mattingKeyColor").value);
      fd.append("chroma_sensitivity", $("mattingSensitivity").value);
      fd.append("chroma_softness", $("mattingSoftness").value);
      fd.append("despill_strength", $("mattingDespill").value);
      fd.append("erode_px", $("mattingErode").value);
      fd.append("sampling_mode", $("vidSamplingMode").value);
      fd.append("denoise_specks", $("mattingDenoiseSpecks").checked ? "true" : "false");

      $("btnUploadVideo").disabled = true;
      toast("正在拆帧并执行抠图，请稍候…");
      try {
        const res = await api(
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/actions/${encodeURIComponent(actionName)}/upload-video`,
          { method: "POST", body: fd }
        );
        state.currentProject = res.project;
        state.currentAction = res.action.name;
        renderAllViews();
        toast(`抠图完成！共提取 ${res.action.frames.length} 帧 (${res.action.matting_mode_used})`);
      } catch (err) {
        toast(err.message, true);
      } finally {
        $("btnUploadVideo").disabled = false;
      }
    };

    $("btnRematte").onclick = async () => {
      if (!state.currentProject) return;
      const actionName = $("vidActionName").value.trim() || state.currentAction;
      $("btnRematte").disabled = true;
      toast("正在用新参数重新抠图…");
      try {
        const res = await api(
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/actions/${encodeURIComponent(actionName)}/rematte`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              target_fps: Number($("vidTargetFps").value),
              max_frames: Number($("vidMaxFrames").value),
              start_sec: Number($("vidStartSec").value || 0),
              end_sec: Number($("vidEndSec").value || 0) > 0 ? Number($("vidEndSec").value) : null,
              mode: $("mattingMode").value,
              ai_model: $("mattingAiModel").value,
              key_color: $("mattingKeyColor").value,
              chroma_sensitivity: Number($("mattingSensitivity").value),
              chroma_softness: Number($("mattingSoftness").value),
              despill_strength: Number($("mattingDespill").value),
              erode_px: Number($("mattingErode").value),
              sampling_mode: $("vidSamplingMode").value,
              denoise_specks: $("mattingDenoiseSpecks").checked,
            }),
          }
        );
        state.currentProject = res.project;
        state.currentAction = res.action.name;
        renderAllViews();
        toast(`重新抠图完成 (${res.action.matting_mode_used})`);
      } catch (err) {
        toast(err.message, true);
      } finally {
        $("btnRematte").disabled = false;
      }
    };

    $("btnGoStep3").onclick = () => switchTab("step3");

    function getAct() {
      return state.currentProject && state.currentProject.actions[state.currentAction];
    }
    $("btnSelectAll").onclick = () => {
      const act = getAct();
      if (!act) return;
      act.frames.forEach((f) => (f.selected = true));
      renderStep3();
    };
    $("btnSelectEvery2").onclick = () => {
      const act = getAct();
      if (!act) return;
      act.frames.forEach((f, i) => (f.selected = i % 2 === 0));
      renderStep3();
    };
    $("btnDropLast").onclick = () => {
      const act = getAct();
      if (!act || act.frames.length < 2) return;
      act.frames[act.frames.length - 1].selected = false;
      renderStep3();
    };
    $("btnSaveSelection").onclick = async () => {
      const act = getAct();
      if (!act) return;
      const selected_indices = act.frames.filter((f) => f.selected).map((f) => f.index);
      const res = await api(
        `/api/projects/${encodeURIComponent(state.currentProject.id)}/actions/${encodeURIComponent(act.name)}/frames/select`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            selected_indices,
            fps: Number($("playFps").value),
            loop: $("playLoop").checked,
          }),
        }
      );
      state.currentProject = res.project;
      renderActionChips();
      toast(`已保存选帧（共保留 ${selected_indices.length} 帧）`);
    };

    $("btnPlayToggle").onclick = () => {
      state.playing = !state.playing;
      $("btnPlayToggle").textContent = state.playing ? "暂停" : "播放";
    };
    $("playtestModeToggle").onchange = (e) => {
      state.playtest.enabled = e.target.checked;
      state.playtest.x = 210;
      state.playtest.y = 300;
      state.playtest.vy = 0;
    };

    window.addEventListener("keydown", (e) => {
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
      const rigTab = $("tab-step6");
      if (rigTab && rigTab.classList.contains("active") && state.rigEditor.playtest.enabled) {
        if (["KeyW", "KeyA", "KeyS", "KeyD", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "KeyJ", "KeyK"].includes(e.code)) {
          e.preventDefault();
          state.rigEditor.playtest.keys.add(e.code);
        }
        if (e.code === "KeyJ") {
          state.rigEditor.playtest.attackKind = "attack";
          state.rigEditor.playtest.attackTimer = 0.64;
          state.rigEditor.animTime = 0;
        } else if (e.code === "KeyK") {
          state.rigEditor.playtest.attackKind = "attack_ranged";
          state.rigEditor.playtest.attackTimer = 0.42;
          state.rigEditor.animTime = 0;
        }
        return;
      }
      if (!state.playtest.enabled) return;
      state.playtest.keys.add(e.code);
      if (e.code === "Space" && state.playtest.y >= 299) {
        e.preventDefault();
        state.playtest.vy = -10.5;
      }
      if (e.code === "KeyJ") {
        state.playtest.attacking = true;
        state.playtest.attackTimer = 26;
      }
    });
    window.addEventListener("keyup", (e) => {
      state.playtest.keys.delete(e.code);
      if (state.rigEditor.playtest) state.rigEditor.playtest.keys.delete(e.code);
    });

    $("btnCloseMaskEditor").onclick = () => $("maskEditorCard").classList.add("hidden");
    $("btnBrushErase").onclick = () => {
      state.maskEditor.brushMode = "erase";
      $("btnBrushErase").className = "btn btn-sm btn-primary";
      $("btnBrushRestore").className = "btn btn-sm btn-outline";
    };
    $("btnBrushRestore").onclick = () => {
      state.maskEditor.brushMode = "restore";
      $("btnBrushRestore").className = "btn btn-sm btn-primary";
      $("btnBrushErase").className = "btn btn-sm btn-outline";
    };
    $("brushSize").oninput = (e) => ($("lblBrushSize").textContent = e.target.value);
    $("btnMaskReset").onclick = () => {
      if (state.maskEditor.actionName !== null) {
        openMaskEditor(state.maskEditor.actionName, state.maskEditor.seqIdx);
      }
    };

    const mc = $("maskCanvas");
    mc.addEventListener("pointerdown", (e) => {
      state.maskEditor.drawing = true;
      mc.setPointerCapture(e.pointerId);
      paintMaskAt(e.clientX, e.clientY);
    });
    mc.addEventListener("pointermove", (e) => {
      if (state.maskEditor.drawing) paintMaskAt(e.clientX, e.clientY);
    });
    mc.addEventListener("pointerup", () => (state.maskEditor.drawing = false));

    $("btnMaskSave").onclick = async () => {
      const { actionName, seqIdx, maskCanvas } = state.maskEditor;
      if (!maskCanvas || !state.currentProject) return;
      maskCanvas.toBlob(async (blob) => {
        const fd = new FormData();
        fd.append("mask", blob, "mask.png");
        try {
          const res = await api(
            `/api/projects/${encodeURIComponent(state.currentProject.id)}/actions/${encodeURIComponent(actionName)}/frames/${seqIdx}/mask`,
            { method: "POST", body: fd }
          );
          state.currentProject = res.project;
          renderAllViews();
          toast(`第 ${seqIdx} 帧遮罩已保存！`);
        } catch (err) {
          toast(err.message, true);
        }
      }, "image/png");
    };

    $("exportActionSelect").onchange = () => {
      const act = state.currentProject.actions[$("exportActionSelect").value];
      if (act) {
        $("exportFps").value = act.fps || 10;
        $("exportLoop").checked = act.loop !== false;
      }
    };
    $("btnExportBundle").onclick = async () => {
      if (!state.currentProject) return;
      const actionName = $("exportActionSelect").value;
      if (!actionName) { toast("暂无可导出的动作", true); return; }
      $("btnExportBundle").disabled = true;
      try {
        const res = await api(
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/actions/${encodeURIComponent(actionName)}/export`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              fps: Number($("exportFps").value),
              loop: $("exportLoop").checked,
              align_mode: $("exportAlignMode").value,
              padding: Number($("exportPadding").value),
              columns: Number($("exportColumns").value),
              godot_res_dir: $("exportGodotResDir").value.trim() || "res://assets/sprites",
              direct_write_godot: $("exportDirectGodot").checked,
            }),
          }
        );
        const m = res.metadata;
        const godotSyncTxt = (m.written_to_godot && m.written_to_godot.length > 0)
          ? `\n- 已直写本地 Godot (${m.written_to_godot.length} 个文件):\n  ${m.written_to_godot.join("\n  ")}`
          : "";
        $("exportResultBox").innerHTML = `
          <div><b>导出成功！</b> <a class="btn btn-sm btn-primary" href="${res.download_url}" download="${res.filename}">下载 ${res.filename}</a></div>
          <p style="margin:8px 0 6px;">
            共 <b>${m.frame_count}</b> 帧 · 单帧尺寸 <b>${m.cell_size.width}×${m.cell_size.height}</b> ·
            精灵图集 <b>${m.spritesheet.width}×${m.spritesheet.height}</b> (${m.spritesheet.columns}列×${m.spritesheet.rows}行)
          </p>
          <pre>Godot 4 接入清单：
- 图集文件: ${m.spritesheet.file}
- SpriteFrames: ${m.godot.tres_file}
- 默认引用路径: ${m.godot.expected_sheet_res_path}
- 脚底对齐建议: AnimatedSprite2D.offset.y = -${(m.cell_size.height / 2).toFixed(1)}${godotSyncTxt}

Unity / UE 提示：
- Unity Sprite Mode = Multiple, Cell Size = ${m.cell_size.width}×${m.cell_size.height}, Pivot = (${m.unity.pivot_normalized.x}, ${m.unity.pivot_normalized.y})
- Unreal Paper2D: ${m.unreal_paper2d.columns}×${m.unreal_paper2d.rows} Grid, ${m.fps} FPS</pre>
        `;
        const a = document.createElement("a");
        a.href = res.download_url;
        a.download = res.filename;
        a.click();
        toast("导出包已生成并开始下载！");
      } catch (err) {
        toast(err.message, true);
      } finally {
        $("btnExportBundle").disabled = false;
      }
    };

    $("btnExportAllBundle").onclick = async () => {
      if (!state.currentProject) return;
      $("btnExportAllBundle").disabled = true;
      try {
        const res = await api(
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/export-all`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              align_mode: $("exportAlignMode").value,
              padding: Number($("exportPadding").value),
              columns: Number($("exportColumns").value),
              godot_res_dir: $("exportGodotResDir").value.trim() || "res://assets/sprites",
              direct_write_godot: $("exportDirectGodot").checked,
            }),
          }
        );
        const m = res.metadata;
        const godotSyncTxt = (m.written_to_godot && m.written_to_godot.length > 0)
          ? `\n- 已直写本地 Godot (${m.written_to_godot.length} 个文件):\n  ${m.written_to_godot.join("\n  ")}`
          : "";
        $("exportResultBox").innerHTML = `
          <div><b>整角色 MultiMesh 合图导出成功！</b> <a class="btn btn-sm btn-primary" href="${res.download_url}" download="${res.filename}">下载 ${res.filename}</a></div>
          <p style="margin:8px 0 6px;">
            共 <b>${m.total_frames}</b> 帧 · 单帧 <b>${m.cell_size.width}×${m.cell_size.height}</b> ·
            大合图 <b>${m.atlas_size.width}×${m.atlas_size.height}</b> (${m.columns}×${m.rows})
          </p>
          <pre>多动作轨道：\n${JSON.stringify(m.animations, null, 2)}${godotSyncTxt}</pre>
        `;
        toast("MultiMesh 多动作合图导出成功！");
      } catch (err) {
        toast(err.message, true);
      } finally {
        $("btnExportAllBundle").disabled = false;
      }
    };

    $("btnRunStaticBatch").onclick = async () => {
      if (!state.currentProject) return;
      const files = $("batchFilesInput").files;
      if (!files || files.length === 0) {
        toast("请先选择至少 1 张需要处理的图片", true);
        return;
      }
      const fd = new FormData();
      for (const f of files) fd.append("files", f);
      fd.append("mode", $("batchMode").value);
      fd.append("target_size", $("batchTargetSize").value);
      fd.append("outline_hex", $("batchOutlineHex").value.trim());
      fd.append("outline_px", $("batchOutlinePx").value);
      fd.append("padding", $("batchPadding").value);
      fd.append("godot_res_dir", $("batchGodotResDir").value.trim() || "res://assets/icons");
      fd.append("direct_write_godot", $("batchDirectGodot").checked ? "true" : "false");

      $("btnRunStaticBatch").disabled = true;
      toast("正在执行批量抠图与规范化…");
      try {
        const res = await api(
          `/api/projects/${encodeURIComponent(state.currentProject.id)}/static-batch`,
          { method: "POST", body: fd }
        );
        state.currentProject = res.project;
        const syncMsg = (res.written_to_godot && res.written_to_godot.length)
          ? ` · 已直写 Godot (${res.written_to_godot.length} 个文件)`
          : "";
        $("batchResultMeta").innerHTML = `共处理 <b>${res.items.length}</b> 张资产${syncMsg} · <a class="btn btn-sm btn-primary" href="${res.download_url}" download="${res.filename}">下载 ${res.filename}</a>`;
        const grid = $("batchPreviewGrid");
        grid.innerHTML = "";
        res.items.forEach((it) => {
          const card = document.createElement("div");
          card.className = "frame-card selected";
          card.innerHTML = `
            <div class="frame-thumb checkerboard"><img src="${fileUrl(state.currentProject.id, it.rel_path)}" /></div>
            <div class="frame-foot"><span>${it.filename}</span><span>${it.width}×${it.height}</span></div>
          `;
          grid.appendChild(card);
        });
        toast(`批量处理完成（${res.items.length} 张）！`);
      } catch (err) {
        toast(err.message, true);
      } finally {
        $("btnRunStaticBatch").disabled = false;
      }
    };

    wireRigEvents();

    $("btnOpenSettings").onclick = () => $("settingsModal").classList.remove("hidden");
    $("btnCloseSettings").onclick = () => $("settingsModal").classList.add("hidden");
    $("btnSaveSettings").onclick = async () => {
      const res = await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          default_provider: $("setDefaultProvider").value,
          gemini_api_key: $("setGeminiKey").value,
          gemini_base_url: $("setGeminiBaseUrl").value,
          gemini_image_model: $("setGeminiImageModel").value,
          veo_model: $("setVeoModel").value,
          custom_http_url: $("setCustomUrl").value,
          custom_http_key: $("setCustomKey").value,
          godot_res_dir: $("setGodotResDir").value,
          godot_project_dir: $("setGodotProjectDir").value.trim(),
        }),
      });
      $("exportGodotResDir").value = res.settings.godot_res_dir;
      $("settingsModal").classList.add("hidden");
      toast("API 与引擎设置已保存");
    };
  }

  // ---- Step 6: 2D Rigging Editor (Parts + Skinned Polygon2D Mesh) ----
  function getActiveRigMode(rig) {
    if (!rig) return "parts";
    if (rig.rig_mode === "skinned_mesh" && rig.skinned_mesh) return "skinned_mesh";
    if (rig.parts && rig.parts.length > 0) return "parts";
    if (rig.skinned_mesh) return "skinned_mesh";
    return "parts";
  }

  function classifyRigRole(name, isRoot, facing = "side_right") {
    const n = String(name || "").toLowerCase().trim();
    if (isRoot || n.includes("torso") || n.includes("pelvis") || n === "root") return "root";
    if (n.includes("chest") || n.includes("spine")) return "chest";
    if (n.includes("head")) return "head";
    if (n.includes("tail")) return "tail";
    if (n.includes("hat") || n.includes("helmet")) return "hat";
    if (n.includes("weapon") || n.includes("sword") || n.includes("gun")) return "weapon";
    if (n.includes("cape") || n.includes("cloak") || n.includes("scabbard")) return "cape";
    if (n.includes("leg_l") || n.includes("thigh_l")) return (n.includes("lower") || n.includes("calf") || n.includes("shin")) ? "leg_l_lower" : "leg_l_upper";
    if (n.includes("leg_r") || n.includes("thigh_r")) return (n.includes("lower") || n.includes("calf") || n.includes("shin")) ? "leg_r_lower" : "leg_r_upper";
    if (n.includes("arm_front") || n.includes("hand_front")) return (n.includes("lower") || n.includes("forearm")) ? "arm_front_lower" : "arm_front_upper";
    if (n.includes("arm_back")) return (n.includes("lower") || n.includes("forearm")) ? "arm_back_lower" : "arm_back_upper";
    if (n.includes("arm_l")) {
      const isLow = n.includes("lower") || n.includes("forearm");
      if (facing === "side_left") return isLow ? "arm_front_lower" : "arm_front_upper";
      return isLow ? "arm_back_lower" : "arm_back_upper";
    }
    if (n.includes("arm_r")) {
      const isLow = n.includes("lower") || n.includes("forearm");
      return isLow ? "arm_front_lower" : "arm_front_upper";
    }
    return "other";
  }

  function applyEase(alpha, mode) {
    const a = Math.max(0, Math.min(1, alpha));
    if (mode === "out") return 1 - Math.pow(1 - a, 3);
    if (mode === "in") return a * a * a;
    if (mode === "snap") return 1 - Math.pow(1 - a, 5);
    if (mode === "inOut") return 0.5 - 0.5 * Math.cos(Math.PI * a);
    if (mode === "backOut") {
      const c1 = 1.70158, c3 = c1 + 1;
      return 1 + c3 * Math.pow(a - 1, 3) + c1 * Math.pow(a - 1, 2);
    }
    if (mode === "hold") return a < 0.85 ? 0 : (a - 0.85) / 0.15;
    return a;
  }

  function samplePiecewise(times, vals, t, duration, loop, eases = null) {
    const localT = loop ? ((t % duration) + duration) % duration : Math.min(t, duration);
    for (let i = 0; i < times.length - 1; i++) {
      if (localT >= times[i] && localT <= times[i + 1]) {
        const span = Math.max(1e-6, times[i + 1] - times[i]);
        const raw = (localT - times[i]) / span;
        const mode = Array.isArray(eases) ? eases[i] : eases;
        const alpha = applyEase(raw, mode);
        return vals[i] + (vals[i + 1] - vals[i]) * alpha;
      }
    }
    return vals[vals.length - 1] || 0;
  }

  function evalRigAnim(mode, t, role, facing = "side_right", charH = 400, isSkinnedMesh = false, rigFlags = null) {
    if (!mode || mode === "pose") return { dx: 0, dy: 0, rot: 0, sx: 1, sy: 1 };
    const dir = facing === "side_left" ? -1 : 1;
    const isCardinalFB = facing === "front" || facing === "back";
    const hRef = Math.max(60, Number(charH) || 400);
    const hasLowerLegs = rigFlags ? Boolean(rigFlags.hasLowerLegs) : true;
    const hasLowerArms = rigFlags ? Boolean(rigFlags.hasLowerArms) : true;

    if (mode === "idle") {
      const times = [0, 0.24, 0.56, 0.80, 1.0];
      const dur = 1.0;
      const breathEases = ["out", "inOut", "in", "out"];
      if (role === "root") {
        return {
          dx: 0,
          dy: samplePiecewise(times, [-0.008 * hRef, -0.002 * hRef, 0.006 * hRef, -0.002 * hRef, -0.008 * hRef], t, dur, true, breathEases),
          rot: samplePiecewise(
            times,
            isCardinalFB
              ? [-0.016, 0, 0.016, 0, -0.016]
              : [-0.012 * dir, 0.006 * dir, 0.020 * dir, 0.006 * dir, -0.012 * dir],
            t,
            dur,
            true,
            breathEases
          ),
          sx: samplePiecewise(times, [0.985, 1.005, 1.030, 1.005, 0.985], t, dur, true, breathEases),
          sy: samplePiecewise(times, [1.018, 0.996, 0.970, 0.996, 1.018], t, dur, true, breathEases),
        };
      }
      if (role === "chest") {
        return {
          dx: 0,
          dy: 0,
          rot: samplePiecewise(
            times,
            isCardinalFB ? [0.016, 0, -0.016, 0, 0.016] : [0.016 * dir, -0.008 * dir, -0.028 * dir, -0.008 * dir, 0.016 * dir],
            t,
            dur,
            true,
            breathEases
          ),
        };
      }
      if (role === "head") {
        return {
          dx: 0,
          dy: samplePiecewise(times, [-0.006 * hRef, 0, 0.007 * hRef, 0, -0.006 * hRef], t - 0.14, dur, true, "inOut"),
          rot: samplePiecewise(
            times,
            isCardinalFB ? [-0.026, 0, 0.026, 0, -0.026] : [-0.028 * dir, 0.006 * dir, 0.036 * dir, 0.006 * dir, -0.028 * dir],
            t - 0.14,
            dur,
            true,
            "inOut"
          ),
        };
      }
      if (role === "arm_front_upper" || role === "arm_back_upper") {
        let vals;
        if (!hasLowerArms && !isCardinalFB) {
          const bias = (role === "arm_front_upper" ? -0.08 : 0.06) * dir;
          const sway = (role === "arm_front_upper" ? 0.06 : -0.05) * dir;
          vals = [bias - sway, bias, bias + sway, bias, bias - sway];
        } else {
          const s = role.includes("front") ? 1 : (isCardinalFB ? -1 : -0.8);
          vals = [-0.07 * s, 0, 0.07 * s, 0, -0.07 * s];
        }
        return { dx: 0, dy: 0, rot: samplePiecewise(times, vals, t - 0.10, dur, true, "inOut") };
      }
      if (role === "arm_front_lower" || role === "arm_back_lower") {
        let vals;
        if (isCardinalFB) {
          const s = role.includes("front") ? 1 : -1;
          vals = [-0.04 * s, 0.04 * s, 0.09 * s, 0.04 * s, -0.04 * s];
        } else {
          vals = isSkinnedMesh
            ? [-0.06 * dir, -0.12 * dir, -0.16 * dir, -0.10 * dir, -0.06 * dir]
            : [-0.10 * dir, -0.16 * dir, -0.22 * dir, -0.14 * dir, -0.10 * dir];
        }
        return { dx: 0, dy: 0, rot: samplePiecewise(times, vals, t - 0.10, dur, true, "inOut") };
      }
      if (role === "cape" || role === "tail") {
        const amp = role === "tail" ? 0.20 : 0.14;
        return {
          dx: 0,
          dy: 0,
          rot: samplePiecewise(times, [-amp * 0.5 * dir, amp * 0.35 * dir, amp * dir, amp * 0.2 * dir, -amp * 0.5 * dir], t - 0.22, dur, true, "inOut"),
        };
      }
      return { dx: 0, dy: 0, rot: 0 };
    }

    if (mode === "walk") {
      const times = [0, 0.125, 0.25, 0.375, 0.50];
      const dur = 0.50;
      const bounce = (isCardinalFB ? -0.038 : -0.032) * hRef;
      const bounceEases = ["in", "out", "in", "out"];
      if (role === "root") {
        return {
          dx: 0,
          dy: samplePiecewise(times, [bounce, 0.003 * hRef, bounce, 0.003 * hRef, bounce], t, dur, true, bounceEases),
          rot: samplePiecewise(
            times,
            isCardinalFB ? [-0.075, 0, 0.075, 0, -0.075] : [0.035 * dir, 0.075 * dir, 0.035 * dir, 0.075 * dir, 0.035 * dir],
            t,
            dur,
            true,
            "inOut"
          ),
          sx: samplePiecewise(times, [0.965, 1.045, 0.965, 1.045, 0.965], t, dur, true, bounceEases),
          sy: samplePiecewise(times, [1.038, 0.955, 1.038, 0.955, 1.038], t, dur, true, bounceEases),
        };
      }
      if (role === "chest") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0.025 * dir, -0.02 * dir, 0.025 * dir, -0.02 * dir, 0.025 * dir], t, dur, true, "inOut") };
      if (role === "head") {
        const hv = isCardinalFB ? [0.05, 0, -0.05, 0, 0.05] : [-0.045 * dir, 0.025 * dir, -0.045 * dir, 0.025 * dir, -0.045 * dir];
        return {
          dx: 0,
          dy: samplePiecewise(times, [-0.008 * hRef, 0.009 * hRef, -0.008 * hRef, 0.009 * hRef, -0.008 * hRef], t - 0.07, dur, true, "inOut"),
          rot: samplePiecewise(times, hv, t - 0.07, dur, true, "inOut"),
        };
      }
      if (role === "cape" || role === "tail") {
        const tv = isSkinnedMesh ? [0.16 * dir, -0.09 * dir, 0.16 * dir, -0.09 * dir, 0.16 * dir] : [0.22 * dir, -0.12 * dir, 0.22 * dir, -0.12 * dir, 0.22 * dir];
        return { dx: 0, dy: 0, rot: samplePiecewise(times, tv, t - 0.10, dur, true, "inOut") };
      }
      if (isCardinalFB) {
        if (role === "leg_l_upper") {
          return {
            dx: 0,
            dy: !hasLowerLegs ? samplePiecewise(times, [-0.016 * hRef, 0, 0, 0, -0.016 * hRef], t, dur, true, "inOut") : 0,
            rot: samplePiecewise(times, [-0.20, 0, 0.20, 0, -0.20], t, dur, true, "inOut"),
            sy: !hasLowerLegs ? samplePiecewise(times, [0.94, 1.0, 1.0, 1.0, 0.94], t, dur, true, "inOut") : 1,
          };
        }
        if (role === "leg_r_upper") {
          return {
            dx: 0,
            dy: !hasLowerLegs ? samplePiecewise(times, [0, 0, -0.016 * hRef, 0, 0], t, dur, true, "inOut") : 0,
            rot: samplePiecewise(times, [0.20, 0, -0.20, 0, 0.20], t, dur, true, "inOut"),
            sy: !hasLowerLegs ? samplePiecewise(times, [1.0, 1.0, 0.94, 1.0, 1.0], t, dur, true, "inOut") : 1,
          };
        }
        if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0.20, 0, -0.20, 0, 0.20], t, dur, true, "inOut") };
        if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [-0.20, 0, 0.20, 0, -0.20], t, dur, true, "inOut") };
        return { dx: 0, dy: 0, rot: 0 };
      }
      if (isSkinnedMesh) {
        if (role === "leg_l_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.20 * dir, -0.04 * dir, -0.22 * dir, 0], t, dur, true, "inOut") };
        if (role === "leg_l_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0.03 * dir, 0.12 * dir, 0.26 * dir, 0.04 * dir, 0.03 * dir], t, dur, true, "inOut") };
        if (role === "leg_r_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [-0.04 * dir, -0.22 * dir, 0, 0.20 * dir, -0.04 * dir], t, dur, true, "inOut") };
        if (role === "leg_r_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0.26 * dir, 0.04 * dir, 0.03 * dir, 0.12 * dir, 0.26 * dir], t, dur, true, "inOut") };
        if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.20 * dir, 0, 0.18 * dir, 0], t, dur, true, "inOut") };
        if (role === "arm_front_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [-0.22 * dir, -0.40 * dir, -0.14 * dir, -0.06 * dir, -0.22 * dir], t, dur, true, "inOut") };
        if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.18 * dir, 0, -0.20 * dir, 0], t, dur, true, "inOut") };
        if (role === "arm_back_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [-0.14 * dir, -0.06 * dir, -0.22 * dir, -0.40 * dir, -0.14 * dir], t, dur, true, "inOut") };
        return { dx: 0, dy: 0, rot: 0 };
      }
      if (!hasLowerLegs) {
        if (role === "leg_l_upper") {
          return {
            dx: 0,
            dy: samplePiecewise(times, [0, -0.006 * hRef, -0.022 * hRef, 0, 0], t, dur, true, "inOut"),
            rot: samplePiecewise(times, [0.03 * dir, 0.36 * dir, -0.07 * dir, -0.38 * dir, 0.03 * dir], t, dur, true, "inOut"),
            sx: samplePiecewise(times, [1.0, 1.01, 1.02, 1.0, 1.0], t, dur, true, "inOut"),
            sy: samplePiecewise(times, [1.0, 0.97, 0.92, 1.0, 1.0], t, dur, true, "inOut"),
          };
        }
        if (role === "leg_r_upper") {
          return {
            dx: 0,
            dy: samplePiecewise(times, [-0.022 * hRef, 0, 0, -0.006 * hRef, -0.022 * hRef], t, dur, true, "inOut"),
            rot: samplePiecewise(times, [-0.07 * dir, -0.38 * dir, 0.03 * dir, 0.36 * dir, -0.07 * dir], t, dur, true, "inOut"),
            sx: samplePiecewise(times, [1.02, 1.0, 1.0, 1.01, 1.02], t, dur, true, "inOut"),
            sy: samplePiecewise(times, [0.92, 1.0, 1.0, 0.97, 0.92], t, dur, true, "inOut"),
          };
        }
      } else {
        if (role === "leg_l_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.28 * dir, -0.06 * dir, -0.30 * dir, 0], t, dur, true, "inOut") };
        if (role === "leg_l_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0.04 * dir, 0.18 * dir, 0.46 * dir, 0.06 * dir, 0.04 * dir], t, dur, true, "inOut") };
        if (role === "leg_r_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [-0.06 * dir, -0.30 * dir, 0, 0.28 * dir, -0.06 * dir], t, dur, true, "inOut") };
        if (role === "leg_r_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0.46 * dir, 0.06 * dir, 0.04 * dir, 0.18 * dir, 0.46 * dir], t, dur, true, "inOut") };
      }
      if (!hasLowerArms) {
        if (role === "arm_front_upper") {
          return {
            dx: samplePiecewise(times, [0, 0.006 * hRef * dir, 0, -0.006 * hRef * dir, 0], t, dur, true, "inOut"),
            dy: samplePiecewise(times, [0, -0.005 * hRef, 0, -0.005 * hRef, 0], t, dur, true, "inOut"),
            rot: samplePiecewise(times, [-0.06 * dir, -0.44 * dir, -0.06 * dir, 0.36 * dir, -0.06 * dir], t, dur, true, "inOut"),
          };
        }
        if (role === "arm_back_upper") {
          return {
            dx: samplePiecewise(times, [0, -0.006 * hRef * dir, 0, 0.006 * hRef * dir, 0], t, dur, true, "inOut"),
            dy: samplePiecewise(times, [0, -0.005 * hRef, 0, -0.005 * hRef, 0], t, dur, true, "inOut"),
            rot: samplePiecewise(times, [-0.06 * dir, 0.36 * dir, -0.06 * dir, -0.44 * dir, -0.06 * dir], t, dur, true, "inOut"),
          };
        }
      } else {
        if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.32 * dir, 0, 0.30 * dir, 0], t, dur, true, "inOut") };
        if (role === "arm_front_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [-0.36 * dir, -0.68 * dir, -0.24 * dir, -0.10 * dir, -0.36 * dir], t, dur, true, "inOut") };
        if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.30 * dir, 0, -0.32 * dir, 0], t, dur, true, "inOut") };
        if (role === "arm_back_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [-0.24 * dir, -0.10 * dir, -0.36 * dir, -0.68 * dir, -0.24 * dir], t, dur, true, "inOut") };
      }
      return { dx: 0, dy: 0, rot: 0 };
    }

    if (mode === "attack_ranged") {
      const times = [0, 0.07, 0.13, 0.24, 0.42];
      const eases = ["out", "snap", "out", "backOut"];
      const dur = 0.42;
      const cycT = ((t % 0.62) + 0.62) % 0.62;
      const aimA = isCardinalFB ? -0.65 : -1.22;
      const kickA = isCardinalFB ? -0.98 : -1.58;
      const frontLegUp = facing === "side_left" ? "leg_l_upper" : "leg_r_upper";
      const backLegUp = facing === "side_left" ? "leg_r_upper" : "leg_l_upper";
      if (role === "root") {
        if (isCardinalFB) {
          return {
            dx: 0,
            dy: samplePiecewise(times, [0, -0.006 * hRef, 0.016 * hRef, 0.006 * hRef, 0], cycT, dur, false, eases),
            rot: samplePiecewise(times, [0, -0.02, 0.04, 0.015, 0], cycT, dur, false, eases),
            sx: samplePiecewise(times, [1, 0.975, 1.065, 0.99, 1], cycT, dur, false, eases),
            sy: samplePiecewise(times, [1, 1.025, 0.935, 1.01, 1], cycT, dur, false, eases),
          };
        }
        return {
          dx: samplePiecewise(times, [0, 0.010 * hRef * dir, -0.038 * hRef * dir, -0.016 * hRef * dir, 0], cycT, dur, false, eases),
          dy: samplePiecewise(times, [0, 0.004 * hRef, 0.014 * hRef, 0.006 * hRef, 0], cycT, dur, false, eases),
          rot: samplePiecewise(times, [0, 0.03 * dir, -0.10 * dir, -0.04 * dir, 0], cycT, dur, false, eases),
          sx: samplePiecewise(times, [1, 0.975, 1.065, 0.99, 1], cycT, dur, false, eases),
          sy: samplePiecewise(times, [1, 1.025, 0.935, 1.01, 1], cycT, dur, false, eases),
        };
      }
      if (role === "chest") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.04 * dir, -0.10 * dir, -0.04 * dir, 0], cycT, dur, false, eases) };
      if (role === "head") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.03 * dir, 0.08 * dir, 0.03 * dir, 0], cycT, dur, false, eases) };
      if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, aimA * dir, kickA * dir, (aimA - 0.12) * dir, 0], cycT, dur, false, eases) };
      if (role === "arm_front_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.18 * dir, -0.45 * dir, -0.22 * dir, 0], cycT, dur, false, eases) };
      if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.55 * dir, -0.78 * dir, -0.48 * dir, 0], cycT, dur, false, eases) };
      if (role === "arm_back_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.42 * dir, -0.60 * dir, -0.35 * dir, 0], cycT, dur, false, eases) };
      if (role === frontLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.06 * dir, -0.14 * dir, -0.08 * dir, 0], cycT, dur, false, eases) };
      if (role === backLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.08 * dir, 0.18 * dir, 0.10 * dir, 0], cycT, dur, false, eases) };
      if (role === "cape" || role === "tail") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.06 * dir, -0.28 * dir, -0.12 * dir, 0], cycT, dur, false, eases) };
      return { dx: 0, dy: 0, rot: 0 };
    }

    if (mode === "attack") {
      // 饥荒 / 咩咩启示录节奏：蓄力压扁(0->0.14s) -> 短暂定格蓄势(0.14->0.20s) -> 极速挥砍拉伸(0.20->0.25s) -> 命中顿帧压扁(0.25->0.34s) -> 弹性回弹(0.34->0.56s)
      const times = [0, 0.14, 0.20, 0.25, 0.34, 0.56];
      const eases = ["out", "hold", "snap", "hold", "backOut"];
      const dur = 0.56;
      const cycT = ((t % 0.88) + 0.88) % 0.88;
      const frontLegUp = facing === "side_left" ? "leg_l_upper" : "leg_r_upper";
      const frontLegLow = facing === "side_left" ? "leg_l_lower" : "leg_r_lower";
      const backLegUp = facing === "side_left" ? "leg_r_upper" : "leg_l_upper";
      const backLegLow = facing === "side_left" ? "leg_r_lower" : "leg_l_lower";
      if (isCardinalFB) {
        const dyLift = (isSkinnedMesh ? -0.014 : -0.022) * hRef;
        const dySlam = (isSkinnedMesh ? 0.024 : 0.036) * hRef;
        if (role === "root") {
          return {
            dx: 0,
            dy: samplePiecewise(times, [0, dyLift, dyLift, dySlam, dySlam * 0.90, 0], cycT, dur, false, eases),
            rot: samplePiecewise(times, [0, -0.07, -0.09, 0.09, 0.07, 0], cycT, dur, false, eases),
            sx: samplePiecewise(times, [1, 1.06, 1.08, 0.94, 1.08, 1], cycT, dur, false, eases),
            sy: samplePiecewise(times, [1, 0.94, 0.92, 1.06, 0.92, 1], cycT, dur, false, eases),
          };
        }
        if (role === "chest") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.08, -0.10, 0.11, 0.08, 0], cycT, dur, false, eases) };
        if (role === "head") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.06, 0.08, -0.09, -0.06, 0], cycT, dur, false, eases) };
        if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, isSkinnedMesh ? [0, -1.20, -1.35, 0.45, 0.35, 0] : [0, -2.35, -2.55, 0.55, 0.42, 0], cycT, dur, false, eases) };
        if (role === "arm_front_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, isSkinnedMesh ? [0, -0.65, -0.75, 0.25, 0.15, 0] : [0, -0.95, -1.05, 0.30, 0.15, 0], cycT, dur, false, eases) };
        if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.40, 0.46, -0.35, -0.25, 0], cycT, dur, false, eases) };
        if (role === "arm_back_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.30, 0.35, -0.22, -0.14, 0], cycT, dur, false, eases) };
        if (role === frontLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.06, 0.08, -0.14, -0.11, 0], cycT, dur, false, eases) };
        if (role === frontLegLow) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.05, -0.06, 0.10, 0.08, 0], cycT, dur, false, eases) };
        if (role === backLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.06, -0.08, 0.14, 0.11, 0], cycT, dur, false, eases) };
        if (role === backLegLow) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.05, 0.06, -0.10, -0.08, 0], cycT, dur, false, eases) };
        if (role === "cape" || role === "tail") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.22, -0.28, 0.50, 0.40, 0], cycT, dur, false, eases) };
        return { dx: 0, dy: 0, rot: 0 };
      }
      if (isSkinnedMesh) {
        if (role === "root") {
          return {
            dx: samplePiecewise(times, [0, -0.026 * hRef * dir, -0.032 * hRef * dir, 0.060 * hRef * dir, 0.052 * hRef * dir, 0], cycT, dur, false, eases),
            dy: samplePiecewise(times, [0, 0.016 * hRef, 0.020 * hRef, 0.028 * hRef, 0.024 * hRef, 0], cycT, dur, false, eases),
            rot: samplePiecewise(times, [0, -0.09 * dir, -0.11 * dir, 0.14 * dir, 0.11 * dir, 0], cycT, dur, false, eases),
            sx: samplePiecewise(times, [1, 1.055, 1.075, 0.945, 1.075, 1], cycT, dur, false, eases),
            sy: samplePiecewise(times, [1, 0.945, 0.930, 1.055, 0.930, 1], cycT, dur, false, eases),
          };
        }
        if (role === "chest") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.08 * dir, -0.10 * dir, 0.14 * dir, 0.11 * dir, 0], cycT, dur, false, eases) };
        if (role === "head") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.08 * dir, 0.10 * dir, -0.11 * dir, -0.08 * dir, 0], cycT, dur, false, eases) };
        if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -1.25 * dir, -1.40 * dir, 0.18 * dir, 0.08 * dir, 0], cycT, dur, false, eases) };
        if (role === "arm_front_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.78 * dir, -0.88 * dir, 0.12 * dir, -0.05 * dir, 0], cycT, dur, false, eases) };
        if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.22 * dir, -0.28 * dir, 0.45 * dir, 0.36 * dir, 0], cycT, dur, false, eases) };
        if (role === "arm_back_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.58 * dir, -0.64 * dir, -0.10 * dir, -0.22 * dir, 0], cycT, dur, false, eases) };
        if (role === frontLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.12 * dir, -0.16 * dir, -0.34 * dir, -0.30 * dir, 0], cycT, dur, false, eases) };
        if (role === frontLegLow) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.18 * dir, 0.22 * dir, 0.30 * dir, 0.25 * dir, 0], cycT, dur, false, eases) };
        if (role === backLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.12 * dir, 0.16 * dir, 0.26 * dir, 0.22 * dir, 0], cycT, dur, false, eases) };
        if (role === backLegLow) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.14 * dir, 0.18 * dir, 0.08 * dir, 0.10 * dir, 0], cycT, dur, false, eases) };
        if (role === "cape" || role === "tail") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.16 * dir, -0.22 * dir, 0.42 * dir, 0.34 * dir, 0], cycT, dur, false, eases) };
        return { dx: 0, dy: 0, rot: 0 };
      }
      const comboIdx = Math.floor(Math.max(0, t) / 0.88) % 2;
      const isHit2 = !hasLowerArms && !isCardinalFB && !isSkinnedMesh && comboIdx === 1;
      if (role === "root") {
        return {
          dx: samplePiecewise(times, [0, -0.035 * hRef * dir, -0.042 * hRef * dir, 0.085 * hRef * dir, 0.072 * hRef * dir, 0], cycT, dur, false, eases),
          dy: samplePiecewise(times, [0, 0.020 * hRef, 0.024 * hRef, isHit2 ? 0.034 * hRef : 0.030 * hRef, isHit2 ? 0.028 * hRef : 0.026 * hRef, 0], cycT, dur, false, eases),
          rot: samplePiecewise(times, [0, -0.11 * dir, -0.14 * dir, isHit2 ? 0.19 * dir : 0.17 * dir, isHit2 ? 0.14 * dir : 0.13 * dir, 0], cycT, dur, false, eases),
          sx: samplePiecewise(times, [1, 1.06, 1.08, 0.94, 1.09, 1], cycT, dur, false, eases),
          sy: samplePiecewise(times, [1, 0.94, 0.92, 1.06, 0.92, 1], cycT, dur, false, eases),
        };
      }
      if (role === "chest") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.09 * dir, -0.12 * dir, 0.17 * dir, 0.13 * dir, 0], cycT, dur, false, eases) };
      if (role === "head") {
        return {
          dx: 0,
          dy: samplePiecewise(times, [0, 0.008 * hRef, 0.010 * hRef, -0.006 * hRef, 0.009 * hRef, 0], cycT, dur, false, eases),
          rot: samplePiecewise(times, [0, 0.09 * dir, 0.11 * dir, -0.13 * dir, -0.09 * dir, 0], cycT, dur, false, eases),
        };
      }
      if (!hasLowerArms) {
        if (comboIdx === 0) {
          // Hit 1: 自下而上撩斩 (Rising Slash — zero face clipping)
          if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.78 * dir, 0.95 * dir, -1.60 * dir, -1.45 * dir, 0], cycT, dur, false, eases) };
          if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.55 * dir, -0.72 * dir, 0.68 * dir, 0.55 * dir, 0], cycT, dur, false, eases) };
        } else {
          // Hit 2: 自上而下斜劈 (Downward Cross-Slash — lifts in front of shoulder, zero face clipping)
          if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -1.55 * dir, -1.75 * dir, 0.52 * dir, 0.38 * dir, 0], cycT, dur, false, eases) };
          if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.45 * dir, 0.60 * dir, -0.65 * dir, -0.50 * dir, 0], cycT, dur, false, eases) };
        }
      } else {
        if (role === "arm_front_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -2.55 * dir, -2.75 * dir, 0.38 * dir, 0.22 * dir, 0], cycT, dur, false, eases) };
        if (role === "arm_front_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -1.10 * dir, -1.20 * dir, 0.20 * dir, -0.10 * dir, 0], cycT, dur, false, eases) };
        if (role === "arm_back_upper") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.35 * dir, -0.45 * dir, 0.72 * dir, 0.56 * dir, 0], cycT, dur, false, eases) };
        if (role === "arm_back_lower") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.75 * dir, -0.90 * dir, -0.15 * dir, -0.30 * dir, 0], cycT, dur, false, eases) };
      }
      if (!hasLowerLegs) {
        if (role === frontLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.14 * dir, -0.18 * dir, -0.40 * dir, -0.35 * dir, 0], cycT, dur, false, eases) };
        if (role === backLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.12 * dir, 0.16 * dir, 0.32 * dir, 0.28 * dir, 0], cycT, dur, false, eases) };
      } else {
        if (role === frontLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.22 * dir, -0.28 * dir, -0.58 * dir, -0.50 * dir, 0], cycT, dur, false, eases) };
        if (role === frontLegLow) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.28 * dir, 0.34 * dir, 0.48 * dir, 0.42 * dir, 0], cycT, dur, false, eases) };
        if (role === backLegUp) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.18 * dir, 0.22 * dir, 0.38 * dir, 0.34 * dir, 0], cycT, dur, false, eases) };
        if (role === backLegLow) return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, 0.20 * dir, 0.26 * dir, 0.12 * dir, 0.10 * dir, 0], cycT, dur, false, eases) };
      }
      if (role === "cape" || role === "tail") return { dx: 0, dy: 0, rot: samplePiecewise(times, [0, -0.24 * dir, -0.30 * dir, 0.56 * dir, 0.44 * dir, 0], cycT, dur, false, eases) };
      return { dx: 0, dy: 0, rot: 0 };
    }
    return { dx: 0, dy: 0, rot: 0, sx: 1, sy: 1 };
  }

  function mulMat2D(m1, m2) {
    return [
      m1[0] * m2[0] + m1[2] * m2[1],
      m1[1] * m2[0] + m1[3] * m2[1],
      m1[0] * m2[2] + m1[2] * m2[3],
      m1[1] * m2[2] + m1[3] * m2[3],
      m1[0] * m2[4] + m1[2] * m2[5] + m1[4],
      m1[1] * m2[4] + m1[3] * m2[5] + m1[5],
    ];
  }

  function applyMat2D(m, x, y) {
    return [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
  }

  function computeRigTransforms(items, animMode, t, facing, testRots, charH = 400, isSkinnedMesh = false, groundAnchor = null) {
    const byId = new Map(items.map((x) => [x.id, x]));
    const childrenMap = new Map();
    const roots = [];
    let hasLowerLegs = false;
    let hasLowerArms = false;
    items.forEach((it) => {
      const r = classifyRigRole(it.name || it.id, !it.parent_id, facing);
      if (r === "leg_l_lower" || r === "leg_r_lower") hasLowerLegs = true;
      if (r === "arm_front_lower" || r === "arm_back_lower") hasLowerArms = true;
      if (it.parent_id && byId.has(it.parent_id) && it.parent_id !== it.id) {
        if (!childrenMap.has(it.parent_id)) childrenMap.set(it.parent_id, []);
        childrenMap.get(it.parent_id).push(it);
      } else {
        roots.push(it);
      }
    });
    const rigFlags = { hasLowerLegs, hasLowerArms };

    const result = new Map();
    const visited = new Set();

    function visit(item, parentM, parentPos, isRootNode) {
      if (visited.has(item.id)) return;
      visited.add(item.id);
      const role = classifyRigRole(item.name || item.id, isRootNode, facing);
      const anim = evalRigAnim(animMode, t, role, facing, charH, isSkinnedMesh, rigFlags);
      const manualRad = (((testRots && testRots[item.id]) || 0) * Math.PI) / 180;
      const rot = anim.rot + manualRad;
      const cos = Math.cos(rot), sin = Math.sin(rot);
      const dx = Number(anim.dx || 0);
      const dy = Number(anim.dy || 0);
      const relX = Number(item.pos_x || 0) - parentPos[0] + dx;
      const relY = Number(item.pos_y || 0) - parentPos[1] + dy;
      const bsx = Number(anim.sx ?? 1);
      const bsy = Number(anim.sy ?? 1);
      const localM = !isRootNode
        ? [cos * bsx, sin * bsx, -sin * bsy, cos * bsy, relX, relY]
        : [cos, sin, -sin, cos, relX, relY];
      let M;
      if (isRootNode) {
        const sx = bsx;
        const sy = bsy;
        if (sx !== 1 || sy !== 1) {
          const [gx, gy] = groundAnchor || [Number(item.pos_x || 0), Number(item.pos_y || 0) + charH * 0.35];
          const G = [sx, 0, 0, sy, gx * (1 - sx), gy * (1 - sy)];
          const scaledLocal = mulMat2D(G, localM);
          M = parentM ? mulMat2D(parentM, scaledLocal) : scaledLocal;
        } else {
          M = parentM ? mulMat2D(parentM, localM) : localM;
        }
      } else {
        M = parentM ? mulMat2D(parentM, localM) : localM;
      }
      const restInv = [1, 0, 0, 1, -Number(item.pos_x || 0), -Number(item.pos_y || 0)];
      const S = mulMat2D(M, restInv);
      result.set(item.id, { M, S, worldPos: [M[4], M[5]], role, anim });

      (childrenMap.get(item.id) || []).forEach((ch) => {
        visit(ch, M, [Number(item.pos_x || 0), Number(item.pos_y || 0)], false);
      });
    }

    roots.forEach((r) => visit(r, null, [0, 0], true));
    items.forEach((it) => {
      if (!visited.has(it.id)) visit(it, null, [0, 0], true);
    });
    return result;
  }

  function getRigViewport(rig, canvas) {
    if (state.rigEditor.dragging && state.rigEditor.dragViewport) {
      return state.rigEditor.dragViewport;
    }
    const sw = (rig && rig.sheet_size && rig.sheet_size[0]) || 1024;
    const sh = (rig && rig.sheet_size && rig.sheet_size[1]) || 1024;
    let minX = 0, minY = 0, maxX = sw, maxY = sh;
    const activeMode = getActiveRigMode(rig);

    if (activeMode === "skinned_mesh" && rig && rig.skinned_mesh) {
      const bb = rig.skinned_mesh.sheet_bbox;
      if (bb && bb.length === 4 && bb[2] > 0 && bb[3] > 0) {
        [minX, minY] = [bb[0], bb[1]];
        maxX = bb[0] + bb[2];
        maxY = bb[1] + bb[3];
      }
    } else if (rig && rig.parts && rig.parts.length > 0) {
      minX = Infinity; minY = Infinity; maxX = -Infinity; maxY = -Infinity;
      rig.parts.forEach((pt) => {
        const lx = Number(pt.pos_x || 0) - Number(pt.pivot_x || 0);
        const ty = Number(pt.pos_y || 0) - Number(pt.pivot_y || 0);
        const rw = Number(pt.width || 0);
        const bh = Number(pt.height || 0);
        if (lx < minX) minX = lx;
        if (ty < minY) minY = ty;
        if (lx + rw > maxX) maxX = lx + rw;
        if (ty + bh > maxY) maxY = ty + bh;
      });
      if (!isFinite(minX) || maxX <= minX || maxY <= minY) {
        minX = 0; minY = 0; maxX = sw; maxY = sh;
      }
    }

    const contentW = Math.max(32, maxX - minX);
    const contentH = Math.max(32, maxY - minY);
    const footX = (minX + maxX) * 0.5;
    const footY = maxY;
    const baseScale = Math.min((canvas.width - 32) / (contentW * 1.28), (canvas.height - 32) / (contentH * 1.38));
    const scale = baseScale * (state.rigEditor.zoom || 1.0);
    const ox = canvas.width / 2 - ((minX + maxX) / 2) * scale + (state.rigEditor.panX || 0);
    const oy = canvas.height / 2 - ((minY + maxY) / 2) * scale + 0.03 * contentH * scale + (state.rigEditor.panY || 0);
    return { sw, sh, scale, ox, oy, contentH, footX, footY };
  }

  function syncRigRotSlider() {
    const slider = $("rigRotSlider");
    const valEl = $("rigRotVal");
    if (!slider || !valEl) return;
    const deg = state.rigEditor.selectedId ? (state.rigEditor.testRotations[state.rigEditor.selectedId] || 0) : 0;
    slider.value = String(deg);
    valEl.textContent = `${deg}°`;
  }

  function drawBoneGizmo(ctx, x0, y0, x1, y1, selected) {
    const dx = x1 - x0, dy = y1 - y0;
    const len = Math.hypot(dx, dy);
    if (len < 2) return;
    const nx = -dy / len, ny = dx / len;
    const halfW = Math.min(6.5, Math.max(3.2, len * 0.12));
    const midX = x0 + dx * 0.18, midY = y0 + dy * 0.18;

    ctx.beginPath();
    ctx.moveTo(x0, y0);
    ctx.lineTo(midX + nx * halfW, midY + ny * halfW);
    ctx.lineTo(x1, y1);
    ctx.lineTo(midX - nx * halfW, midY - ny * halfW);
    ctx.closePath();
    ctx.fillStyle = selected ? "rgba(76, 194, 255, 0.34)" : "rgba(52, 211, 153, 0.24)";
    ctx.fill();
    ctx.strokeStyle = selected ? "#4cc2ff" : "rgba(52, 211, 153, 0.9)";
    ctx.lineWidth = selected ? 2 : 1.4;
    ctx.stroke();
  }

  function weightHeatColor(w) {
    if (w >= 0.65) return `rgba(248, 113, 113, ${0.45 + w * 0.45})`;
    if (w >= 0.30) return `rgba(251, 191, 36, ${0.4 + w * 0.45})`;
    return `rgba(56, 189, 248, ${0.25 + w * 0.5})`;
  }

  async function refreshRigPartsPrompt(copyToClipboard = false) {
    if (!$("rigPromptOutput")) return;
    const facingVal = $("rigFacing") ? $("rigFacing").value : "side_right";
    const cameraView = facingVal === "front" ? "front_facing" : (facingVal === "back" ? "back_facing" : facingVal);
    const data = await api("/api/prompts/character", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        character_desc: $("rigPromptDesc") ? $("rigPromptDesc").value : "",
        art_style: $("rigPromptStyle") ? $("rigPromptStyle").value : "match_ref",
        camera_view: cameraView,
        backdrop_key: $("rigPromptBackdrop") ? $("rigPromptBackdrop").value : "green",
        mode: "parts_sheet",
        rig_preset: $("rigPromptPreset") ? $("rigPromptPreset").value : "standard_8",
        use_reference: $("rigPromptUseRef") ? $("rigPromptUseRef").checked : true,
        include_weapon: $("rigPromptIncludeWeapon") ? $("rigPromptIncludeWeapon").checked : false,
      }),
    });
    $("rigPromptOutput").value = data.banana_prompt || "";
    if (copyToClipboard && $("rigPromptOutput").value) {
      try {
        await navigator.clipboard.writeText($("rigPromptOutput").value);
      } catch {
        $("rigPromptOutput").select();
        document.execCommand("copy");
      }
      toast("已生成并复制 Google 拆件提示词！直接附带参考图发给 Google 即可");
    }
  }

  function updateRigDownloadRefLink() {
    const btn = $("btnRigDownloadRef");
    if (!btn) return;
    const p = state.currentProject;
    let rel = "";
    if (p) {
      if (p.rig && (p.rig.skinned_mesh || (p.rig.parts && p.rig.parts.length))) {
        rel = "rig/parts_sheet.png";
      } else if (p.raw_reference) {
        rel = p.raw_reference;
      } else if (p.preprocessed_reference) {
        rel = p.preprocessed_reference;
      }
    }
    if (p && rel) {
      btn.href = fileUrl(p.id, rel);
      btn.classList.remove("disabled");
    } else {
      btn.removeAttribute("href");
      btn.classList.add("disabled");
    }
  }

  function renderRigPresets() {
    const sel = $("rigPresetSelect");
    const btnLoad = $("btnRigLoadPreset");
    const btnSave = $("btnRigSavePreset");
    const btnOver = $("btnRigOverwritePreset");
    const btnDel = $("btnRigDeletePreset");
    if (!sel) return;

    const p = state.currentProject;
    const rig = p && p.rig ? p.rig : null;
    const presets = (rig && Array.isArray(rig.presets)) ? rig.presets : [];

    sel.innerHTML = "";
    if (presets.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "（暂无已保存方案）";
      sel.appendChild(opt);
      state.rigEditor.selectedPresetId = "";
    } else {
      const validIds = new Set(presets.map((pr) => pr.id));
      if (!state.rigEditor.selectedPresetId || !validIds.has(state.rigEditor.selectedPresetId)) {
        state.rigEditor.selectedPresetId = presets[presets.length - 1].id;
      }
      presets.forEach((pr) => {
        const opt = document.createElement("option");
        opt.value = pr.id;
        const isMesh = pr.rig_mode === "skinned_mesh";
        const count = isMesh ? (pr.bones || []).length : (pr.parts || []).length;
        const modeTag = isMesh ? "软蒙皮" : "刚体";
        const facingMap = { front: "正面", back: "背面", side_right: "右", side_left: "左" };
        const facingTag = facingMap[pr.facing] || "右";
        const countStr = count === 0 ? `${facingTag}·${modeTag}·空方案` : (isMesh ? `${facingTag}·${modeTag}·${count}骨` : `${facingTag}·${modeTag}·${count}件`);
        opt.textContent = `${pr.name} [${countStr}]`;
        if (pr.id === state.rigEditor.selectedPresetId) opt.selected = true;
        sel.appendChild(opt);
      });
    }

    const hasPreset = presets.length > 0 && Boolean(state.rigEditor.selectedPresetId);
    const btnCreateEmpty = $("btnRigCreateEmptyPreset");
    if (btnCreateEmpty) btnCreateEmpty.disabled = !p;
    if (btnSave) btnSave.disabled = !p;
    if (btnLoad) btnLoad.disabled = !hasPreset;
    if (btnOver) btnOver.disabled = !hasPreset || !p;
    if (btnDel) btnDel.disabled = !hasPreset;
  }

  function switchLocalRigView(viewKey, flipH = false) {
    state.rigEditor.flipPreview = Boolean(flipH);
    if ($("rigFlipPreview")) $("rigFlipPreview").checked = state.rigEditor.flipPreview;
    const p = state.currentProject;
    const rig = p && p.rig ? p.rig : null;
    if (!rig || !rig.views) return;
    const vd = rig.views[viewKey];
    if (!vd || !vd.parts || vd.parts.length === 0) return;
    if (rig.active_view !== viewKey) {
      rig.active_view = viewKey;
      rig.facing = vd.facing || (viewKey === "front" ? "front" : (viewKey === "back" ? "back" : "side_right"));
      rig.sheet_size = vd.sheet_size || rig.sheet_size;
      rig.parts = vd.parts;
      rig.slots = vd.slots || [];
      vd.parts.forEach((pt) => {
        const key = `${p.id}:${pt.file}`;
        if (!state.rigEditor.partImgs.has(key)) {
          const img = new Image();
          img.onload = () => drawRigCanvas();
          img.src = fileUrl(p.id, pt.rel_path);
          state.rigEditor.partImgs.set(key, img);
        }
      });
      renderRigViewBar(rig);
    }
  }

  function getActiveRigBuild(rig) {
    if (!rig || !rig.active_build_id || !Array.isArray(rig.builds)) return null;
    return rig.builds.find((b) => b.id === rig.active_build_id) || null;
  }

  function renderRigViewBar(rig) {
    const views = (rig && rig.views) || {};
    const activeView = (rig && rig.active_view) || "side";
    document.querySelectorAll(".rig-view-tab").forEach((btn) => {
      const vk = btn.dataset.rigView;
      btn.classList.toggle("active", vk === activeView);
      const dot = $(`rigViewDot_${vk}`);
      if (dot) {
        const ready = Boolean(views[vk] && views[vk].parts && views[vk].parts.length > 0);
        dot.classList.toggle("ready", ready);
      }
    });
    const multiviewChk = $("rigExportMultiview");
    if (multiviewChk && !multiviewChk.dataset.userSet) {
      const readyCount = ["front", "side", "back"].filter((vk) => views[vk] && views[vk].parts && views[vk].parts.length > 0).length;
      multiviewChk.checked = readyCount >= 2;
    }
  }

  function renderRigBuildsUI(rig) {
    const sel = $("rigBuildSelect");
    const symSel = $("rigBuildSymbol");
    const statusEl = $("rigOvStatus");
    const delBtn = $("btnRigDelBuild");
    if (!sel) return;

    const builds = (rig && rig.builds) || [];
    const activeId = (rig && rig.active_build_id) || "";
    sel.innerHTML = `<option value="">默认基础外观 (Base)</option>`;
    builds.forEach((b) => {
      const opt = document.createElement("option");
      opt.value = b.id;
      const cnt = Object.keys(b.overrides || {}).length;
      opt.textContent = `${b.name} (${cnt}件替换)`;
      if (b.id === activeId) opt.selected = true;
      sel.appendChild(opt);
    });
    if (delBtn) delBtn.disabled = !activeId;

    const activeBuild = getActiveRigBuild(rig);
    const av = (rig && rig.active_view) || "side";
    const sym = symSel ? symSel.value : "swap_body";
    const ov = activeBuild && activeBuild.overrides ? activeBuild.overrides[`${av}:${sym}`] : null;
    if ($("rigOvX")) $("rigOvX").value = ov ? String(ov.offset_x || 0) : "0";
    if ($("rigOvY")) $("rigOvY").value = ov ? String(ov.offset_y || 0) : "0";
    if ($("rigOvScale")) $("rigOvScale").value = ov ? String(ov.scale || 1.0) : "1.0";
    if ($("rigOvRot")) $("rigOvRot").value = ov ? String(ov.rot_deg || 0) : "0";
    if (statusEl) {
      if (!activeBuild) statusEl.textContent = "默认基础外观";
      else if (ov) statusEl.textContent = `${av} · ${sym} 已替换 (${ov.width}×${ov.height})`;
      else statusEl.textContent = `${av} · ${sym} 沿用基础`;
    }
    if (activeBuild && activeBuild.overrides && state.currentProject) {
      Object.values(activeBuild.overrides).forEach((entry) => {
        const key = `${state.currentProject.id}:${entry.file}`;
        if (!state.rigEditor.buildImgs.has(key)) {
          const im = new Image();
          im.onload = () => drawRigCanvas();
          im.src = fileUrl(state.currentProject.id, entry.rel_path);
          state.rigEditor.buildImgs.set(key, im);
        }
      });
    }
  }

  function updateRigStrategySummary() {
    const summary = $("rigStrategySummary");
    if (!summary) return;
    const strategyLabels = {
      skinned_mesh: "单图软蒙皮网格",
      auto: "自动识别整图 / 平铺图",
      connected: "平铺连通域切片",
      whole_body: "强制整图分件",
    };
    const facingLabels = { side_right: "朝右", side_left: "朝左", front: "正面", back: "背面" };
    const strategy = $("rigSplitStrategy") ? $("rigSplitStrategy").value : "skinned_mesh";
    const facing = $("rigFacing") ? $("rigFacing").value : "side_right";
    summary.textContent = `${strategyLabels[strategy] || strategy} · ${facingLabels[facing] || facing}`;
  }

  function renderRigEditor() {
    updateRigDownloadRefLink();
    renderRigPresets();
    updateRigStrategySummary();
    const p = state.currentProject;
    const rig = p && p.rig ? p.rig : null;
    const activeMode = getActiveRigMode(rig);
    const hasRig = Boolean(rig && (((rig.parts || []).length > 0) || rig.skinned_mesh));
    const listEl = $("rigPartsList");
    const badge = $("rigStatsBadge");
    const quickBar = $("rigQuickActions");
    const btnMeshMode = $("rigModeSwitchMesh");
    const btnPartsMode = $("rigModeSwitchParts");
    const importStatus = $("rigImportStatus");
    if (importStatus) {
      if (!hasRig) importStatus.textContent = "等待素材";
      else if (activeMode === "skinned_mesh") importStatus.textContent = `已生成 · 软蒙皮 ${((rig.skinned_mesh.bones || []).length)} 骨`;
      else importStatus.textContent = `已生成 · 刚体 ${(rig.parts || []).length} 件`;
    }
    renderRigViewBar(rig);
    renderRigBuildsUI(rig);

    if (!hasRig) {
      if (badge) badge.textContent = "未生成";
      if (quickBar) quickBar.innerHTML = "";
      [btnMeshMode, btnPartsMode].forEach((btn) => {
        if (!btn) return;
        btn.disabled = true;
        btn.classList.remove("btn-primary");
        btn.classList.add("btn-outline");
      });
      if ($("rigPartsSummary")) $("rigPartsSummary").textContent = "绑定尚未生成";
      listEl.innerHTML = `<div class="rig-empty-state"><strong>还没有可编辑的部件</strong><span>在上方「准备骨骼素材」选择一种方式：上传拆件平铺图，或直接用当前立绘生成软蒙皮网格。</span></div>`;
      drawRigCanvas();
      return;
    }

    const hasParts = Boolean(rig.parts && rig.parts.length > 0);
    const hasMesh = Boolean(rig.skinned_mesh && rig.skinned_mesh.vertices);

    if (btnMeshMode) {
      btnMeshMode.disabled = !hasMesh;
      btnMeshMode.classList.toggle("btn-primary", activeMode === "skinned_mesh");
      btnMeshMode.classList.toggle("btn-outline", activeMode !== "skinned_mesh");
    }
    if (btnPartsMode) {
      btnPartsMode.disabled = !hasParts;
      btnPartsMode.classList.toggle("btn-primary", activeMode === "parts");
      btnPartsMode.classList.toggle("btn-outline", activeMode !== "parts");
    }
    if ($("rigExplodeWrap")) $("rigExplodeWrap").classList.toggle("hidden", activeMode !== "parts");
    if ($("rigMeshOverlayWrap")) $("rigMeshOverlayWrap").classList.toggle("hidden", activeMode !== "skinned_mesh");
    if ($("rigWeightOverlayWrap")) $("rigWeightOverlayWrap").classList.toggle("hidden", activeMode !== "skinned_mesh");
    if ($("rigFacing") && rig.facing) {
      $("rigFacing").value = rig.facing;
    }
    updateRigStrategySummary();

    listEl.innerHTML = "";

    if (activeMode === "skinned_mesh") {
      const sm = rig.skinned_mesh;
      const bones = sm.bones || [];
      if (badge) badge.textContent = `软蒙皮 · ${sm.vertices.length}点 / ${sm.triangles.length}面 / ${bones.length}骨`;
      if ($("rigPartsSummary")) $("rigPartsSummary").textContent = `${bones.length} 根骨骼 · 点击选中，拖动关节或修改父级`;

      const meshKey = `${p.id}:${sm.rel_path}:${sm.width}x${sm.height}`;
      if (state.rigEditor.meshImgKey !== meshKey || !state.rigEditor.meshImg) {
        const img = new Image();
        img.onload = () => drawRigCanvas();
        img.src = fileUrl(p.id, sm.rel_path);
        state.rigEditor.meshImg = img;
        state.rigEditor.meshImgKey = meshKey;
      }

      if (!state.rigEditor.selectedId || !bones.some((b) => b.id === state.rigEditor.selectedId)) {
        state.rigEditor.selectedId = bones[0] ? bones[0].id : null;
        state.rigEditor.selectedKind = "bone";
      }

      if (quickBar) {
        quickBar.innerHTML = `
          <button id="btnRigAddBone" class="btn btn-sm btn-outline">+ 添加骨骼</button>
          <button id="btnRigDelBone" class="btn btn-sm btn-ghost">删除选中骨骼</button>
          <button id="btnRigRecomputeWeights" class="btn btn-sm btn-primary">重算网格权重</button>
        `;
        $("btnRigAddBone").onclick = () => addSkinnedBone();
        $("btnRigDelBone").onclick = () => deleteSelectedSkinnedBone();
        $("btnRigRecomputeWeights").onclick = () => recomputeActiveMeshWeights();
      }

      bones.forEach((b) => {
        const row = document.createElement("div");
        row.className = `rig-bone-row ${state.rigEditor.selectedId === b.id ? "active" : ""}`;
        row.onclick = () => {
          state.rigEditor.selectedId = b.id;
          state.rigEditor.selectedKind = "bone";
          renderRigEditor();
        };

        const nameInp = document.createElement("input");
        nameInp.type = "text";
        nameInp.value = b.name;
        nameInp.onclick = (e) => e.stopPropagation();
        nameInp.onchange = (e) => {
          b.name = e.target.value.trim() || b.id;
          drawRigCanvas();
        };

        const parentSel = document.createElement("select");
        parentSel.innerHTML = `<option value="">(根骨骼)</option>`;
        parentSel.onclick = (e) => e.stopPropagation();
        bones.forEach((cand) => {
          if (cand.id === b.id) return;
          const opt = document.createElement("option");
          opt.value = cand.id;
          opt.textContent = `父: ${cand.name}`;
          if (b.parent_id === cand.id) opt.selected = true;
          parentSel.appendChild(opt);
        });
        parentSel.onchange = (e) => {
          b.parent_id = e.target.value;
          drawRigCanvas();
        };

        const infCnt = (b.weights || []).filter((w) => w > 0.05).length;
        const statSpan = document.createElement("span");
        statSpan.className = "hint";
        statSpan.style.margin = "0";
        statSpan.textContent = `${infCnt} 顶点`;

        row.appendChild(nameInp);
        row.appendChild(parentSel);
        row.appendChild(statSpan);
        listEl.appendChild(row);
      });
    } else {
      const parts = rig.parts || [];
      if (badge) badge.textContent = `刚体拆件 · ${parts.length} 个部件`;
      if ($("rigPartsSummary")) $("rigPartsSummary").textContent = `${parts.length} 个部件 · 点击行选中，可直接拖动画布`;

      parts.forEach((pt) => {
        const key = `${p.id}:${pt.file}`;
        if (!state.rigEditor.partImgs.has(key)) {
          const img = new Image();
          img.onload = () => drawRigCanvas();
          img.src = fileUrl(p.id, pt.rel_path);
          state.rigEditor.partImgs.set(key, img);
        }
      });

      if (!state.rigEditor.selectedId || !parts.some((pt) => pt.id === state.rigEditor.selectedId)) {
        state.rigEditor.selectedId = parts[0] ? parts[0].id : null;
        state.rigEditor.selectedKind = "part";
      }

      if (quickBar) {
        quickBar.innerHTML = `
          <button id="btnRigAutoAssemble" class="btn btn-sm btn-primary">自动拼装站姿</button>
          <button id="btnRigPresetSideRight" class="btn btn-sm btn-outline">套用侧面层级</button>
          <button id="btnRigPresetFront" class="btn btn-sm btn-outline">套用正面层级</button>
        `;
        $("btnRigAutoAssemble").onclick = () => autoAssembleRigParts();
        $("btnRigPresetSideRight").onclick = () => applyRigHierarchyPreset("side_right");
        $("btnRigPresetFront").onclick = () => applyRigHierarchyPreset("front");
      }

      parts.forEach((pt) => {
        const row = document.createElement("div");
        row.className = `rig-part-row ${state.rigEditor.selectedId === pt.id ? "active" : ""}`;
        row.onclick = () => {
          state.rigEditor.selectedId = pt.id;
          state.rigEditor.selectedKind = "part";
          renderRigEditor();
        };

        const thumb = document.createElement("img");
        thumb.className = "rig-part-thumb checkerboard";
        thumb.src = fileUrl(p.id, pt.rel_path);

        const nameInp = document.createElement("input");
        nameInp.type = "text";
        nameInp.className = "rig-part-name";
        nameInp.value = pt.name;
        nameInp.onclick = (e) => e.stopPropagation();
        nameInp.onchange = (e) => {
          pt.name = e.target.value.trim() || pt.id;
          drawRigCanvas();
        };

        const parentSel = document.createElement("select");
        parentSel.innerHTML = `<option value="">(根骨骼)</option>`;
        parentSel.onclick = (e) => e.stopPropagation();
        parts.forEach((cand) => {
          if (cand.id === pt.id) return;
          const opt = document.createElement("option");
          opt.value = cand.id;
          opt.textContent = `父: ${cand.name}`;
          if (pt.parent_id === cand.id) opt.selected = true;
          parentSel.appendChild(opt);
        });
        parentSel.onchange = (e) => {
          pt.parent_id = e.target.value;
          drawRigCanvas();
        };

        const zInp = document.createElement("input");
        zInp.type = "number";
        zInp.title = "Z 层级";
        zInp.value = pt.z_index || 0;
        zInp.onclick = (e) => e.stopPropagation();
        zInp.onchange = (e) => {
          pt.z_index = Number(e.target.value) || 0;
          drawRigCanvas();
        };

        const rotInp = document.createElement("input");
        rotInp.type = "number";
        rotInp.step = "1";
        rotInp.min = "-180";
        rotInp.max = "180";
        rotInp.title = "静止基准角 (°)，校正歪斜腿/臂原画";
        rotInp.value = Number(pt.rest_rot_deg || 0);
        rotInp.onclick = (e) => e.stopPropagation();
        rotInp.onchange = (e) => {
          pt.rest_rot_deg = Number(e.target.value) || 0;
          drawRigCanvas();
        };

        const symSel = document.createElement("select");
        symSel.title = "换装插槽 (OverrideSymbol)";
        [
          ["", "素体(不换)"],
          ["swap_body", "swap_body"],
          ["swap_hat", "swap_hat"],
          ["swap_back", "swap_back"],
          ["swap_weapon", "swap_weapon"],
          ["swap_offhand", "swap_offhand"],
          ["swap_face", "swap_face"],
        ].forEach(([val, lbl]) => {
          const o = document.createElement("option");
          o.value = val;
          o.textContent = lbl;
          if ((pt.symbol || "") === val) o.selected = true;
          symSel.appendChild(o);
        });
        symSel.onclick = (e) => e.stopPropagation();
        symSel.onchange = (e) => {
          pt.symbol = e.target.value;
          drawRigCanvas();
        };

        const maskBtn = document.createElement("button");
        maskBtn.className = "btn btn-sm btn-outline rig-mask-btn";
        maskBtn.textContent = "修遮罩";
        maskBtn.onclick = (e) => {
          e.stopPropagation();
          state.rigEditor.selectedId = pt.id;
          state.rigEditor.selectedKind = "part";
          openRigPartMaskEditor(pt.id);
          renderRigEditor();
        };

        const mainRow = document.createElement("div");
        mainRow.className = "rig-part-main";
        mainRow.append(thumb, nameInp, maskBtn);

        const makeField = (labelText, control) => {
          const field = document.createElement("div");
          field.className = "rig-field";
          const lbl = document.createElement("label");
          lbl.textContent = labelText;
          field.append(lbl, control);
          return field;
        };
        const fields = document.createElement("div");
        fields.className = "rig-part-fields";
        fields.append(
          makeField("换装插槽", symSel),
          makeField("父部件", parentSel),
          makeField("Z 层级", zInp),
          makeField("基准角 °", rotInp)
        );
        row.append(mainRow, fields);
        listEl.appendChild(row);
      });
    }

    syncRigRotSlider();
    drawRigCanvas();
  }

  function autoAssembleRigParts() {
    const rig = state.currentProject && state.currentProject.rig;
    if (!rig || !rig.parts || rig.parts.length === 0) return;
    if (!window.confirm("确定按默认规则重排全部部件位置与层级吗？（建议先点「另存新方案」备份当前调整）")) {
      return;
    }
    const facing = rig.facing || ($("rigFacing") ? $("rigFacing").value : "side_right");
    rig.facing = facing;
    const dir = facing === "side_left" ? -1 : 1;
    const sw = (rig.sheet_size && rig.sheet_size[0]) || 1024;
    const sh = (rig.sheet_size && rig.sheet_size[1]) || 1024;

    const torso = rig.parts.find((x) => x.name.includes("torso") || x.name.includes("pelvis")) || rig.parts[0];
    torso.parent_id = "";
    torso.z_index = 2;
    torso.pivot_x = Math.round((torso.width * 0.5) * 10) / 10;
    torso.pivot_y = Math.round((torso.height * 0.5) * 10) / 10;
    torso.pos_x = Math.round((sw * 0.5) * 10) / 10;
    torso.pos_y = Math.round((sh * 0.5) * 10) / 10;

    const tx = torso.pos_x, ty = torso.pos_y, tw = torso.width, th = torso.height;
    const neckY = ty - th * 0.46;
    const shY = ty - th * 0.34;
    const hipY = ty + th * 0.44;
    const findByName = (key) => rig.parts.find((x) => x.name === key || x.name.includes(key));

    rig.parts.forEach((pt) => {
      if (pt.id === torso.id) return;
      const nm = pt.name;
      if (nm.includes("head")) {
        pt.parent_id = torso.id;
        pt.z_index = 4;
        pt.pivot_x = Math.round((pt.width * 0.5) * 10) / 10;
        pt.pivot_y = Math.round((pt.height * 0.88) * 10) / 10;
        pt.pos_x = Math.round(tx * 10) / 10;
        pt.pos_y = Math.round((neckY + 6) * 10) / 10;
      } else if (nm.includes("cape") || nm.includes("cloak")) {
        pt.parent_id = torso.id;
        pt.z_index = 0;
        pt.pivot_x = Math.round((pt.width * (facing === "side_left" ? 0.15 : 0.85)) * 10) / 10;
        pt.pivot_y = Math.round(Math.min(18, pt.height * 0.12) * 10) / 10;
        pt.pos_x = Math.round((tx - dir * tw * 0.30) * 10) / 10;
        pt.pos_y = Math.round(shY * 10) / 10;
      } else if (nm.includes("leg_l") && !nm.includes("lower")) {
        pt.parent_id = torso.id;
        pt.z_index = facing === "side_left" ? 3 : 1;
        pt.pivot_x = Math.round((pt.width * 0.5) * 10) / 10;
        pt.pivot_y = Math.round(Math.min(16, pt.height * 0.12) * 10) / 10;
        pt.pos_x = Math.round((tx - tw * 0.24) * 10) / 10;
        pt.pos_y = Math.round(hipY * 10) / 10;
      } else if (nm.includes("leg_r") && !nm.includes("lower")) {
        pt.parent_id = torso.id;
        pt.z_index = facing === "side_right" ? 3 : 1;
        pt.pivot_x = Math.round((pt.width * 0.5) * 10) / 10;
        pt.pivot_y = Math.round(Math.min(16, pt.height * 0.12) * 10) / 10;
        pt.pos_x = Math.round((tx + tw * 0.24) * 10) / 10;
        pt.pos_y = Math.round(hipY * 10) / 10;
      } else if (nm.includes("arm_front") && !nm.includes("lower")) {
        pt.parent_id = torso.id;
        pt.z_index = 5;
        pt.pivot_x = Math.round((pt.width * 0.5) * 10) / 10;
        pt.pivot_y = Math.round(Math.min(18, pt.height * 0.20) * 10) / 10;
        pt.pos_x = Math.round((tx - dir * tw * 0.28) * 10) / 10;
        pt.pos_y = Math.round(shY * 10) / 10;
      } else if (nm.includes("arm_back") && !nm.includes("lower")) {
        pt.parent_id = torso.id;
        pt.z_index = 1;
        pt.pivot_x = Math.round((pt.width * 0.5) * 10) / 10;
        pt.pivot_y = Math.round(Math.min(18, pt.height * 0.20) * 10) / 10;
        pt.pos_x = Math.round((tx + dir * tw * 0.36) * 10) / 10;
        pt.pos_y = Math.round(shY * 10) / 10;
      } else if (nm === "arm_l") {
        pt.parent_id = torso.id;
        pt.z_index = facing === "side_right" ? 1 : 5;
        pt.pivot_x = Math.round((pt.width * 0.5) * 10) / 10;
        pt.pivot_y = Math.round(Math.min(18, pt.height * 0.20) * 10) / 10;
        pt.pos_x = Math.round((tx - tw * 0.40) * 10) / 10;
        pt.pos_y = Math.round(shY * 10) / 10;
      } else if (nm === "arm_r") {
        pt.parent_id = torso.id;
        pt.z_index = facing === "side_left" ? 1 : 5;
        pt.pivot_x = Math.round((pt.width * 0.5) * 10) / 10;
        pt.pivot_y = Math.round(Math.min(18, pt.height * 0.20) * 10) / 10;
        pt.pos_x = Math.round((tx + tw * 0.40) * 10) / 10;
        pt.pos_y = Math.round(shY * 10) / 10;
      }
    });

    // Attach forearms/lower arms and shins/boots after upper segments are placed
    rig.parts.forEach((pt) => {
      if (!pt.name.endsWith("_lower")) return;
      const upName = pt.name.slice(0, -6) + "_upper";
      const up = findByName(upName);
      if (up) {
        pt.parent_id = up.id;
        pt.z_index = pt.name.includes("arm_front") ? 6 : (up.z_index || 1);
        pt.pivot_x = Math.round((pt.width * 0.5) * 10) / 10;
        pt.pivot_y = Math.round(Math.min(20, pt.height * 0.16) * 10) / 10;
        pt.pos_x = up.pos_x;
        pt.pos_y = Math.round((up.pos_y + (up.height - up.pivot_y) * 0.82) * 10) / 10;
      }
    });

    const frontHand = findByName("arm_front_lower") || findByName("arm_front") || findByName(facing === "side_left" ? "arm_l" : "arm_r") || torso;
    const weaponPart = findByName("weapon");
    if (weaponPart && frontHand) {
      weaponPart.parent_id = frontHand.id;
      weaponPart.z_index = 7;
      weaponPart.pivot_x = Math.round((weaponPart.width * 0.25) * 10) / 10;
      weaponPart.pivot_y = Math.round((weaponPart.height * 0.75) * 10) / 10;
      weaponPart.pos_x = frontHand.pos_x;
      weaponPart.pos_y = Math.round((frontHand.pos_y + (frontHand.height - frontHand.pivot_y) * 0.8) * 10) / 10;
    }

    if (Array.isArray(rig.slots)) {
      const wpnSlot = rig.slots.find((s) => s.name === "weapon_slot");
      if (wpnSlot && frontHand) {
        wpnSlot.parent_id = frontHand.id;
        wpnSlot.pos_x = frontHand.pos_x;
        wpnSlot.pos_y = Math.round((frontHand.pos_y + (frontHand.height - frontHand.pivot_y) * 0.82) * 10) / 10;
      }
      const flSlot = rig.slots.find((s) => s.name === "flask_slot");
      if (flSlot) {
        flSlot.parent_id = torso.id;
        flSlot.pos_x = Math.round((tx - dir * tw * 0.22) * 10) / 10;
        flSlot.pos_y = Math.round((ty + th * 0.12) * 10) / 10;
      }
    }

    state.rigEditor.zoom = 1.0;
    state.rigEditor.panX = 0;
    state.rigEditor.panY = 0;
    renderRigEditor();
    toast("已按部件名自动拼装站姿，可继续微调位置和红点 Pivot");
  }

  function applyRigHierarchyPreset(presetFacing) {
    const rig = state.currentProject && state.currentProject.rig;
    if (!rig || !rig.parts || rig.parts.length === 0) return;
    if (!window.confirm("确定套用默认层级与 Z 序覆盖当前配置吗？")) {
      return;
    }
    rig.facing = presetFacing;
    if ($("rigFacing")) $("rigFacing").value = presetFacing;
    const root = rig.parts.find((x) => x.name.includes("torso") || x.name.includes("pelvis")) || rig.parts[0];
    const zMapSide = { cape_back: 0, leg_l: 1, torso: 2, leg_r: 3, head: 4, arm_front: 5, arm_r: 5, arm_l: 1 };
    const zMapFront = { cape_back: 0, leg_l: 1, leg_r: 1, torso: 2, head: 4, arm_l: 5, arm_r: 5 };
    const zMap = presetFacing === "front" ? zMapFront : zMapSide;

    rig.parts.forEach((pt) => {
      if (pt.id === root.id) pt.parent_id = "";
      else if (!pt.parent_id) pt.parent_id = root.id;
      for (const [k, zv] of Object.entries(zMap)) {
        if (pt.name.includes(k)) {
          pt.z_index = zv;
          break;
        }
      }
    });
    renderRigEditor();
    toast(`已套用${presetFacing === "front" ? "正面" : "侧面"}层级与 Z 序`);
  }

  function addSkinnedBone() {
    const rig = state.currentProject && state.currentProject.rig;
    if (!rig || !rig.skinned_mesh) return;
    const bones = rig.skinned_mesh.bones || [];
    const par = bones.find((b) => b.id === state.rigEditor.selectedId) || bones[0];
    const idx = bones.length + 1;
    const newId = `bone_custom_${Date.now().toString().slice(-4)}`;
    const px = par ? Number(par.tip_x || par.pos_x) : 200;
    const py = par ? Number(par.tip_y || par.pos_y) : 200;
    const nb = {
      id: newId,
      name: `custom_${idx}`,
      parent_id: par ? par.id : "",
      pos_x: Math.round(px * 10) / 10,
      pos_y: Math.round(py * 10) / 10,
      tip_x: Math.round((px + 28) * 10) / 10,
      tip_y: Math.round((py + 18) * 10) / 10,
      weights: new Array((rig.skinned_mesh.vertices || []).length).fill(0),
    };
    bones.push(nb);
    state.rigEditor.selectedId = newId;
    state.rigEditor.selectedKind = "bone";
    renderRigEditor();
    recomputeActiveMeshWeights();
  }

  function deleteSelectedSkinnedBone() {
    const rig = state.currentProject && state.currentProject.rig;
    if (!rig || !rig.skinned_mesh) return;
    const bones = rig.skinned_mesh.bones || [];
    if (bones.length <= 1) {
      toast("至少保留一根根骨骼", true);
      return;
    }
    const sel = state.rigEditor.selectedId;
    const idx = bones.findIndex((b) => b.id === sel);
    if (idx < 0) return;
    const removed = bones[idx];
    if (!removed.parent_id) {
      toast("不能直接删除根骨骼", true);
      return;
    }
    bones.forEach((b) => {
      if (b.parent_id === removed.id) b.parent_id = removed.parent_id;
    });
    bones.splice(idx, 1);
    state.rigEditor.selectedId = bones[0].id;
    renderRigEditor();
    recomputeActiveMeshWeights();
  }

  async function recomputeActiveMeshWeights() {
    const p = state.currentProject;
    if (!p || !p.rig || !p.rig.skinned_mesh) return;
    try {
      const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/recompute-weights`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          bones: p.rig.skinned_mesh.bones || [],
          falloff: p.rig.skinned_mesh.weight_falloff || 2.8,
          max_influences: 3,
        }),
      });
      state.currentProject = res.project;
      renderRigEditor();
      toast("已按当前骨骼重算网格权重");
    } catch (err) {
      toast(err.message, true);
    }
  }

  function drawDecoupledWeaponAttackFX(ctx, opts) {
    const {
      anchorX, anchorY, handX, handY, dir, scale, t, animMode, weaponImg, isHitstop, hasLowerArms = true
    } = opts;
    if (animMode !== "attack") return;
    const times = [0, 0.14, 0.20, 0.25, 0.34, 0.56];
    const eases = ["out", "hold", "snap", "hold", "backOut"];
    const dur = 0.56;
    const cycT = ((t % 0.88) + 0.88) % 0.88;
    const comboIdx = Math.floor(Math.max(0, t) / 0.88) % 2;
    const isRising = !hasLowerArms && comboIdx === 0;
    const isDownCombo = !hasLowerArms && comboIdx === 1;

    // 独立挂点武器角度（相对正前方水平线，-为向上/后蓄力，+为向下挥砍穿透）
    let restA = -0.35, windA = -2.15, windHoldA = -2.25, slashEndA = 1.12, slashHoldA = 1.20;
    let aStart = -1.65, aEndTarget = 1.05, arcCCW = false;
    if (isRising) {
      // Hit 1: 自下而上撩斩 (BOTTOM -> FRONT -> TOP)
      restA = 0.35; windA = 2.15; windHoldA = 2.30; slashEndA = -0.85; slashHoldA = -0.95;
      aStart = 1.35; aEndTarget = -1.25; arcCCW = true;
    } else if (isDownCombo) {
      // Hit 2: 自上而下斜劈 (TOP -> FRONT -> BOTTOM)
      restA = 0.35; windA = -1.35; windHoldA = -1.50; slashEndA = 1.25; slashHoldA = 1.35;
      aStart = -1.35; aEndTarget = 1.25; arcCCW = false;
    }
    const wepAngle = samplePiecewise(times, [restA, windA, windHoldA, slashEndA, slashHoldA, restA], cycT, dur, false, eases);
    const useHand = handX != null && handY != null;
    const orbitR = useHand ? 0 : 46 * scale;
    const wepLen = 148 * scale;
    const arcOuter = 46 * scale + wepLen * 0.96;
    const arcInner = 46 * scale + wepLen * 0.36;

    ctx.save();
    ctx.translate(anchorX, anchorY);
    if (dir < 0) ctx.scale(-1, 1);

    // 1. 挥砍残影弧（Slash Smear Crescent，仅在挥砍与顿帧阶段显示）
    if (cycT >= 0.195 && cycT <= 0.38) {
      const pSlash = Math.min(1, Math.max(0, (cycT - 0.20) / 0.055));
      const fade = cycT <= 0.26 ? 1 : Math.max(0, 1 - (cycT - 0.26) / 0.12);
      const aEnd = aStart + (aEndTarget - aStart) * Math.max(0.25, pSlash);

      ctx.save();
      ctx.globalAlpha = 0.85 * fade;
      const grad = ctx.createRadialGradient(0, 0, arcInner, 0, 0, arcOuter);
      grad.addColorStop(0, "rgba(255, 196, 84, 0.0)");
      grad.addColorStop(0.6, "rgba(255, 224, 130, 0.58)");
      grad.addColorStop(1, "rgba(255, 255, 255, 0.97)");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(0, 0, arcOuter, aStart, aEnd, arcCCW);
      ctx.arc(0, 0, arcInner, aEnd, aStart, !arcCCW);
      ctx.closePath();
      ctx.fill();

      // 锋利高光前缘
      ctx.strokeStyle = `rgba(255,255,255,${0.95 * fade})`;
      ctx.lineWidth = Math.max(2, 4.5 * scale);
      ctx.beginPath();
      const leadStart = arcCCW ? Math.min(aStart, aEnd + 0.95) : Math.max(aStart, aEnd - 0.95);
      ctx.arc(0, 0, arcOuter - 2 * scale, leadStart, aEnd, arcCCW);
      ctx.stroke();
      ctx.restore();
    }

    // 2. 命中星芒闪烁（Hit-flash Burst）
    if (cycT >= 0.245 && cycT <= 0.32) {
      const bf = 1 - (cycT - 0.245) / 0.075;
      const burstA = hasLowerArms ? aEndTarget * 0.65 : aEndTarget * 0.72;
      const hx = Math.cos(burstA) * (46 * scale + wepLen * 0.78);
      const hy = Math.sin(burstA) * (46 * scale + wepLen * 0.78);
      const br = (28 + 20 * (1 - bf)) * scale;
      ctx.save();
      ctx.translate(hx, hy);
      ctx.globalAlpha = bf;
      ctx.fillStyle = "#fff8dc";
      ctx.beginPath();
      for (let i = 0; i < 8; i++) {
        const ang = (i * Math.PI) / 4;
        const r = i % 2 === 0 ? br : br * 0.24;
        if (i === 0) ctx.moveTo(Math.cos(ang) * r, Math.sin(ang) * r);
        else ctx.lineTo(Math.cos(ang) * r, Math.sin(ang) * r);
      }
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }

    // 3. 蓄力闪光提示（Anticipation Glint）
    if (cycT >= 0.12 && cycT <= 0.20) {
      const gf = Math.sin(((cycT - 0.12) / 0.08) * Math.PI);
      const glintA = hasLowerArms ? windA : aStart;
      const gx = Math.cos(glintA) * (46 * scale + wepLen * 0.78);
      const gy = Math.sin(glintA) * (46 * scale + wepLen * 0.78);
      ctx.save();
      ctx.translate(gx, gy);
      ctx.globalAlpha = gf * 0.9;
      ctx.fillStyle = "#ffffff";
      const gr = 14 * scale;
      ctx.beginPath();
      ctx.moveTo(0, -gr); ctx.lineTo(gr * 0.25, -gr * 0.25);
      ctx.lineTo(gr, 0); ctx.lineTo(gr * 0.25, gr * 0.25);
      ctx.lineTo(0, gr); ctx.lineTo(-gr * 0.25, gr * 0.25);
      ctx.lineTo(-gr, 0); ctx.lineTo(-gr * 0.25, -gr * 0.25);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }
    ctx.restore();

    // 4. 独立轨道挂点武器（有 weapon_slot 时直接锚定在手上，否则绕挥砍中心轨道旋转）
    ctx.save();
    if (useHand) {
      ctx.translate(handX, handY);
    } else {
      ctx.translate(anchorX, anchorY);
    }
    if (dir < 0) ctx.scale(-1, 1);
    ctx.rotate(wepAngle);
    if (orbitR) ctx.translate(orbitR, 0);
    if (weaponImg && weaponImg.complete && weaponImg.naturalWidth) {
      const drawW = wepLen;
      const drawH = drawW * (weaponImg.naturalHeight / Math.max(1, weaponImg.naturalWidth));
      ctx.drawImage(weaponImg, -drawW * 0.12, -drawH * 0.5, drawW, drawH);
    } else {
      // 占位大砍刀（木柄 + 护手 + 厚刃）
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      // 木柄
      ctx.fillStyle = "#7c4a26";
      ctx.strokeStyle = "#2b1b12";
      ctx.lineWidth = Math.max(1.5, 2.5 * scale);
      ctx.beginPath();
      ctx.roundRect(-22 * scale, -6 * scale, 42 * scale, 12 * scale, 4 * scale);
      ctx.fill();
      ctx.stroke();
      // 护手
      ctx.fillStyle = "#d99b26";
      ctx.beginPath();
      ctx.roundRect(14 * scale, -22 * scale, 10 * scale, 44 * scale, 3 * scale);
      ctx.fill();
      ctx.stroke();
      // 刀刃
      ctx.fillStyle = isHitstop ? "#ffffff" : "#dce6f2";
      ctx.beginPath();
      ctx.moveTo(24 * scale, -14 * scale);
      ctx.lineTo(wepLen * 0.80, -18 * scale);
      ctx.lineTo(wepLen, -2 * scale);
      ctx.lineTo(wepLen * 0.72, 16 * scale);
      ctx.lineTo(24 * scale, 12 * scale);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      // 刀背高光
      ctx.fillStyle = "rgba(255,255,255,0.6)";
      ctx.beginPath();
      ctx.moveTo(28 * scale, -11 * scale);
      ctx.lineTo(wepLen * 0.76, -14 * scale);
      ctx.lineTo(wepLen * 0.72, -6 * scale);
      ctx.lineTo(28 * scale, -4 * scale);
      ctx.closePath();
      ctx.fill();
    }

    ctx.restore();
  }

  function drawRigCanvas() {
    const canvas = $("rigCanvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#18202c";
    ctx.fillRect(0, 0, w, h);

    const p = state.currentProject;
    const rig = p && p.rig ? p.rig : null;
    if (!rig || ((!rig.parts || rig.parts.length === 0) && !rig.skinned_mesh)) return;

    const { scale, ox, oy, contentH, footX, footY: groundFootY } = getRigViewport(rig, canvas);
    const groundAnchor = [footX, groundFootY];
    const activeMode = getActiveRigMode(rig);
    const animMode = state.rigEditor.animMode || "pose";
    const t = state.rigEditor.animTime || 0;
    const facing = rig.facing || "side_right";
    const testRots = state.rigEditor.testRotations || {};
    const showBones = !$("rigShowBones") || $("rigShowBones").checked;

    if (activeMode === "skinned_mesh" && rig.skinned_mesh) {
      const sm = rig.skinned_mesh;
      const bones = sm.bones || [];
      const verts = sm.vertices || [];
      const tris = sm.triangles || [];
      const [bx0, by0, cw, ch] = sm.sheet_bbox || [0, 0, sm.width, sm.height];

      // Subtle floor reference at foot bottom
      const footY = oy + (by0 + ch) * scale;
      ctx.strokeStyle = "rgba(255,255,255,0.12)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(20, footY);
      ctx.lineTo(w - 20, footY);
      ctx.stroke();

      const xforms = computeRigTransforms(bones, animMode, t, facing, testRots, contentH, true, groundAnchor);
      let smHitShakeX = 0;
      if (animMode === "attack") {
        const atkCyc = ((t % 0.88) + 0.88) % 0.88;
        if (atkCyc >= 0.245 && atkCyc <= 0.315) {
          smHitShakeX = Math.sin(atkCyc * 210) * 2.8 * (1 - (atkCyc - 0.245) / 0.07);
        }
      }
      const smOx = ox + smHitShakeX;

      // Compute LBS deformed vertex positions in canvas coordinates
      const defCanvas = new Array(verts.length);
      for (let v = 0; v < verts.length; v++) {
        const rx = bx0 + verts[v][0];
        const ry = by0 + verts[v][1];
        let wx = 0, wy = 0, wSum = 0;
        for (let bi = 0; bi < bones.length; bi++) {
          const bw = (bones[bi].weights && bones[bi].weights[v]) || 0;
          if (bw <= 0) continue;
          const xf = xforms.get(bones[bi].id);
          if (!xf) continue;
          const [tx, ty] = applyMat2D(xf.S, rx, ry);
          wx += bw * tx;
          wy += bw * ty;
          wSum += bw;
        }
        if (wSum <= 1e-5) {
          wx = rx;
          wy = ry;
        } else if (Math.abs(wSum - 1.0) > 1e-3) {
          wx /= wSum;
          wy /= wSum;
        }
        defCanvas[v] = [smOx + wx * scale, oy + wy * scale];
      }

      // Draw textured deformed triangles
      const meshImg = state.rigEditor.meshImg;
      if (meshImg && meshImg.complete && meshImg.naturalWidth) {
        for (let ti = 0; ti < tris.length; ti++) {
          const [i0, i1, i2] = tris[ti];
          const p0 = defCanvas[i0], p1 = defCanvas[i1], p2 = defCanvas[i2];
          const u0 = verts[i0][0], v0 = verts[i0][1];
          const u1 = verts[i1][0], v1 = verts[i1][1];
          const u2 = verts[i2][0], v2 = verts[i2][1];

          const du1 = u1 - u0, dv1 = v1 - v0;
          const du2 = u2 - u0, dv2 = v2 - v0;
          const det = du1 * dv2 - du2 * dv1;
          if (Math.abs(det) < 1e-6) continue;

          const dx1 = p1[0] - p0[0], dy1 = p1[1] - p0[1];
          const dx2 = p2[0] - p0[0], dy2 = p2[1] - p0[1];
          const a = (dx1 * dv2 - dx2 * dv1) / det;
          const b = (dy1 * dv2 - dy2 * dv1) / det;
          const c = (du1 * dx2 - du2 * dx1) / det;
          const d = (du1 * dy2 - du2 * dy1) / det;
          const e = p0[0] - a * u0 - c * v0;
          const f = p0[1] - b * u0 - d * v0;

          // Expand clip triangle slightly from centroid to remove sub-pixel seams
          const cx = (p0[0] + p1[0] + p2[0]) / 3;
          const cy = (p0[1] + p1[1] + p2[1]) / 3;
          const expand = (pt) => {
            const vx = pt[0] - cx, vy = pt[1] - cy;
            const dLen = Math.hypot(vx, vy) || 1;
            return [pt[0] + (vx / dLen) * 0.55, pt[1] + (vy / dLen) * 0.55];
          };
          const e0 = expand(p0), e1 = expand(p1), e2 = expand(p2);

          ctx.save();
          ctx.beginPath();
          ctx.moveTo(e0[0], e0[1]);
          ctx.lineTo(e1[0], e1[1]);
          ctx.lineTo(e2[0], e2[1]);
          ctx.closePath();
          ctx.clip();
          ctx.setTransform(a, b, c, d, e, f);
          ctx.drawImage(meshImg, 0, 0);
          ctx.restore();
        }
      }

      // Optional wireframe overlay
      if ($("rigShowMesh") && $("rigShowMesh").checked) {
        ctx.strokeStyle = "rgba(76, 194, 255, 0.34)";
        ctx.lineWidth = 0.8;
        ctx.beginPath();
        for (let ti = 0; ti < tris.length; ti++) {
          const [i0, i1, i2] = tris[ti];
          const p0 = defCanvas[i0], p1 = defCanvas[i1], p2 = defCanvas[i2];
          ctx.moveTo(p0[0], p0[1]);
          ctx.lineTo(p1[0], p1[1]);
          ctx.lineTo(p2[0], p2[1]);
          ctx.lineTo(p0[0], p0[1]);
        }
        ctx.stroke();
      }

      // Optional selected-bone weight heatmap
      if ($("rigShowWeights") && $("rigShowWeights").checked && state.rigEditor.selectedId) {
        const selBone = bones.find((b) => b.id === state.rigEditor.selectedId);
        if (selBone && selBone.weights) {
          for (let v = 0; v < verts.length; v++) {
            const wVal = selBone.weights[v] || 0;
            if (wVal < 0.02) continue;
            ctx.fillStyle = weightHeatColor(wVal);
            ctx.beginPath();
            ctx.arc(defCanvas[v][0], defCanvas[v][1], 3.5 + wVal * 3.5, 0, Math.PI * 2);
            ctx.fill();
          }
        }
      }

      // Draw bones & joint/tip handles
      if (showBones) {
        bones.forEach((b) => {
          const xf = xforms.get(b.id);
          if (!xf) return;
          const [sx, sy] = applyMat2D(xf.S, b.pos_x, b.pos_y);
          const [tx, ty] = applyMat2D(xf.S, b.tip_x ?? b.pos_x, b.tip_y ?? (b.pos_y + 24));
          const cx0 = ox + sx * scale, cy0 = oy + sy * scale;
          const cx1 = ox + tx * scale, cy1 = oy + ty * scale;
          const isSel = state.rigEditor.selectedId === b.id;
          drawBoneGizmo(ctx, cx0, cy0, cx1, cy1, isSel);

          ctx.fillStyle = isSel ? "#f87171" : "#fbbf24";
          ctx.beginPath();
          ctx.arc(cx0, cy0, isSel ? 5.5 : 4.2, 0, Math.PI * 2);
          ctx.fill();

          // Tip diamond handle
          ctx.fillStyle = isSel ? "#4cc2ff" : "#34d399";
          ctx.beginPath();
          ctx.moveTo(cx1, cy1 - 4.5);
          ctx.lineTo(cx1 + 4.5, cy1);
          ctx.lineTo(cx1, cy1 + 4.5);
          ctx.lineTo(cx1 - 4.5, cy1);
          ctx.closePath();
          ctx.fill();
        });

        // Slots deformed by parent bone
        (rig.slots || []).forEach((sl) => {
          const xf = xforms.get(sl.parent_id);
          const [wx, wy] = xf ? applyMat2D(xf.S, sl.pos_x, sl.pos_y) : [sl.pos_x, sl.pos_y];
          const sx = ox + wx * scale, sy = oy + wy * scale;
          const isSel = state.rigEditor.selectedKind === "slot" && state.rigEditor.selectedId === sl.name;
          ctx.strokeStyle = isSel ? "#ffffff" : "#22d3ee";
          ctx.lineWidth = isSel ? 2.5 : 2;
          ctx.beginPath();
          ctx.arc(sx, sy, 6.5, 0, Math.PI * 2);
          ctx.stroke();
          ctx.fillStyle = "#22d3ee";
          ctx.font = "11px sans-serif";
          ctx.fillText(sl.name, sx + 9, sy + 4);
        });
      }
      return;
    }

    // ---- Parts (Rigid Sprite2D) Mode ----
    const parts = rig.parts || [];
    const sorted = [...parts].sort((a, b) => (a.z_index || 0) - (b.z_index || 0));
    const explode = animMode === "pose" && Boolean($("rigExplodePreview") && $("rigExplodePreview").checked);
    const rootPt = parts.find((x) => !x.parent_id) || parts[0];
    const explodeOffset = (pt) => {
      if (!explode || !rootPt || pt.id === rootPt.id) return { dx: 0, dy: 0 };
      return { dx: (pt.pos_x - rootPt.pos_x) * 0.35, dy: (pt.pos_y - rootPt.pos_y) * 0.35 };
    };

    const xforms = computeRigTransforms(parts, animMode, t, facing, testRots, contentH, false, groundAnchor);
    const activeBuild = getActiveRigBuild(rig);
    const activeView = rig.active_view || (facing === "front" ? "front" : (facing === "back" ? "back" : "side"));
    const showGhost = Boolean(state.rigEditor.showGhost && activeBuild && animMode === "pose");
    const flipX = Boolean(state.rigEditor.flipPreview);
    const playOffX = state.rigEditor.playtest && state.rigEditor.playtest.enabled ? state.rigEditor.playtest.x : 0;
    const playOffY = state.rigEditor.playtest && state.rigEditor.playtest.enabled ? state.rigEditor.playtest.y : 0;
    const anchorCenterX = rootPt ? rootPt.pos_x : (w * 0.5 - ox) / Math.max(0.001, scale);
    let hitShakeX = 0;
    if (animMode === "attack") {
      const atkCyc = ((t % 0.88) + 0.88) % 0.88;
      if (atkCyc >= 0.245 && atkCyc <= 0.315) {
        hitShakeX = Math.sin(atkCyc * 210) * 2.8 * (1 - (atkCyc - 0.245) / 0.07);
      }
    }
    const baseEffOx = ox + playOffX;
    const effOx = baseEffOx + hitShakeX;
    const effOy = oy + playOffY;

    // 2.5D 动态地面接触阴影 + 脚步/前冲扬尘粒子（绘制在角色部件之前）
    {
      const rootXfSh = rootPt ? xforms.get(rootPt.id) : null;
      const rootDx = rootXfSh && rootXfSh.anim ? Number(rootXfSh.anim.dx || 0) : 0;
      const rootDy = rootXfSh && rootXfSh.anim ? Number(rootXfSh.anim.dy || 0) : 0;
      const rootSx = rootXfSh && rootXfSh.anim && rootXfSh.anim.sx != null ? Number(rootXfSh.anim.sx) : 1;
      const rawDirSh = facing === "side_left" ? -1 : 1;
      const dirSignSh = rawDirSh * (flipX ? -1 : 1);
      const mirrorCxSh = baseEffOx + anchorCenterX * scale;
      const rawShadowX = baseEffOx + (footX + rootDx) * scale;
      const shadowX = flipX ? (2 * mirrorCxSh - rawShadowX) : rawShadowX;
      const shadowY = effOy + groundFootY * scale + 2 * scale;
      const liftFactor = Math.max(0.72, Math.min(1.16, 1 + rootDy / Math.max(1, contentH * 0.22))) * (0.5 + 0.5 * rootSx);
      const shRx = Math.max(18, contentH * 0.20 * scale * liftFactor);
      const shRy = Math.max(6, contentH * 0.048 * scale * liftFactor);

      ctx.save();
      ctx.translate(shadowX, shadowY);
      ctx.scale(1, shRy / shRx);
      const shGrad = ctx.createRadialGradient(0, 0, shRx * 0.1, 0, 0, shRx);
      shGrad.addColorStop(0, "rgba(8, 12, 20, 0.42)");
      shGrad.addColorStop(0.65, "rgba(8, 12, 20, 0.20)");
      shGrad.addColorStop(1, "rgba(8, 12, 20, 0.0)");
      ctx.fillStyle = shGrad;
      ctx.beginPath();
      ctx.arc(0, 0, shRx, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      const drawDustCluster = (cx, cy, ageNorm, puffScale, driftDir) => {
        const a = Math.max(0, Math.min(1, ageNorm));
        const alpha = (1 - a) * (1 - a) * 0.55;
        if (alpha <= 0.02) return;
        ctx.save();
        ctx.fillStyle = `rgba(226, 214, 192, ${alpha.toFixed(3)})`;
        for (let i = 0; i < 3; i++) {
          const px = cx + driftDir * (10 + i * 11 + a * (26 + i * 9)) * scale * puffScale;
          const py = cy - (3 + i * 3 + a * (14 + i * 5)) * scale * puffScale;
          const pr = (6 + i * 2 + a * (12 + i * 3)) * scale * puffScale;
          ctx.beginPath();
          ctx.arc(px, py, Math.max(1.5, pr), 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      };

      if (animMode === "walk") {
        const wt = ((t % 0.50) + 0.50) % 0.50;
        [0.125, 0.375].forEach((trig) => {
          let dt = wt - trig;
          if (dt < 0) dt += 0.50;
          if (dt >= 0 && dt <= 0.18) {
            drawDustCluster(shadowX - dirSignSh * 6 * scale, shadowY, dt / 0.18, 0.85, -dirSignSh);
          }
        });
      } else if (animMode === "attack") {
        const at = ((t % 0.88) + 0.88) % 0.88;
        if (at >= 0.20 && at <= 0.38) {
          drawDustCluster(shadowX - dirSignSh * 18 * scale, shadowY, (at - 0.20) / 0.18, 1.15, -dirSignSh);
        }
      }
    }

    sorted.forEach((pt) => {
      const img = state.rigEditor.partImgs.get(`${p.id}:${pt.file}`);
      const xf = xforms.get(pt.id);
      if (!xf) return;
      const off = explodeOffset(pt);
      const M = xf.M;
      const sym = (pt.symbol || "").trim();
      const ov = activeBuild && sym && activeBuild.overrides ? activeBuild.overrides[`${activeView}:${sym}`] : null;
      const ovImg = ov ? state.rigEditor.buildImgs.get(`${p.id}:${ov.file}`) : null;

      ctx.save();
      if (flipX) {
        const mirrorCx = effOx + anchorCenterX * scale;
        ctx.translate(mirrorCx, 0);
        ctx.scale(-1, 1);
        ctx.translate(-mirrorCx, 0);
      }
      ctx.transform(scale, 0, 0, scale, effOx + off.dx * scale, effOy + off.dy * scale);
      ctx.transform(M[0], M[1], M[2], M[3], M[4], M[5]);
      const restRad = ((Number(pt.rest_rot_deg) || 0) * Math.PI) / 180;
      if (restRad) ctx.rotate(restRad);

      if (ov && ovImg && ovImg.complete && ovImg.naturalWidth) {
        if (showGhost && img && img.complete && img.naturalWidth) {
          ctx.save();
          ctx.globalAlpha = 0.28;
          ctx.drawImage(img, -pt.pivot_x, -pt.pivot_y, pt.width, pt.height);
          ctx.restore();
        }
        ctx.save();
        ctx.translate(pt.width * 0.5 - pt.pivot_x + (Number(ov.offset_x) || 0), pt.height * 0.5 - pt.pivot_y + (Number(ov.offset_y) || 0));
        const ovRot = ((Number(ov.rot_deg) || 0) * Math.PI) / 180;
        if (ovRot) ctx.rotate(ovRot);
        const ovScale = Math.max(0.1, Number(ov.scale) || 1.0);
        ctx.scale(ovScale, ovScale);
        ctx.drawImage(ovImg, -ovImg.naturalWidth * 0.5, -ovImg.naturalHeight * 0.5);
        ctx.restore();
      } else if (img && img.complete && img.naturalWidth) {
        ctx.drawImage(img, -pt.pivot_x, -pt.pivot_y, pt.width, pt.height);
      }

      if (showBones && state.rigEditor.selectedKind === "part" && state.rigEditor.selectedId === pt.id) {
        ctx.strokeStyle = "#4cc2ff";
        ctx.lineWidth = 1.5 / Math.max(0.2, scale);
        ctx.strokeRect(-pt.pivot_x, -pt.pivot_y, pt.width, pt.height);
      }
      ctx.restore();
    });

    // 独立挂点武器 + 挥砍残影弧 / 射击枪口闪光预览
    {
      const byIdForFx = new Map(parts.map((x) => [x.id, x]));
      const mirrorCxFx = effOx + anchorCenterX * scale;
      const fxToCanvasX = (worldX) => {
        const raw = effOx + worldX * scale;
        return flipX ? (2 * mirrorCxFx - raw) : raw;
      };
      const fxToCanvasY = (worldY) => effOy + worldY * scale;
      const wpnSlot = (rig.slots || []).find((s) => s.name === "weapon_slot");
      let handX = null, handY = null;
      if (wpnSlot) {
        const slotPar = byIdForFx.get(wpnSlot.parent_id);
        const slotPXf = slotPar ? xforms.get(slotPar.id) : null;
        const slotPOff = slotPar ? explodeOffset(slotPar) : { dx: 0, dy: 0 };
        const [swx, swy] = slotPXf ? applyMat2D(slotPXf.S, wpnSlot.pos_x, wpnSlot.pos_y) : [wpnSlot.pos_x, wpnSlot.pos_y];
        handX = fxToCanvasX(swx + slotPOff.dx);
        handY = fxToCanvasY(swy + slotPOff.dy);
      }
      const frontArmPt = parts.find((pt) => {
        const xf = xforms.get(pt.id);
        return xf && xf.role === "arm_front_upper";
      });
      const hasLowerArmsFx = parts.some((pt) => {
        const xf = xforms.get(pt.id);
        return xf && (xf.role === "arm_front_lower" || xf.role === "arm_back_lower");
      });
      const rawDir = facing === "side_left" ? -1 : 1;
      const dirSign = rawDir * (flipX ? -1 : 1);

      if (animMode === "attack" && !parts.some((pt) => (pt.symbol || "").trim() === "swap_weapon")) {
        const rootXf = rootPt ? xforms.get(rootPt.id) : null;
        const armXf = frontArmPt ? xforms.get(frontArmPt.id) : null;
        const slashWX = armXf
          ? armXf.worldPos[0] + rawDir * 0.16 * contentH
          : (rootXf ? rootXf.worldPos[0] : anchorCenterX) + rawDir * 0.14 * contentH;
        const slashWY = armXf
          ? armXf.worldPos[1] + 0.16 * contentH
          : (rootXf ? rootXf.worldPos[1] : 640) - 0.12 * contentH;
        const anchorX = fxToCanvasX(slashWX);
        const anchorY = fxToCanvasY(slashWY);
        const wepOv = activeBuild && activeBuild.overrides ? activeBuild.overrides[`${activeView}:swap_weapon`] : null;
        const wepImg = wepOv ? state.rigEditor.buildImgs.get(`${p.id}:${wepOv.file}`) : null;
        const cycT = ((t % 0.88) + 0.88) % 0.88;
        drawDecoupledWeaponAttackFX(ctx, {
          anchorX,
          anchorY,
          handX,
          handY,
          dir: dirSign,
          scale,
          t,
          animMode,
          weaponImg: wepImg,
          isHitstop: cycT >= 0.24 && cycT <= 0.31,
          hasLowerArms: hasLowerArmsFx,
        });
      } else if (animMode === "attack_ranged") {
        const cycT = ((t % 0.62) + 0.62) % 0.62;
        if (cycT >= 0.11 && cycT <= 0.24) {
          let fx = handX, fy = handY;
          if (fx == null && frontArmPt) {
            const armXf = xforms.get(frontArmPt.id);
            if (armXf) {
              fx = fxToCanvasX(armXf.worldPos[0] + rawDir * 0.20 * contentH);
              fy = fxToCanvasY(armXf.worldPos[1] + 0.02 * contentH);
            }
          }
          if (fx != null && fy != null) {
            const mx = fx + dirSign * 14 * scale;
            const ringP = Math.min(1, Math.max(0, (cycT - 0.11) / 0.13));
            ctx.save();
            ctx.translate(mx, fy);
            ctx.strokeStyle = `rgba(240, 236, 224, ${(0.55 * (1 - ringP)).toFixed(3)})`;
            ctx.lineWidth = Math.max(1.2, (3.2 * (1 - ringP * 0.6)) * scale);
            ctx.beginPath();
            ctx.ellipse(dirSign * ringP * 16 * scale, 0, (10 + ringP * 20) * scale, (16 + ringP * 26) * scale, 0, 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
            if (cycT <= 0.19) {
              const pf = 1 - (cycT - 0.11) / 0.08;
              const br = (20 + 24 * pf) * scale;
              ctx.save();
              ctx.translate(mx, fy);
              ctx.globalAlpha = Math.max(0, Math.min(1, pf * 1.1));
              ctx.fillStyle = "#fff5b8";
              ctx.beginPath();
              for (let i = 0; i < 8; i++) {
                const ang = (i * Math.PI) / 4;
                const r = i % 2 === 0 ? br : br * 0.28;
                if (i === 0) ctx.moveTo(Math.cos(ang) * r, Math.sin(ang) * r);
                else ctx.lineTo(Math.cos(ang) * r, Math.sin(ang) * r);
              }
              ctx.closePath();
              ctx.fill();
              ctx.restore();
            }
          }
        }
      }
    }

    if (state.rigEditor.playtest && state.rigEditor.playtest.enabled) {
      ctx.save();
      ctx.fillStyle = "rgba(15, 23, 42, 0.78)";
      ctx.fillRect(12, 12, 340, 28);
      ctx.fillStyle = "#34d399";
      ctx.font = "12px sans-serif";
      const skinTxt = activeBuild ? ` | 皮肤: ${activeBuild.name}` : "";
      ctx.fillText(`试玩中: W/A/S/D 移动 · J 近战 · K 射击 | 视角: ${activeView}${flipX ? "(镜像)" : ""}${skinTxt}`, 20, 30);
      ctx.restore();
    }

    if (showBones) {
      const mirrorCx = effOx + anchorCenterX * scale;
      const toCanvasX = (worldX) => {
        const raw = effOx + worldX * scale;
        return flipX ? (2 * mirrorCx - raw) : raw;
      };
      const toCanvasY = (worldY) => effOy + worldY * scale;
      const byId = new Map(parts.map((x) => [x.id, x]));
      parts.forEach((pt) => {
        const xf = xforms.get(pt.id);
        if (!xf) return;
        const off = explodeOffset(pt);
        const cx = toCanvasX(xf.worldPos[0] + off.dx);
        const cy = toCanvasY(xf.worldPos[1] + off.dy);
        const isSel = state.rigEditor.selectedKind === "part" && state.rigEditor.selectedId === pt.id;

        if (pt.parent_id && byId.has(pt.parent_id)) {
          const par = byId.get(pt.parent_id);
          const pXf = xforms.get(par.id);
          const pOff = explodeOffset(par);
          if (pXf) {
            drawBoneGizmo(
              ctx,
              toCanvasX(pXf.worldPos[0] + pOff.dx),
              toCanvasY(pXf.worldPos[1] + pOff.dy),
              cx,
              cy,
              isSel
            );
          }
        }

        ctx.fillStyle = isSel ? "#f87171" : "#fbbf24";
        ctx.beginPath();
        ctx.arc(cx, cy, isSel ? 5.5 : 4.5, 0, Math.PI * 2);
        ctx.fill();
      });

      (rig.slots || []).forEach((sl) => {
        const par = byId.get(sl.parent_id);
        const pXf = par ? xforms.get(par.id) : null;
        const pOff = par ? explodeOffset(par) : { dx: 0, dy: 0 };
        const [wx, wy] = pXf ? applyMat2D(pXf.S, sl.pos_x, sl.pos_y) : [sl.pos_x, sl.pos_y];
        const sx = toCanvasX(wx + pOff.dx);
        const sy = toCanvasY(wy + pOff.dy);
        const isSel = state.rigEditor.selectedKind === "slot" && state.rigEditor.selectedId === sl.name;
        ctx.strokeStyle = isSel ? "#ffffff" : "#22d3ee";
        ctx.lineWidth = isSel ? 2.5 : 2;
        ctx.beginPath();
        ctx.arc(sx, sy, 6.5, 0, Math.PI * 2);
        ctx.stroke();
        ctx.fillStyle = "#22d3ee";
        ctx.font = "11px sans-serif";
        ctx.fillText(sl.name, sx + 9, sy + 4);
      });
    }
  }

  // ---- Step 6: Per-Part Inline Mask Editor ----
  function closeRigPartMaskEditor() {
    state.rigEditor.maskEdit.open = false;
    state.rigEditor.maskEdit.partId = null;
    state.rigEditor.maskEdit.undoStack = [];
    if ($("rigPartMaskCard")) $("rigPartMaskCard").classList.add("hidden");
  }

  function redrawRigPartMaskCanvas() {
    const { srcImg, maskCanvas } = state.rigEditor.maskEdit;
    const view = $("rigPartMaskCanvas");
    if (!srcImg || !maskCanvas || !view) return;
    const ctx = view.getContext("2d");
    const w = view.width, h = view.height;
    const sq = 12;
    for (let y = 0; y < h; y += sq) {
      for (let x = 0; x < w; x += sq) {
        ctx.fillStyle = ((x / sq + y / sq) % 2 === 0) ? "#232a38" : "#2f384a";
        ctx.fillRect(x, y, sq, sq);
      }
    }
    const tmp = document.createElement("canvas");
    tmp.width = w; tmp.height = h;
    const tctx = tmp.getContext("2d");
    tctx.drawImage(srcImg, 0, 0, w, h);
    const srcData = tctx.getImageData(0, 0, w, h);
    const maskData = maskCanvas.getContext("2d").getImageData(0, 0, w, h);
    for (let i = 0; i < srcData.data.length; i += 4) {
      srcData.data[i + 3] = maskData.data[i];
    }
    tctx.putImageData(srcData, 0, 0);
    ctx.drawImage(tmp, 0, 0);
  }

  function openRigPartMaskEditor(partId) {
    const p = state.currentProject;
    const pt = p && p.rig && (p.rig.parts || []).find((x) => x.id === partId);
    if (!pt) return;

    const card = $("rigPartMaskCard");
    if (!card) return;
    card.classList.remove("hidden");
    $("rigPartMaskTitle").textContent = `部件遮罩精修 · ${pt.name} (${pt.width}×${pt.height})`;
    state.rigEditor.maskEdit.open = true;
    state.rigEditor.maskEdit.partId = partId;
    state.rigEditor.maskEdit.undoStack = [];

    const srcUrl = fileUrl(p.id, pt.source_rel_path || pt.rel_path);
    const fallbackUrl = fileUrl(p.id, pt.rel_path);
    const maskUrl = pt.mask_rel_path ? fileUrl(p.id, pt.mask_rel_path) : fallbackUrl;

    const loadImg = (url, fallback) => new Promise((resolve) => {
      const im = new Image();
      im.onload = () => resolve({ img: im, fromFallback: false });
      im.onerror = () => {
        if (fallback && fallback !== url) {
          const im2 = new Image();
          im2.onload = () => resolve({ img: im2, fromFallback: true });
          im2.src = fallback;
        } else {
          resolve({ img: im, fromFallback: true });
        }
      };
      im.src = url;
    });

    Promise.all([
      loadImg(srcUrl, fallbackUrl),
      loadImg(maskUrl, fallbackUrl),
    ]).then(([srcRes, maskRes]) => {
      const srcImg = srcRes.img;
      const maskImg = maskRes.img;
      const w = srcImg.naturalWidth || pt.width;
      const h = srcImg.naturalHeight || pt.height;

      state.rigEditor.maskEdit.srcImg = srcImg;
      const off = document.createElement("canvas");
      off.width = w; off.height = h;
      const octx = off.getContext("2d");
      octx.drawImage(maskImg, 0, 0, w, h);

      // If mask loaded from RGBA part file (legacy project without _mask.png), extract alpha into RGB grayscale
      if (!pt.mask_rel_path || maskRes.fromFallback) {
        const md = octx.getImageData(0, 0, w, h);
        for (let i = 0; i < md.data.length; i += 4) {
          const a = md.data[i + 3];
          md.data[i] = a;
          md.data[i + 1] = a;
          md.data[i + 2] = a;
          md.data[i + 3] = 255;
        }
        octx.putImageData(md, 0, 0);
      }
      state.rigEditor.maskEdit.maskCanvas = off;

      const view = $("rigPartMaskCanvas");
      view.width = w;
      view.height = h;
      redrawRigPartMaskCanvas();
      card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  function paintRigPartMaskAt(clientX, clientY) {
    const view = $("rigPartMaskCanvas");
    const { maskCanvas, brushMode } = state.rigEditor.maskEdit;
    if (!maskCanvas || !view) return;
    const rect = view.getBoundingClientRect();
    const x = ((clientX - rect.left) / rect.width) * view.width;
    const y = ((clientY - rect.top) / rect.height) * view.height;
    const r = Number($("rigMaskBrushSize").value) * (view.width / Math.max(1, rect.width));

    const mctx = maskCanvas.getContext("2d");
    mctx.fillStyle = brushMode === "erase" ? "#000000" : "#ffffff";
    mctx.beginPath();
    mctx.arc(x, y, r / 2, 0, Math.PI * 2);
    mctx.fill();
    redrawRigPartMaskCanvas();
  }

  async function runRigSliceOrMesh(useExisting = false) {
    if (!state.currentProject) return;
    const f = $("rigSheetInput").files[0];
    if (!useExisting && !f) {
      toast("请先选择角色立绘或拆件图，或点击「用当前立绘生成」", true);
      return;
    }
    const curRig = state.currentProject.rig;
    if (curRig && ((curRig.parts && curRig.parts.length > 0) || curRig.skinned_mesh)) {
      if (!window.confirm("当前已有骨骼配置，重新生成/切片会覆盖当前画布（已保存的方案存档会保留）。确定继续吗？")) {
        return;
      }
    }
    const fd = new FormData();
    if (!useExisting && f) fd.append("image", f);
    fd.append("use_existing_image", useExisting ? "true" : "false");
    fd.append("mode", $("rigSliceMode").value);
    fd.append("split_strategy", $("rigSplitStrategy") ? $("rigSplitStrategy").value : "auto");
    fd.append("facing", $("rigFacing") ? $("rigFacing").value : "side_right");
    fd.append("neck_ratio", String((Number($("rigNeckRatio") ? $("rigNeckRatio").value : 40) || 40) / 100));
    fd.append("hip_ratio", String((Number($("rigHipRatio") ? $("rigHipRatio").value : 69) || 69) / 100));
    fd.append("mesh_density", String(Number($("rigMeshDensity") ? $("rigMeshDensity").value : 18) || 18));

    $("btnSliceRigSheet").disabled = true;
    $("btnUseExistingRigImg").disabled = true;
    toast("正在生成 2D 骨骼 / 软蒙皮网格…");
    try {
      const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/slice`, {
        method: "POST",
        body: fd,
      });
      state.currentProject = res.project;
      state.rigEditor.partImgs.clear();
      state.rigEditor.meshImg = null;
      state.rigEditor.meshImgKey = "";
      state.rigEditor.selectedId = null;
      state.rigEditor.testRotations = {};
      closeRigPartMaskEditor();
      renderRigEditor();
      if (res.rig.rig_mode === "skinned_mesh" && res.rig.skinned_mesh) {
        const sm = res.rig.skinned_mesh;
        toast(`软蒙皮网格生成成功：${sm.vertices.length} 顶点 · ${sm.triangles.length} 三角面 · ${sm.bones.length} 根骨骼！`);
      } else {
        toast(`切片成功，共识别 ${res.rig.parts.length} 个独立部件！`);
      }
    } catch (err) {
      toast(err.message, true);
    } finally {
      $("btnSliceRigSheet").disabled = false;
      $("btnUseExistingRigImg").disabled = false;
    }
  }

  function wireRigEvents() {
    if ($("rigSplitStrategy")) {
      $("rigSplitStrategy").onchange = () => updateRigStrategySummary();
    }
    document.querySelectorAll(".rig-view-tab").forEach((btn) => {
      btn.onclick = async () => {
        const p = state.currentProject;
        if (!p) return;
        const targetView = btn.dataset.rigView;
        const curRig = p.rig || {};
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/switch-view`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              view: targetView,
              parts: curRig.parts || [],
              slots: curRig.slots || [],
              facing: curRig.facing || "side_right",
            }),
          });
          state.currentProject = res.project;
          state.rigEditor.selectedId = null;
          state.rigEditor.testRotations = {};
          state.rigEditor.flipPreview = false;
          if ($("rigFlipPreview")) $("rigFlipPreview").checked = false;
          renderRigEditor();
        } catch (err) {
          toast(err.message, true);
        }
      };
    });

    if ($("btnRigSliceTurnaround") && $("rigTurnaroundInput")) {
      $("btnRigSliceTurnaround").onclick = () => $("rigTurnaroundInput").click();
      $("rigTurnaroundInput").onchange = async (e) => {
        const f = e.target.files[0];
        if (!f || !state.currentProject) return;
        const fd = new FormData();
        fd.append("image", f);
        fd.append("mode", $("rigSliceMode") ? $("rigSliceMode").value : "hybrid");
        fd.append("split_strategy", "whole_body");
        fd.append("neck_ratio", String((Number($("rigNeckRatio") ? $("rigNeckRatio").value : 40) || 40) / 100));
        fd.append("hip_ratio", String((Number($("rigHipRatio") ? $("rigHipRatio").value : 69) || 69) / 100));
        toast("正在拆解三视图 (FRONT / SIDE / BACK)…");
        try {
          const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/slice-turnaround`, {
            method: "POST",
            body: fd,
          });
          state.currentProject = res.project;
          state.rigEditor.partImgs.clear();
          state.rigEditor.selectedId = null;
          renderRigEditor();
          toast("三视图自动切分完成！可点击上方 FRONT / SIDE / BACK 切换检查或点「W/A/S/D 试玩」");
        } catch (err) {
          toast(err.message, true);
        } finally {
          e.target.value = "";
        }
      };
    }

    if ($("rigFlipPreview")) {
      $("rigFlipPreview").onchange = (e) => {
        state.rigEditor.flipPreview = Boolean(e.target.checked);
        drawRigCanvas();
      };
    }
    if ($("rigShowGhost")) {
      $("rigShowGhost").onchange = (e) => {
        state.rigEditor.showGhost = Boolean(e.target.checked);
        drawRigCanvas();
      };
    }
    if ($("rigExportMultiview")) {
      $("rigExportMultiview").onchange = (e) => {
        e.target.dataset.userSet = "1";
      };
    }
    if ($("btnRigPlaytest")) {
      $("btnRigPlaytest").onclick = () => {
        const pt = state.rigEditor.playtest;
        pt.enabled = !pt.enabled;
        pt.x = 0;
        pt.y = 0;
        pt.keys.clear();
        pt.attackTimer = 0;
        $("btnRigPlaytest").classList.toggle("active", pt.enabled);
        $("btnRigPlaytest").textContent = pt.enabled ? "退出试玩" : "W/A/S/D 试玩";
        if (!pt.enabled) {
          state.rigEditor.animMode = "pose";
          if ($("rigAnimMode")) $("rigAnimMode").value = "pose";
          switchLocalRigView((state.currentProject && state.currentProject.rig && state.currentProject.rig.active_view) || "side", false);
        } else {
          toast("试玩已开启：按 W/A/S/D 切换朝向并移动，J 近战挥砍，K 远程射击");
        }
        drawRigCanvas();
      };
    }

    if ($("rigBuildSelect")) {
      $("rigBuildSelect").onchange = async (e) => {
        if (!state.currentProject) return;
        try {
          const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/active-build`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ build_id: e.target.value }),
          });
          state.currentProject = res.project;
          renderRigEditor();
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("rigBuildSymbol")) {
      $("rigBuildSymbol").onchange = () => renderRigBuildsUI(state.currentProject && state.currentProject.rig);
    }
    if ($("btnRigNewBuild")) {
      $("btnRigNewBuild").onclick = async () => {
        if (!state.currentProject) return;
        const name = window.prompt("请输入新皮肤包名称（如：beer_barrel_armor）：", "skin_01");
        if (!name || !name.trim()) return;
        try {
          const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/builds`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: name.trim() }),
          });
          state.currentProject = res.project;
          renderRigEditor();
          toast(`已创建皮肤包「${res.build.name}」`);
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("btnRigDelBuild")) {
      $("btnRigDelBuild").onclick = async () => {
        const rig = state.currentProject && state.currentProject.rig;
        const bid = rig && rig.active_build_id;
        if (!state.currentProject || !bid) return;
        if (!window.confirm("确定删除当前选中的换装皮肤包吗？")) return;
        try {
          const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/builds/${encodeURIComponent(bid)}`, {
            method: "DELETE",
          });
          state.currentProject = res.project;
          renderRigEditor();
          toast("已删除皮肤包");
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("btnRigUploadOverride")) {
      $("btnRigUploadOverride").onclick = async () => {
        const p = state.currentProject;
        const rig = p && p.rig;
        const bid = rig && rig.active_build_id;
        if (!p || !bid) {
          toast("请先点「+ 新建皮肤包」或选择一个非默认皮肤包", true);
          return;
        }
        const f = $("rigBuildOverrideFile") && $("rigBuildOverrideFile").files[0];
        if (!f) {
          toast("请先选择要替换的装备/部件图片", true);
          return;
        }
        const sym = $("rigBuildSymbol") ? $("rigBuildSymbol").value : "swap_body";
        const av = (rig && rig.active_view) || "side";
        const fd = new FormData();
        fd.append("image", f);
        fd.append("view", av);
        fd.append("symbol", sym);
        fd.append("mode", $("rigSliceMode") ? $("rigSliceMode").value : "hybrid");
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/builds/${encodeURIComponent(bid)}/override`, {
            method: "POST",
            body: fd,
          });
          state.currentProject = res.project;
          state.rigEditor.buildImgs.delete(`${p.id}:${res.override.file}`);
          renderRigEditor();
          toast(`已在 ${av} 视角替换「${sym}」，可开启「叠影对齐」微调位置`);
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("btnRigSaveOverrideTf")) {
      $("btnRigSaveOverrideTf").onclick = async () => {
        const p = state.currentProject;
        const rig = p && p.rig;
        const bid = rig && rig.active_build_id;
        if (!p || !bid) return;
        const sym = $("rigBuildSymbol") ? $("rigBuildSymbol").value : "swap_body";
        const av = (rig && rig.active_view) || "side";
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/builds/${encodeURIComponent(bid)}/transform`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              view: av,
              symbol: sym,
              offset_x: Number($("rigOvX") ? $("rigOvX").value : 0) || 0,
              offset_y: Number($("rigOvY") ? $("rigOvY").value : 0) || 0,
              scale: Number($("rigOvScale") ? $("rigOvScale").value : 1) || 1.0,
              rot_deg: Number($("rigOvRot") ? $("rigOvRot").value : 0) || 0,
            }),
          });
          state.currentProject = res.project;
          renderRigEditor();
          toast(`已保存 ${av}:${sym} 对齐参数`);
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("btnRigRemoveOverride")) {
      $("btnRigRemoveOverride").onclick = async () => {
        const p = state.currentProject;
        const rig = p && p.rig;
        const bid = rig && rig.active_build_id;
        if (!p || !bid) return;
        const sym = $("rigBuildSymbol") ? $("rigBuildSymbol").value : "swap_body";
        const av = (rig && rig.active_view) || "side";
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/builds/${encodeURIComponent(bid)}/transform`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ view: av, symbol: sym, remove: true }),
          });
          state.currentProject = res.project;
          renderRigEditor();
          toast(`已移除 ${av}:${sym} 替换贴图`);
        } catch (err) {
          toast(err.message, true);
        }
      };
    }

    if ($("btnRigGenCopyPrompt")) {
      $("btnRigGenCopyPrompt").onclick = () => refreshRigPartsPrompt(true).catch((err) => toast(err.message, true));
    }
    ["rigPromptPreset", "rigPromptStyle", "rigPromptBackdrop", "rigFacing", "rigPromptUseRef", "rigPromptIncludeWeapon"].forEach((id) => {
      if ($(id)) {
        $(id).onchange = () => {
          if (id === "rigFacing") updateRigStrategySummary();
          refreshRigPartsPrompt(false).catch(() => {});
        };
      }
    });
    if ($("btnRigSwitchConnected")) {
      $("btnRigSwitchConnected").onclick = () => {
        if ($("rigSliceMode")) $("rigSliceMode").value = "hybrid";
        if ($("rigSplitStrategy")) $("rigSplitStrategy").value = "connected";
        updateRigStrategySummary();
        if ($("rigSheetInput")) $("rigSheetInput").scrollIntoView({ behavior: "smooth", block: "center" });
        toast("已切换到「AI+纯色切片 + 仅平铺图连通域切片」，请上传 Google 生成的拆件图！");
      };
    }

    if ($("rigShowBones")) $("rigShowBones").onchange = () => drawRigCanvas();
    if ($("rigExplodePreview")) $("rigExplodePreview").onchange = () => drawRigCanvas();
    if ($("rigShowMesh")) $("rigShowMesh").onchange = () => drawRigCanvas();
    if ($("rigShowWeights")) $("rigShowWeights").onchange = () => drawRigCanvas();

    if ($("rigAnimMode")) {
      $("rigAnimMode").onchange = (e) => {
        state.rigEditor.animMode = e.target.value;
        state.rigEditor.animTime = 0;
        if (state.rigEditor.animMode !== "pose") state.rigEditor.animPlaying = true;
        if ($("btnRigAnimToggle")) $("btnRigAnimToggle").textContent = state.rigEditor.animPlaying ? "暂停" : "播放";
        drawRigCanvas();
      };
    }
    if ($("btnRigAnimToggle")) {
      $("btnRigAnimToggle").onclick = () => {
        if (state.rigEditor.animMode === "pose") {
          state.rigEditor.animMode = "idle";
          if ($("rigAnimMode")) $("rigAnimMode").value = "idle";
          state.rigEditor.animPlaying = true;
        } else {
          state.rigEditor.animPlaying = !state.rigEditor.animPlaying;
        }
        $("btnRigAnimToggle").textContent = state.rigEditor.animPlaying ? "暂停" : "播放";
        drawRigCanvas();
      };
    }
    if ($("rigAnimSpeed")) {
      $("rigAnimSpeed").oninput = (e) => {
        state.rigEditor.animSpeed = Number(e.target.value) || 1.0;
      };
    }
    if ($("rigRotSlider")) {
      $("rigRotSlider").oninput = (e) => {
        const deg = Number(e.target.value) || 0;
        if (state.rigEditor.selectedId) {
          state.rigEditor.testRotations[state.rigEditor.selectedId] = deg;
        }
        if ($("rigRotVal")) $("rigRotVal").textContent = `${deg}°`;
        drawRigCanvas();
      };
    }
    if ($("btnRigResetPose")) {
      $("btnRigResetPose").onclick = () => {
        state.rigEditor.testRotations = {};
        state.rigEditor.animMode = "pose";
        if ($("rigAnimMode")) $("rigAnimMode").value = "pose";
        syncRigRotSlider();
        drawRigCanvas();
      };
    }
    if ($("btnRigBakeRot")) {
      $("btnRigBakeRot").onclick = () => {
        const rig = state.currentProject && state.currentProject.rig;
        if (!rig || getActiveRigMode(rig) !== "parts") {
          toast("请在「刚体拆件模式」下选中部件后使用设为基准角", true);
          return;
        }
        const pt = (rig.parts || []).find((x) => x.id === state.rigEditor.selectedId);
        if (!pt) {
          toast("请先选中一个部件", true);
          return;
        }
        const deg = Number(state.rigEditor.testRotations[pt.id]) || 0;
        if (!deg) {
          toast("请先拖动「测试旋转」滑块调整角度，再点击设为基准角", true);
          return;
        }
        pt.rest_rot_deg = Math.round(((Number(pt.rest_rot_deg) || 0) + deg) * 10) / 10;
        // Rotate descendant joints around this part's pivot so lower limbs stay attached
        const rad = (deg * Math.PI) / 180;
        const c = Math.cos(rad), s = Math.sin(rad);
        const descIds = new Set();
        const queue = [pt.id];
        while (queue.length > 0) {
          const curId = queue.shift();
          (rig.parts || []).forEach((ch) => {
            if (ch.parent_id === curId && !descIds.has(ch.id) && ch.id !== pt.id) {
              descIds.add(ch.id);
              const dx = Number(ch.pos_x || 0) - pt.pos_x;
              const dy = Number(ch.pos_y || 0) - pt.pos_y;
              ch.pos_x = Math.round((pt.pos_x + c * dx - s * dy) * 10) / 10;
              ch.pos_y = Math.round((pt.pos_y + s * dx + c * dy) * 10) / 10;
              queue.push(ch.id);
            }
          });
        }
        state.rigEditor.testRotations[pt.id] = 0;
        renderRigEditor();
        toast(`已将 ${deg}° 写入「${pt.name}」静止基准角，请记得保存或另存方案`);
      };
    }

    if ($("rigPresetSelect")) {
      $("rigPresetSelect").onchange = (e) => {
        state.rigEditor.selectedPresetId = e.target.value;
        renderRigPresets();
      };
    }
    const buildPresetBody = (name, presetId = null, opts = {}) => {
      const rig = state.currentProject && state.currentProject.rig;
      const isEmpty = Boolean(opts.empty);
      const chosenMode = opts.rig_mode || getActiveRigMode(rig);
      const chosenFacing = opts.facing || (rig && rig.facing) || ($("rigFacing") ? $("rigFacing").value : "side_right");
      return {
        name,
        preset_id: presetId,
        rig_mode: chosenMode,
        facing: chosenFacing,
        parts: isEmpty ? [] : ((rig && rig.parts) || []),
        slots: isEmpty ? [] : ((rig && rig.slots) || []),
        bones: isEmpty ? [] : ((rig && rig.skinned_mesh && rig.skinned_mesh.bones) || []),
      };
    };
    const autoPresetName = (p, facing, mode, isEmpty) => {
      const fMap = { front: "正面", back: "背面", side_right: "右视", side_left: "左视" };
      const mMap = { parts: "刚体", skinned_mesh: "软蒙皮" };
      const count = ((p.rig && p.rig.presets) || []).length + 1;
      return `${p.name || "角色"}_${fMap[facing] || "右视"}_${mMap[mode] || "刚体"}${isEmpty ? "_空" : ""}_${count}`;
    };
    if ($("btnRigCreateEmptyPreset")) {
      $("btnRigCreateEmptyPreset").onclick = async () => {
        const p = state.currentProject;
        if (!p || !p.rig) return;
        const chosenFacing = $("rigNewPresetFacing") ? $("rigNewPresetFacing").value : "side_right";
        const chosenMode = $("rigNewPresetMode") ? $("rigNewPresetMode").value : "parts";
        const rawName = $("rigNewPresetName") ? $("rigNewPresetName").value.trim() : "";
        const name = rawName || autoPresetName(p, chosenFacing, chosenMode, true);
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/presets`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(buildPresetBody(name, null, { empty: true, facing: chosenFacing, rig_mode: chosenMode })),
          });
          // Save and immediately load into canvas so facing/mode switch takes effect right away
          const loadRes = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/presets/${encodeURIComponent(res.preset.id)}/load`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rig_mode: chosenMode }),
          });
          state.currentProject = loadRes.project;
          state.rigEditor.selectedPresetId = res.preset.id;
          state.rigEditor.partImgs.clear();
          state.rigEditor.meshImg = null;
          state.rigEditor.meshImgKey = "";
          state.rigEditor.testRotations = {};
          if ($("rigNewPresetName")) $("rigNewPresetName").value = "";
          if ($("rigFacing")) $("rigFacing").value = chosenFacing;
          renderRigEditor();
          toast(`已新建并切换到空方案「${res.preset.name}」`);
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("btnRigSavePreset")) {
      $("btnRigSavePreset").onclick = async () => {
        const p = state.currentProject;
        if (!p || !p.rig) return;
        const chosenFacing = $("rigNewPresetFacing") ? $("rigNewPresetFacing").value : ((p.rig && p.rig.facing) || "side_right");
        const chosenMode = $("rigNewPresetMode") ? $("rigNewPresetMode").value : getActiveRigMode(p.rig);
        const rawName = $("rigNewPresetName") ? $("rigNewPresetName").value.trim() : "";
        const name = rawName || autoPresetName(p, chosenFacing, chosenMode, false);
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/presets`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(buildPresetBody(name, null, { facing: chosenFacing, rig_mode: chosenMode })),
          });
          state.currentProject = res.project;
          state.rigEditor.selectedPresetId = res.preset.id;
          if ($("rigNewPresetName")) $("rigNewPresetName").value = "";
          renderRigEditor();
          toast(`已保存方案「${res.preset.name}」`);
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("btnRigOverwritePreset")) {
      $("btnRigOverwritePreset").onclick = async () => {
        const p = state.currentProject;
        const pid = state.rigEditor.selectedPresetId;
        if (!p || !p.rig || !pid) return;
        const cur = (p.rig.presets || []).find((x) => x.id === pid);
        const curName = cur ? cur.name : "当前方案";
        if (!window.confirm(`确定用当前画布配置覆盖保存方案「${curName}」吗？`)) return;
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/presets`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(buildPresetBody(curName, pid)),
          });
          state.currentProject = res.project;
          renderRigEditor();
          toast(`已覆盖更新方案「${res.preset.name}」`);
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("btnRigLoadPreset")) {
      $("btnRigLoadPreset").onclick = async () => {
        const p = state.currentProject;
        const pid = state.rigEditor.selectedPresetId;
        if (!p || !pid) return;
        const chosenMode = $("rigPresetLoadMode") ? $("rigPresetLoadMode").value : "";
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/presets/${encodeURIComponent(pid)}/load`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rig_mode: chosenMode || null }),
          });
          state.currentProject = res.project;
          state.rigEditor.partImgs.clear();
          state.rigEditor.meshImg = null;
          state.rigEditor.meshImgKey = "";
          state.rigEditor.testRotations = {};
          state.rigEditor.animMode = "pose";
          if ($("rigAnimMode")) $("rigAnimMode").value = "pose";
          state.rigEditor.zoom = 1.0;
          state.rigEditor.panX = 0;
          state.rigEditor.panY = 0;
          if ($("rigZoomSlider")) $("rigZoomSlider").value = "1.0";
          closeRigPartMaskEditor();
          renderRigEditor();
          const activeMode = (res.rig && res.rig.rig_mode) === "skinned_mesh" ? "软蒙皮" : "刚体拆件";
          const isEmpty = res.rig && !(res.rig.parts && res.rig.parts.length) && !(res.rig.skinned_mesh && res.rig.skinned_mesh.bones && res.rig.skinned_mesh.bones.length);
          toast(`已加载方案「${res.preset.name}」（${activeMode}${isEmpty ? " · 空方案" : ""}）`);
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("btnRigDeletePreset")) {
      $("btnRigDeletePreset").onclick = async () => {
        const p = state.currentProject;
        const pid = state.rigEditor.selectedPresetId;
        if (!p || !p.rig || !pid) return;
        const cur = (p.rig.presets || []).find((x) => x.id === pid);
        if (!window.confirm(`确定删除方案「${cur ? cur.name : pid}」吗？`)) return;
        try {
          const res = await api(`/api/projects/${encodeURIComponent(p.id)}/rig/presets/${encodeURIComponent(pid)}`, {
            method: "DELETE",
          });
          state.currentProject = res.project;
          state.rigEditor.selectedPresetId = "";
          renderRigEditor();
          toast("已删除保存方案");
        } catch (err) {
          toast(err.message, true);
        }
      };
    }
    if ($("rigZoomSlider")) {
      $("rigZoomSlider").oninput = (e) => {
        state.rigEditor.zoom = Number(e.target.value) || 1.0;
        drawRigCanvas();
      };
    }
    if ($("btnRigResetView")) {
      $("btnRigResetView").onclick = () => {
        state.rigEditor.zoom = 1.0;
        state.rigEditor.panX = 0;
        state.rigEditor.panY = 0;
        if ($("rigZoomSlider")) $("rigZoomSlider").value = "1.0";
        drawRigCanvas();
      };
    }

    if ($("rigModeSwitchMesh")) {
      $("rigModeSwitchMesh").onclick = () => {
        const rig = state.currentProject && state.currentProject.rig;
        if (!rig || !rig.skinned_mesh) return;
        rig.rig_mode = "skinned_mesh";
        state.rigEditor.selectedId = (rig.skinned_mesh.bones[0] && rig.skinned_mesh.bones[0].id) || null;
        state.rigEditor.selectedKind = "bone";
        renderRigEditor();
      };
    }
    if ($("rigModeSwitchParts")) {
      $("rigModeSwitchParts").onclick = () => {
        const rig = state.currentProject && state.currentProject.rig;
        if (!rig || !rig.parts || rig.parts.length === 0) return;
        rig.rig_mode = "parts";
        state.rigEditor.selectedId = rig.parts[0].id;
        state.rigEditor.selectedKind = "part";
        renderRigEditor();
      };
    }

    $("btnSliceRigSheet").onclick = () => runRigSliceOrMesh(false);
    if ($("btnUseExistingRigImg")) {
      $("btnUseExistingRigImg").onclick = () => runRigSliceOrMesh(true);
    }

    const rc = $("rigCanvas");
    rc.addEventListener("wheel", (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.1 : 0.9;
      state.rigEditor.zoom = Math.max(0.5, Math.min(2.5, Math.round(state.rigEditor.zoom * factor * 100) / 100));
      if ($("rigZoomSlider")) $("rigZoomSlider").value = String(state.rigEditor.zoom);
      drawRigCanvas();
    }, { passive: false });

    rc.addEventListener("pointerdown", (e) => {
      const rig = state.currentProject && state.currentProject.rig;
      if (!rig) return;
      const rect = rc.getBoundingClientRect();
      const cx = (e.clientX - rect.left) * (rc.width / Math.max(1, rect.width));
      const cy = (e.clientY - rect.top) * (rc.height / Math.max(1, rect.height));
      state.rigEditor.dragViewport = null;
      const vp = getRigViewport(rig, rc);
      const { scale, ox, oy } = vp;
      const wx = (cx - ox) / scale;
      const wy = (cy - oy) / scale;

      state.rigEditor.lastX = e.clientX;
      state.rigEditor.lastY = e.clientY;
      state.rigEditor.movedMeshBone = false;

      if (e.button === 1 || e.altKey) {
        state.rigEditor.dragging = true;
        state.rigEditor.dragMode = "pan";
        rc.setPointerCapture(e.pointerId);
        return;
      }

      if (state.rigEditor.animMode !== "pose") {
        toast("当前正在动画试播，切回「姿态编辑」后再拖拽骨骼/部件");
        return;
      }

      state.rigEditor.dragViewport = vp;

      const activeMode = getActiveRigMode(rig);

      // 1. Hit-test cyan slots
      const hitSlot = (rig.slots || []).find((sl) => {
        const sx = ox + sl.pos_x * scale;
        const sy = oy + sl.pos_y * scale;
        return Math.hypot(cx - sx, cy - sy) <= 11;
      });
      if (hitSlot) {
        state.rigEditor.selectedKind = "slot";
        state.rigEditor.selectedId = hitSlot.name;
        state.rigEditor.dragging = true;
        state.rigEditor.dragMode = "slot";
        rc.setPointerCapture(e.pointerId);
        drawRigCanvas();
        return;
      }

      if (activeMode === "skinned_mesh" && rig.skinned_mesh) {
        const bones = rig.skinned_mesh.bones || [];
        // Hit-test bone tips first
        for (let i = bones.length - 1; i >= 0; i--) {
          const b = bones[i];
          const tx = ox + Number(b.tip_x ?? b.pos_x) * scale;
          const ty = oy + Number(b.tip_y ?? (b.pos_y + 24)) * scale;
          if (Math.hypot(cx - tx, cy - ty) <= 11) {
            state.rigEditor.selectedId = b.id;
            state.rigEditor.selectedKind = "bone";
            state.rigEditor.dragging = true;
            state.rigEditor.dragMode = "tip";
            rc.setPointerCapture(e.pointerId);
            renderRigEditor();
            return;
          }
        }
        // Hit-test bone root joints
        for (let i = bones.length - 1; i >= 0; i--) {
          const b = bones[i];
          const bx = ox + Number(b.pos_x) * scale;
          const by = oy + Number(b.pos_y) * scale;
          if (Math.hypot(cx - bx, cy - by) <= 11) {
            state.rigEditor.selectedId = b.id;
            state.rigEditor.selectedKind = "bone";
            state.rigEditor.dragging = true;
            state.rigEditor.dragMode = e.shiftKey ? "joint_only" : "pos";
            rc.setPointerCapture(e.pointerId);
            renderRigEditor();
            return;
          }
        }
        return;
      }

      // Parts mode hit-testing
      const parts = rig.parts || [];
      // First check pivot circles
      for (let i = parts.length - 1; i >= 0; i--) {
        const pt = parts[i];
        const px = ox + pt.pos_x * scale;
        const py = oy + pt.pos_y * scale;
        if (Math.hypot(cx - px, cy - py) <= 10) {
          state.rigEditor.selectedId = pt.id;
          state.rigEditor.selectedKind = "part";
          state.rigEditor.dragging = true;
          state.rigEditor.dragMode = "pivot";
          rc.setPointerCapture(e.pointerId);
          renderRigEditor();
          return;
        }
      }

      if (e.shiftKey && state.rigEditor.selectedId) {
        state.rigEditor.dragging = true;
        state.rigEditor.dragMode = "pivot";
        rc.setPointerCapture(e.pointerId);
        return;
      }

      // Hit-test part bounding rects top-down by z_index
      const topDown = [...parts].sort((a, b) => (b.z_index || 0) - (a.z_index || 0));
      const hitPart = topDown.find((pt) => {
        const restRad = ((Number(pt.rest_rot_deg) || 0) * Math.PI) / 180;
        const dx = wx - pt.pos_x;
        const dy = wy - pt.pos_y;
        const c = Math.cos(-restRad), s = Math.sin(-restRad);
        const lx = c * dx - s * dy;
        const ly = s * dx + c * dy;
        return lx >= -pt.pivot_x && lx <= pt.width - pt.pivot_x && ly >= -pt.pivot_y && ly <= pt.height - pt.pivot_y;
      });
      if (hitPart) {
        state.rigEditor.selectedId = hitPart.id;
        state.rigEditor.selectedKind = "part";
        state.rigEditor.dragging = true;
        state.rigEditor.dragMode = "pos";
        rc.setPointerCapture(e.pointerId);
        renderRigEditor();
      }
    });

    rc.addEventListener("pointermove", (e) => {
      if (!state.rigEditor.dragging) return;
      const rig = state.currentProject && state.currentProject.rig;
      if (!rig) return;

      const rect = rc.getBoundingClientRect();
      if (state.rigEditor.dragMode === "pan") {
        state.rigEditor.panX += (e.clientX - state.rigEditor.lastX) * (rc.width / Math.max(1, rect.width));
        state.rigEditor.panY += (e.clientY - state.rigEditor.lastY) * (rc.height / Math.max(1, rect.height));
        state.rigEditor.lastX = e.clientX;
        state.rigEditor.lastY = e.clientY;
        drawRigCanvas();
        return;
      }

      const { scale } = getRigViewport(rig, rc);
      const dx = ((e.clientX - state.rigEditor.lastX) * (rc.width / Math.max(1, rect.width))) / scale;
      const dy = ((e.clientY - state.rigEditor.lastY) * (rc.height / Math.max(1, rect.height))) / scale;
      state.rigEditor.lastX = e.clientX;
      state.rigEditor.lastY = e.clientY;

      if (state.rigEditor.dragMode === "slot") {
        const sl = (rig.slots || []).find((x) => x.name === state.rigEditor.selectedId);
        if (sl) {
          sl.pos_x = Math.round((sl.pos_x + dx) * 10) / 10;
          sl.pos_y = Math.round((sl.pos_y + dy) * 10) / 10;
          drawRigCanvas();
        }
        return;
      }

      if (getActiveRigMode(rig) === "skinned_mesh" && rig.skinned_mesh) {
        const bone = (rig.skinned_mesh.bones || []).find((x) => x.id === state.rigEditor.selectedId);
        if (!bone) return;
        state.rigEditor.movedMeshBone = true;
        if (state.rigEditor.dragMode === "tip") {
          bone.tip_x = Math.round(((bone.tip_x ?? bone.pos_x) + dx) * 10) / 10;
          bone.tip_y = Math.round(((bone.tip_y ?? bone.pos_y) + dy) * 10) / 10;
        } else if (state.rigEditor.dragMode === "joint_only") {
          bone.pos_x = Math.round((bone.pos_x + dx) * 10) / 10;
          bone.pos_y = Math.round((bone.pos_y + dy) * 10) / 10;
        } else {
          bone.pos_x = Math.round((bone.pos_x + dx) * 10) / 10;
          bone.pos_y = Math.round((bone.pos_y + dy) * 10) / 10;
          bone.tip_x = Math.round(((bone.tip_x ?? bone.pos_x) + dx) * 10) / 10;
          bone.tip_y = Math.round(((bone.tip_y ?? bone.pos_y) + dy) * 10) / 10;
        }
        drawRigCanvas();
        return;
      }

      const pt = (rig.parts || []).find((x) => x.id === state.rigEditor.selectedId);
      if (!pt) return;
      if (state.rigEditor.dragMode === "pivot") {
        // Compensate pos_x/pos_y simultaneously so the sprite image stays locked in place while moving Pivot!
        const restRad = ((Number(pt.rest_rot_deg) || 0) * Math.PI) / 180;
        const cr = Math.cos(-restRad), sr = Math.sin(-restRad);
        pt.pivot_x = Math.round((pt.pivot_x + cr * dx - sr * dy) * 10) / 10;
        pt.pivot_y = Math.round((pt.pivot_y + sr * dx + cr * dy) * 10) / 10;
        pt.pos_x = Math.round((pt.pos_x + dx) * 10) / 10;
        pt.pos_y = Math.round((pt.pos_y + dy) * 10) / 10;
      } else {
        pt.pos_x = Math.round((pt.pos_x + dx) * 10) / 10;
        pt.pos_y = Math.round((pt.pos_y + dy) * 10) / 10;
      }
      drawRigCanvas();
    });

    rc.addEventListener("pointerup", () => {
      const wasMeshMove = state.rigEditor.dragging && state.rigEditor.movedMeshBone;
      const wasDragging = state.rigEditor.dragging;
      state.rigEditor.dragging = false;
      state.rigEditor.dragViewport = null;
      state.rigEditor.movedMeshBone = false;
      if (wasMeshMove) {
        recomputeActiveMeshWeights();
      } else if (wasDragging) {
        drawRigCanvas();
      }
    });

    // Inline Part Mask Editor events
    if ($("btnRigMaskClose")) $("btnRigMaskClose").onclick = () => closeRigPartMaskEditor();
    if ($("btnRigMaskErase")) {
      $("btnRigMaskErase").onclick = () => {
        state.rigEditor.maskEdit.brushMode = "erase";
        $("btnRigMaskErase").classList.add("btn-primary");
        $("btnRigMaskErase").classList.remove("btn-outline");
        $("btnRigMaskRestore").classList.add("btn-outline");
        $("btnRigMaskRestore").classList.remove("btn-primary");
      };
    }
    if ($("btnRigMaskRestore")) {
      $("btnRigMaskRestore").onclick = () => {
        state.rigEditor.maskEdit.brushMode = "restore";
        $("btnRigMaskRestore").classList.add("btn-primary");
        $("btnRigMaskRestore").classList.remove("btn-outline");
        $("btnRigMaskErase").classList.add("btn-outline");
        $("btnRigMaskErase").classList.remove("btn-primary");
      };
    }
    if ($("btnRigMaskUndo")) {
      $("btnRigMaskUndo").onclick = () => {
        const me = state.rigEditor.maskEdit;
        if (!me.maskCanvas || me.undoStack.length === 0) return;
        const snap = me.undoStack.pop();
        me.maskCanvas.getContext("2d").putImageData(snap, 0, 0);
        redrawRigPartMaskCanvas();
      };
    }
    const pmc = $("rigPartMaskCanvas");
    if (pmc) {
      pmc.addEventListener("pointerdown", (e) => {
        const me = state.rigEditor.maskEdit;
        if (!me.maskCanvas) return;
        const mctx = me.maskCanvas.getContext("2d");
        me.undoStack.push(mctx.getImageData(0, 0, me.maskCanvas.width, me.maskCanvas.height));
        if (me.undoStack.length > 15) me.undoStack.shift();
        me.drawing = true;
        pmc.setPointerCapture(e.pointerId);
        paintRigPartMaskAt(e.clientX, e.clientY);
      });
      pmc.addEventListener("pointermove", (e) => {
        if (!state.rigEditor.maskEdit.drawing) return;
        paintRigPartMaskAt(e.clientX, e.clientY);
      });
      pmc.addEventListener("pointerup", () => {
        state.rigEditor.maskEdit.drawing = false;
      });
    }
    if ($("btnRigMaskSave")) {
      $("btnRigMaskSave").onclick = () => {
        const me = state.rigEditor.maskEdit;
        const p = state.currentProject;
        if (!me.maskCanvas || !p || !me.partId) return;
        $("btnRigMaskSave").disabled = true;
        me.maskCanvas.toBlob(async (blob) => {
          try {
            const fd = new FormData();
            fd.append("mask", blob, "part_mask.png");
            const res = await api(
              `/api/projects/${encodeURIComponent(p.id)}/rig/parts/${encodeURIComponent(me.partId)}/mask`,
              { method: "POST", body: fd }
            );
            state.currentProject = res.project;
            const part = res.part;
            state.rigEditor.partImgs.delete(`${p.id}:${part.file}`);
            renderRigEditor();
            toast(`部件「${part.name}」遮罩已保存！`);
          } catch (err) {
            toast(err.message, true);
          } finally {
            $("btnRigMaskSave").disabled = false;
          }
        }, "image/png");
      };
    }

    $("btnSaveRig").onclick = async () => {
      const rig = state.currentProject && state.currentProject.rig;
      if (!rig) return;
      const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/update`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          parts: rig.parts || [],
          slots: rig.slots || [],
          rig_mode: getActiveRigMode(rig),
          facing: rig.facing || ($("rigFacing") ? $("rigFacing").value : "side_right"),
          skinned_mesh: rig.skinned_mesh || null,
        }),
      });
      state.currentProject = res.project;
      toast("骨骼绑定配置已保存");
    };

    $("btnExportRig").onclick = async () => {
      if (!state.currentProject) return;
      $("btnExportRig").disabled = true;
      try {
        await $("btnSaveRig").onclick();
        const rig = state.currentProject.rig;
        const activeMode = getActiveRigMode(rig);
        const wantMultiview = Boolean($("rigExportMultiview") && $("rigExportMultiview").checked) && activeMode === "parts";
        const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/export`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            godot_res_dir: $("rigGodotResDir").value.trim() || "res://assets/rigs",
            direct_write_godot: $("rigDirectGodot").checked,
            export_mode: wantMultiview ? "multiview" : activeMode,
            include_animations: $("rigIncludeAnims") ? $("rigIncludeAnims").checked : true,
          }),
        });
        const m = res.metadata;
        const syncMsg = (m.written_to_godot && m.written_to_godot.length)
          ? ` · 已直写 Godot (${m.written_to_godot.length} 个文件)`
          : "";
        const modeLabel = m.export_mode === "skinned_mesh"
          ? "Polygon2D 软蒙皮"
          : (m.export_mode === "multiview" ? "三朝向 PaperDoll + Builds" : "Skeleton2D 刚体拆件");
        $("rigExportResult").innerHTML = `导出成功 (${modeLabel})：<b>${m.tscn_file}</b>${syncMsg} · <a class="btn btn-sm btn-primary" href="${res.download_url}" download="${res.filename}">下载 ${res.filename}</a>`;
        toast("Godot 4 骨骼场景 (.tscn) 导出成功！");
      } catch (err) {
        toast(err.message, true);
      } finally {
        $("btnExportRig").disabled = false;
      }
    };

    wireGameAssetsEvents();
  }

  // ---- Tab 7: Game Asset Screening & Direct Import ----
  function populateStudioAssetsDropdown() {
    const sel = $("gaStudioAssetSelect");
    if (!sel) return;
    sel.innerHTML = "";
    const p = state.currentProject;
    const opts = [];
    if (p && p.preprocessed_reference) {
      opts.push({ rel: p.preprocessed_reference, label: `立绘预处理参考图 (${p.preprocessed_reference.split("/").pop()})` });
    }
    if (p && p.raw_reference) {
      opts.push({ rel: p.raw_reference, label: `原始立绘 (${p.raw_reference.split("/").pop()})` });
    }
    if (p && Array.isArray(p.static_assets)) {
      p.static_assets.forEach((it) => {
        opts.push({ rel: it.rel_path, label: `Tab 5 批处理: ${it.filename} (${it.width}×${it.height})` });
      });
    }
    if (opts.length === 0) {
      const o = document.createElement("option");
      o.value = "";
      o.textContent = "当前角色暂无已加工资产（先去 Tab 1/5 生成）";
      sel.appendChild(o);
      return;
    }
    opts.forEach((it) => {
      const o = document.createElement("option");
      o.value = it.rel;
      o.textContent = it.label;
      sel.appendChild(o);
    });
  }

  function currentGameSlot() {
    return state.gameAssets.slots.find((s) => s.id === state.gameAssets.selectedSlotId) || null;
  }

  async function loadGameAssetsCatalog(explicitDir = null) {
    const dirVal = explicitDir !== null ? explicitDir : ($("gaProjectDir").value.trim());
    const q = dirVal ? `?project_dir=${encodeURIComponent(dirVal)}` : "";
    const data = await api(`/api/game-assets/catalog${q}`);
    state.gameAssets.loaded = true;
    state.gameAssets.projectDir = data.project_dir || "";
    state.gameAssets.categories = data.categories || [];
    state.gameAssets.slots = data.slots || [];
    state.gameAssets.overrides = data.overrides || {};
    $("gaProjectDir").value = state.gameAssets.projectDir;
    $("gaStatus").textContent = `已联动 ${state.gameAssets.slots.length} 个游戏槽位 · ${Object.keys(state.gameAssets.overrides).length} 项生效覆盖`;
    if (!currentGameSlot() && state.gameAssets.slots.length > 0) {
      const preferred = state.gameAssets.slots.find((s) => s.category === "art_style") || state.gameAssets.slots[0];
      state.gameAssets.selectedSlotId = preferred.id;
      if (state.gameAssets.activeCategory === "all" && preferred.category === "art_style") {
        state.gameAssets.activeCategory = "art_style";
      }
      state.gameAssets.previewResPath = preferred.active_override || (preferred.candidates[0] && preferred.candidates[0].res_path) || "";
    } else {
      const cur = currentGameSlot();
      if (cur && !cur.candidates.some((c) => c.res_path === state.gameAssets.previewResPath)) {
        state.gameAssets.previewResPath = cur.active_override || (cur.candidates[0] && cur.candidates[0].res_path) || "";
      }
    }
    renderGameAssets();
    renderWorkflowChrome(state.activeTab);
  }

  function renderGameAssets() {
    const ga = state.gameAssets;
    const catBar = $("gaCategoryTabs");
    catBar.innerHTML = "";
    const cats = [{ id: "all", label: "全部" }, ...ga.categories];
    cats.forEach((c) => {
      const b = document.createElement("button");
      b.className = `ga-cat-pill ${ga.activeCategory === c.id ? "active" : ""}`;
      b.textContent = c.label;
      b.onclick = () => {
        ga.activeCategory = c.id;
        const firstMatch = ga.slots.find((s) => c.id === "all" || s.category === c.id);
        if (firstMatch && (!currentGameSlot() || (c.id !== "all" && currentGameSlot().category !== c.id))) {
          ga.selectedSlotId = firstMatch.id;
          ga.previewResPath = firstMatch.active_override || (firstMatch.candidates[0] && firstMatch.candidates[0].res_path) || "";
        }
        renderGameAssets();
      };
      catBar.appendChild(b);
    });

    const listEl = $("gaSlotList");
    listEl.innerHTML = "";
    const kw = (ga.search || "").trim().toLowerCase();
    const filtered = ga.slots.filter((s) => {
      if (ga.activeCategory !== "all" && s.category !== ga.activeCategory) return false;
      if (!kw) return true;
      return s.id.toLowerCase().includes(kw) || s.label.toLowerCase().includes(kw);
    });
    filtered.forEach((s) => {
      const btn = document.createElement("button");
      btn.className = `ga-slot-item ${s.id === ga.selectedSlotId ? "selected" : ""}`;
      const dotCls = s.active_override ? "is-active" : (s.candidates.length > 0 ? "has-cands" : "");
      btn.innerHTML = `
        <span style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${s.label}</span>
        <span style="display:flex; align-items:center; gap:6px; flex-shrink:0;">
          <span class="hint" style="margin:0;">${s.candidates.length}</span>
          <span class="ga-slot-dot ${dotCls}"></span>
        </span>
      `;
      btn.onclick = () => {
        ga.selectedSlotId = s.id;
        ga.previewResPath = s.active_override || (s.candidates[0] && s.candidates[0].res_path) || "";
        renderGameAssets();
      };
      listEl.appendChild(btn);
    });

    renderGameAssetStage();
    renderGameAssetCandidates();
  }

  function renderGameAssetStage() {
    const ga = state.gameAssets;
    const slot = currentGameSlot();
    const stage = $("gaStage");
    stage.className = `ga-stage bg-${ga.bgMode}`;
    if (!slot) {
      $("gaSlotTitle").textContent = "请选择左侧游戏槽位";
      $("gaSlotSpec").textContent = "";
      $("gaActiveBadge").textContent = "未选择";
      $("gaActiveBadge").className = "ga-badge";
      $("gaPreviewPath").textContent = "";
      $("btnGaApply").disabled = true;
      $("btnGaReset").disabled = true;
      stage.innerHTML = `<span class="hint">点击左侧槽位或右侧候选即可大图对比</span>`;
      return;
    }

    $("gaSlotTitle").textContent = `${slot.label} (${slot.id})`;
    $("gaSlotSpec").textContent = `分类: ${slot.category} · 规格: ${slot.spec || slot.kind}`;
    if (slot.active_override) {
      $("gaActiveBadge").textContent = `已启用: ${slot.active_override.split("/").pop()}`;
      $("gaActiveBadge").className = "ga-badge active";
    } else {
      $("gaActiveBadge").textContent = "当前: 默认程序化资产";
      $("gaActiveBadge").className = "ga-badge";
    }

    const cand = slot.candidates.find((c) => c.res_path === ga.previewResPath) || slot.candidates[0] || null;
    if (cand) ga.previewResPath = cand.res_path;
    $("btnGaApply").disabled = !cand || cand.res_path === slot.active_override;
    $("btnGaReset").disabled = !slot.active_override;

    if (!cand) {
      $("gaPreviewPath").textContent = `候选目录: assets/candidates/${slot.id}/ (暂无候选文件，可在下方上传或从工作台导入)`;
      stage.innerHTML = `<span class="hint">暂无候选资源 · 可从下方直接上传图片/音频入库</span>`;
      return;
    }

    $("gaPreviewPath").textContent = `${cand.res_path} · ${(cand.size_bytes / 1024).toFixed(1)} KB`;
    const url = `${cand.preview_url}&t=${Date.now()}`;
    if (["png", "jpg", "jpeg", "webp", "svg"].includes(cand.ext)) {
      stage.innerHTML = `<img src="${url}" style="transform: scale(${ga.zoom});" alt="${cand.name}" />`;
    } else if (["wav", "ogg", "mp3"].includes(cand.ext)) {
      stage.innerHTML = `<div style="text-align:center; width:85%;"><div style="margin-bottom:10px; font-weight:600;">${cand.name}</div><audio controls src="${url}" style="width:100%;"></audio></div>`;
    } else {
      stage.innerHTML = `<div style="text-align:center;"><div style="font-weight:600; margin-bottom:6px;">${cand.name}</div><div class="hint">${cand.ext.toUpperCase()} 场景 / 模型资产 · 请在 Godot 编辑器内预览</div></div>`;
    }
  }

  function renderGameAssetCandidates() {
    const ga = state.gameAssets;
    const slot = currentGameSlot();
    const grid = $("gaCandidateGrid");
    grid.innerHTML = "";
    if (!slot) {
      $("gaCandCount").textContent = "0 个候选";
      return;
    }
    $("gaCandCount").textContent = `${slot.candidates.length} 个候选`;
    slot.candidates.forEach((cand) => {
      const isSel = cand.res_path === ga.previewResPath;
      const isActive = cand.res_path === slot.active_override;
      const card = document.createElement("div");
      card.className = `ga-cand-card ${isSel ? "selected" : ""} ${isActive ? "active-override" : ""}`;
      let thumbHtml = `<span class="hint">${cand.ext.toUpperCase()}</span>`;
      if (["png", "jpg", "jpeg", "webp", "svg"].includes(cand.ext)) {
        thumbHtml = `<img src="${cand.preview_url}" alt="${cand.name}" />`;
      } else if (["wav", "ogg", "mp3"].includes(cand.ext)) {
        thumbHtml = `<span style="font-size:22px;">🔊</span>`;
      }
      card.innerHTML = `
        <div class="ga-cand-thumb">${thumbHtml}</div>
        <div class="ga-cand-meta">
          <div class="ga-cand-name">${cand.name}</div>
          ${isActive ? `<div class="ga-cand-tag">✓ 游戏当前启用</div>` : `<div class="hint" style="margin:0;">${(cand.size_bytes / 1024).toFixed(1)} KB</div>`}
        </div>
      `;
      card.onclick = () => {
        ga.previewResPath = cand.res_path;
        renderGameAssetStage();
        renderGameAssetCandidates();
      };
      grid.appendChild(card);
    });
  }

  function wireGameAssetsEvents() {
    $("btnGaRefresh").onclick = () => {
      loadGameAssetsCatalog($("gaProjectDir").value.trim()).then(() => toast("游戏槽位目录已刷新")).catch((err) => toast(err.message, true));
    };
    $("gaSearch").oninput = () => {
      state.gameAssets.search = $("gaSearch").value;
      renderGameAssets();
    };
    document.querySelectorAll(".ga-bg-btn").forEach((b) => {
      b.onclick = () => {
        state.gameAssets.bgMode = b.dataset.bg;
        document.querySelectorAll(".ga-bg-btn").forEach((x) => x.classList.toggle("active", x === b));
        renderGameAssetStage();
      };
    });
    $("gaZoom").oninput = () => {
      state.gameAssets.zoom = Number($("gaZoom").value);
      const img = $("gaStage").querySelector("img");
      if (img) img.style.transform = `scale(${state.gameAssets.zoom})`;
    };
    $("btnGaApply").onclick = async () => {
      const slot = currentGameSlot();
      if (!slot || !state.gameAssets.previewResPath) return;
      try {
        await api("/api/game-assets/select", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            slot_id: slot.id,
            res_path: state.gameAssets.previewResPath,
            project_dir: state.gameAssets.projectDir,
          }),
        });
        await loadGameAssetsCatalog(state.gameAssets.projectDir);
        toast(`已应用到游戏槽位：${slot.label}`);
      } catch (err) {
        toast(err.message, true);
      }
    };
    $("btnGaReset").onclick = async () => {
      const slot = currentGameSlot();
      if (!slot) return;
      try {
        await api("/api/game-assets/reset", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ slot_id: slot.id, project_dir: state.gameAssets.projectDir }),
        });
        await loadGameAssetsCatalog(state.gameAssets.projectDir);
        toast(`已恢复默认资产：${slot.label}`);
      } catch (err) {
        toast(err.message, true);
      }
    };
    $("btnGaUpload").onclick = async () => {
      const slot = currentGameSlot();
      if (!slot) { toast("请先选择左侧目标槽位", true); return; }
      const f = $("gaUploadFile").files[0];
      if (!f) { toast("请先选择要上传的本地文件", true); return; }
      const fd = new FormData();
      fd.append("slot_id", slot.id);
      fd.append("file", f);
      fd.append("apply_now", $("gaUploadApplyNow").checked ? "true" : "false");
      fd.append("project_dir", state.gameAssets.projectDir);
      try {
        const res = await api("/api/game-assets/upload", { method: "POST", body: fd });
        state.gameAssets.previewResPath = res.res_path;
        await loadGameAssetsCatalog(state.gameAssets.projectDir);
        toast(`已入库到 ${slot.id}/${res.filename}`);
      } catch (err) {
        toast(err.message, true);
      }
    };
    $("btnGaImportStudio").onclick = async () => {
      const slot = currentGameSlot();
      const rel = $("gaStudioAssetSelect").value;
      if (!slot || !state.currentProject || !rel) {
        toast("请先确保已选中槽位且当前项目有可导入素材", true);
        return;
      }
      try {
        const res = await api("/api/game-assets/import-from-project", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            project_id: state.currentProject.id,
            rel_path: rel,
            slot_id: slot.id,
            apply_now: $("gaUploadApplyNow").checked,
            project_dir: state.gameAssets.projectDir,
          }),
        });
        state.gameAssets.previewResPath = res.res_path;
        await loadGameAssetsCatalog(state.gameAssets.projectDir);
        toast(`已从工作台一键导入：${res.filename}`);
      } catch (err) {
        toast(err.message, true);
      }
    };
  }

  async function pollApiJob(projectId, actionName, providerId, jobId) {
    const timer = setInterval(async () => {
      try {
        const res = await api(
          `/api/projects/${encodeURIComponent(projectId)}/actions/${encodeURIComponent(actionName)}/jobs/${encodeURIComponent(providerId)}/${encodeURIComponent(jobId)}`
        );
        $("apiJobStatus").textContent = res.job.message || res.job.status;
        if (res.job.status === "succeeded") {
          clearInterval(timer);
          if (res.project) {
            state.currentProject = res.project;
            state.currentAction = actionName;
            renderAllViews();
          }
          toast("API 视频生成并抠图完成！");
        } else if (res.job.status === "failed") {
          clearInterval(timer);
          toast(`生成失败: ${res.job.message}`, true);
        }
      } catch (err) {
        clearInterval(timer);
        toast(err.message, true);
      }
    }, 5000);
  }

  async function init() {
    wireEvents();
    const boot = await api("/api/bootstrap");
    state.bootstrap = boot;
    state.projects = boot.projects || [];
    populateSettingsForm(boot.settings, boot.providers);
    await refreshCharPrompt();
    await refreshPrompt();

    if (state.projects.length === 0) {
      await createNewProject("Hero_01");
    } else {
      await selectProject(state.projects[0].id);
    }
    let initialTab = "step1";
    try {
      const hashTab = (window.location.hash || "").replace(/^#/, "");
      const savedTab = localStorage.getItem("sf.activeTab") || "";
      if (TAB_META[hashTab]) initialTab = hashTab;
      else if (TAB_META[savedTab]) initialTab = savedTab;
    } catch (_) {}
    switchTab(initialTab);
    requestAnimationFrame(animationTick);
  }

  init().catch((err) => toast(`初始化失败: ${err.message}`, true));
})();
