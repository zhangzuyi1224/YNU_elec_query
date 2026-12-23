(() => {
  const SMTP_GUIDES = {
    qq: "QQ 邮箱：登录网页版 QQ 邮箱，进入「设置 - 账户」，向下开启「POP3/IMAP/SMTP 服务」，按提示生成 16 位授权码填入上方即可（不要填 QQ 登录密码）。",
    "163": "网易 163 邮箱：登录网页版 163 邮箱，进入「设置 - POP3/SMTP/IMAP」，开启「IMAP/SMTP 服务」，新增并复制客户端授权密码填入上方。",
    "126": "网易 126 邮箱：登录网页版 126 邮箱，进入「设置 - POP3/SMTP/IMAP」，开启「IMAP/SMTP 服务」，生成客户端授权密码填入上方。",
    gmail: "Gmail：需先开启 Google 账号「两步验证」，随后在账号安全设置中创建一个「应用专用密码」（16 位）填入授权码栏。",
    outlook: "Outlook / Hotmail：使用端口 587 且关闭 SSL（启用 STARTTLS）；若开启了两步验证，需在微软安全设置中生成应用密码。",
    custom: "自定义 SMTP：请向邮箱服务商或学校信息中心确认 SMTP 服务器地址、端口（SSL 常用 465，STARTTLS 常用 587）及授权密码。",
  };

  const state = {
    data: null,
    historyScope: "current",
    logFilter: "important",
    times: [],
    activePreset: "qq",
    formsInitialized: false,
    cachedLogs: [],
    dormDirty: false,
    emailDirty: false,
    timeInputTouched: false,
  };

  const DORM_CLEAN_HINT = "带「即时生效」的开关与启停按钮自动保存；修改账号、宿舍、时间点或阈值后，请点右侧按钮保存。";
  const DORM_DIRTY_HINT = "你修改了账号、宿舍、时间点或阈值，尚未保存，请点击右侧「保存参数修改」。";
  const EMAIL_CLEAN_HINT = "带「即时生效」的开关拨动后自动保存；修改上方输入框、邮箱预设或 SSL 设置后，请点右侧按钮保存。";
  const EMAIL_DIRTY_HINT = "你修改了邮箱输入框、预设或 SSL 连接参数，尚未保存，请点击右侧「保存参数修改」。";

  function setDormDirty(dirty) {
    state.dormDirty = dirty;
    const bar = $("#dorm-action-bar");
    const dot = $("#dorm-status-dot");
    const hint = $("#dorm-dirty-hint");
    if (bar) bar.classList.toggle("is-dirty", dirty);
    if (dot) dot.className = dirty ? "status-dot is-warn" : "status-dot is-active";
    if (hint) hint.textContent = dirty ? DORM_DIRTY_HINT : DORM_CLEAN_HINT;
  }

  function setEmailDirty(dirty) {
    state.emailDirty = dirty;
    const bar = $("#email-action-bar");
    const dot = $("#email-status-dot");
    const hint = $("#email-dirty-hint");
    if (bar) bar.classList.toggle("is-dirty", dirty);
    if (dot) dot.className = dirty ? "status-dot is-warn" : "status-dot is-active";
    if (hint) hint.textContent = dirty ? EMAIL_DIRTY_HINT : EMAIL_CLEAN_HINT;
  }

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function showToast(message, kind = "info") {
    const stack = $("#toast-stack");
    const el = document.createElement("div");
    el.className = `toast ${kind === "error" ? "is-error" : kind === "ok" ? "is-ok" : ""}`;
    el.textContent = message;
    stack.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3800);
  }

  async function apiRequest(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await resp.json().catch(() => ({ ok: false, error: "服务返回格式异常" }));
    if (!resp.ok || data.ok === false) {
      throw new Error(data.error || `请求失败 (${resp.status})`);
    }
    return data;
  }

  // ---- Tabs ----
  function switchTab(tabName) {
    $$(".tab-btn").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    $$(".tab-panel").forEach((panel) => {
      const active = panel.id === `panel-${tabName}`;
      panel.classList.toggle("is-active", active);
      panel.hidden = !active;
    });
    if (tabName === "logs") {
      loadLogs();
    }
  }

  $$(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // ---- Password visibility toggles ----
  $$("[data-toggle-pw]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById(btn.dataset.togglePw);
      if (!input) return;
      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      btn.textContent = showing ? "显示" : "隐藏";
    });
  });

  // ---- Arc Gauge Geometry (240 deg sweep: -210 deg to +30 deg) ----
  const GAUGE_CX = 140;
  const GAUGE_CY = 148;
  const GAUGE_R = 104;
  const START_DEG = -210;
  const SWEEP_DEG = 240;

  function polarToCartesian(cx, cy, r, deg) {
    const rad = (deg * Math.PI) / 180;
    return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
  }

  function describeArc(cx, cy, r, startDeg, endDeg) {
    const start = polarToCartesian(cx, cy, r, startDeg);
    const end = polarToCartesian(cx, cy, r, endDeg);
    const largeArc = Math.abs(endDeg - startDeg) > 180 ? 1 : 0;
    return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
  }

  function initGaugeStaticGeometry() {
    const track = $("#gauge-track");
    const fill = $("#gauge-fill");
    const ticksGroup = $("#gauge-ticks");

    const fullPath = describeArc(GAUGE_CX, GAUGE_CY, GAUGE_R, START_DEG, START_DEG + SWEEP_DEG);
    track.setAttribute("d", fullPath);
    fill.setAttribute("d", fullPath);

    const totalLen = fill.getTotalLength();
    fill.dataset.totalLen = String(totalLen);
    fill.style.strokeDasharray = `${totalLen}`;
    fill.style.strokeDashoffset = `${totalLen}`;

    ticksGroup.innerHTML = "";
    const totalTicks = 24;
    for (let i = 0; i <= totalTicks; i++) {
      const deg = START_DEG + (SWEEP_DEG * i) / totalTicks;
      const isMajor = i % 6 === 0;
      const innerR = GAUGE_R - (isMajor ? 22 : 18);
      const outerR = GAUGE_R - 13;
      const p1 = polarToCartesian(GAUGE_CX, GAUGE_CY, innerR, deg);
      const p2 = polarToCartesian(GAUGE_CX, GAUGE_CY, outerR, deg);
      const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", p1.x.toFixed(1));
      line.setAttribute("y1", p1.y.toFixed(1));
      line.setAttribute("x2", p2.x.toFixed(1));
      line.setAttribute("y2", p2.y.toFixed(1));
      if (isMajor) line.classList.add("is-major");
      ticksGroup.appendChild(line);
    }
  }

  function renderGauge(latest, latestMatchesCurrent, threshold) {
    const fill = $("#gauge-fill");
    const markerGroup = $("#gauge-threshold-marker");
    const readingWrap = $(".gauge-reading");
    const valEl = $("#meter-value");
    const unitEl = $("#meter-unit");
    const deltaEl = $("#meter-delta");
    const chipEl = $("#meter-status-chip");
    const totalLen = parseFloat(fill.dataset.totalLen || "435");

    const value = latest && latest.numericValue !== null && latest.numericValue !== undefined
      ? Number(latest.numericValue)
      : null;

    if (value === null || Number.isNaN(value)) {
      valEl.textContent = "--";
      unitEl.textContent = "度";
      deltaEl.textContent = "点击右上角按钮获取实时数据";
      chipEl.textContent = "等待查询";
      chipEl.className = "state-chip";
      readingWrap.classList.remove("is-warn");
      fill.style.strokeDashoffset = `${totalLen}`;
      markerGroup.innerHTML = "";
      return;
    }

    const numericThreshold = threshold !== null && threshold !== undefined ? Number(threshold) : null;
    const isLow = numericThreshold !== null && value < numericThreshold;
    const scaleMax = Math.max(100, Math.ceil((Math.max(value, (numericThreshold || 20) * 2) * 1.15) / 20) * 20);
    const ratio = Math.max(0, Math.min(1, value / scaleMax));

    fill.setAttribute("stroke", isLow ? "url(#gaugeWarn)" : "url(#gaugeHealthy)");
    fill.style.strokeDashoffset = `${(totalLen * (1 - ratio)).toFixed(2)}`;

    valEl.textContent = Number.isInteger(value) ? String(value) : value.toFixed(2).replace(/\.?0+$/, "");
    unitEl.textContent = latest.unit || "度";
    readingWrap.classList.toggle("is-warn", isLow);

    if (!latestMatchesCurrent) {
      chipEl.textContent = "非当前宿舍缓存";
      chipEl.className = "state-chip";
      deltaEl.textContent = `当前显示为历史记录（${latest.subBuilding || latest.building} ${latest.room}），建议立即查询`;
    } else if (isLow) {
      chipEl.textContent = "电量低于阈值";
      chipEl.className = "state-chip is-warn";
      deltaEl.textContent = `低于阈值 ${(numericThreshold - value).toFixed(2).replace(/\.?0+$/, "")} 度，请及时购电`;
    } else if (numericThreshold !== null) {
      chipEl.textContent = "电量充足";
      chipEl.className = "state-chip is-healthy";
      deltaEl.textContent = `高于告警阈值 ${(value - numericThreshold).toFixed(2).replace(/\.?0+$/, "")} 度`;
    } else {
      chipEl.textContent = "已更新";
      chipEl.className = "state-chip is-healthy";
      deltaEl.textContent = "尚未设置低电量告警阈值";
    }

    // Threshold notch on dial
    markerGroup.innerHTML = "";
    if (numericThreshold !== null && numericThreshold > 0) {
      const tRatio = Math.max(0.02, Math.min(0.98, numericThreshold / scaleMax));
      const deg = START_DEG + SWEEP_DEG * tRatio;
      const pOut = polarToCartesian(GAUGE_CX, GAUGE_CY, GAUGE_R + 12, deg);
      const pIn = polarToCartesian(GAUGE_CX, GAUGE_CY, GAUGE_R - 11, deg);
      const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", pIn.x.toFixed(1));
      line.setAttribute("y1", pIn.y.toFixed(1));
      line.setAttribute("x2", pOut.x.toFixed(1));
      line.setAttribute("y2", pOut.y.toFixed(1));
      line.setAttribute("stroke", "#C2410C");
      line.setAttribute("stroke-width", "2.5");
      line.setAttribute("stroke-linecap", "round");
      markerGroup.appendChild(line);
    }
  }

  // ---- Trend Chart SVG ----
  function renderTrendChart(records, threshold) {
    const svg = $("#trend-svg");
    const emptyEl = $("#chart-empty");
    const tooltip = $("#chart-tooltip");
    tooltip.hidden = true;

    const points = (records || []).filter(
      (r) => r.numericValue !== null && r.numericValue !== undefined && !Number.isNaN(Number(r.numericValue))
    );

    if (points.length === 0) {
      svg.innerHTML = "";
      emptyEl.hidden = false;
      return;
    }
    emptyEl.hidden = true;

    const W = 620;
    const H = 230;
    const pad = { top: 20, right: 20, bottom: 32, left: 46 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const vals = points.map((p) => Number(p.numericValue));
    const tVal = threshold !== null && threshold !== undefined ? Number(threshold) : null;
    const maxRaw = Math.max(...vals, tVal || 0, 10);
    const minRaw = Math.min(...vals, 0);
    const yMax = Math.ceil((maxRaw * 1.15) / 10) * 10;
    const yMin = Math.max(0, Math.floor(minRaw / 10) * 10);
    const yRange = Math.max(1, yMax - yMin);

    const xAt = (idx) =>
      points.length === 1 ? pad.left + plotW / 2 : pad.left + (plotW * idx) / (points.length - 1);
    const yAt = (v) => pad.top + plotH - ((v - yMin) / yRange) * plotH;

    let html = `
      <defs>
        <linearGradient id="trendAreaFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#0F766E" stop-opacity="0.18"/>
          <stop offset="100%" stop-color="#0F766E" stop-opacity="0.01"/>
        </linearGradient>
      </defs>
    `;

    // Horizontal grid lines (4 steps)
    for (let i = 0; i <= 4; i++) {
      const val = yMin + (yRange * i) / 4;
      const y = yAt(val);
      html += `<line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${W - pad.right}" y2="${y.toFixed(1)}" stroke="#E2E8F0" stroke-width="1"/>`;
      html += `<text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#64748B" font-size="11">${Math.round(val)}</text>`;
    }

    // Threshold dashed reference line
    if (tVal !== null && tVal >= yMin && tVal <= yMax) {
      const ty = yAt(tVal);
      html += `<line x1="${pad.left}" y1="${ty.toFixed(1)}" x2="${W - pad.right}" y2="${ty.toFixed(1)}" stroke="#C2410C" stroke-width="1.5" stroke-dasharray="5 4"/>`;
      html += `<text x="${W - pad.right}" y="${(ty - 6).toFixed(1)}" text-anchor="end" fill="#C2410C" font-size="11" font-weight="600">告警阈值 ${tVal} 度</text>`;
    }

    // Area + polyline
    const coords = points.map((p, idx) => ({ x: xAt(idx), y: yAt(Number(p.numericValue)), p }));
    if (coords.length > 1) {
      const linePath = coords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`).join(" ");
      const areaPath = `${linePath} L ${coords[coords.length - 1].x.toFixed(1)} ${(pad.top + plotH).toFixed(1)} L ${coords[0].x.toFixed(1)} ${(pad.top + plotH).toFixed(1)} Z`;
      html += `<path d="${areaPath}" fill="url(#trendAreaFill)"/>`;
      html += `<path d="${linePath}" fill="none" stroke="#0F766E" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>`;
    }

    // X-axis labels (up to 5 evenly spaced)
    const labelCount = Math.min(5, coords.length);
    const shownIdx = new Set();
    for (let i = 0; i < labelCount; i++) {
      const idx = labelCount === 1 ? 0 : Math.round((i * (coords.length - 1)) / (labelCount - 1));
      if (shownIdx.has(idx)) continue;
      shownIdx.add(idx);
      const rawTime = String(coords[idx].p.updateTime || "");
      const shortLabel = rawTime.length >= 16 ? rawTime.slice(5, 16) : rawTime;
      html += `<text x="${coords[idx].x.toFixed(1)}" y="${H - 8}" text-anchor="middle" fill="#64748B" font-size="11">${shortLabel}</text>`;
    }

    // Interactive dots
    coords.forEach((c, idx) => {
      const low = tVal !== null && Number(c.p.numericValue) < tVal;
      const fillCol = low ? "#C2410C" : "#0F766E";
      html += `<circle class="chart-dot" data-idx="${idx}" cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="4.5" fill="#FFFFFF" stroke="${fillCol}" stroke-width="2.5" style="cursor:pointer"/>`;
      if (coords.length === 1) {
        html += `<text x="${c.x.toFixed(1)}" y="${(c.y - 12).toFixed(1)}" text-anchor="middle" fill="${fillCol}" font-size="12" font-weight="700">${escapeHtml(String(c.p.value ?? ""))} ${escapeHtml(c.p.unit || "度")}</text>`;
      }
    });

    svg.innerHTML = html;

    const stage = $("#chart-stage");
    svg.querySelectorAll(".chart-dot").forEach((dot) => {
      dot.addEventListener("mouseenter", () => {
        const idx = Number(dot.dataset.idx);
        const c = coords[idx];
        const rect = dot.getBoundingClientRect();
        const stageRect = stage.getBoundingClientRect();
        const room = `${c.p.subBuilding || c.p.building || ""} ${c.p.room || ""}`.trim();
        tooltip.innerHTML = `<strong>${c.p.value} ${c.p.unit || "度"}</strong><br>${room}<br>${c.p.updateTime || ""}`;
        tooltip.style.left = `${rect.left - stageRect.left + rect.width / 2}px`;
        tooltip.style.top = `${rect.top - stageRect.top}px`;
        tooltip.hidden = false;
      });
      dot.addEventListener("mouseleave", () => {
        tooltip.hidden = true;
      });
    });
  }

  // ---- History Table ----
  function renderHistoryTable(records, threshold) {
    const tbody = $("#history-tbody");
    const countEl = $("#history-count");
    const list = [...(records || [])].reverse().slice(0, 20);
    countEl.textContent = `${records ? records.length : 0} 条记录`;

    if (list.length === 0) {
      tbody.innerHTML = `<tr><td colspan="4" class="empty-cell">暂无查询记录</td></tr>`;
      return;
    }

    const tVal = threshold !== null && threshold !== undefined ? Number(threshold) : null;
    tbody.innerHTML = list
      .map((rec) => {
        const val = rec.numericValue;
        const low = tVal !== null && val !== null && val < tVal;
        const room = [rec.campus, rec.subBuilding || rec.building, rec.floor, rec.room].filter(Boolean).join(" ");
        const badge = low
          ? `<span class="state-chip is-warn">低于阈值</span>`
          : `<span class="state-chip is-healthy">正常</span>`;
        return `
          <tr>
            <td class="tabular">${escapeHtml(rec.updateTime || "-")}</td>
            <td>${escapeHtml(room || "-")}</td>
            <td class="num-col"><strong>${escapeHtml(String(rec.value ?? "-"))}</strong> ${escapeHtml(rec.unit || "度")}</td>
            <td>${badge}</td>
          </tr>
        `;
      })
      .join("");
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // ---- Time tags ----
  function renderTimeTags() {
    const wrap = $("#time-tags");
    if (state.times.length === 0) {
      wrap.innerHTML = `<span class="field-hint">尚未添加时间点</span>`;
      return;
    }
    wrap.innerHTML = state.times
      .map(
        (t) => `
          <span class="time-tag">
            ${escapeHtml(t)}
            <button type="button" data-remove-time="${escapeHtml(t)}" aria-label="删除时间点 ${escapeHtml(t)}">&times;</button>
          </span>
        `
      )
      .join("");

    wrap.querySelectorAll("[data-remove-time]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.removeTime;
        state.times = state.times.filter((t) => t !== target);
        renderTimeTags();
        setDormDirty(true);
      });
    });
  }

  $("#in-new-time").addEventListener("input", () => {
    state.timeInputTouched = true;
    setDormDirty(true);
  });

  $("#btn-add-time").addEventListener("click", () => {
    const raw = ($("#in-new-time").value || "").trim();
    if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(raw)) {
      showToast("请选择有效的时间点（HH:MM）", "error");
      return;
    }
    if (!state.times.includes(raw)) {
      state.times.push(raw);
      state.times.sort();
      renderTimeTags();
      setDormDirty(true);
      state.timeInputTouched = false;
      showToast(`已添加时间点 ${raw}，请点击底部「保存参数修改」生效`, "info");
    } else {
      state.timeInputTouched = false;
      showToast(`时间点 ${raw} 已在列表中`, "info");
    }
  });

  // ---- SMTP Presets ----
  function detectPresetKey(host, presets) {
    const h = (host || "").trim().toLowerCase();
    for (const [key, item] of Object.entries(presets || {})) {
      if (key !== "custom" && item.smtpHost && item.smtpHost.toLowerCase() === h) {
        return key;
      }
    }
    return "custom";
  }

  function renderSmtpPresets(presets) {
    const bar = $("#smtp-preset-bar");
    bar.innerHTML = Object.entries(presets || {})
      .map(
        ([key, item]) => `
          <button type="button" class="preset-btn ${state.activePreset === key ? "is-active" : ""}" data-preset="${key}">
            ${escapeHtml(item.label)}
          </button>
        `
      )
      .join("");

    bar.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.preset;
        const preset = presets[key];
        if (!preset) return;
        state.activePreset = key;
        if (key !== "custom") {
          $("#in-smtp-host").value = preset.smtpHost || "";
          $("#in-smtp-port").value = String(preset.smtpPort || 465);
          $("#in-smtp-ssl").checked = Boolean(preset.useSsl);
          setEmailDirty(true);
        }
        $("#smtp-guide-text").textContent = SMTP_GUIDES[key] || SMTP_GUIDES.custom;
        renderSmtpPresets(presets);
      });
    });
    $("#smtp-guide-text").textContent = SMTP_GUIDES[state.activePreset] || SMTP_GUIDES.custom;
  }

  // ---- Populate Forms (split so saving one tab never overwrites unsaved edits in another) ----
  function populateDormForm(data) {
    const { config } = data;
    const acc = config.account || {};
    const q = config.query || {};
    const auto = config.autoQuery || {};

    $("#in-username").value = acc.name || "";
    $("#in-password").value = "";
    $("#in-password").placeholder = acc.hasPassword ? "已保存，留空则保持原密码" : "请输入一卡通密码";

    $("#in-campus").value = q.campusName || "";
    $("#in-district").value = q.districtKeyword || "";
    $("#in-building").value = q.buildingKeyword || "";
    $("#in-floor").value = q.floorName || "";
    $("#in-room").value = q.roomName || "";
    $("#in-elcsys").value = q.elcsysId || "6";
    $("#in-display-building").value = q.displayBuilding || "";
    $("#in-display-sub").value = q.displaySubBuilding || "";

    $("#in-auto-enabled").checked = Boolean(auto.enabled);
    state.times = [...(auto.times || [])];
    renderTimeTags();
    $("#in-threshold").value = auto.warningThreshold ?? "";
  }

  function populateEmailForm(data) {
    const { config, smtpPresets } = data;
    const em = config.email || {};

    $("#in-email-enabled").checked = Boolean(em.enabled);
    $("#in-smtp-host").value = em.smtpHost || "smtp.qq.com";
    $("#in-smtp-port").value = String(em.smtpPort || 465);
    $("#in-smtp-ssl").checked = Boolean(em.useSsl);
    $("#in-email-sender").value = em.sender || "";
    $("#in-email-auth").value = "";
    $("#in-email-auth").placeholder = em.hasAuthCode ? "已保存，留空则保持原授权码" : "请输入邮箱授权码";
    $("#in-email-recipients").value = (em.recipients || []).join("\n");
    $("#in-email-cooldown").value = String(em.cooldownMinutes ?? 360);
    $("#in-email-every").checked = Boolean(em.notifyOnEveryQuery);

    state.activePreset = detectPresetKey(em.smtpHost, smtpPresets);
    renderSmtpPresets(smtpPresets);
  }

  function populateForms(data) {
    populateDormForm(data);
    populateEmailForm(data);
    state.formsInitialized = true;
  }

  // ---- Render Overview & Header ----
  function renderOverview(data) {
    state.data = data;
    const { config, latest, latestMatchesCurrent, scheduler, configExists, configError } = data;
    const q = config.query || {};
    const auto = config.autoQuery || {};
    const em = config.email || {};

    const roomPath = [q.campusName, q.displayBuilding || q.districtKeyword, q.displaySubBuilding || q.buildingKeyword, q.floorName, q.roomName]
      .filter(Boolean)
      .join(" ");
    $("#header-room-path").textContent = roomPath || "尚未配置宿舍";

    if (data.version && data.version.currentVersion) {
      const curEl = $("#header-version-current");
      if (curEl) curEl.textContent = data.version.currentVersion;
    }

    // Banner for missing/broken config
    const banner = $("#config-banner");
    if (!configExists) {
      banner.textContent = "未检测到 query_config.json，请先在「宿舍与定时」中填写一卡通账号与宿舍信息并保存。";
      banner.hidden = false;
    } else if (configError) {
      banner.textContent = `配置文件存在格式问题：${configError}。请在「宿舍与定时」修正并保存。`;
      banner.hidden = false;
    } else {
      banner.hidden = true;
    }

    // Scheduler pill & daemon box
    const dot = $("#scheduler-dot");
    const schedText = $("#scheduler-text");
    const daemon = data.daemon || { running: false, pid: null };
    if (scheduler.querying) {
      dot.className = "status-dot is-active";
      schedText.textContent = "正在查询实时电量";
    } else if (scheduler.lastError) {
      dot.className = "status-dot is-warn";
      schedText.textContent = "最近查询异常";
    } else if (scheduler.active && scheduler.nextRunTime) {
      dot.className = "status-dot is-active";
      schedText.textContent = daemon.running
        ? `后台监测中 下次 ${scheduler.nextRunTime.slice(5)}`
        : `下次自动查询 ${scheduler.nextRunTime.slice(5)}`;
    } else {
      dot.className = "status-dot";
      schedText.textContent = "定时查询未开启";
    }

    const daemonBox = $("#daemon-status-box");
    const daemonTitle = $("#daemon-status-title");
    const daemonDesc = $("#daemon-status-desc");
    const daemonBtn = $("#btn-toggle-daemon");
    if (daemonBox) {
      daemonBox.classList.toggle("is-running", Boolean(daemon.running));
      if (daemon.running) {
        daemonTitle.textContent = `后台静默监测运行中（PID ${daemon.pid}）`;
        daemonDesc.textContent = "关闭浏览器或终端窗口后依然会按设定时间自动查询并发送提醒";
        daemonBtn.textContent = "停止后台";
        daemonBtn.dataset.action = "stop";
      } else {
        daemonTitle.textContent = "后台静默监测未运行";
        daemonDesc.textContent = "保存并开启每日自动查询时会自动拉起，关闭网页后持续监测";
        daemonBtn.textContent = "启动后台";
        daemonBtn.dataset.action = "start";
      }
    }

    // Autostart quick button & card
    const autostartOn = Boolean(data.autostart);
    const topAutoBtn = $("#btn-autostart-service");
    const topAutoLabel = $("#autostart-btn-label");
    if (topAutoBtn && topAutoLabel) {
      topAutoBtn.classList.toggle("is-enabled", autostartOn);
      topAutoLabel.textContent = autostartOn ? "已开启服务自启" : "设置查询服务自启";
      topAutoBtn.title = autostartOn ? "查询服务已设为开机自启，点击可关闭" : "点击设置查询服务开机自动启动";
      topAutoBtn.dataset.enabled = autostartOn ? "true" : "false";
    }
    const autoBox = $("#autostart-status-box");
    const autoTitle = $("#autostart-status-title");
    const autoBtn = $("#btn-toggle-autostart");
    if (autoBox && autoTitle && autoBtn) {
      autoBox.classList.toggle("is-running", autostartOn);
      autoTitle.textContent = autostartOn ? "查询服务开机自启：已开启" : "查询服务开机自启：未开启";
      autoBtn.textContent = autostartOn ? "关闭自启" : "设置开机自启";
      autoBtn.dataset.enabled = autostartOn ? "true" : "false";
    }

    // Meter & Meta
    renderGauge(latest, latestMatchesCurrent, auto.warningThreshold);
    $("#meta-threshold").textContent =
      auto.warningThreshold !== null && auto.warningThreshold !== undefined ? `${auto.warningThreshold} 度` : "未设置";
    $("#meta-updated").textContent = latest && latest.updateTime ? latest.updateTime.slice(5, 16) : "暂无记录";
    $("#meta-next-run").textContent = scheduler.active && scheduler.nextRunTime ? scheduler.nextRunTime.slice(5) : "未开启";
    $("#meta-email-state").textContent = em.enabled
      ? `已开启 (${(em.recipients || []).length} 位收件人)`
      : "未开启";

    const records = state.historyScope === "current" ? data.history : data.allHistory;
    $("#trend-subtitle").textContent =
      state.historyScope === "current"
        ? `当前监测目标的历史电量变化（共 ${(data.history || []).length} 次）`
        : `本地日志中全部宿舍查询记录（最近 ${(data.allHistory || []).length} 次）`;
    renderTrendChart(records, auto.warningThreshold);
    renderHistoryTable(records, auto.warningThreshold);

    if (!state.formsInitialized) {
      populateForms(data);
    }
  }

  async function refreshState({ syncForms = false } = {}) {
    try {
      const data = await apiRequest("/api/state");
      if (syncForms) state.formsInitialized = false;
      renderOverview(data);
    } catch (err) {
      showToast(`读取状态失败：${err.message}`, "error");
    }
  }

  // ---- Scope toggle ----
  $("#btn-scope-current").addEventListener("click", () => {
    state.historyScope = "current";
    $("#btn-scope-current").classList.add("is-active");
    $("#btn-scope-all").classList.remove("is-active");
    if (state.data) renderOverview(state.data);
  });
  $("#btn-scope-all").addEventListener("click", () => {
    state.historyScope = "all";
    $("#btn-scope-all").classList.add("is-active");
    $("#btn-scope-current").classList.remove("is-active");
    if (state.data) renderOverview(state.data);
  });

  // ---- Query Now ----
  $("#btn-query-now").addEventListener("click", async () => {
    const btn = $("#btn-query-now");
    const spinner = $("#query-spinner");
    const label = $("#query-btn-label");
    btn.disabled = true;
    spinner.hidden = false;
    label.textContent = "正在登录查询...";
    try {
      const res = await apiRequest("/api/query", {
        method: "POST",
        body: JSON.stringify({ notifyDesktop: false }),
      });
      renderOverview(res.state);
      const val = res.result ? `${res.result.value} ${res.result.unit || "度"}` : "";
      let msg = `查询完成：当前剩余 ${val}`;
      if (res.alert && res.alert.emailSent) {
        msg += `（${res.alert.emailMessage}）`;
      }
      showToast(msg, "ok");
    } catch (err) {
      showToast(err.message, "error");
      refreshState();
    } finally {
      btn.disabled = false;
      spinner.hidden = true;
      label.textContent = "立即查询电费";
    }
  });

  // ---- Online Dorm Cascade Selector ----
  const selArea = $("#sel-area");
  const selDist = $("#sel-district");
  const selBui = $("#sel-building");
  const selFloor = $("#sel-floor");
  const selRoom = $("#sel-room");

  function resetSelect(sel, placeholder) {
    sel.innerHTML = `<option value="">${placeholder}</option>`;
    sel.disabled = true;
  }

  function fillSelect(sel, items, placeholder) {
    sel.innerHTML =
      `<option value="">${placeholder}</option>` +
      items.map((item) => `<option value="${escapeHtml(item.id)}" data-name="${escapeHtml(item.name)}">${escapeHtml(item.name)}</option>`).join("");
    sel.disabled = items.length === 0;
  }

  async function loadCascadeLevel(level, params, targetSel, placeholder) {
    const status = $("#cascade-status");
    status.textContent = "正在从一卡通拉取列表...";
    try {
      const res = await apiRequest("/api/dorm/options", {
        method: "POST",
        body: JSON.stringify({
          level,
          username: $("#in-username").value.trim(),
          password: $("#in-password").value.trim(),
          elcsysId: $("#in-elcsys").value.trim() || "6",
          ...params,
        }),
      });
      fillSelect(targetSel, res.options || [], placeholder);
      status.textContent = `已加载 ${(res.options || []).length} 项`;
    } catch (err) {
      status.textContent = `加载失败：${err.message}`;
      showToast(err.message, "error");
    }
  }

  $("#btn-load-cascade").addEventListener("click", async () => {
    const box = $("#cascade-box");
    box.hidden = false;
    resetSelect(selDist, "先选校区");
    resetSelect(selBui, "先选园区");
    resetSelect(selFloor, "先选楼栋");
    resetSelect(selRoom, "先选楼层");
    await loadCascadeLevel("areas", {}, selArea, "请选择校区");
  });

  selArea.addEventListener("change", async () => {
    resetSelect(selDist, "加载中...");
    resetSelect(selBui, "先选园区");
    resetSelect(selFloor, "先选楼栋");
    resetSelect(selRoom, "先选楼层");
    if (!selArea.value) return;
    await loadCascadeLevel("districts", { areaId: selArea.value }, selDist, "请选择园区");
  });

  selDist.addEventListener("change", async () => {
    resetSelect(selBui, "加载中...");
    resetSelect(selFloor, "先选楼栋");
    resetSelect(selRoom, "先选楼层");
    if (!selDist.value) return;
    await loadCascadeLevel("buildings", { areaId: selArea.value, districtId: selDist.value }, selBui, "请选择楼栋");
  });

  selBui.addEventListener("change", async () => {
    resetSelect(selFloor, "加载中...");
    resetSelect(selRoom, "先选楼层");
    if (!selBui.value) return;
    await loadCascadeLevel(
      "floors",
      { areaId: selArea.value, districtId: selDist.value, buildId: selBui.value },
      selFloor,
      "请选择楼层"
    );
  });

  selFloor.addEventListener("change", async () => {
    resetSelect(selRoom, "加载中...");
    if (!selFloor.value) return;
    await loadCascadeLevel(
      "rooms",
      { areaId: selArea.value, districtId: selDist.value, buildId: selBui.value, floorId: selFloor.value },
      selRoom,
      "请选择房间"
    );
  });

  selRoom.addEventListener("change", () => {
    if (!selRoom.value) return;
    const areaName = selArea.selectedOptions[0]?.dataset.name || "";
    const distName = selDist.selectedOptions[0]?.dataset.name || "";
    const buiName = selBui.selectedOptions[0]?.dataset.name || "";
    const floorName = selFloor.selectedOptions[0]?.dataset.name || "";
    const roomName = selRoom.selectedOptions[0]?.dataset.name || "";

    $("#in-campus").value = areaName.replace(/校区$/, "");
    $("#in-district").value = distName.replace(/幢$/, "");
    $("#in-building").value = buiName.replace(/栋$/, "");
    $("#in-floor").value = floorName;
    $("#in-room").value = roomName;
    $("#in-display-building").value = distName;
    $("#in-display-sub").value = buiName;
    setDormDirty(true);
    showToast(`已填入 ${areaName} ${buiName} ${floorName} ${roomName}，记得点击保存`, "ok");
  });

  // ---- Mark dorm form dirty on edits & daemon toggle ----
  $("#form-dorm").addEventListener("input", (e) => {
    if (e.target && e.target.id !== "in-new-time" && e.target.id !== "in-auto-enabled") {
      setDormDirty(true);
    }
  });
  $("#form-dorm").addEventListener("change", (e) => {
    if (
      e.target &&
      e.target.id !== "in-new-time" &&
      e.target.id !== "in-auto-enabled" &&
      !e.target.id.startsWith("sel-")
    ) {
      setDormDirty(true);
    }
  });

  async function toggleServiceAutostart() {
    const currentOn = Boolean(state.data && state.data.autostart);
    const nextEnabled = !currentOn;
    const btns = [$("#btn-autostart-service"), $("#btn-toggle-autostart")].filter(Boolean);
    btns.forEach((b) => {
      b.disabled = true;
    });
    try {
      const res = await apiRequest("/api/autostart", {
        method: "POST",
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      renderOverview(res.state);
      if (res.state && res.state.config && res.state.config.autoQuery) {
        $("#in-auto-enabled").checked = Boolean(res.state.config.autoQuery.enabled);
      }
      showToast(res.message, "ok");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btns.forEach((b) => {
        b.disabled = false;
      });
    }
  }

  $("#btn-autostart-service").addEventListener("click", toggleServiceAutostart);
  $("#btn-toggle-autostart").addEventListener("click", toggleServiceAutostart);

  $("#btn-toggle-daemon").addEventListener("click", async () => {
    const btn = $("#btn-toggle-daemon");
    const action = btn.dataset.action === "stop" ? "stop" : "start";
    btn.disabled = true;
    try {
      const res = await apiRequest(`/api/daemon/${action}`, { method: "POST", body: "{}" });
      renderOverview(res.state);
      showToast(res.message, "ok");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  window.addEventListener("beforeunload", (e) => {
    if (state.dormDirty || state.emailDirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });

  // ---- Save Dorm & Schedule ----
  async function persistDormConfig(customSuccessMsg) {
    // 如果用户在时间框里挑了新时间但忘了点“添加时间点”，保存时自动一并加入
    if (state.timeInputTouched) {
      const pendingTime = ($("#in-new-time").value || "").trim();
      if (/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(pendingTime) && !state.times.includes(pendingTime)) {
        state.times.push(pendingTime);
        state.times.sort();
        renderTimeTags();
      }
      state.timeInputTouched = false;
    }
    const btn = $("#btn-save-dorm");
    btn.disabled = true;
    try {
      const payload = {
        account: {
          name: $("#in-username").value.trim(),
          password: $("#in-password").value.trim(),
        },
        query: {
          elcsysId: $("#in-elcsys").value.trim() || "6",
          campusName: $("#in-campus").value.trim(),
          districtKeyword: $("#in-district").value.trim(),
          buildingKeyword: $("#in-building").value.trim(),
          floorName: $("#in-floor").value.trim(),
          roomName: $("#in-room").value.trim(),
          displayBuilding: $("#in-display-building").value.trim(),
          displaySubBuilding: $("#in-display-sub").value.trim(),
        },
        autoQuery: {
          enabled: $("#in-auto-enabled").checked,
          times: state.times,
          warningThreshold: $("#in-threshold").value.trim() === "" ? null : Number($("#in-threshold").value),
        },
      };
      const res = await apiRequest("/api/config/dorm", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      populateDormForm(res.state);
      setDormDirty(false);
      renderOverview(res.state);
      showToast(customSuccessMsg || res.message || "宿舍与定时配置已保存", "ok");
      return true;
    } catch (err) {
      showToast(err.message, "error");
      return false;
    } finally {
      btn.disabled = false;
    }
  }

  $("#form-dorm").addEventListener("submit", async (e) => {
    e.preventDefault();
    await persistDormConfig();
  });

  // 切换“启用每日自动查询”开关时自动保存，刷新不丢失
  $("#in-auto-enabled").addEventListener("change", async () => {
    const enabled = $("#in-auto-enabled").checked;
    const ok = await persistDormConfig(
      enabled ? "已开启每日自动查询并启动后台监测" : "已关闭每日自动查询"
    );
    if (!ok) {
      $("#in-auto-enabled").checked = !enabled;
    }
  });

  // ---- Email Config & Test ----
  function collectEmailPayload() {
    return {
      enabled: $("#in-email-enabled").checked,
      smtpHost: $("#in-smtp-host").value.trim(),
      smtpPort: Number($("#in-smtp-port").value || 465),
      useSsl: $("#in-smtp-ssl").checked,
      sender: $("#in-email-sender").value.trim(),
      authCode: $("#in-email-auth").value.trim(),
      recipients: $("#in-email-recipients").value,
      cooldownMinutes: Number($("#in-email-cooldown").value || 0),
      notifyOnEveryQuery: $("#in-email-every").checked,
    };
  }

  async function persistEmailConfig(customSuccessMsg) {
    const btn = $("#btn-save-email");
    btn.disabled = true;
    try {
      const res = await apiRequest("/api/config/email", {
        method: "POST",
        body: JSON.stringify(collectEmailPayload()),
      });
      populateEmailForm(res.state);
      setEmailDirty(false);
      renderOverview(res.state);
      showToast(customSuccessMsg || res.message || "邮件提醒配置已保存", "ok");
      return true;
    } catch (err) {
      showToast(err.message, "error");
      return false;
    } finally {
      btn.disabled = false;
    }
  }

  $("#form-email").addEventListener("submit", async (e) => {
    e.preventDefault();
    await persistEmailConfig();
  });

  // 切换“启用邮件提醒”或“每次查询都发送电量简报”开关时立即保存，避免刷新丢失
  $("#in-email-enabled").addEventListener("change", async () => {
    const enabled = $("#in-email-enabled").checked;
    const hasSender = Boolean($("#in-email-sender").value.trim());
    const hasRec = Boolean($("#in-email-recipients").value.trim());
    const hasAuth =
      Boolean($("#in-email-auth").value.trim()) ||
      Boolean(state.data && state.data.config && state.data.config.email && state.data.config.email.hasAuthCode);
    const msg = enabled
      ? hasSender && hasRec && hasAuth
        ? "已开启并保存邮件提醒"
        : "已开启邮件提醒（请继续完善发件邮箱、授权码和收件人并保存）"
      : "已关闭并保存邮件提醒";
    const ok = await persistEmailConfig(msg);
    if (!ok) {
      $("#in-email-enabled").checked = !enabled;
    }
  });

  $("#in-email-every").addEventListener("change", async () => {
    const every = $("#in-email-every").checked;
    const ok = await persistEmailConfig(every ? "已开启每次查询发送简报" : "已切换为仅低于阈值时发邮件");
    if (!ok) {
      $("#in-email-every").checked = !every;
    }
  });

  $("#form-email").addEventListener("input", (e) => {
    if (e.target && e.target.id !== "in-email-enabled" && e.target.id !== "in-email-every") {
      setEmailDirty(true);
    }
  });
  $("#in-smtp-ssl").addEventListener("change", () => setEmailDirty(true));

  $("#btn-test-email").addEventListener("click", async () => {
    const btn = $("#btn-test-email");
    const box = $("#email-test-feedback");
    btn.disabled = true;
    btn.textContent = "正在发送测试邮件...";
    box.hidden = true;
    try {
      const res = await apiRequest("/api/email/test", {
        method: "POST",
        body: JSON.stringify(collectEmailPayload()),
      });
      box.className = "test-feedback is-ok";
      box.textContent = res.message;
      box.hidden = false;
      showToast("测试邮件已发送", "ok");
    } catch (err) {
      box.className = "test-feedback is-error";
      box.textContent = err.message;
      box.hidden = false;
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "发送测试邮件";
    }
  });

  // ---- Logs ----
  function renderLogs() {
    const list = $("#log-list");
    const filtered = state.cachedLogs.filter((entry) => {
      if (state.logFilter === "all") return true;
      if (state.logFilter === "warn") return entry.level === "WARNING" || entry.level === "ERROR";
      return entry.level !== "DEBUG";
    });

    if (filtered.length === 0) {
      list.innerHTML = `<div class="empty-cell">当前筛选条件下暂无日志</div>`;
      return;
    }

    list.innerHTML = [...filtered]
      .reverse()
      .map(
        (e) => `
          <div class="log-row">
            <span class="log-time">${escapeHtml(e.time || "-")}</span>
            <span class="log-level lv-${escapeHtml(e.level)}">${escapeHtml(e.level)}</span>
            <span class="log-msg">${escapeHtml(e.message)}</span>
          </div>
        `
      )
      .join("");
  }

  async function loadLogs() {
    try {
      const res = await apiRequest("/api/logs?limit=180");
      state.cachedLogs = res.entries || [];
      renderLogs();
    } catch (err) {
      showToast(`读取日志失败：${err.message}`, "error");
    }
  }

  $$("[data-log-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.logFilter = btn.dataset.logFilter;
      $$("[data-log-filter]").forEach((b) => b.classList.toggle("is-active", b === btn));
      renderLogs();
    });
  });

  $("#btn-refresh-logs").addEventListener("click", loadLogs);

  async function checkLatestVersion() {
    const linkEl = $("#header-version-link");
    const curEl = $("#header-version-current");
    const latEl = $("#header-version-latest");
    if (!linkEl || !curEl || !latEl) return;

    try {
      const info = await apiRequest("/api/version");
      if (info.currentVersion) {
        curEl.textContent = info.currentVersion;
      }
      linkEl.href = info.updateUrl || info.repoUrl || linkEl.href;
      linkEl.classList.remove("is-latest", "has-update");

      if (info.status === "ok" && info.latestVersion) {
        if (info.hasUpdate) {
          linkEl.classList.add("has-update");
          latEl.textContent = `最新 ${info.latestVersion} 点击更新`;
          linkEl.title = `发现 GitHub 新版本 ${info.latestVersion}（当前 ${info.currentVersion}），点击前往仓库更新`;
        } else {
          linkEl.classList.add("is-latest");
          latEl.textContent = `GitHub 最新 ${info.latestVersion}`;
          linkEl.title = `当前已是 GitHub 最新版本 ${info.latestVersion}，点击访问仓库`;
        }
      } else {
        latEl.textContent = "前往仓库检查更新";
        linkEl.title = "暂无法连接 GitHub 获取最新版本号，点击直接访问仓库查看";
      }
    } catch (_err) {
      latEl.textContent = "前往仓库检查更新";
    }
  }

  // ---- Init ----
  initGaugeStaticGeometry();
  refreshState({ syncForms: true });
  checkLatestVersion();
  setInterval(() => refreshState({ syncForms: false }), 30000);
})();
