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
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
      });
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

    loadDashboard().catch(() => {});
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
