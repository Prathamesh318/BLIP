(() => {
  const COLORS = ["#5b5fef", "#ff7a59", "#16b87a", "#f2a900", "#ec4899", "#0ea5e9", "#8b5cf6"];
  const CUR_SYM = { INR: "₹", USD: "$", EUR: "€", GBP: "£" };

  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) {
    tg.ready();
    tg.expand();
  }
  const initData = tg ? tg.initData || "" : "";

  const state = {
    range: "month",
    kindFilter: "all",
    search: "",
    data: null,
    activeTab: "overview",
    groups: [],
    activeGroupId: null,
    groupData: null,
    groupKindFilter: "all",
  };

  function money(amount, currency) {
    const code = currency || (state.data && state.data.user.currency) || "INR";
    const sym = CUR_SYM[code] || `${code} `;
    const num = Number(amount || 0);
    const frac = Math.abs(num - Math.round(num)) > 1e-6;
    return `${sym}${num.toLocaleString("en-IN", {
      minimumFractionDigits: frac ? 2 : 0,
      maximumFractionDigits: frac ? 2 : 0,
    })}`;
  }

  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.remove("show"), 2000);
  }

  async function api(path, options = {}) {
    const resp = await fetch(path, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": initData,
        ...(options.headers || {}),
      },
    });
    if (resp.status === 401) {
      document.getElementById("app-shell").hidden = true;
      document.getElementById("auth-gate").hidden = false;
      throw new Error("unauthorized");
    }
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || "Something went wrong");
    }
    return resp.json();
  }

  function renderDonut(categories) {
    const svg = document.getElementById("donut-svg");
    const legend = document.getElementById("cat-legend");
    const countEl = document.getElementById("donut-count");
    svg.innerHTML = "";
    legend.innerHTML = "";
    countEl.textContent = String(categories.length);

    if (categories.length === 0) {
      const bg = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      bg.setAttribute("cx", "60");
      bg.setAttribute("cy", "60");
      bg.setAttribute("r", "44");
      bg.setAttribute("fill", "none");
      bg.setAttribute("stroke", "rgba(19,22,43,0.08)");
      bg.setAttribute("stroke-width", "16");
      svg.appendChild(bg);
      legend.innerHTML = '<div class="empty-msg">No expenses yet for this range.</div>';
      return;
    }

    const r = 44;
    const circ = 2 * Math.PI * r;
    let offset = 0;

    categories.slice(0, 6).forEach((cat, i) => {
      const color = COLORS[i % COLORS.length];
      const frac = Math.max(0.01, cat.share_pct / 100);
      const dash = frac * circ;

      const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      c.setAttribute("cx", "60");
      c.setAttribute("cy", "60");
      c.setAttribute("r", String(r));
      c.setAttribute("fill", "none");
      c.setAttribute("stroke", color);
      c.setAttribute("stroke-width", "16");
      c.setAttribute("stroke-dasharray", `${dash} ${circ - dash}`);
      c.setAttribute("stroke-dashoffset", String(-offset));
      svg.appendChild(c);
      offset += dash;

      const row = document.createElement("div");
      row.className = "legend-row";
      row.innerHTML = `
        <span class="legend-left"><span class="swatch" style="background:${color}"></span>${cat.category}</span>
        <span class="legend-amt">${money(cat.total)} · ${Math.round(cat.share_pct)}%</span>
      `;
      legend.appendChild(row);
    });
  }

  function renderHeatmap(heatmap) {
    const grid = document.getElementById("heatmap-grid");
    const detail = document.getElementById("day-detail");
    grid.innerHTML = "";

    heatmap.forEach((day, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      const lvl = day.habit_count === 0 ? 0 : day.habit_count === 1 ? 1 : day.habit_count === 2 ? 2 : 3;
      btn.className = `heat-cell lvl-${lvl}`;
      btn.title = `${day.label}: ${day.habit_count} habit(s)`;
      btn.addEventListener("click", () => {
        grid.querySelectorAll(".heat-cell").forEach((c) => c.classList.remove("selected"));
        btn.classList.add("selected");
        const habitsText = day.habits.length ? day.habits.join(", ") : "no habits";
        const spendText = day.spent > 0 ? money(day.spent) : "no spend";
        detail.textContent = `${day.weekday}, ${day.label} — ${habitsText} · ${spendText}`;
      });
      if (idx === heatmap.length - 1) {
        btn.classList.add("selected");
        const habitsText = day.habits.length ? day.habits.join(", ") : "no habits";
        const spendText = day.spent > 0 ? money(day.spent) : "no spend";
        detail.textContent = `Today (${day.label}) — ${habitsText} · ${spendText}`;
      }
      grid.appendChild(btn);
    });
  }

  function renderLogs() {
    const list = document.getElementById("logs-list");
    list.innerHTML = "";
    const entries = (state.data && state.data.entries) || [];
    const q = state.search.toLowerCase().trim();

    const filtered = entries.filter((e) => {
      if (state.kindFilter !== "all" && e.kind !== state.kindFilter) return false;
      if (q && !e.item.toLowerCase().includes(q) && !e.category.toLowerCase().includes(q)) return false;
      return true;
    });

    if (filtered.length === 0) {
      list.innerHTML = '<div class="card empty-msg">No matching logs yet.</div>';
      return;
    }

    filtered.forEach((e) => {
      const row = document.createElement("div");
      row.className = "log-item";

      const main = document.createElement("div");
      main.className = "log-main";
      main.innerHTML = `<div class="log-title">${e.item}</div><div class="log-sub">${e.category} · ${e.date_label} ${e.time_local}</div>`;

      const right = document.createElement("div");
      right.className = "log-right";

      const val = document.createElement("span");
      val.className = `log-val ${e.kind}`;
      if (e.kind === "expense") {
        val.textContent = money(e.amount, e.currency);
      } else if (e.unit && e.unit !== "count") {
        val.textContent = `${Number(e.value).toLocaleString()} ${e.unit}`;
      } else {
        val.textContent = "done";
      }

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "icon-btn";
      editBtn.textContent = "✎";
      editBtn.title = "Edit";
      editBtn.addEventListener("click", () => openEditModal(e));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "icon-btn del";
      delBtn.textContent = "✕";
      delBtn.title = "Delete";
      delBtn.addEventListener("click", async () => {
        try {
          await api(`/api/v1/miniapp/entries/${e.id}`, { method: "DELETE" });
          showToast("Deleted");
          await loadDashboard();
        } catch (err) {
          showToast(err.message);
        }
      });

      right.append(val, editBtn, delBtn);
      row.append(main, right);
      list.appendChild(row);
    });
  }

  function renderGoalsAndRecurring() {
    const gList = document.getElementById("goals-list");
    const rList = document.getElementById("recurring-list");
    const goals = (state.data && state.data.goals) || [];
    const recurring = (state.data && state.data.recurring) || [];

    gList.innerHTML = "";
    if (goals.length === 0) {
      gList.innerHTML = '<div class="empty-msg">No habit goals yet. Add one below!</div>';
    } else {
      goals.forEach((g) => {
        const div = document.createElement("div");
        div.className = "goal-row";
        const label = g.period === "week"
          ? `${g.current}/${Math.round(g.target_value)} days this week`
          : `${g.current}/${g.target_value} avg/day`;
        div.innerHTML = `
          <div class="goal-top">
            <div><strong>${g.item}</strong> · <span class="muted-sm">${label} ${g.hit ? "✓" : ""}</span></div>
            <button type="button" class="goal-del" aria-label="Remove goal">✕</button>
          </div>
          <div class="track"><div class="fill ${g.hit ? "hit" : ""}" style="width:${g.pct}%"></div></div>
        `;
        div.querySelector(".goal-del").addEventListener("click", async () => {
          try {
            await api(`/api/v1/miniapp/goals/${encodeURIComponent(g.item)}`, { method: "DELETE" });
            showToast("Goal removed");
            await loadDashboard();
          } catch (err) {
            showToast(err.message);
          }
        });
        gList.appendChild(div);
      });
    }

    rList.innerHTML = "";
    if (recurring.length === 0) {
      rList.innerHTML = '<div class="empty-msg">No recurring bills or habits set yet.</div>';
    } else {
      recurring.forEach((r) => {
        const div = document.createElement("div");
        div.className = "rec-row";
        div.textContent = r.summary;
        rList.appendChild(div);
      });
    }
  }

  function renderAll() {
    const d = state.data;
    if (!d) return;
    document.getElementById("user-greeting").textContent = `Hey, ${d.user.first_name}`;
    document.getElementById("range-label").textContent = d.summary.label;
    document.getElementById("total-spent").textContent = money(d.summary.total_spent);
    document.getElementById("hero-meta").textContent =
      `${d.summary.expense_count} expenses · ${d.summary.spending_days} active days`;

    const deltaEl = document.getElementById("spent-delta");
    if (d.summary.prev_spent > 0) {
      const pct = ((d.summary.total_spent - d.summary.prev_spent) / d.summary.prev_spent) * 100;
      const sign = pct >= 0 ? "+" : "";
      deltaEl.textContent = `${sign}${Math.round(pct)}% vs prev`;
      deltaEl.classList.toggle("up", pct > 0);
    } else {
      deltaEl.textContent = "";
    }

    const budgetWrap = document.getElementById("budget-wrap");
    if (d.summary.range === "week" && d.user.weekly_budget) {
      budgetWrap.hidden = false;
      const pct = Math.round((d.summary.total_spent / d.user.weekly_budget) * 100);
      document.getElementById("budget-text").textContent =
        `${money(d.summary.total_spent)} / ${money(d.user.weekly_budget)} (${pct}%)`;
      const fill = document.getElementById("budget-fill");
      fill.style.width = `${Math.min(100, pct)}%`;
      fill.classList.toggle("over", pct > 100);
    } else {
      budgetWrap.hidden = true;
    }

    document.getElementById("top-exp-chip").textContent = d.summary.top_expense
      ? `Top: ${d.summary.top_expense.item} ${money(d.summary.top_expense.amount)}`
      : "";

    renderDonut(d.summary.categories);
    renderHeatmap(d.heatmap);
    renderLogs();
    renderGoalsAndRecurring();
  }

  function openEditModal(entry) {
    document.getElementById("edit-id").value = entry.id;
    document.getElementById("edit-kind").value = entry.kind;
    document.getElementById("edit-item").value = entry.item;
    document.getElementById("edit-category").value = entry.category;
    const lbl = document.getElementById("edit-num-label");
    lbl.firstChild.textContent = entry.kind === "expense" ? "Amount " : `Value (${entry.unit || "count"}) `;
    document.getElementById("edit-num").value = entry.kind === "expense" ? entry.amount : (entry.value || 1);
    document.getElementById("edit-modal").hidden = false;
  }

  async function loadDashboard() {
    const d = await api(`/api/v1/miniapp/dashboard?range=${state.range}`);
    state.data = d;
    document.getElementById("auth-gate").hidden = true;
    document.getElementById("app-shell").hidden = false;
    renderAll();
  }

  function renderGroupSwitcher() {
    const wrap = document.getElementById("group-switcher");
    const empty = document.getElementById("groups-empty");
    const content = document.getElementById("group-content");
    wrap.innerHTML = "";

    if (!state.groups || state.groups.length === 0) {
      wrap.hidden = true;
      content.hidden = true;
      empty.hidden = false;
      return;
    }

    empty.hidden = true;
    wrap.hidden = false;
    state.groups.forEach((g) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `grp-pill ${g.group_chat_id === state.activeGroupId ? "active" : ""}`;
      btn.textContent = `${g.title} (${g.member_count})`;
      btn.addEventListener("click", async () => {
        state.activeGroupId = g.group_chat_id;
        renderGroupSwitcher();
        await loadGroupDetail(g.group_chat_id);
      });
      wrap.appendChild(btn);
    });
  }

  function renderGroupLogs() {
    const list = document.getElementById("grp-logs-list");
    list.innerHTML = "";
    const entries = (state.groupData && state.groupData.entries) || [];
    const filtered = entries.filter((e) => {
      if (state.groupKindFilter !== "all" && e.kind !== state.groupKindFilter) return false;
      return true;
    });

    if (filtered.length === 0) {
      list.innerHTML = '<div class="card empty-msg">No group activity yet. Try adding an expense or habit above!</div>';
      return;
    }

    filtered.forEach((e) => {
      const row = document.createElement("div");
      row.className = "log-item";

      const main = document.createElement("div");
      main.className = "log-main";
      main.innerHTML = `<div class="log-title">${e.item}</div><div class="log-sub">${e.paid_by_name} · ${e.category} · ${e.date_label} ${e.time_local}</div>`;

      const right = document.createElement("div");
      right.className = "log-right";

      const val = document.createElement("span");
      val.className = `log-val ${e.kind}`;
      if (e.kind === "expense") {
        val.textContent = money(e.amount, e.currency);
      } else if (e.unit && e.unit !== "count") {
        val.textContent = `${Number(e.value).toLocaleString()} ${e.unit}`;
      } else {
        val.textContent = "done";
      }
      right.appendChild(val);

      if (e.can_delete) {
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "icon-btn del";
        delBtn.textContent = "✕";
        delBtn.title = "Remove your entry";
        delBtn.addEventListener("click", async () => {
          try {
            await api(`/api/v1/miniapp/groups/${state.activeGroupId}/entries/${e.id}`, {
              method: "DELETE",
            });
            showToast("Removed");
            await loadGroupDetail(state.activeGroupId);
          } catch (err) {
            showToast(err.message);
          }
        });
        right.appendChild(delBtn);
      }

      row.append(main, right);
      list.appendChild(row);
    });
  }

  function renderGroupDetail() {
    const d = state.groupData;
    const content = document.getElementById("group-content");
    if (!d) {
      content.hidden = true;
      return;
    }
    content.hidden = false;

    const cur = d.group.currency;
    document.getElementById("grp-title").textContent = d.group.title;
    document.getElementById("grp-total").textContent = money(d.split.total_spent, cur);
    document.getElementById("grp-meta").textContent =
      `${d.group.member_count} members · ${money(d.split.per_person, cur)}/person`;

    const netEl = document.getElementById("grp-your-net");
    const yourNet = Number(d.split.your_net || 0);
    if (d.group.expense_count === 0) {
      netEl.textContent = "";
    } else if (yourNet > 0.01) {
      netEl.textContent = `You get +${money(yourNet, cur)}`;
      netEl.classList.remove("up");
    } else if (yourNet < -0.01) {
      netEl.textContent = `You owe ${money(-yourNet, cur)}`;
      netEl.classList.add("up");
    } else {
      netEl.textContent = "Settled";
      netEl.classList.remove("up");
    }

    const balWrap = document.getElementById("grp-balances");
    balWrap.innerHTML = "";
    d.split.balances.forEach((b) => {
      const row = document.createElement("div");
      row.className = "grp-bal-row";
      const cls = b.net > 0.01 ? "pos" : b.net < -0.01 ? "neg" : "neu";
      const balLabel = b.net > 0.01
        ? `+${money(b.net, cur)}`
        : b.net < -0.01
          ? `-${money(-b.net, cur)}`
          : "settled";
      const nameTxt = b.is_you ? `${b.name} (you)` : b.name;
      row.innerHTML = `
        <span>${nameTxt}</span>
        <strong>${money(b.paid, cur)}</strong>
        <em class="${cls}">${balLabel}</em>
      `;
      balWrap.appendChild(row);
    });

    const settleWrap = document.getElementById("grp-settle");
    settleWrap.innerHTML = "";
    if (d.split.transfers && d.split.transfers.length > 0) {
      settleWrap.hidden = false;
      const kicker = document.createElement("div");
      kicker.className = "grp-settle-k";
      kicker.textContent = "Settle up";
      settleWrap.appendChild(kicker);
      d.split.transfers.forEach((t) => {
        const div = document.createElement("div");
        div.className = "grp-settle-row";
        div.textContent = `${t.from_name} → ${t.to_name}: ${money(t.amount, cur)}`;
        settleWrap.appendChild(div);
      });
    } else {
      settleWrap.hidden = true;
    }

    const catsWrap = document.getElementById("grp-cats");
    const catsCount = document.getElementById("grp-exp-count");
    catsCount.textContent = `${d.group.expense_count} expense${d.group.expense_count === 1 ? "" : "s"}`;
    catsWrap.innerHTML = "";
    if (d.categories.length === 0) {
      catsWrap.innerHTML = '<div class="empty-msg">No shared expenses logged yet.</div>';
    } else {
      d.categories.slice(0, 6).forEach((c, i) => {
        const color = COLORS[i % COLORS.length];
        const row = document.createElement("div");
        row.className = "grp-cat-row";
        row.innerHTML = `
          <span class="grp-cat-name">${c.category}</span>
          <div class="track"><div class="fill" style="width:${Math.max(4, c.share_pct)}%;background:${color}"></div></div>
          <span class="grp-cat-amt">${money(c.total, cur)} (${Math.round(c.share_pct)}%)</span>
        `;
        catsWrap.appendChild(row);
      });
    }

    document.getElementById("grp-board-week").textContent = d.leaderboard.week_label;
    const boardWrap = document.getElementById("grp-board");
    boardWrap.innerHTML = "";
    if (d.leaderboard.rows.length === 0) {
      boardWrap.innerHTML = '<div class="empty-msg">No habits logged in this group this week.</div>';
    } else {
      const medals = ["🥇", "🥈", "🥉"];
      d.leaderboard.rows.forEach((r, idx) => {
        const div = document.createElement("div");
        div.className = "grp-board-row";
        const prefix = idx < 3 ? medals[idx] : `${idx + 1}.`;
        const nameTxt = r.is_you ? `${r.name} (you)` : r.name;
        div.innerHTML = `
          <span class="medal">${prefix}</span>
          <strong>${nameTxt}</strong>
          <span class="meta">${r.days_active}/7d · ${r.log_count} log${r.log_count === 1 ? "" : "s"}</span>
        `;
        boardWrap.appendChild(div);
      });
    }

    renderGroupLogs();
  }

  async function loadGroupDetail(groupId) {
    if (!groupId) return;
    const payload = await api(`/api/v1/miniapp/groups/${groupId}`);
    state.groupData = payload;
    renderGroupDetail();
  }

  async function loadGroups(preferredGroupId = null) {
    const resp = await api("/api/v1/miniapp/groups");
    state.groups = resp.groups || [];
    if (state.groups.length === 0) {
      state.activeGroupId = null;
      state.groupData = null;
      renderGroupSwitcher();
      return;
    }
    const match = preferredGroupId
      ? state.groups.find((g) => g.group_chat_id === preferredGroupId)
      : null;
    if (match) {
      state.activeGroupId = match.group_chat_id;
    } else if (!state.groups.some((g) => g.group_chat_id === state.activeGroupId)) {
      state.activeGroupId = state.groups[0].group_chat_id;
    }
    renderGroupSwitcher();
    await loadGroupDetail(state.activeGroupId);
  }

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
    const rangeToggle = document.querySelector(".range-toggle");
    if (rangeToggle) rangeToggle.hidden = tabName === "groups";
  }

  function init() {
    if (!initData) {
      document.getElementById("auth-gate").hidden = false;
      return;
    }

    document.querySelectorAll(".range-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        document.querySelectorAll(".range-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.range = btn.dataset.range;
        await loadDashboard();
      });
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const nextTab = btn.dataset.tab;
        switchTab(nextTab);
        if (nextTab === "groups") {
          await loadGroups().catch(() => {});
        }
      });
    });

    document.querySelectorAll(".grp-filter-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll(".grp-filter-chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        state.groupKindFilter = chip.dataset.gkind;
        renderGroupLogs();
      });
    });

    document.getElementById("grp-add-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.activeGroupId) return;
      const input = document.getElementById("grp-add-input");
      const text = input.value.trim();
      if (!text) return;
      try {
        await api(`/api/v1/miniapp/groups/${state.activeGroupId}/entries`, {
          method: "POST",
          body: JSON.stringify({ text }),
        });
        input.value = "";
        showToast("Logged to group!");
        await loadGroupDetail(state.activeGroupId);
      } catch (err) {
        showToast(err.message);
      }
    });

    document.querySelectorAll(".filter-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.querySelectorAll(".filter-chip").forEach((c) => c.classList.remove("active"));
        chip.classList.add("active");
        state.kindFilter = chip.dataset.kind;
        renderLogs();
      });
    });

    document.getElementById("log-search").addEventListener("input", (e) => {
      state.search = e.target.value;
      renderLogs();
    });

    document.getElementById("quick-add-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = document.getElementById("quick-add-input");
      const text = input.value.trim();
      if (!text) return;
      try {
        await api("/api/v1/miniapp/entries", {
          method: "POST",
          body: JSON.stringify({ text }),
        });
        input.value = "";
        showToast("Logged!");
        await loadDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById("goal-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const item = document.getElementById("goal-item").value.trim();
      const target_value = Number(document.getElementById("goal-target").value);
      const period = document.getElementById("goal-period").value;
      try {
        await api("/api/v1/miniapp/goals", {
          method: "POST",
          body: JSON.stringify({ item, target_value, period }),
        });
        e.target.reset();
        showToast("Goal saved!");
        await loadDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById("edit-cancel").addEventListener("click", () => {
      document.getElementById("edit-modal").hidden = true;
    });

    document.getElementById("edit-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = document.getElementById("edit-id").value;
      const kind = document.getElementById("edit-kind").value;
      const item = document.getElementById("edit-item").value.trim();
      const category = document.getElementById("edit-category").value.trim();
      const numVal = document.getElementById("edit-num").value;
      const payload = { item, category };
      if (kind === "expense") payload.amount = String(numVal);
      else payload.value = Number(numVal);
      try {
        await api(`/api/v1/miniapp/entries/${id}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        document.getElementById("edit-modal").hidden = true;
        showToast("Updated!");
        await loadDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    const params = new URLSearchParams(window.location.search);
    const startParam = (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) || "";
    const openGroups = params.get("tab") === "groups" || startParam === "groups" || startParam.startsWith("grp_");
    let preferredGroupId = null;
    if (params.get("group") && /^-?\d+$/.test(params.get("group"))) {
      preferredGroupId = Number(params.get("group"));
    } else if (startParam.startsWith("grp_") && /^-?\d+$/.test(startParam.slice(4))) {
      preferredGroupId = Number(startParam.slice(4));
    }

    if (openGroups) {
      switchTab("groups");
      loadDashboard().catch(() => {});
      loadGroups(preferredGroupId).catch(() => {});
    } else {
      loadDashboard().catch(() => {});
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
