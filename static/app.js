(() => {
  const state = {
    bootstrap: null,
    projects: [],
    currentProject: null,
    currentAction: "idle",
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
      dragging: false,
      dragMode: "pos",
      lastX: 0,
      lastY: 0,
      partImgs: new Map(),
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

  // ---- Tabs ----
  function switchTab(tabKey) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabKey);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabKey}`);
    });
    if (tabKey === "step3") {
      renderStep3();
    } else if (tabKey === "step4") {
      syncExportActionDropdown();
    } else if (tabKey === "step6") {
      renderRigEditor();
    } else if (tabKey === "step7") {
      populateStudioAssetsDropdown();
      if (!state.gameAssets.loaded) {
        loadGameAssetsCatalog().catch((err) => toast(err.message, true));
      } else {
        renderGameAssets();
      }
    }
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

  async function selectProject(projectId) {
    const data = await api(`/api/projects/${encodeURIComponent(projectId)}`);
    state.currentProject = data.project;
    const actions = Object.keys(state.currentProject.actions || {});
    state.currentAction = actions.length > 0 ? actions[0] : "idle";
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
      if (!state.playtest.enabled) return;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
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

  // ---- Step 6: 2D Rigging Editor ----
  function renderRigEditor() {
    const p = state.currentProject;
    const rig = p && p.rig ? p.rig : null;
    const listEl = $("rigPartsList");
    if (!rig || !rig.parts || rig.parts.length === 0) {
      listEl.innerHTML = `<p class="hint">请先在左侧上传 Banana 3 生成的拆件平铺图，点击「自动切片拆件」。</p>`;
      drawRigCanvas();
      return;
    }

    rig.parts.forEach((pt) => {
      const key = `${p.id}:${pt.file}`;
      if (!state.rigEditor.partImgs.has(key)) {
        const img = new Image();
        img.onload = () => drawRigCanvas();
        img.src = fileUrl(p.id, pt.rel_path);
        state.rigEditor.partImgs.set(key, img);
      }
    });
    if (!state.rigEditor.selectedId) state.rigEditor.selectedId = rig.parts[0].id;

    listEl.innerHTML = "";
    rig.parts.forEach((pt) => {
      const row = document.createElement("div");
      row.className = `rig-part-row ${state.rigEditor.selectedId === pt.id ? "active" : ""}`;
      row.onclick = () => { state.rigEditor.selectedId = pt.id; renderRigEditor(); };

      const thumb = document.createElement("img");
      thumb.className = "rig-part-thumb checkerboard";
      thumb.src = fileUrl(p.id, pt.rel_path);

      const nameInp = document.createElement("input");
      nameInp.type = "text";
      nameInp.value = pt.name;
      nameInp.onchange = (e) => { pt.name = e.target.value.trim() || pt.id; drawRigCanvas(); };

      const parentSel = document.createElement("select");
      parentSel.innerHTML = `<option value="">(根骨骼)</option>`;
      rig.parts.forEach((cand) => {
        if (cand.id === pt.id) return;
        const opt = document.createElement("option");
        opt.value = cand.id;
        opt.textContent = `父: ${cand.name}`;
        if (pt.parent_id === cand.id) opt.selected = true;
        parentSel.appendChild(opt);
      });
      parentSel.onchange = (e) => { pt.parent_id = e.target.value; drawRigCanvas(); };

      const zInp = document.createElement("input");
      zInp.type = "number";
      zInp.title = "Z 层级";
      zInp.value = pt.z_index || 0;
      zInp.onchange = (e) => { pt.z_index = Number(e.target.value) || 0; drawRigCanvas(); };

      row.appendChild(thumb);
      row.appendChild(nameInp);
      row.appendChild(parentSel);
      row.appendChild(zInp);
      listEl.appendChild(row);
    });
    drawRigCanvas();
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
    if (!rig || !rig.parts) return;

    const sw = (rig.sheet_size && rig.sheet_size[0]) || 1024;
    const sh = (rig.sheet_size && rig.sheet_size[1]) || 1024;
    const scale = Math.min((w - 40) / sw, (h - 40) / sh);
    const ox = (w - sw * scale) / 2;
    const oy = (h - sh * scale) / 2;

    const sorted = [...rig.parts].sort((a, b) => (a.z_index || 0) - (b.z_index || 0));
    const explode = Boolean($("rigExplodePreview") && $("rigExplodePreview").checked);
    const rootPt = rig.parts.find((x) => !x.parent_id) || rig.parts[0];
    const explodeOffset = (pt) => {
      if (!explode || !rootPt || pt.id === rootPt.id) return { dx: 0, dy: 0 };
      return {
        dx: (pt.pos_x - rootPt.pos_x) * 0.35,
        dy: (pt.pos_y - rootPt.pos_y) * 0.35,
      };
    };

    sorted.forEach((pt) => {
      const img = state.rigEditor.partImgs.get(`${p.id}:${pt.file}`);
      const off = explodeOffset(pt);
      const cx = ox + (pt.pos_x + off.dx) * scale;
      const cy = oy + (pt.pos_y + off.dy) * scale;
      const dw = pt.width * scale;
      const dh = pt.height * scale;
      const pxOff = pt.pivot_x * scale;
      const pyOff = pt.pivot_y * scale;
      if (img && img.complete && img.naturalWidth) {
        ctx.drawImage(img, cx - pxOff, cy - pyOff, dw, dh);
      }
      if (state.rigEditor.selectedId === pt.id) {
        ctx.strokeStyle = "#4cc2ff";
        ctx.lineWidth = 1.5;
        ctx.strokeRect(cx - pxOff, cy - pyOff, dw, dh);
      }
    });

    // Draw parent-child bone lines, red pivot dots, and cyan weapon/flask slot markers
    const byId = new Map(rig.parts.map((x) => [x.id, x]));
    rig.parts.forEach((pt) => {
      const off = explodeOffset(pt);
      const cx = ox + (pt.pos_x + off.dx) * scale;
      const cy = oy + (pt.pos_y + off.dy) * scale;
      if (pt.parent_id && byId.has(pt.parent_id)) {
        const par = byId.get(pt.parent_id);
        const pOff = explodeOffset(par);
        ctx.strokeStyle = "rgba(52, 211, 153, 0.85)";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(ox + (par.pos_x + pOff.dx) * scale, oy + (par.pos_y + pOff.dy) * scale);
        ctx.lineTo(cx, cy);
        ctx.stroke();
      }
      ctx.fillStyle = state.rigEditor.selectedId === pt.id ? "#f87171" : "#fbbf24";
      ctx.beginPath();
      ctx.arc(cx, cy, 4.5, 0, Math.PI * 2);
      ctx.fill();
    });

    (rig.slots || []).forEach((sl) => {
      const par = byId.get(sl.parent_id);
      const pOff = par ? explodeOffset(par) : { dx: 0, dy: 0 };
      const sx = ox + (sl.pos_x + pOff.dx) * scale;
      const sy = oy + (sl.pos_y + pOff.dy) * scale;
      ctx.strokeStyle = "#22d3ee";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(sx, sy, 6, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = "#22d3ee";
      ctx.font = "11px sans-serif";
      ctx.fillText(sl.name, sx + 8, sy + 4);
    });
  }

  function wireRigEvents() {
    if ($("rigExplodePreview")) {
      $("rigExplodePreview").onchange = () => drawRigCanvas();
    }
    $("btnSliceRigSheet").onclick = async () => {
      if (!state.currentProject) return;
      const f = $("rigSheetInput").files[0];
      if (!f) { toast("请先选择角色立绘或拆件图", true); return; }
      const fd = new FormData();
      fd.append("image", f);
      fd.append("mode", $("rigSliceMode").value);
      fd.append("split_strategy", $("rigSplitStrategy") ? $("rigSplitStrategy").value : "auto");
      fd.append("neck_ratio", String((Number($("rigNeckRatio") ? $("rigNeckRatio").value : 40) || 40) / 100));
      fd.append("hip_ratio", String((Number($("rigHipRatio") ? $("rigHipRatio").value : 69) || 69) / 100));
      $("btnSliceRigSheet").disabled = true;
      toast("正在智能识别并自动拆件…");
      try {
        const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/slice`, {
          method: "POST",
          body: fd,
        });
        state.currentProject = res.project;
        state.rigEditor.partImgs.clear();
        state.rigEditor.selectedId = null;
        renderRigEditor();
        toast(`切片成功，共识别 ${res.rig.parts.length} 个独立部件！`);
      } catch (err) {
        toast(err.message, true);
      } finally {
        $("btnSliceRigSheet").disabled = false;
      }
    };

    const rc = $("rigCanvas");
    rc.addEventListener("pointerdown", (e) => {
      const rig = state.currentProject && state.currentProject.rig;
      if (!rig || !state.rigEditor.selectedId) return;
      state.rigEditor.dragging = true;
      state.rigEditor.dragMode = e.shiftKey ? "pivot" : "pos";
      state.rigEditor.lastX = e.clientX;
      state.rigEditor.lastY = e.clientY;
      rc.setPointerCapture(e.pointerId);
    });
    rc.addEventListener("pointermove", (e) => {
      if (!state.rigEditor.dragging) return;
      const rig = state.currentProject && state.currentProject.rig;
      const pt = rig && rig.parts.find((x) => x.id === state.rigEditor.selectedId);
      if (!pt) return;
      const sw = (rig.sheet_size && rig.sheet_size[0]) || 1024;
      const sh = (rig.sheet_size && rig.sheet_size[1]) || 1024;
      const scale = Math.min((rc.width - 40) / sw, (rc.height - 40) / sh);
      const rect = rc.getBoundingClientRect();
      const dx = ((e.clientX - state.rigEditor.lastX) * (rc.width / Math.max(1, rect.width))) / scale;
      const dy = ((e.clientY - state.rigEditor.lastY) * (rc.height / Math.max(1, rect.height))) / scale;
      state.rigEditor.lastX = e.clientX;
      state.rigEditor.lastY = e.clientY;
      if (state.rigEditor.dragMode === "pivot") {
        pt.pivot_x = Math.round((pt.pivot_x + dx) * 10) / 10;
        pt.pivot_y = Math.round((pt.pivot_y + dy) * 10) / 10;
      } else {
        pt.pos_x = Math.round((pt.pos_x + dx) * 10) / 10;
        pt.pos_y = Math.round((pt.pos_y + dy) * 10) / 10;
      }
      drawRigCanvas();
    });
    rc.addEventListener("pointerup", () => { state.rigEditor.dragging = false; });

    $("btnSaveRig").onclick = async () => {
      const rig = state.currentProject && state.currentProject.rig;
      if (!rig) return;
      const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/update`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ parts: rig.parts, slots: rig.slots || [] }),
      });
      state.currentProject = res.project;
      toast("骨骼绑定配置已保存");
    };

    $("btnExportRig").onclick = async () => {
      if (!state.currentProject) return;
      $("btnExportRig").disabled = true;
      try {
        await $("btnSaveRig").onclick();
        const res = await api(`/api/projects/${encodeURIComponent(state.currentProject.id)}/rig/export`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            godot_res_dir: $("rigGodotResDir").value.trim() || "res://assets/rigs",
            direct_write_godot: $("rigDirectGodot").checked,
          }),
        });
        const m = res.metadata;
        const syncMsg = (m.written_to_godot && m.written_to_godot.length)
          ? ` · 已直写 Godot (${m.written_to_godot.length} 个文件)`
          : "";
        $("rigExportResult").innerHTML = `导出成功：<b>${m.tscn_file}</b>${syncMsg} · <a class="btn btn-sm btn-primary" href="${res.download_url}" download="${res.filename}">下载 ${res.filename}</a>`;
        toast("Godot Skeleton2D .tscn 导出成功！");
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
    requestAnimationFrame(animationTick);
  }

  init().catch((err) => toast(`初始化失败: ${err.message}`, true));
})();
