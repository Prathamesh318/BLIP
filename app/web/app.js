(() => {
  const CURRENCY_SYM = { INR: "₹", USD: "$", EUR: "€", GBP: "£" };

  const state = {
    botName: "Micro-Tracker",
    botUsername: "",
    telegramUrl: "",
    currency: "INR",
    sessionSpent: 0,
    sessionHabits: 0,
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
        { name: "food", amt: "₹1,180", pct: 48, color: "#ff6f3c" },
        { name: "transport", amt: "₹820", pct: 33, color: "#e29a1e" },
        { name: "groceries", amt: "₹480", pct: 19, color: "#1f9a6c" },
      ],
      habits: [
        { name: "gym", meta: "4/7d · 180 min", mask: [1, 0, 1, 0, 1, 1, 0] },
        { name: "walk", meta: "5/7d · 28,400 steps", mask: [1, 1, 0, 1, 1, 1, 0] },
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
        "• gym: 4/7d · 180 min · ● ○ ● ○ ● ● ○ (+1d)",
        "• walk: 5/7d · 28,400 steps · ● ● ○ ● ● ● ○",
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
        { name: "groceries", amt: "₹920", pct: 56, color: "#1f9a6c" },
        { name: "health", amt: "₹440", pct: 27, color: "#745bf5" },
        { name: "transport", amt: "₹280", pct: 17, color: "#e29a1e" },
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
        { name: "food", amt: "₹2,460", pct: 45, color: "#ff6f3c" },
        { name: "entertainment", amt: "₹1,680", pct: 31, color: "#745bf5" },
        { name: "transport", amt: "₹1,280", pct: 24, color: "#e29a1e" },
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

  function updateTallyUI() {
    const spendEl = document.getElementById("tally-spend");
    const habitEl = document.getElementById("tally-habits");
    if (spendEl) spendEl.textContent = formatMoney(state.sessionSpent, state.currency);
    if (habitEl) {
      habitEl.textContent = `${state.sessionHabits} ${state.sessionHabits === 1 ? "habit" : "habits"}`;
    }
  }

  function appendBubble(text, kind, tags = []) {
    const feed = document.getElementById("chat-feed");
    if (!feed) return;
    const div = document.createElement("div");
    div.className = `bubble ${kind === "user" ? "bubble-user" : "bubble-bot"}`;
    div.textContent = text;

    if (tags.length > 0) {
      const meta = document.createElement("div");
      meta.className = "bubble-meta";
      tags.forEach((t) => {
        const span = document.createElement("span");
        span.className = `tag ${t.cls}`;
        span.textContent = t.label;
        meta.appendChild(span);
      });
      div.appendChild(meta);
    }

    feed.appendChild(div);
    feed.scrollTop = feed.scrollHeight;
  }

  async function loadPublicInfo() {
    const statusPill = document.getElementById("live-status");
    const statusText = document.getElementById("live-status-text");
    try {
      const resp = await fetch("/api/v1/public/info");
      if (!resp.ok) throw new Error("bad status");
      const info = await resp.json();

      state.botName = info.bot_name || "Micro-Tracker";
      state.botUsername = info.bot_username || "";
      state.telegramUrl = info.telegram_url || "";
      state.currency = info.default_currency || "INR";

      const nameIds = ["nav-bot-name", "demo-bot-name", "footer-bot-name"];
      nameIds.forEach((id) => {
        const node = document.getElementById(id);
        if (node) node.textContent = state.botName;
      });

      if (state.botUsername) {
        const handleEl = document.getElementById("demo-bot-handle");
        if (handleEl) handleEl.textContent = `@${state.botUsername} · live parser`;
        const heroCta = document.getElementById("hero-cta-label");
        if (heroCta) heroCta.textContent = `Open @${state.botUsername}`;
        const botCta = document.getElementById("bottom-cta-label");
        if (botCta) botCta.textContent = `Open @${state.botUsername} ↗`;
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

      const parserVal = document.getElementById("stat-parser");
      const parserLbl = document.getElementById("stat-parser-lbl");
      if (parserVal && parserLbl) {
        if (info.llm_enabled) {
          parserVal.textContent = "Hybrid";
          parserLbl.textContent = info.llm_model ? info.llm_model : "Rules + LLM";
        } else {
          parserVal.textContent = "<1 ms";
          parserLbl.textContent = "Local rule engine";
        }
      }

      if (statusPill && statusText) {
        if (info.db_ok) {
          statusPill.classList.remove("offline");
          statusText.textContent = "Live";
        } else {
          statusPill.classList.add("offline");
          statusText.textContent = "Degraded";
        }
      }
      updateTallyUI();
    } catch {
      if (statusPill && statusText) {
        statusPill.classList.add("offline");
        statusText.textContent = "Demo";
      }
    }
  }

  async function sendDemoNote(rawText) {
    const text = rawText.trim();
    if (!text) return;

    appendBubble(text, "user");
    const sendBtn = document.getElementById("demo-send");
    if (sendBtn) sendBtn.disabled = true;

    try {
      const resp = await fetch("/api/v1/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          default_currency: state.currency,
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();

      if (!data.entries || data.entries.length === 0) {
        appendBubble(
          'Couldn’t log that yet. Try "auto 140", "gym 45m", or "walk 5200".',
          "bot"
        );
        return;
      }

      const lines = data.entries.map((e) => {
        if (e.kind === "expense") {
          const cur = e.currency || state.currency;
          state.sessionSpent += Number(e.amount || 0);
          return `Logged: ${e.item} · ${formatMoney(e.amount, cur)}`;
        }
        state.sessionHabits += 1;
        const val =
          e.unit && e.unit !== "count" ? `${Number(e.value).toLocaleString()} ${e.unit}` : "done";
        return `Logged: ${e.item} · ${val}`;
      });

      const tags = [];
      const seenCats = new Set();
      data.entries.forEach((e) => {
        if (!seenCats.has(e.category)) {
          seenCats.add(e.category);
          tags.push({ cls: "tag-cat", label: e.category });
        }
      });
      tags.push({
        cls: data.used_llm ? "tag-llm" : "tag-rule",
        label: data.used_llm ? "✨ llm fallback" : "⚡ rule · <1ms",
      });

      if (data.unparsed_segments && data.unparsed_segments.length > 0) {
        lines.push(`Skipped: ${data.unparsed_segments.join(", ")}`);
      }

      appendBubble(lines.join("\n"), "bot", tags);
      updateTallyUI();
    } catch {
      appendBubble("Could not reach /api/v1/parse right now.", "bot");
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
        <span class="cat-name">${c.name}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${c.pct}%;background:${c.color}"></div></div>
        <span class="cat-amt">${c.amt}</span>
      `;
      catWrap.appendChild(row);
    });

    const habitWrap = document.getElementById("digest-habits");
    habitWrap.innerHTML = "";
    preset.habits.forEach((h) => {
      const row = document.createElement("div");
      row.className = "habit-row";
      const dots = h.mask
        .map((hit) => `<span class="dot ${hit ? "on" : ""}"></span>`)
        .join("");
      row.innerHTML = `
        <div class="habit-info"><strong>${h.name}</strong><span>${h.meta}</span></div>
        <div class="habit-dots">${dots}</div>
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

    const buddy = document.querySelector(".perched-buddy");
    if (buddy) {
      buddy.addEventListener("click", () => {
        showToast("Hi! Try texting 'auto 140' below.");
      });
    }
  }

  function init() {
    loadPublicInfo();
    renderDigestPreset("balanced");
    initCursorBuddy();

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

    document.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const sample = chip.getAttribute("data-sample") || "";
        sendDemoNote(sample);
      });
    });

    document.querySelectorAll(".preset-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        document.querySelectorAll(".preset-tab").forEach((t) => {
          t.classList.remove("active");
          t.setAttribute("aria-selected", "false");
        });
        tab.classList.add("active");
        tab.setAttribute("aria-selected", "true");
        renderDigestPreset(tab.getAttribute("data-preset"));
      });
    });

    document.querySelectorAll(".cmd-card").forEach((card) => {
      card.addEventListener("click", async () => {
        const cmd = card.getAttribute("data-copy") || "";
        try {
          await navigator.clipboard.writeText(cmd);
          showToast(`Copied: ${cmd}`);
        } catch {
          showToast(cmd);
        }
      });
    });

    const copyInviteBtn = document.getElementById("copy-invite-btn");
    if (copyInviteBtn) {
      copyInviteBtn.addEventListener("click", async () => {
        const url = state.telegramUrl || window.location.origin;
        try {
          await navigator.clipboard.writeText(url);
          showToast(`Copied link: ${url}`);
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
