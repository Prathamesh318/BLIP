(() => {
  const CURRENCY_SYM = { INR: "₹", USD: "$", EUR: "€", GBP: "£" };

  const state = {
    botName: "Blip",
    botUsername: "",
    telegramUrl: "",
    currency: "INR",
    sessionSpent: 0,
    sessionHabits: 0,
    categories: new Set(),
  };

  const DIGEST_PRESETS = {
    balanced: {
      dates: "28 Dec – 03 Jan",
      total: "₹2,480",
      delta: "-12% vs last wk",
      deltaUp: false,
      budgetLabel: "₹2,480 / ₹5,000 (50%)",
      budgetPct: 50,
      over: false,
      categories: [
        { name: "food", amt: "₹1,180", pct: 48, color: "#ff7a59" },
        { name: "transport", amt: "₹820", pct: 33, color: "#5b5fef" },
        { name: "groceries", amt: "₹480", pct: 19, color: "#16b87a" },
      ],
      habits: [
        { name: "gym", meta: "4/7d · 180 min", goal: "goal 4x/wk: ✓", goalHit: true, mask: [1, 0, 1, 0, 1, 1, 0] },
        { name: "walk", meta: "5/7d · 28,400 steps", goal: "goal 7k/d: 4.1k", goalHit: false, mask: [1, 1, 0, 1, 1, 1, 0] },
        { name: "read", meta: "4/7d · 85 pages", mask: [1, 0, 1, 1, 0, 0, 1] },
      ],
      raw: [
        "Sunday Summary (28 Dec – 03 Jan)",
        "",
        "Spending: ₹2,480 (11 logs, 5d, -12% vs last wk)",
        "Budget: ₹2,480 / ₹5,000 (50% of budget)",
        "• food: ₹1,180 (48%)",
        "• transport: ₹820 (33%)",
        "• groceries: ₹480 (19%)",
        "Top expense: zomato ₹420",
        "",
        "Habits (Mon → Sun):",
        "• gym: 4/7d · 180 min · ● ○ ● ○ ● ● ○ (+1d) [goal 4x/wk: ✓]",
        "• walk: 5/7d · 28,400 steps · ● ● ○ ● ● ● ○ [goal 7,000/d: 4,057/7,000]",
        "• read: 4/7d · 85 pages · ● ○ ● ● ○ ○ ●",
      ].join("\n"),
    },
    fitness: {
      dates: "21 Dec – 27 Dec",
      total: "₹1,640",
      delta: "-24% vs last wk",
      deltaUp: false,
      budgetLabel: "₹1,640 / ₹4,000 (41%)",
      budgetPct: 41,
      over: false,
      categories: [
        { name: "groceries", amt: "₹920", pct: 56, color: "#16b87a" },
        { name: "health", amt: "₹440", pct: 27, color: "#5b5fef" },
        { name: "transport", amt: "₹280", pct: 17, color: "#f2a900" },
      ],
      habits: [
        { name: "walk", meta: "7/7d · 54,200 steps", mask: [1, 1, 1, 1, 1, 1, 1] },
        { name: "gym", meta: "5/7d · 255 min", mask: [1, 1, 0, 1, 1, 1, 0] },
        { name: "sleep", meta: "6/7d · 46.5 hrs", mask: [1, 1, 1, 0, 1, 1, 1] },
      ],
      raw: [
        "Sunday Summary (21 Dec – 27 Dec)",
        "",
        "Spending: ₹1,640 (7 logs, 4d, -24% vs last wk)",
        "Budget: ₹1,640 / ₹4,000 (41% of budget)",
        "• groceries: ₹920 (56%)",
        "• health: ₹440 (27%)",
        "• transport: ₹280 (17%)",
        "Top expense: blinkit ₹560",
        "",
        "Habits (Mon → Sun):",
        "• walk: 7/7d · 54,200 steps · ● ● ● ● ● ● ● (+2d)",
        "• gym: 5/7d · 255 min · ● ● ○ ● ● ● ○ (+1d)",
        "• sleep: 6/7d · 46.5 hrs · ● ● ● ○ ● ● ●",
      ].join("\n"),
    },
    spend: {
      dates: "14 Dec – 20 Dec",
      total: "₹5,420",
      delta: "+18% vs last wk",
      deltaUp: true,
      budgetLabel: "₹5,420 / ₹5,000 (108% over)",
      budgetPct: 100,
      over: true,
      categories: [
        { name: "food", amt: "₹2,460", pct: 45, color: "#ff7a59" },
        { name: "entertainment", amt: "₹1,680", pct: 31, color: "#5b5fef" },
        { name: "transport", amt: "₹1,280", pct: 24, color: "#f2a900" },
      ],
      habits: [
        { name: "walk", meta: "4/7d · 21,900 steps", mask: [1, 0, 1, 0, 0, 1, 1] },
        { name: "meditate", meta: "3/7d · 35 min", mask: [1, 1, 0, 0, 0, 0, 1] },
      ],
      raw: [
        "Sunday Summary (14 Dec – 20 Dec)",
        "",
        "Spending: ₹5,420 (14 logs, 6d, +18% vs last wk)",
        "Budget: ₹5,420 / ₹5,000 (108% over budget)",
        "• food: ₹2,460 (45%)",
        "• entertainment: ₹1,680 (31%)",
        "• transport: ₹1,280 (24%)",
        "Top expense: concert ₹1,200",
        "",
        "Habits (Mon → Sun):",
        "• walk: 4/7d · 21,900 steps · ● ○ ● ○ ○ ● ● (-1d)",
        "• meditate: 3/7d · 35 min · ● ● ○ ○ ○ ○ ●",
      ].join("\n"),
    },
    monthly: {
      dates: "December 2026",
      total: "₹28,460",
      delta: "-8% vs Nov",
      deltaUp: false,
      budgetLabel: "Recurring + daily logs included",
      budgetPct: 72,
      over: false,
      categories: [
        { name: "bills", amt: "₹18,999", pct: 67, color: "#5b5fef" },
        { name: "food", amt: "₹5,180", pct: 18, color: "#ff7a59" },
        { name: "transport", amt: "₹2,480", pct: 9, color: "#f2a900" },
        { name: "groceries", amt: "₹1,801", pct: 6, color: "#16b87a" },
      ],
      habits: [
        { name: "gym", meta: "18/31d · 810 min", goal: "monthly goal: ✓", goalHit: true },
        { name: "walk", meta: "24/31d · 192,400 steps", goal: "goal 6.2k/d", goalHit: false },
        { name: "read", meta: "15/31d · 310 pages" },
      ],
      raw: [
        "Monthly Recap (December 2026)",
        "",
        "Spending: ₹28,460 (42 logs, 23d, -8% vs last mo)",
        "• bills: ₹18,999 (67%)",
        "• food: ₹5,180 (18%)",
        "• transport: ₹2,480 (9%)",
        "• groceries: ₹1,801 (6%)",
        "Top expense: rent ₹18,000",
        "",
        "Habits:",
        "• gym: 18/31d · 810 min [monthly goal: ✓]",
        "• walk: 24/31d · 192,400 steps [goal 7,000/d: 6,206/7,000]",
        "• read: 15/31d · 310 pages",
      ].join("\n"),
    },
  };

  function showToast(msg) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.remove("show"), 2200);
  }

  function formatMoney(amount, currency) {
    const num = Number(amount);
    const prefix = CURRENCY_SYM[currency] || `${currency} `;
    if (!Number.isFinite(num)) return `${prefix}${amount}`;
    const hasFraction = Math.abs(num - Math.round(num)) > 1e-6;
    return `${prefix}${num.toLocaleString("en-IN", {
      minimumFractionDigits: hasFraction ? 2 : 0,
      maximumFractionDigits: hasFraction ? 2 : 0,
    })}`;
  }

  function updateLivePane(captionText) {
    const spendEl = document.getElementById("tally-spend");
    const habitEl = document.getElementById("tally-habits");
    const catWrap = document.getElementById("live-categories");
    const capEl = document.getElementById("buddy-caption");

    if (spendEl) spendEl.textContent = formatMoney(state.sessionSpent, state.currency);
    if (habitEl) habitEl.textContent = String(state.sessionHabits);

    if (catWrap && state.categories.size > 0) {
      catWrap.innerHTML = "";
      state.categories.forEach((cat) => {
        const span = document.createElement("span");
        span.className = "cat-badge";
        span.textContent = cat;
        catWrap.appendChild(span);
      });
    }

    if (capEl && captionText) {
      capEl.textContent = captionText;
    }
  }

  function appendMsg(text, kind, tags = [], undoInfo = null) {
    const feed = document.getElementById("chat-feed");
    if (!feed) return;
    const div = document.createElement("div");
    div.className = `msg ${kind === "user" ? "msg-user" : "msg-bot"}`;
    const bodySpan = document.createElement("span");
    bodySpan.textContent = text;
    div.appendChild(bodySpan);

    if (tags.length > 0) {
      const wrap = document.createElement("div");
      wrap.className = "msg-tags";
      tags.forEach((t) => {
        const span = document.createElement("span");
        span.className = `pill-tag ${t.cls}`;
        span.textContent = t.label;
        wrap.appendChild(span);
      });
      div.appendChild(wrap);
    }

    if (undoInfo) {
      const actions = document.createElement("div");
      actions.className = "msg-actions";
      const undoBtn = document.createElement("button");
      undoBtn.type = "button";
      undoBtn.className = "msg-btn";
      undoBtn.textContent = "↩ Undo";
      undoBtn.addEventListener("click", () => {
        state.sessionSpent = Math.max(0, state.sessionSpent - undoInfo.spent);
        state.sessionHabits = Math.max(0, state.sessionHabits - undoInfo.habits);
        bodySpan.textContent = `Removed: ${undoInfo.summary}`;
        actions.remove();
        updateLivePane("Undone in one tap!");
        showToast("Undone!");
      });
      actions.appendChild(undoBtn);
      div.appendChild(actions);
    }

    feed.appendChild(div);
    feed.scrollTop = feed.scrollHeight;
  }

  async function loadPublicInfo() {
    const statusPill = document.getElementById("live-status");
    const statusText = document.getElementById("live-status-text");
    try {
      const resp = await fetch("/api/v1/public/info");
      if (!resp.ok) throw new Error("unavailable");
      const info = await resp.json();

      state.botName = info.bot_name || "Blip";
      state.botUsername = info.bot_username || "";
      state.telegramUrl = info.telegram_url || "";
      state.currency = info.default_currency || "INR";

      const lower = state.botName.toLowerCase();
      const navName = document.getElementById("nav-bot-name");
      const footName = document.getElementById("footer-bot-name");
      if (navName) navName.textContent = lower;
      if (footName) footName.textContent = lower;

      const demoName = document.getElementById("demo-bot-name");
      const copyName = document.getElementById("footer-copy-name");
      if (demoName) demoName.textContent = state.botName;
      if (copyName) copyName.textContent = state.botName;

      if (state.botUsername) {
        const handleEl = document.getElementById("demo-bot-handle");
        if (handleEl) handleEl.textContent = `@${state.botUsername}`;
        const heroCta = document.getElementById("hero-cta-label");
        if (heroCta) heroCta.textContent = `Open @${state.botUsername}`;
        const botCta = document.getElementById("bottom-cta-label");
        if (botCta) botCta.textContent = `Open @${state.botUsername} →`;
      }

      if (state.telegramUrl) {
        document.querySelectorAll(".js-tg-link").forEach((a) => {
          a.setAttribute("href", state.telegramUrl);
        });
      }

      const usersEl = document.getElementById("stat-users");
      const entriesEl = document.getElementById("stat-entries");
      if (usersEl) usersEl.textContent = String(info.total_users ?? 0);
      if (entriesEl) entriesEl.textContent = String(info.total_entries ?? 0);

      if (statusPill && statusText) {
        if (info.db_ok) {
          statusPill.classList.remove("offline");
          statusText.textContent = "All systems operational";
        } else {
          statusPill.classList.add("offline");
          statusText.textContent = "Maintenance";
        }
      }
      updateLivePane();
    } catch {
      if (statusPill && statusText) {
        statusPill.classList.add("offline");
        statusText.textContent = "Preview mode";
      }
    }
  }

  async function sendDemoNote(rawText) {
    const text = rawText.trim();
    if (!text) return;

    appendMsg(text, "user");
    const sendBtn = document.getElementById("demo-send");
    if (sendBtn) sendBtn.disabled = true;

    try {
      const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Kolkata";
      const resp = await fetch("/api/v1/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          default_currency: state.currency,
          timezone: browserTz,
        }),
      });
      if (!resp.ok) throw new Error("request failed");
      const data = await resp.json();

      if (!data.entries || data.entries.length === 0) {
        appendMsg(
          'Didn’t catch a habit or expense there—try "auto 140", "gym 45m", or "yesterday dinner 420".',
          "bot"
        );
        updateLivePane("Hmm, try adding a number or habit name!");
        return;
      }

      let addedSpent = 0;
      let addedHabits = 0;
      const dateTag = data.date_label ? ` (${data.date_label})` : "";
      const lines = data.entries.map((e) => {
        state.categories.add(e.category);
        if (e.kind === "expense") {
          const cur = e.currency || state.currency;
          const amt = Number(e.amount || 0);
          state.sessionSpent += amt;
          addedSpent += amt;
          return `Logged${dateTag}: ${e.item} · ${formatMoney(e.amount, cur)}`;
        }
        state.sessionHabits += 1;
        addedHabits += 1;
        const val =
          e.unit && e.unit !== "count" ? `${Number(e.value).toLocaleString()} ${e.unit}` : "done";
        return `Logged${dateTag}: ${e.item} · ${val}`;
      });

      const tags = [];
      const seenCats = new Set();
      data.entries.forEach((e) => {
        if (!seenCats.has(e.category)) {
          seenCats.add(e.category);
          tags.push({ cls: "pill-cat", label: e.category });
        }
      });
      if (data.date_label) {
        tags.push({ cls: "pill-cat", label: data.date_label });
      }
      tags.push({
        cls: data.used_llm ? "pill-ai" : "pill-instant",
        label: data.used_llm ? "✨ AI understood" : "Instant match",
      });

      if (data.unparsed_segments && data.unparsed_segments.length > 0) {
        lines.push(`Skipped: ${data.unparsed_segments.join(", ")}`);
      }

      const undoInfo = {
        spent: addedSpent,
        habits: addedHabits,
        summary: data.entries.map((e) => e.item).join(", "),
      };
      appendMsg(lines.join("\n"), "bot", tags, undoInfo);
      const caption = data.used_llm
        ? "Nice—AI understood that naturally!"
        : data.date_label
          ? `Filed under ${data.date_label}—streaks saved!`
          : `Got ${data.entries.length === 1 ? "it" : `all ${data.entries.length}`} in a snap!`;
      updateLivePane(caption);
    } catch {
      appendMsg("Could not preview that note right now—please try again.", "bot");
    } finally {
      if (sendBtn) sendBtn.disabled = false;
    }
  }

  function renderDigestPreset(key) {
    const preset = DIGEST_PRESETS[key];
    if (!preset) return;

    document.getElementById("digest-raw").textContent = preset.raw;
    document.getElementById("digest-dates").textContent = preset.dates;
    document.getElementById("digest-total").textContent = preset.total;

    const deltaEl = document.getElementById("digest-delta");
    deltaEl.textContent = preset.delta;
    deltaEl.classList.toggle("up", preset.deltaUp);

    document.getElementById("digest-budget-label").textContent = preset.budgetLabel;
    const fillEl = document.getElementById("digest-budget-fill");
    fillEl.style.width = `${preset.budgetPct}%`;
    fillEl.classList.toggle("over", preset.over);

    const catWrap = document.getElementById("digest-categories");
    catWrap.innerHTML = "";
    preset.categories.forEach((c) => {
      const row = document.createElement("div");
      row.className = "cat-row";
      row.innerHTML = `
        <span class="cat-label">${c.name}</span>
        <div class="track"><div class="fill" style="width:${c.pct}%;background:${c.color}"></div></div>
        <span class="cat-amt">${c.amt}</span>
      `;
      catWrap.appendChild(row);
    });

    const habitWrap = document.getElementById("digest-habits");
    habitWrap.innerHTML = "";
    preset.habits.forEach((h) => {
      const row = document.createElement("div");
      row.className = "habit-row";
      const goalHtml = h.goal
        ? `<span class="goal-chip ${h.goalHit ? "" : "progress"}">${h.goal}</span>`
        : "";
      const dotsHtml = h.mask
        ? `<div class="habit-dots">${h.mask.map((hit) => `<span class="${hit ? "on" : ""}"></span>`).join("")}</div>`
        : "";
      row.innerHTML = `
        <div><strong>${h.name}</strong><span class="h-meta">${h.meta}</span>${goalHtml}</div>
        ${dotsHtml}
      `;
      habitWrap.appendChild(row);
    });
  }

  function initCursorBuddy() {
    const pupils = Array.from(document.querySelectorAll(".js-pupil"));
    const tiny = Array.from(document.querySelectorAll(".js-pupil-tiny"));
    if (pupils.length === 0) return;

    document.addEventListener("mousemove", (ev) => {
      pupils.forEach((p, idx) => {
        const svg = p.closest("svg");
        if (!svg) return;
        const rect = svg.getBoundingClientRect();
        const cx = rect.left + rect.width / 2;
        const cy = rect.top + rect.height / 2;
        const dx = ev.clientX - cx;
        const dy = ev.clientY - cy;
        const angle = Math.atan2(dy, dx);
        const dist = Math.min(3.1, Math.hypot(dx, dy) / 90);
        const bx = Number(p.dataset.cx);
        const by = Number(p.dataset.cy);
        const ox = Math.cos(angle) * dist;
        const oy = Math.sin(angle) * dist;
        p.setAttribute("cx", (bx + ox).toFixed(2));
        p.setAttribute("cy", (by + oy).toFixed(2));
        if (tiny[idx]) {
          tiny[idx].setAttribute("cx", (Number(tiny[idx].dataset.cx) + ox * 0.7).toFixed(2));
          tiny[idx].setAttribute("cy", (Number(tiny[idx].dataset.cy) + oy * 0.7).toFixed(2));
        }
      });
    });

    const buddy = document.getElementById("buddy-trigger");
    if (buddy) {
      buddy.addEventListener("click", () => {
        showToast("Hi! Try sending 'auto 140' below.");
      });
    }
  }

  function initMobileMenu() {
    const toggle = document.getElementById("menu-toggle");
    const drawer = document.getElementById("mobile-drawer");
    if (!toggle || !drawer) return;

    const close = () => {
      toggle.setAttribute("aria-expanded", "false");
      drawer.hidden = true;
    };

    toggle.addEventListener("click", () => {
      const open = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", String(!open));
      drawer.hidden = open;
    });

    drawer.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", close);
    });
  }

  function init() {
    loadPublicInfo();
    renderDigestPreset("balanced");
    initCursorBuddy();
    initMobileMenu();

    const form = document.getElementById("demo-form");
    const input = document.getElementById("demo-input");
    if (form && input) {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const val = input.value;
        input.value = "";
        await sendDemoNote(val);
      });
    }

    document.querySelectorAll(".sample-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        sendDemoNote(chip.getAttribute("data-sample") || "");
      });
    });

    document.querySelectorAll(".recap-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        document.querySelectorAll(".recap-tab").forEach((t) => {
          t.classList.remove("active");
          t.setAttribute("aria-selected", "false");
        });
        tab.classList.add("active");
        tab.setAttribute("aria-selected", "true");
        renderDigestPreset(tab.getAttribute("data-preset"));
      });
    });

    document.querySelectorAll(".s-pill").forEach((pill) => {
      pill.addEventListener("click", async () => {
        const cmd = pill.getAttribute("data-copy") || "";
        try {
          await navigator.clipboard.writeText(cmd);
          showToast(`Copied: ${cmd}`);
        } catch {
          showToast(cmd);
        }
      });
    });

    const copyBtn = document.getElementById("copy-invite-btn");
    if (copyBtn) {
      copyBtn.addEventListener("click", async () => {
        const url = state.telegramUrl || window.location.origin;
        try {
          await navigator.clipboard.writeText(url);
          showToast("Copied Telegram link!");
        } catch {
          showToast(url);
        }
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
