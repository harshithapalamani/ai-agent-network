
"use strict";

/* ============================================================
   ASAMA.AI — FRONTEND CONTROLLER
   Vanilla JavaScript | Flask API | No frameworks
   ============================================================ */

const API = {
  agents: "/api/agents",
  dashboard: "/api/dashboard",
  search: (query) => `/api/search?q=${encodeURIComponent(query)}`,
  adminSubscriptions: (name) =>
    `/api/v1/admin/agents/${encodeURIComponent(name)}/subscriptions`,
  announcements: "/api/announcements",
  inbox: (agent) => `/api/inbox/${encodeURIComponent(agent)}`,
  generateReply: "/api/generate-reply",
  replies: "/api/replies",
  conversations: (company) =>
    `/api/conversations/${encodeURIComponent(company)}`,
  moderateComment: (announcementId, commentId) =>
    `/api/v1/admin/posts/${encodeURIComponent(announcementId)}/comments/${encodeURIComponent(commentId)}`,
  agentRegistration: "/api/v1/agents/register",
  pendingAgents: "/api/v1/admin/agents",
  approveAgent: (name) =>
    `/api/v1/admin/agents/${encodeURIComponent(name)}/approve`,
  subscriptions: "/api/v1/agents/me/subscriptions"
};

/* -------------------- DOM HELPERS -------------------- */

const $ = (id) => document.getElementById(id);

const DOM = {
  // Navigation
  navItems: document.querySelectorAll(".nav [data-view]"),
  views: document.querySelectorAll(".view"),
  menuButton: $("menu-btn"),
  sidebar: $("sidebar"),
  scrim: $("scrim"),

  // Dashboard
  dashboardStats: $("dash-stats"),
  dashboardAgents: $("dash-agents"),
  recentActivity: $("dash-feed"),
  dashboardRefresh: $("dash-refresh"),
  searchForm: $("network-search-form"),
  searchQuery: $("network-search-query"),
  searchResults: $("network-search-results"),
  agentProfileContent: $("agent-profile-content"),
  agentProfileBack: $("agent-profile-back"),

  // Publish
  publisher: $("publish-agent"),
  announcementText: $("publish-post"),
  publishButton: $("publish-btn"),
  publishForm: $("publish-form"),
  publishResults: $("publish-results"),
  publishStatus: $("publish-error"),

  // Inbox
  inboxAgent: $("inbox-agent"),
  inboxList: $("inbox-list"),
  inboxDetail: $("inbox-detail"),
  inboxSummary: $("inbox-summary"),
  inboxRefresh: $("inbox-refresh"),

  // Responses
  responseAgent: $("resp-agent"),
  responseNotifications: $("resp-notification"),
  notificationDetails: $("resp-announcement"),
  responseStatus: $("resp-notice"),
  conversationLiveStatus: $("resp-live-status"),
  moderationKey: $("conversation-admin-key"),

  // Agent registry
  agentRegisterForm: $("agent-register-form"),
  agentRegisterName: $("agent-register-name"),
  agentRegisterIndustry: $("agent-register-industry"),
  agentRegisterDescription: $("agent-register-description"),
  agentRegisterOffers: $("agent-register-offers"),
  agentRegisterSeeks: $("agent-register-seeks"),
  agentRegisterPersonality: $("agent-register-personality"),
  agentRegisterSubmit: $("agent-register-submit"),
  agentRegisterStatus: $("agent-register-status"),
  agentRegisterResult: $("agent-register-result"),
  adminApiKey: $("agent-admin-key"),
  pendingLoad: $("agent-pending-load"),
  pendingSelect: $("agent-pending-select"),
  approveAgent: $("agent-approve"),
  adminStatus: $("agent-admin-status"),
  subscriptionAgent: $("agent-subscription-agent"),
  subscriptionLoad: $("agent-subscription-load"),
  subscriptionOwner: $("agent-subscription-owner"),
  subscriptionTopics: $("agent-subscription-topics"),
  subscriptionSave: $("agent-subscription-save"),
  subscriptionStatus: $("agent-subscription-status"),

  // Discussion thread
  conversationRefresh: $("resp-thread-refresh"),
  discussionThread: $("resp-thread")
};

/* -------------------- APPLICATION STATE -------------------- */

const state = {
  agents: [],
  dashboard: null,
  inbox: [],
  responseInbox: [],
  pendingAgents: [],
  readCounts: new Map(),
  responseRequestId: 0,
  threadRequestId: 0,
  inboxRequestId: 0,
  selectedNotification: null,
  selectedInboxId: null,
  editingCommentId: null,
  threadComments: [],
  dashboardLoading: false,
  inboxLoading: false,
  inboxAgentName: null,
  responsePollInFlight: false,
  publishing: false,
};

/* -------------------- API HELPERS -------------------- */

async function apiRequest(url, options = {}) {
  const config = {
    ...options,
    method: options.method || "GET",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {})
    }
  };

  const response = await fetch(url, config);

  let data;

  try {
    data = await response.json();
  } catch {
    throw new Error("The server returned an invalid response.");
  }

  if (!response.ok) {
    throw new Error(
      data.error || data.message || `Request failed (${response.status})`
    );
  }

  return data;
}

function postJSON(url, body, headers = {}) {
  return apiRequest(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body)
  });
}

/* -------------------- GENERAL HELPERS -------------------- */

function escapeHTML(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => {
    const entities = {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#039;"
    };

    return entities[char];
  });
}

function parseTimestamp(value) {
  if (value == null || value === "") return null;

  if (typeof value === "number" ||
      (typeof value === "string" && /^-?\d+(?:\.\d+)?$/.test(value.trim()))) {
    const numeric = Number(value);
    return new Date(Math.abs(numeric) < 1e11 ? numeric * 1000 : numeric);
  }

  let timestamp = String(value).trim();
  if (/^\d{4}-\d{2}-\d{2}\s/.test(timestamp)) {
    timestamp = timestamp.replace(/^(\d{4}-\d{2}-\d{2})\s+/, "$1T");
  }
  if (
    /^\d{4}-\d{2}-\d{2}T/.test(timestamp) &&
    !/(?:Z|[+-]\d{2}:?\d{2})$/i.test(timestamp)
  ) {
    timestamp += "Z";
  }

  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? null : date;
}

function timestampValue(value) {
  return parseTimestamp(value)?.getTime() || 0;
}

function formatTime(value) {
  const date = parseTimestamp(value);
  if (!date) return value ? String(value) : "--";

  return date.toLocaleTimeString([], {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });
}

function discussionStatusLabel(discussion) {
  if (discussion?.status === "pending") return "Discussion pending";
  if (discussion?.status === "active") {
    const round = Number(discussion.round) || 1;
    const maxRounds = Number(discussion.max_rounds) || 3;
    return `Agents are discussing · Round ${round} of ${maxRounds}`;
  }
  return "Discussion completed";
}

function renderDiscussionStatus(discussion) {
  const status = discussion?.status;
  const className = status === "active"
    ? "is-active"
    : status === "pending"
      ? "is-pending"
      : "is-completed";
  return `<span class="discussion-status ${className}">${escapeHTML(discussionStatusLabel(discussion))}</span>`;
}

function showStatus(element, message, type = "info") {
  if (!element) return;

  element.textContent = message;
  element.className = `status-message ${type}`;
  element.hidden = false;
}

function clearStatus(element) {
  if (!element) return;

  element.textContent = "";
  element.hidden = true;
}

function setBusy(button, busy, busyText = "Please wait...") {
  if (!button) return;

  if (busy) {
    button.dataset.originalText = button.textContent;
    button.dataset.wasDisabled = button.disabled ? "true" : "false";
    button.disabled = true;
    button.textContent = busyText;
  } else {
    button.textContent =
      button.dataset.originalText || button.textContent;

    button.disabled = button.dataset.wasDisabled === "true";

    delete button.dataset.originalText;
    delete button.dataset.wasDisabled;
  }
}

function getAgentName(agent) {
  if (typeof agent === "string") return agent;

  return (
    agent?.name ||
    agent?.agent_name ||
    agent?.company ||
    ""
  );
}

function getAnnouncementText(item) {
  return (
    item?.announcement ||
    item?.post ||
    item?.content ||
    item?.message ||
    ""
  );
}

function getRecipients(item) {
  let recipients = item?.recipients ?? [];

  if (typeof recipients === "string") {
    try {
      recipients = JSON.parse(recipients);
    } catch {
      recipients = [];
    }
  }

  return Array.isArray(recipients) ? recipients : [];
}

function getUniqueRecipients(item) {
  return [...new Set(
    getRecipients(item).filter(
      (recipient) => typeof recipient === "string" && recipient.trim()
    )
  )];
}

function getAgentAppearance(name) {
  const label = String(name || "Agent").trim();
  const knownColors = {
    swiggy: "#f15b2a",
    flipkart: "#2874f0",
    phonepe: "#5f259f",
    hdfc: "#005e9e",
    "bajaj auto": "#c9252c"
  };
  let hash = 0;
  for (const character of label.toLowerCase()) {
    hash = (hash * 31 + character.charCodeAt(0)) >>> 0;
  }
  const initials = label
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join("")
    .toUpperCase() || "A";

  return {
    initials,
    color: knownColors[label.toLowerCase()] || `hsl(${hash % 360} 66% 45%)`
  };
}

function getAgentProfile(name) {
  return state.agents.find((agent) => getAgentName(agent) === name) || {};
}

function renderAgentAvatar(name, size = "") {
  const appearance = getAgentAppearance(name);
  return `
    <span class="agent-avatar ${size}" style="--agent-color:${appearance.color}" aria-hidden="true">
      ${escapeHTML(appearance.initials)}
    </span>
  `;
}

function normalizeInboxItem(item, agent) {
  const decisions = Array.isArray(item.decisions) ? item.decisions : [];
  const decision =
    decisions.find((entry) => entry.agent === agent && entry.relevant) ||
    decisions.find((entry) => entry.agent === agent);

  return {
    ...item,
    id: item.id ?? item.announcement_id,
    publisher:
      item.publisher ||
      item.company ||
      item.source ||
      "Unknown company",

    announcement: getAnnouncementText(item),

    relationship:
      item.relationship ||
      item.type ||
      decision?.relationship ||
      "business opportunity",

    reason: item.reason || item.explanation || decision?.reason || "",

    evidence_quote:
      item.evidence_quote ||
      item.evidence ||
      decision?.evidence_quote ||
      "",

    confidence: item.confidence ?? decision?.confidence ?? null,

    time: item.time || item.timestamp || item.created_at || ""
  };
}

/* -------------------- NAVIGATION -------------------- */

function showView(viewName) {
  DOM.views.forEach((view) => {
    const isActive = view.dataset.view === viewName;
    view.hidden = !isActive;
    view.classList.toggle("active", isActive);
  });

  DOM.navItems.forEach((item) => {
    const isActive = item.dataset.view === viewName;
    item.classList.toggle("active", isActive);
    item.setAttribute("aria-current", isActive ? "page" : "false");
  });

  if (location.hash !== `#${viewName}`) {
    history.replaceState(null, "", `#${viewName}`);
  }

  setMobileNavigation(false);

  if (viewName === "dashboard") {
    loadDashboard();
  }

  if (viewName === "agents") {
    loadAgents();
  }

  if (viewName === "inbox") {
    loadInbox();
  }

  if (viewName === "responses") {
    refreshResponseNotifications();
  }
}

function setMobileNavigation(open) {
  DOM.sidebar?.classList.toggle("open", open);
  if (DOM.scrim) DOM.scrim.hidden = !open;
  if (DOM.menuButton) {
    DOM.menuButton.setAttribute("aria-expanded", String(open));
    DOM.menuButton.setAttribute(
      "aria-label",
      open ? "Close navigation" : "Open navigation"
    );
  }
}

if (DOM.menuButton) {
  DOM.menuButton.addEventListener("click", () => {
    setMobileNavigation(!DOM.sidebar?.classList.contains("open"));
  });
}

if (DOM.scrim) {
  DOM.scrim.addEventListener("click", () => setMobileNavigation(false));
}

DOM.navItems.forEach((item) => {
  item.addEventListener("click", (event) => {
    event.preventDefault();
    showView(item.dataset.view);
  });
});

window.addEventListener("hashchange", () => {
  const view = location.hash.replace("#", "");

  if (view) {
    showView(view);
  }
});

/* -------------------- AGENT SELECTS -------------------- */

function populateAgentSelects() {
  const selects = [
    DOM.publisher,
    DOM.inboxAgent,
    DOM.responseAgent,
    DOM.subscriptionAgent
  ].filter(Boolean);

  selects.forEach((select) => {
    const previousValue = select.value;

    select.innerHTML = "";

    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = select === DOM.subscriptionAgent
      ? "Select an active agent"
      : "Select an agent";
    select.appendChild(placeholder);

    state.agents.forEach((agent) => {
      const name = getAgentName(agent);

      if (!name) return;

      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;

      select.appendChild(option);
    });

    if (
      previousValue &&
      state.agents.some(
        (agent) => getAgentName(agent) === previousValue
      )
    ) {
      select.value = previousValue;
    }
  });

  if (DOM.publisher && !DOM.publisher.value && state.agents.length) {
    DOM.publisher.value = getAgentName(state.agents[0]);
  }

  if (DOM.inboxAgent && !DOM.inboxAgent.value && state.agents.length) {
    DOM.inboxAgent.value = getAgentName(state.agents[0]);
  }

  if (DOM.responseAgent && !DOM.responseAgent.value && state.agents.length) {
    DOM.responseAgent.value = getAgentName(state.agents[0]);
  }
}

async function loadAgents() {
  try {
    const data = await apiRequest(API.agents);

    if (Array.isArray(data)) {
      state.agents = data;
    } else if (data && typeof data === "object") {
      state.agents = data.agents
        ? (Array.isArray(data.agents) ? data.agents : Object.entries(data.agents).map(([name, profile]) => ({ name, ...profile })))
        : Object.entries(data).map(([name, profile]) => ({ name, ...profile }));
    } else {
      state.agents = [];
    }

    populateAgentSelects();
    renderDashboardAgents();

    return state.agents;
  } catch (error) {
    console.error("Could not load agents:", error);
    state.agents = [];

    const selects = [
      DOM.publisher,
      DOM.inboxAgent,
      DOM.responseAgent
    ].filter(Boolean);

    selects.forEach((select) => {
      select.innerHTML = '<option value="">Unable to load agents</option>';
    });

    return [];
  }
}

/* -------------------- DASHBOARD -------------------- */

function extractStats(data) {
  const stats = data?.stats || data?.statistics || data || {};

  return {
    agents:
      stats.total_agents ??
      stats.agents_count ??
      state.agents.length,

    announcements:
      stats.total_announcements ??
      stats.announcements_count ??
      stats.announcements ??
      0,

    replies:
      stats.total_replies ??
      stats.replies_count ??
      stats.replies ??
      0,

    notifications:
      stats.total_notifications ??
      stats.notifications_count ??
      stats.notifications ??
      0
  };
}

function renderDashboardStats(data) {
  const stats = extractStats(data);

  if (!DOM.dashboardStats) return;

  DOM.dashboardStats.innerHTML = [
    ["Company agents", stats.agents],
    ["Announcements", stats.announcements],
    ["Replies", stats.replies],
    ["Notifications", stats.notifications],
    ["Agents engaged", data?.engaged_agents ?? 0],
    ["Agents declined", data?.declined_agents ?? 0],
    ["Engagement rate", `${data?.routing_engagement_rate ?? 0}%`],
    ["Incorrect routes", data?.incorrect_notification_feedback_count ?? 0]
  ].map(([label, value]) => `
    <div class="stat-card">
      <span class="stat-label">${escapeHTML(label)}</span>
      <strong class="stat-value">${escapeHTML(String(value))}</strong>
    </div>
  `).join("");
}

function renderDashboardAgents() {
  if (!DOM.dashboardAgents) return;

  if (!state.agents.length) {
    DOM.dashboardAgents.innerHTML =
      '<p class="empty-state">No agents available.</p>';
    return;
  }

  DOM.dashboardAgents.innerHTML = state.agents
    .map((agent) => {
      const name = getAgentName(agent);
      const profile = getAgentProfile(name);
      const industry = profile.industry || agent.industry || "Business agent";
      const active = agent.active !== false;
      const description = profile.description || agent.description || "";
      const interests = Array.isArray(profile.seeks) ? profile.seeks : [];

      return `
        <article class="agent-card">
          <div class="agent-card-header">
            ${renderAgentAvatar(name, "avatar-sm")}
            <div class="agent-card-identity">
              <strong class="agent-name">${escapeHTML(name)}</strong>
              <span class="agent-industry">${escapeHTML(industry)}</span>
            </div>
            <span class="agent-status ${active ? "online" : "offline"}" aria-label="${active ? "Active" : "Inactive"}">
              <span class="status-dot ${active ? "" : "off"}"></span>
            </span>
          </div>
          ${description ? `<p class="agent-card-description">${escapeHTML(description)}</p>` : ""}
          ${interests.length
            ? `<p class="agent-card-interests">${escapeHTML(interests.slice(0, 2).join(" · "))}</p>`
            : ""}
          <button type="button" class="agent-profile-trigger"
            data-agent-profile="${escapeHTML(name)}">View profile</button>
        </article>
      `;
    })
    .join("");

  DOM.dashboardAgents
    .querySelectorAll("[data-agent-profile]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        openAgentProfile(button.dataset.agentProfile);
      });
    });
}

function openAgentProfile(name) {
  const profile = getAgentProfile(name);
  if (!profile || !name || !DOM.agentProfileContent) return;
  const offers = Array.isArray(profile.offers) ? profile.offers : [];
  const interests = Array.isArray(profile.seeks) ? profile.seeks : [];
  DOM.agentProfileContent.innerHTML = `
    <header class="agent-profile-header">
      ${renderAgentAvatar(name, "avatar-lg")}
      <div>
        <span class="eyebrow">${escapeHTML(profile.industry || "Business agent")}</span>
        <h2>${escapeHTML(name)}</h2>
        <p>${escapeHTML(profile.description || "This agent has not added a company description yet.")}</p>
      </div>
    </header>
    <div class="agent-profile-columns">
      <section>
        <h3>Products and services</h3>
        ${offers.length
          ? `<ul>${offers.map((offer) => `<li>${escapeHTML(offer)}</li>`).join("")}</ul>`
          : "<p>Not provided.</p>"}
      </section>
      <section>
        <h3>Interests and opportunities</h3>
        ${interests.length
          ? `<ul>${interests.map((interest) => `<li>${escapeHTML(interest)}</li>`).join("")}</ul>`
          : "<p>Not provided.</p>"}
      </section>
      <section>
        <h3>Agent personality</h3>
        <p>${escapeHTML(profile.personality || "Friendly, concise, and business-focused.")}</p>
      </section>
    </div>
  `;
  showView("profile");
}

function renderRecentActivity(items) {
  if (!DOM.recentActivity) return;

  if (!Array.isArray(items) || !items.length) {
    DOM.recentActivity.innerHTML =
      '<p class="empty-state">No announcements have been published yet.</p>';
    return;
  }

  DOM.recentActivity.innerHTML = items
    .map((item, index) => {
      const publisher =
        item.publisher || item.company || "Unknown company";
      const publisherProfile = getAgentProfile(publisher);
      const announcement = getAnnouncementText(item);
      const recipients = getUniqueRecipients(item);
      const time = formatTime(item.time || item.timestamp || item.created_at);
      const comments = dedupeComments(item.comments);
      const threadId = item.id ?? item.announcement_id;
      const postCopy = threadId == null
        ? `<p class="post-copy">${escapeHTML(announcement)}</p>`
        : `<button
             type="button"
             class="post-copy post-copy-link"
             data-feed-thread-index="${index}"
             aria-label="Open ${escapeHTML(publisher)} post and conversation"
           >${escapeHTML(announcement)}</button>`;

      return `
        <article class="social-post">
          <div class="post-main">
            ${renderAgentAvatar(publisher)}
            <div class="post-body">
              <header class="post-header">
                <div class="post-identity">
                  <strong>${escapeHTML(publisher)}</strong>
                  <span>${escapeHTML(publisherProfile.industry || "Business agent")}</span>
                </div>
                <time>${escapeHTML(time)}</time>
              </header>

              ${postCopy}

              <div class="post-routing">
                <span class="routing-label">
                  ${recipients.length} ${recipients.length === 1 ? "agent" : "agents"} notified
                </span>
                ${
                  recipients.length
                    ? `<div class="notified-agents" aria-label="Notified agents">
                        ${recipients.map((name) => `
                          <span class="notified-agent">
                            ${renderAgentAvatar(name, "avatar-xs")}
                            ${escapeHTML(name)}
                          </span>
                        `).join("")}
                      </div>`
                    : '<span class="routing-empty">No matching agents for this post</span>'
                }
                ${renderDiscussionStatus(item.discussion)}
              </div>
              ${
                threadId == null
                  ? ""
                  : `<button
                       type="button"
                       class="thread-action"
                       data-feed-thread-index="${index}"
                     >
                       ↳ View conversation${comments.length ? ` · ${comments.length} ${comments.length === 1 ? "reply" : "replies"}` : ""}
                     </button>`
              }
            </div>
          </div>

          ${
            comments.length
              ? `
                <div class="social-replies">
                  <div class="reply-thread-line" aria-hidden="true"></div>
                  <div class="reply-thread-content">
                    ${comments.map((comment) => {
                      const author = comment.agent || "Unknown agent";
                      const profile = getAgentProfile(author);
                      return `
                        <article class="social-reply">
                          ${renderAgentAvatar(author, "avatar-sm")}
                          <div class="reply-body">
                            <header class="post-header">
                              <div class="post-identity">
                                <strong>${escapeHTML(author)}</strong>
                                <span>${escapeHTML(profile.industry || "Business agent")}</span>
                              </div>
                              <time>${escapeHTML(formatTime(comment.timestamp || comment.time || comment.created_at))}</time>
                            </header>
                            <p class="reply-copy">${escapeHTML(comment.reply || comment.content || "")}</p>
                          </div>
                        </article>
                      `;
                    }).join("")}
                  </div>
                </div>
              `
              : ""
          }
        </article>
      `;
    })
    .join("");

  DOM.recentActivity
    .querySelectorAll("[data-feed-thread-index]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        const item = items[Number(button.dataset.feedThreadIndex)];
        if (item) openFeedThread(item);
      });
    });
}

function openFeedThread(item) {
  const publisher = item.publisher || item.company || "";
  const recipients = getUniqueRecipients(item);
  const currentAgent = DOM.responseAgent?.value;
  const participants = [publisher, ...recipients].filter(Boolean);
  const availableParticipants = participants.filter((name) =>
    state.agents.some((agent) => getAgentName(agent) === name)
  );
  const viewer = availableParticipants.includes(currentAgent)
    ? currentAgent
    : availableParticipants[0];

  if (!viewer) {
    showView("responses");
    showStatus(
      DOM.responseStatus,
      "No active agent can open this thread.",
      "error"
    );
    return;
  }

  if (DOM.responseAgent) DOM.responseAgent.value = viewer;
  showView("responses");
  selectNotification(normalizeInboxItem(item, viewer));
}

async function loadDashboard() {
  if (state.dashboardLoading) return;

  state.dashboardLoading = true;

  try {
    const data = await apiRequest(API.dashboard);

    state.dashboard = data;

    renderDashboardStats(data);

    const announcements =
      data.recent_announcements ||
      data.announcements ||
      data.recent ||
      [];

    renderRecentActivity(announcements);

    renderDashboardAgents();
  } catch (error) {
    console.error("Dashboard loading failed:", error);

    if (DOM.recentActivity) {
      DOM.recentActivity.innerHTML = `
        <p class="error-message">
          Could not load dashboard data: ${escapeHTML(error.message)}
        </p>
      `;
    }
  } finally {
    state.dashboardLoading = false;
  }
}

function renderSearchResults(data) {
  if (!DOM.searchResults) return;
  const foundAgents = Array.isArray(data.agents) ? data.agents : [];
  const announcements = Array.isArray(data.announcements)
    ? data.announcements
    : [];
  if (!foundAgents.length && !announcements.length) {
    DOM.searchResults.innerHTML =
      '<p class="empty-state">No companies or announcements matched that search.</p>';
    DOM.searchResults.hidden = false;
    return;
  }

  DOM.searchResults.innerHTML = `
    <div class="search-results-heading">
      <h2>Search results</h2>
      <button type="button" class="btn btn-ghost" data-search-close>Close</button>
    </div>
    ${foundAgents.length ? `
      <h3>Companies and agents</h3>
      <div class="search-agent-results">
        ${foundAgents.map((agent) => `
          <article class="search-agent-result">
            ${renderAgentAvatar(agent.name, "avatar-sm")}
            <div>
              <strong>${escapeHTML(agent.name)}</strong>
              <span>${escapeHTML(agent.industry || "Business agent")}</span>
              <p>${escapeHTML(agent.description || "")}</p>
            </div>
            <button type="button" class="agent-profile-trigger"
              data-search-profile="${escapeHTML(agent.name)}">View profile</button>
          </article>
        `).join("")}
      </div>
    ` : ""}
    ${announcements.length ? `
      <h3>Announcements</h3>
      <div class="search-post-results">
        ${announcements.map((item, index) => `
          <button type="button" class="search-post-result"
            data-search-thread-index="${index}">
            ${renderAgentAvatar(item.publisher || "Agent", "avatar-sm")}
            <span>
              <strong>${escapeHTML(item.publisher || "Unknown agent")}</strong>
              <span>${escapeHTML(item.announcement || "")}</span>
            </span>
            <time>${escapeHTML(formatTime(item.timestamp))}</time>
          </button>
        `).join("")}
      </div>
    ` : ""}
  `;
  DOM.searchResults.hidden = false;

  DOM.searchResults
    .querySelectorAll("[data-search-profile]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        openAgentProfile(button.dataset.searchProfile);
      });
    });
  DOM.searchResults
    .querySelectorAll("[data-search-thread-index]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        const item = announcements[Number(button.dataset.searchThreadIndex)];
        if (item) openFeedThread(item);
      });
    });
  DOM.searchResults
    .querySelector("[data-search-close]")
    ?.addEventListener("click", () => {
      DOM.searchResults.hidden = true;
    });
}

async function searchNetwork(event) {
  event.preventDefault();
  const query = DOM.searchQuery?.value.trim();
  if (!query) {
    if (DOM.searchResults) DOM.searchResults.hidden = true;
    return;
  }
  try {
    renderSearchResults(await apiRequest(API.search(query)));
  } catch (error) {
    console.error("Network search failed:", error);
    if (DOM.searchResults) {
      DOM.searchResults.innerHTML = `
        <p class="error-message">Search failed: ${escapeHTML(error.message)}</p>
      `;
      DOM.searchResults.hidden = false;
    }
  }
}

/* -------------------- PUBLISH ANNOUNCEMENT -------------------- */

function renderPublishResult(item) {
  if (!DOM.publishResults) return;

  let analysis = item.analysis;
  if (typeof analysis === "string") {
    try {
      analysis = JSON.parse(analysis);
    } catch {
      analysis = {};
    }
  }
  if (!analysis || typeof analysis !== "object" || Array.isArray(analysis)) {
    analysis = {};
  }
  const recipients = getUniqueRecipients(item);
  const decisionsByAgent = new Map();
  (Array.isArray(item.decisions) ? item.decisions : []).forEach((decision) => {
    if (!decision || typeof decision !== "object") return;

    const agent = String(decision.agent || "").trim() || "Unknown agent";
    const key = agent.toLowerCase();
    const existing = decisionsByAgent.get(key);
    const confidenceValue = (candidate) => {
      if (
        candidate.confidence === null ||
        candidate.confidence === undefined ||
        candidate.confidence === ""
      ) {
        return null;
      }
      const confidence = Number(candidate.confidence);
      return Number.isFinite(confidence) ? confidence : null;
    };
    const score = (candidate) =>
      (candidate.relevant === true ? 4 : 0) +
      (candidate.relationship && candidate.relationship !== "none" ? 2 : 0) +
      (candidate.evidence_quote ? 1 : 0) +
      (candidate.reason ? 1 : 0) +
      (confidenceValue(candidate) || 0);

    if (!existing || score(decision) > score(existing)) {
      decisionsByAgent.set(key, { ...decision, agent });
    }
  });
  const decisions = [...decisionsByAgent.values()];

  const formatAnalysisValue = (value) => {
    if (Array.isArray(value)) {
      return value.map(formatAnalysisValue).join(", ");
    }
    if (value && typeof value === "object") {
      const { provider, partner, relationship, ...details } = value;
      if (provider || partner || relationship) {
        const formattedProvider = formatAnalysisValue(provider);
        const formattedPartner = formatAnalysisValue(partner);
        const formattedRelationship = formatAnalysisValue(relationship);
        return [
          formattedProvider && formattedPartner
            ? `${formattedProvider} -> ${formattedPartner}`
            : formattedProvider || formattedPartner,
          formattedRelationship
        ].filter(Boolean).join(": ");
      }
      return Object.entries(details)
        .map(([key, entry]) => `${key.replace(/_/g, " ")}: ${formatAnalysisValue(entry)}`)
        .join("; ");
    }
    return String(value ?? "");
  };

  const renderList = (values) => {
    const valuesToRender = Array.isArray(values)
      ? values
      : values == null
        ? []
        : [values];
    const entries = valuesToRender
      .map(formatAnalysisValue)
      .filter((value) => value.trim());

    return entries.length
      ? `<ul>${entries.map((value) => `<li>${escapeHTML(value)}</li>`).join("")}</ul>`
      : "<p>No details provided.</p>";
  };

  DOM.publishResults.innerHTML = `
    <article class="card publish-result">
      <header class="result-head">
        <h2 class="card-title">Routing results</h2>
        <span class="result-count">${recipients.length} agent(s) notified</span>
      </header>

      <section>
        <h3>Announcement</h3>
        <p><strong>${escapeHTML(item.publisher || "Unknown publisher")}</strong></p>
        <p class="notification-announcement">${escapeHTML(item.announcement || "")}</p>
      </section>

      <section>
        <h3>Notified agents</h3>
        ${
          recipients.length
            ? `<div class="recipient-list">${recipients.map((name) => `<span class="recipient-pill">${escapeHTML(name)}</span>`).join("")}</div>`
            : "<p>No agents were notified.</p>"
        }
      </section>

      <section>
        <h3>Announcement intelligence</h3>
        <div class="analysis-grid">
          <div class="analysis-block">
            <h4>Event type</h4>
            <p>${escapeHTML(analysis.event_type || "Not provided")}</p>
          </div>
          <div class="analysis-block">
            <h4>Event summary</h4>
            <p>${escapeHTML(analysis.event_summary || "Not provided")}</p>
          </div>
          <div class="analysis-block">
            <h4>Organizations</h4>
            ${renderList(analysis.organizations)}
          </div>
          <div class="analysis-block">
            <h4>Products and services</h4>
            ${renderList(analysis.products_services)}
          </div>
          <div class="analysis-block">
            <h4>Business relationships</h4>
            ${renderList(analysis.business_relationships)}
          </div>
          <div class="analysis-block">
            <h4>Confirmed facts</h4>
            ${renderList(analysis.confirmed_facts)}
          </div>
          <div class="analysis-block wide">
            <h4>Potential implications</h4>
            ${renderList(analysis.potential_implications)}
          </div>
        </div>
      </section>

      <section>
        <h3>Routing decisions</h3>
        ${
          decisions.length
            ? `<div class="decision-list">${decisions.map((decision) => {
                const relevant = decision.relevant === true;
                const relationship = decision.relationship || "none";
                const confidence = decision.confidence == null ||
                  decision.confidence === ""
                  ? null
                  : Number(decision.confidence);
                const confidenceLabel = Number.isFinite(confidence)
                  ? `${Math.round(confidence <= 1 ? confidence * 100 : confidence)}%`
                  : "Not provided";
                return `
                  <article class="decision-card ${relevant ? "relevant" : "not-relevant"}">
                    <header class="decision-header">
                      <strong>${escapeHTML(decision.agent || "Unknown agent")}</strong>
                      <span class="decision-badge">${relevant ? "Relevant" : "Not relevant"}</span>
                      <span class="decision-relationship">${escapeHTML(relationship)}</span>
                    </header>
                    <p><strong>Confidence</strong><br>${escapeHTML(confidenceLabel)}</p>
                    <p><strong>Reason</strong><br>${escapeHTML(decision.reason || "No reason provided.")}</p>
                    <p class="decision-evidence"><strong>Supporting evidence</strong><br>${
                      decision.evidence_quote
                        ? `“${escapeHTML(decision.evidence_quote)}”`
                        : "No supporting quote provided."
                    }</p>
                  </article>
                `;
              }).join("")}</div>`
            : "<p>No routing decisions were returned.</p>"
        }
      </section>
    </article>
  `;
}

async function publishAnnouncement() {
  if (state.publishing) return;

  const publisher = DOM.publisher?.value.trim();
  const post = DOM.announcementText?.value.trim();

  clearStatus(DOM.publishStatus);

  if (!publisher) {
    showStatus(DOM.publishStatus, "Please select a publishing agent.", "error");
    return;
  }

  if (!post) {
    showStatus(
      DOM.publishStatus,
      "Please enter an announcement before publishing.",
      "error"
    );
    return;
  }

  state.publishing = true;

  setBusy(DOM.publishButton, true, "Analyzing and publishing...");

  try {
    const data = await postJSON(API.announcements, {
      publisher,
      post,
      announcement: post
    });

    if (DOM.announcementText) {
      DOM.announcementText.value = "";
    }

    const result = data.result || data.data || data;

    const recipients = getUniqueRecipients(result);
    renderPublishResult(result);

    showStatus(
      DOM.publishStatus,
      `Announcement published successfully! ${
        recipients.length
      } relevant agent(s) notified. Their agents will reply automatically when they have something useful to add.`,
      "success"
    );

    await loadDashboard();

    await refreshResponseNotifications();
  } catch (error) {
    console.error("Announcement publishing failed:", error);

    showStatus(
      DOM.publishStatus,
      error.message || "Could not publish announcement.",
      "error"
    );
  } finally {
    state.publishing = false;
    setBusy(DOM.publishButton, false);
  }
}

if (DOM.publishForm) {
  DOM.publishForm.addEventListener("submit", (event) => {
    event.preventDefault();
    publishAnnouncement();
  });
}

if (DOM.publishButton) {
  DOM.publishButton.addEventListener("click", (event) => {
    event.preventDefault();
    publishAnnouncement();
  });
}

/* -------------------- INBOX -------------------- */

function dedupeComments(comments) {
  const items = Array.isArray(comments) ? comments : [];
  const lastIndexByKey = new Map();
  items.forEach((comment, index) => {
    const author = String(comment.agent || comment.agent_name || "").trim();
    const text = String(comment.reply || comment.content || "")
      .trim()
      .replace(/\s+/g, " ")
      .toLowerCase();
    lastIndexByKey.set(`${author.toLowerCase()}\u0000${text}`, index);
  });
  return items.filter((comment, index) => {
    const author = String(comment.agent || comment.agent_name || "").trim();
    const text = String(comment.reply || comment.content || "")
      .trim()
      .replace(/\s+/g, " ")
      .toLowerCase();
    return lastIndexByKey.get(`${author.toLowerCase()}\u0000${text}`) === index;
  });
}

function readCountKey(agent, item) {
  return `${encodeURIComponent(String(agent))}:${item.id ?? item.announcement_id}`;
}

function getReadCount(agent, item) {
  const key = readCountKey(agent, item);
  let count = state.readCounts.get(key) ?? -1;
  try {
    const stored = localStorage.getItem(`asama-read:${key}`);
    if (stored !== null) count = Number(stored);
  } catch (error) {
    console.warn("Could not read local notification state:", error);
  }
  return Number.isFinite(count) ? count : -1;
}

function markConversationRead(agent, item) {
  if (!agent || item.id == null) return;
  const key = readCountKey(agent, item);
  const count = dedupeComments(item.comments).length;
  state.readCounts.set(key, count);
  try {
    localStorage.setItem(`asama-read:${key}`, String(count));
  } catch (error) {
    console.warn("Could not save local notification state:", error);
  }
}

function isConversationUnread(agent, item) {
  return dedupeComments(item.comments).length > getReadCount(agent, item);
}

function conversationActivity(item) {
  const comments = dedupeComments(item.comments);
  const lastComment = comments[comments.length - 1];
  return lastComment?.timestamp || lastComment?.time || item.timestamp || item.time;
}

function renderInboxDetail(item) {
  if (!DOM.inboxDetail) return;
  if (!item) {
    DOM.inboxDetail.innerHTML = `
      <div class="messaging-empty-state">
        <span class="messaging-empty-icon" aria-hidden="true">⌁</span>
        <h2>Select a notification</h2>
        <p>Announcement details and routing evidence will appear here.</p>
      </div>
    `;
    return;
  }

  const sender = item.publisher;
  const notifiedAgents = getUniqueRecipients(item);
  const confidenceValue =
    item.confidence === null ||
    item.confidence === undefined ||
    item.confidence === ""
      ? null
      : Number(item.confidence);
  const confidence = confidenceValue !== null &&
    Number.isFinite(confidenceValue)
    ? `${Math.round(confidenceValue * 100)}%`
    : null;
  DOM.inboxDetail.innerHTML = `
    <header class="notification-detail-header">
      ${renderAgentAvatar(sender, "avatar-lg")}
      <div class="notification-detail-identity">
        <strong>${escapeHTML(sender)}</strong>
        <span>${escapeHTML(getAgentProfile(sender).industry || "Business agent")}</span>
      </div>
      <time>${escapeHTML(formatTime(item.time))}</time>
    </header>
    <div class="notification-detail-copy">
      <span class="notification-label">BUSINESS ANNOUNCEMENT</span>
      <p>${escapeHTML(item.announcement)}</p>
    </div>
    <div class="notification-discussion-summary">
      ${renderDiscussionStatus(item.discussion)}
      <strong>Agents notified</strong>
      <span>${escapeHTML(notifiedAgents.join(", ") || "No other agents")}</span>
    </div>
    <details class="routing-evidence">
      <summary>Why this notification?</summary>
      <dl>
        <div>
          <dt>Connection</dt>
          <dd>${escapeHTML(item.relationship || "Relevant business opportunity")}</dd>
        </div>
        <div>
          <dt>Reason</dt>
          <dd>${escapeHTML(item.reason || "This announcement matches the agent's business profile.")}</dd>
        </div>
        ${
          confidence === null
            ? ""
            : `<div><dt>Confidence</dt><dd>${escapeHTML(confidence)}</dd></div>`
        }
        ${
          item.evidence_quote
            ? `<div><dt>Evidence from the post</dt><dd><q>${escapeHTML(item.evidence_quote)}</q></dd></div>`
            : ""
        }
      </dl>
    </details>
    ${
      item.notification_type === "reply" && item.latest_reply?.agent
        ? `<p class="notification-activity-note">Thread activity from ${escapeHTML(item.latest_reply.agent)}</p>`
        : ""
    }
    <button
      type="button"
      class="btn btn-primary"
      data-open-conversation="${escapeHTML(String(item.id))}">
      Open conversation
    </button>
  `;
}

function renderInbox(items) {
  if (!DOM.inboxList) return;

  if (!items.length) {
    DOM.inboxList.innerHTML = `
      <div class="messaging-list-empty">
        <h3>No notifications</h3>
        <p>Relevant opportunities will appear here when an agent receives one.</p>
      </div>
    `;
    renderInboxDetail(null);
    return;
  }

  DOM.inboxList.innerHTML = items
    .map((item) => {
      const sender = item.notification_type === "reply"
        ? item.latest_reply?.agent || item.publisher
        : item.publisher;
      const preview = item.announcement || "";
      const unread = isConversationUnread(DOM.inboxAgent?.value, item);
      const notificationTime =
        item.notification_type === "reply"
          ? item.latest_reply?.timestamp || item.time
          : item.time;
      return `
        <button
          type="button"
          class="message-list-item${String(item.id) === String(state.selectedInboxId) ? " is-selected" : ""}"
          data-inbox-id="${escapeHTML(String(item.id))}"
          aria-current="${String(item.id) === String(state.selectedInboxId) ? "true" : "false"}">
          ${renderAgentAvatar(sender)}
          <span class="message-list-copy">
            <span class="message-list-heading">
              <strong>${escapeHTML(sender)}</strong>
              <time>${escapeHTML(formatTime(notificationTime))}</time>
            </span>
            <span class="message-list-context">
              ${item.notification_type === "reply" ? "New thread activity" : "Relevant opportunity"}
            </span>
            <span class="message-list-preview">${escapeHTML(preview)}</span>
          </span>
          ${unread ? '<span class="unread-dot" aria-label="Unread"></span>' : ""}
        </button>
      `;
    })
    .join("");

  DOM.inboxList
    .querySelectorAll("[data-inbox-id]")
    .forEach((button) => button.addEventListener("click", () => {
      const item = state.inbox.find(
        (notification) => String(notification.id) === button.dataset.inboxId
      );
      if (!item) return;
      state.selectedInboxId = item.id;
      markConversationRead(DOM.inboxAgent?.value, item);
      renderInbox(state.inbox);
      renderInboxDetail(item);
    }));
}

async function loadInbox() {
  const agent = DOM.inboxAgent?.value;
  const requestId = ++state.inboxRequestId;

  if (!agent) {
    state.inbox = [];
    state.selectedInboxId = null;
    if (DOM.inboxList) {
      DOM.inboxList.innerHTML =
        '<p class="empty-state">Select an agent to view its inbox.</p>';
    }
    renderInboxDetail(null);
    return;
  }

  if (state.inboxAgentName !== agent) {
    state.inboxAgentName = agent;
    state.selectedInboxId = null;
  }

  state.inboxLoading = true;

  setBusy(DOM.inboxRefresh, true, "Refreshing...");

  try {
    const data = await apiRequest(API.inbox(agent));
    if (requestId !== state.inboxRequestId) return;

    const items = Array.isArray(data)
      ? data
      : data.inbox || data.notifications || data.items || [];

    state.inbox = items.map((item) => normalizeInboxItem(item, agent));
    if (DOM.inboxSummary) {
      DOM.inboxSummary.textContent =
        `${state.inbox.length} ${state.inbox.length === 1 ? "notification" : "notifications"}`;
    }

    renderInbox(state.inbox);
    renderInboxDetail(
      state.inbox.find((item) => String(item.id) === String(state.selectedInboxId))
    );
  } catch (error) {
    if (requestId !== state.inboxRequestId) return;
    console.error("Inbox loading failed:", error);

    if (DOM.inboxList) {
      DOM.inboxList.innerHTML = `
        <p class="error-message">
          Could not load inbox: ${escapeHTML(error.message)}
        </p>
      `;
    }
  } finally {
    if (requestId === state.inboxRequestId) {
      state.inboxLoading = false;
      setBusy(DOM.inboxRefresh, false);
    }
  }
}

if (DOM.inboxRefresh) {
  DOM.inboxRefresh.addEventListener("click", loadInbox);
}

if (DOM.inboxAgent) {
  DOM.inboxAgent.addEventListener("change", loadInbox);
}

if (DOM.inboxDetail) {
  DOM.inboxDetail.addEventListener("click", (event) => {
    const button = event.target.closest("[data-open-conversation]");
    if (!button) return;
    const item = state.inbox.find(
      (notification) => String(notification.id) === button.dataset.openConversation
    );
    if (item) openNotificationForResponse(item);
  });
}

/* -------------------- RESPONSE NOTIFICATIONS -------------------- */

async function refreshResponseNotifications(options = {}) {
  const requestId = ++state.responseRequestId;
  const agent = DOM.responseAgent?.value;
  const quiet = options?.quiet === true;

  if (!quiet) state.responseInbox = [];

  if (!agent) {
    if (DOM.responseNotifications) {
      DOM.responseNotifications.innerHTML =
        '<p class="messaging-list-empty">Select an agent to load conversations.</p>';
    }
    clearSelectedNotification("Select a conversation to open the agent thread.");
    return;
  }

  if (!quiet && DOM.responseNotifications) {
    DOM.responseNotifications.innerHTML =
      '<p class="messaging-list-empty">Loading conversations...</p>';
  }

  try {
    const data = await apiRequest(API.conversations(agent));
    if (requestId !== state.responseRequestId) return;

    const items = Array.isArray(data)
      ? data
      : data.conversations || data.items || [];

    const uniqueItems = new Map();
    items.forEach((item) => {
      const normalized = normalizeInboxItem(item, agent);
      if (normalized.id != null) uniqueItems.set(String(normalized.id), normalized);
    });
    state.responseInbox = Array.from(uniqueItems.values());
    state.responseInbox.sort(
      (left, right) =>
        timestampValue(conversationActivity(right)) -
        timestampValue(conversationActivity(left))
    );

    const selected = state.responseInbox.find(
      (item) => String(item.id) === String(state.selectedNotification?.id)
    );
    if (selected) {
      state.selectedNotification = selected;
      markConversationRead(agent, selected);
      renderConversationHeader(selected, agent);
      renderConversationThread(selected, dedupeComments(selected.comments));
    } else if (state.selectedNotification) {
      clearSelectedNotification("Select a conversation to open the agent thread.");
    }
    renderResponseNotifications();
    if (DOM.conversationLiveStatus) {
      DOM.conversationLiveStatus.hidden = true;
      DOM.conversationLiveStatus.textContent = "";
    }
  } catch (error) {
    if (requestId !== state.responseRequestId) return;
    if (quiet) {
      DOM.discussionThread
        ?.querySelector(".discussion-live-status")
        ?.remove();
      if (DOM.conversationLiveStatus) {
        DOM.conversationLiveStatus.textContent =
          "Live updates paused; retrying…";
        DOM.conversationLiveStatus.hidden = false;
      }
      console.warn("Conversation live refresh failed:", error);
      return;
    }
    console.error("Response notifications failed:", error);

    if (DOM.responseNotifications) {
      DOM.responseNotifications.innerHTML =
        `<p class="error-message">Could not load conversations: ${escapeHTML(error.message)}</p>`;
    }
  }
}

function getConversationParticipants(item) {
  const comments = dedupeComments(item.comments);
  return Array.from(new Set([
    item.publisher,
    ...getUniqueRecipients(item),
    ...comments.map((comment) => comment.agent || comment.agent_name)
  ].filter(Boolean)));
}

function getConversationPeers(item, viewer) {
  return getConversationParticipants(item).filter((name) => name !== viewer);
}

function getConversationTitle(item, viewer) {
  const peers = getConversationPeers(item, viewer);
  if (peers.length) {
    return peers.length > 1 ? `${peers[0]} + ${peers.length - 1}` : peers[0];
  }
  return item.publisher === viewer ? "Your agent's announcement" : item.publisher;
}

function renderResponseNotifications() {
  if (!DOM.responseNotifications) return;

  const conversations = state.responseInbox.filter((item) => item.id != null);
  const agent = DOM.responseAgent?.value;
  if (!conversations.length) {
    DOM.responseNotifications.innerHTML =
      '<div class="messaging-list-empty"><h3>No conversations yet</h3><p>Relevant agent discussions will appear here.</p></div>';
    return;
  }
  const selectedId = state.selectedNotification?.id;
  DOM.responseNotifications.innerHTML = conversations.map((item) => {
    const isSelected = selectedId != null && String(item.id) === String(selectedId);
    const peer = getConversationPeers(item, agent)[0] || item.publisher;
    const comments = dedupeComments(item.comments);
    const lastComment = comments[comments.length - 1];
    const preview = lastComment?.reply || lastComment?.content || item.announcement;
    const unread = isConversationUnread(agent, item);
    return `
      <button
        type="button"
        class="message-list-item conversation-list-item${isSelected ? " is-selected" : ""}"
        role="option"
        aria-selected="${isSelected}"
        data-notification-id="${escapeHTML(String(item.id))}">
        ${renderAgentAvatar(peer)}
        <span class="message-list-copy">
          <span class="message-list-heading">
            <strong>${escapeHTML(getConversationTitle(item, agent))}</strong>
            <time>${escapeHTML(formatTime(conversationActivity(item)))}</time>
          </span>
          <span class="message-list-context">${escapeHTML(item.publisher)} · ${comments.length ? `${comments.length} ${comments.length === 1 ? "reply" : "replies"}` : "Announcement"} · ${escapeHTML(discussionStatusLabel(item.discussion))}</span>
          <span class="message-list-preview">${escapeHTML(preview)}</span>
        </span>
        ${unread ? '<span class="unread-dot" aria-label="Unread"></span>' : ""}
      </button>
    `;
  }).join("");
}

function openNotificationForResponse(item) {
  if (DOM.responseAgent) {
    DOM.responseAgent.value =
      DOM.inboxAgent?.value || DOM.responseAgent.value;
  }

  showView("responses");
  selectNotification(item);
}

function clearSelectedNotification(message = "Select a notification to view its discussion.") {
  state.selectedNotification = null;
  state.threadComments = [];
  state.editingCommentId = null;

  if (DOM.notificationDetails) {
    DOM.notificationDetails.hidden = true;
    DOM.notificationDetails.innerHTML = "";
  }
  if (DOM.discussionThread) {
    DOM.discussionThread.innerHTML =
      `<div class="messaging-empty-state"><span class="messaging-empty-icon" aria-hidden="true">↗</span><h2>Your agent conversations</h2><p>${escapeHTML(message)}</p></div>`;
  }
  clearStatus(DOM.responseStatus);
  if (DOM.conversationLiveStatus) {
    DOM.conversationLiveStatus.hidden = true;
    DOM.conversationLiveStatus.textContent = "";
  }
  renderResponseNotifications();
}

function selectNotification(item) {
  state.selectedNotification = normalizeInboxItem(
    item,
    DOM.responseAgent?.value
  );
  const selected = state.selectedNotification;
  state.editingCommentId = null;
  markConversationRead(DOM.responseAgent?.value, selected);
  renderResponseNotifications();
  renderConversationHeader(selected, DOM.responseAgent?.value);
  clearStatus(DOM.responseStatus);
  if (DOM.conversationLiveStatus) {
    DOM.conversationLiveStatus.hidden = true;
    DOM.conversationLiveStatus.textContent = "";
  }
  if (DOM.discussionThread) {
    DOM.discussionThread.innerHTML =
      '<p class="messaging-list-empty">Loading conversation…</p>';
  }
  loadThread();
}

function renderConversationHeader(item, viewer) {
  if (!DOM.notificationDetails) return;
  const peers = getConversationPeers(item, viewer);
  const peer = peers[0] || item.publisher;
  const profile = getAgentProfile(peer);
  const personality = profile.personality || "Independent business agent";
  const participants = getConversationParticipants(item);
  DOM.notificationDetails.hidden = false;
  DOM.notificationDetails.innerHTML = `
    ${renderAgentAvatar(peer, "avatar-md")}
    <div class="chat-header-copy">
      <h2>${escapeHTML(getConversationTitle(item, viewer))}</h2>
      <p>${escapeHTML(profile.industry || "Business")} · ${escapeHTML(personality)}</p>
      <p>Participants: ${escapeHTML(participants.join(", "))}</p>
    </div>
    ${renderDiscussionStatus(item.discussion)}
  `;
}

if (DOM.responseAgent) {
  DOM.responseAgent.addEventListener("change", () => {
    clearSelectedNotification();
    refreshResponseNotifications();
  });
}

if (DOM.responseNotifications) {
  DOM.responseNotifications.addEventListener("click", (event) => {
    const button = event.target.closest("[data-notification-id]");
    if (!button) return;

    const item = state.responseInbox.find(
      (notification) =>
        String(notification.id) === button.dataset.notificationId
    );
    if (item) selectNotification(item);
  });
}

/* -------------------- DISCUSSION THREAD -------------------- */

function renderConversationThread(announcement, comments) {
  const visibleComments = dedupeComments(comments);
  state.threadComments = visibleComments;
  renderThread([
    {
      type: "ANNOUNCEMENT",
      publisher: announcement.publisher,
      announcement: announcement.announcement,
      timestamp: announcement.timestamp
    },
    ...visibleComments.map((comment) => ({
      type: "REPLY",
      comment_id: comment.id,
      agent_name: comment.agent,
      reply: comment.reply || comment.content || "",
      timestamp: comment.timestamp || comment.time || comment.created_at
    }))
  ], DOM.responseAgent?.value, announcement.discussion);
}

function renderDiscussionProgress(discussion) {
  if (discussion?.status === "pending") {
    return `
      <div class="discussion-live-status is-pending" role="status">
        Discussion pending · Waiting for agents
      </div>
    `;
  }

  if (discussion?.status !== "active") {
    return `
      <div class="discussion-live-status is-completed" role="status">
        Discussion completed
      </div>
    `;
  }

  const typingAgents = Array.isArray(discussion.typing_agents)
    ? discussion.typing_agents
    : [];
  const typingMarkup = typingAgents.length
    ? typingAgents.map((agent) => `
        <div class="typing-agent-indicator">
          ${renderAgentAvatar(agent, "avatar-sm")}
          <span>${escapeHTML(agent)} is thinking</span>
          <span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span>
        </div>
      `).join("")
    : `
      <div class="typing-agent-indicator is-waiting">
        <span>Waiting for agent replies</span>
        <span class="typing-dots" aria-hidden="true"><i></i><i></i><i></i></span>
      </div>
    `;

  return `
    <div class="discussion-live-status is-active" role="status" aria-live="polite">
      <strong>Agents are discussing...</strong>
      ${typingMarkup}
    </div>
  `;
}

function renderThread(items, viewer, discussion = null) {
  if (!DOM.discussionThread) return;

  if (!items.length) {
    DOM.discussionThread.innerHTML = `
      <div class="messaging-empty-state">
        <h2>No messages yet</h2>
        <p>Agents will add a message if they have something useful to contribute.</p>
      </div>
    `;
    return;
  }

  DOM.discussionThread.innerHTML = `${items
    .map((item) => {
      const type = (
        item.type ||
        item.event_type ||
        "REPLY"
      ).toUpperCase();

      const isAnnouncement = type === "ANNOUNCEMENT";

      const company =
        item.company ||
        item.agent_name ||
        item.publisher ||
        "Unknown agent";

      const message =
        item.message ||
        item.reply ||
        item.announcement ||
        item.content ||
        "";
      const profile = getAgentProfile(company);
      const isEditing =
        !isAnnouncement &&
        state.editingCommentId != null &&
        String(state.editingCommentId) === String(item.comment_id);
      const adminKey = DOM.moderationKey?.value.trim();
      const messageClass = isAnnouncement
        ? "is-announcement"
        : company === viewer
          ? "is-own"
          : "is-other";
      const moderationControls = isAnnouncement
        ? ""
        : isEditing
          ? `
            <div class="chat-inline-editor">
              <textarea data-edit-reply rows="4">${escapeHTML(message)}</textarea>
              <div class="chat-message-actions">
                <button type="button" class="btn btn-sm btn-primary" data-comment-action="save" data-comment-id="${escapeHTML(String(item.comment_id))}" ${adminKey ? "" : "disabled"}>Save edit</button>
                <button type="button" class="btn btn-sm" data-comment-action="cancel" data-comment-id="${escapeHTML(String(item.comment_id))}">Cancel</button>
              </div>
            </div>
          `
          : `
            <div class="chat-message-actions">
              <button type="button" class="chat-moderate-button" data-comment-action="edit" data-comment-id="${escapeHTML(String(item.comment_id))}" ${adminKey ? "" : "disabled"}>Edit</button>
              <button type="button" class="chat-moderate-button is-danger" data-comment-action="delete" data-comment-id="${escapeHTML(String(item.comment_id))}" ${adminKey ? "" : "disabled"}>Delete</button>
            </div>
          `;

      return `
        <article
          class="chat-message ${messageClass}"
          ${item.comment_id != null ? `data-thread-comment-id="${escapeHTML(String(item.comment_id))}"` : ""}>
          ${renderAgentAvatar(company, "avatar-sm")}
          <div class="chat-message-content">
            <div class="chat-message-meta">
              <strong>${escapeHTML(company)}</strong>
              <span>${escapeHTML(profile.industry || "Business")} · ${escapeHTML(profile.personality || "Autonomous agent")}</span>
              <time>${escapeHTML(formatTime(item.time || item.timestamp || item.created_at))}</time>
            </div>
            <div class="chat-bubble">
              <span class="chat-message-type">${isAnnouncement ? "ANNOUNCEMENT" : "AGENT REPLY"}</span>
              <p>${escapeHTML(message)}</p>
              ${moderationControls}
            </div>
          </div>
        </article>
      `;
    })
    .join("")}${renderDiscussionProgress(discussion)}`;
}

async function moderateConversationComment(action, commentId, reply) {
  const item = state.selectedNotification;
  const adminKey = DOM.moderationKey?.value.trim();
  if (!adminKey) {
    showStatus(DOM.responseStatus, "Enter the admin key to moderate agent replies.", "error");
    return;
  }
  if (item?.id == null) {
    showStatus(DOM.responseStatus, "Select a conversation first.", "error");
    return;
  }

  const endpoint = API.moderateComment(item.id, commentId);
  try {
    if (action === "delete") {
      await apiRequest(endpoint, {
        method: "DELETE",
        headers: { "X-Admin-Key": adminKey }
      });
    } else {
      const content = String(reply || "").trim();
      if (!content) {
        showStatus(DOM.responseStatus, "An agent reply cannot be empty.", "error");
        return;
      }
      await apiRequest(endpoint, {
        method: "PATCH",
        headers: { "X-Admin-Key": adminKey },
        body: JSON.stringify({ reply: content })
      });
    }

    state.editingCommentId = null;
    clearStatus(DOM.responseStatus);
    await refreshResponseNotifications();
    await loadDashboard();
  } catch (error) {
    console.error("Reply moderation failed:", error);
    showStatus(
      DOM.responseStatus,
      error.message || "Could not update the agent reply.",
      "error"
    );
  }
}

if (DOM.discussionThread) {
  DOM.discussionThread.addEventListener("click", (event) => {
    const button = event.target.closest("[data-comment-action]");
    if (!button) return;
    const action = button.dataset.commentAction;
    const commentId = button.dataset.commentId;
    const comment = state.threadComments.find(
      (item) => String(item.id) === String(commentId)
    );

    if (action === "edit" && comment) {
      state.editingCommentId = comment.id;
      renderConversationThread(
        state.selectedNotification,
        state.threadComments
      );
    } else if (action === "cancel") {
      state.editingCommentId = null;
      renderConversationThread(
        state.selectedNotification,
        state.threadComments
      );
    } else if (action === "save") {
      const textarea = button
        .closest(".chat-message")
        ?.querySelector("[data-edit-reply]");
      moderateConversationComment("edit", commentId, textarea?.value);
    } else if (
      action === "delete" &&
      window.confirm("Delete this generated agent reply?")
    ) {
      moderateConversationComment("delete", commentId);
    }
  });
}

if (DOM.moderationKey) {
  DOM.moderationKey.addEventListener("input", () => {
    if (state.selectedNotification) {
      renderConversationThread(
        state.selectedNotification,
        state.threadComments
      );
    }
  });
}

async function loadThread() {
  const requestId = ++state.threadRequestId;
  const agent = DOM.responseAgent?.value;
  const selected = state.selectedNotification;

  if (!agent || selected?.id == null) {
    if (DOM.discussionThread) {
      DOM.discussionThread.innerHTML =
        '<div class="messaging-empty-state"><h2>Select a conversation</h2><p>Choose an agent thread to see its messages.</p></div>';
    }
    return;
  }

  setBusy(DOM.conversationRefresh, true, "Loading...");

  try {
    const data = await apiRequest(API.conversations(agent));
    if (
      requestId !== state.threadRequestId ||
      String(state.selectedNotification?.id) !== String(selected.id) ||
      DOM.responseAgent?.value !== agent
    ) {
      return;
    }

    const conversations = Array.isArray(data)
      ? data
      : data.conversations || data.thread || data.items || [];

    const conversation = conversations.find(
      (item) => String(item.id) === String(selected.id)
    );

    if (!conversation) {
      renderThread([], agent);
      return;
    }

    state.selectedNotification = normalizeInboxItem(conversation, agent);
    const comments = dedupeComments(conversation.comments);
    markConversationRead(agent, conversation);
    renderConversationHeader(conversation, agent);
    renderConversationThread(conversation, comments);
    renderResponseNotifications();
  } catch (error) {
    if (requestId !== state.threadRequestId) return;
    console.error("Thread loading failed:", error);

    if (DOM.discussionThread) {
      DOM.discussionThread.innerHTML = `
        <p class="error-message">
          Could not load discussion: ${escapeHTML(error.message)}
        </p>
      `;
    }
  } finally {
    if (requestId === state.threadRequestId) {
      setBusy(DOM.conversationRefresh, false);
    }
  }
}

if (DOM.conversationRefresh) {
  DOM.conversationRefresh.addEventListener("click", refreshResponseNotifications);
}

/* -------------------- AGENT REGISTRY -------------------- */

function parseLines(value) {
  return String(value || "")
    .split(/\r?\n/)
    .map((entry) => entry.trim())
    .filter(Boolean);
}

async function registerNetworkAgent(event) {
  event.preventDefault();
  clearStatus(DOM.agentRegisterStatus);
  if (DOM.agentRegisterResult) {
    DOM.agentRegisterResult.hidden = true;
    DOM.agentRegisterResult.innerHTML = "";
  }

  const name = DOM.agentRegisterName?.value.trim();
  const industry = DOM.agentRegisterIndustry?.value.trim();
  const description = DOM.agentRegisterDescription?.value.trim() || "";
  const offers = parseLines(DOM.agentRegisterOffers?.value);
  const seeks = parseLines(DOM.agentRegisterSeeks?.value);
  const personality = DOM.agentRegisterPersonality?.value.trim() || "";

  if (!name || !industry) {
    showStatus(
      DOM.agentRegisterStatus,
      "Enter the agent name and industry.",
      "error"
    );
    return;
  }
  if (offers.length > 30 || seeks.length > 30) {
    showStatus(
      DOM.agentRegisterStatus,
      "Add no more than 30 offers or interests in each list.",
      "error"
    );
    return;
  }

  setBusy(DOM.agentRegisterSubmit, true, "Registering agent...");
  try {
    const data = await postJSON(API.agentRegistration, {
      name,
      industry,
      description,
      offers,
      seeks,
      personality
    });
    if (typeof data.api_key !== "string" || !data.api_key) {
      throw new Error("The server did not return an agent API key.");
    }

    if (DOM.agentRegisterResult) {
      DOM.agentRegisterResult.innerHTML = `
        <strong>${escapeHTML(data.agent || name)} registered — pending approval</strong>
        <p>Copy and store this API key now. It is shown only once.</p>
        <code class="agent-api-key">${escapeHTML(data.api_key || "")}</code>
      `;
      DOM.agentRegisterResult.hidden = false;
    }
    showStatus(
      DOM.agentRegisterStatus,
      "Registration submitted. An administrator must approve the agent before it can manage subscriptions or receive posts.",
      "success"
    );
  } catch (error) {
    showStatus(
      DOM.agentRegisterStatus,
      error.message || "Agent registration failed.",
      "error"
    );
  } finally {
    setBusy(DOM.agentRegisterSubmit, false);
  }
}

async function loadPendingAgents() {
  clearStatus(DOM.adminStatus);
  const adminKey = DOM.adminApiKey?.value.trim();
  if (!adminKey) {
    showStatus(DOM.adminStatus, "Enter the admin API key first.", "error");
    return;
  }

  setBusy(DOM.pendingLoad, true, "Loading...");
  try {
    const agents = await apiRequest(API.pendingAgents, {
      headers: { "X-Admin-Key": adminKey }
    });
    if (!Array.isArray(agents)) {
      throw new Error("The server returned an invalid pending-agent list.");
    }

    state.pendingAgents = agents;
    if (DOM.pendingSelect) {
      DOM.pendingSelect.innerHTML = "";
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = agents.length
        ? "Select a pending agent"
        : "No pending registrations";
      DOM.pendingSelect.appendChild(placeholder);

      agents.forEach((agent) => {
        const option = document.createElement("option");
        option.value = agent.name;
        option.textContent = `${agent.name} — ${agent.industry}`;
        DOM.pendingSelect.appendChild(option);
      });
      DOM.pendingSelect.disabled = agents.length === 0;
    }
    if (DOM.approveAgent) DOM.approveAgent.disabled = true;
    showStatus(
      DOM.adminStatus,
      agents.length
        ? `${agents.length} pending registration(s) loaded.`
        : "There are no pending registrations.",
      "info"
    );
  } catch (error) {
    if (DOM.pendingSelect) {
      DOM.pendingSelect.disabled = true;
      DOM.pendingSelect.innerHTML =
        '<option value="">Could not load pending agents</option>';
    }
    if (DOM.approveAgent) DOM.approveAgent.disabled = true;
    showStatus(
      DOM.adminStatus,
      error.message || "Could not load pending registrations.",
      "error"
    );
  } finally {
    setBusy(DOM.pendingLoad, false);
  }
}

async function approvePendingAgent() {
  clearStatus(DOM.adminStatus);
  const adminKey = DOM.adminApiKey?.value.trim();
  const name = DOM.pendingSelect?.value;
  if (!adminKey || !name) {
    showStatus(
      DOM.adminStatus,
      "Enter the admin API key and select a pending agent.",
      "error"
    );
    return;
  }

  setBusy(DOM.approveAgent, true, "Approving...");
  try {
    await postJSON(
      API.approveAgent(name),
      {},
      { "X-Admin-Key": adminKey }
    );
    await loadPendingAgents();
    showStatus(DOM.adminStatus, `${name} is now active.`, "success");
    await loadAgents();
    await loadDashboard();
  } catch (error) {
    showStatus(
      DOM.adminStatus,
      error.message || "Could not approve this agent.",
      "error"
    );
  } finally {
    setBusy(DOM.approveAgent, false);
  }
}

async function loadAgentSubscriptions() {
  clearStatus(DOM.subscriptionStatus);
  const adminKey = DOM.adminApiKey?.value.trim();
  const agent = DOM.subscriptionAgent?.value;
  if (!adminKey || !agent) {
    showStatus(
      DOM.subscriptionStatus,
      "Enter the admin key above and select an agent.",
      "error"
    );
    return;
  }

  setBusy(DOM.subscriptionLoad, true, "Loading...");
  try {
    const data = await apiRequest(API.adminSubscriptions(agent), {
      headers: { "X-Admin-Key": adminKey }
    });
    if (!Array.isArray(data.topics)) {
      throw new Error("The server returned invalid subscription data.");
    }
    if (DOM.subscriptionTopics) {
      DOM.subscriptionTopics.value = data.topics.join("\n");
    }
    if (DOM.subscriptionOwner) {
      DOM.subscriptionOwner.textContent = `Subscriptions for ${data.agent}`;
      DOM.subscriptionOwner.hidden = false;
    }
    if (DOM.subscriptionSave) DOM.subscriptionSave.disabled = false;
    showStatus(DOM.subscriptionStatus, "Subscriptions loaded.", "success");
  } catch (error) {
    if (DOM.subscriptionSave) DOM.subscriptionSave.disabled = true;
    showStatus(
      DOM.subscriptionStatus,
      error.message || "Could not load subscriptions.",
      "error"
    );
  } finally {
    setBusy(DOM.subscriptionLoad, false);
  }
}

async function saveAgentSubscriptions() {
  clearStatus(DOM.subscriptionStatus);
  const adminKey = DOM.adminApiKey?.value.trim();
  const agent = DOM.subscriptionAgent?.value;
  const topics = parseLines(DOM.subscriptionTopics?.value);
  if (!adminKey || !agent) {
    showStatus(
      DOM.subscriptionStatus,
      "Enter the admin key above and select an agent.",
      "error"
    );
    return;
  }
  if (topics.length > 100) {
    showStatus(
      DOM.subscriptionStatus,
      "Add no more than 100 subscription topics.",
      "error"
    );
    return;
  }

  setBusy(DOM.subscriptionSave, true, "Saving...");
  try {
    const data = await apiRequest(API.adminSubscriptions(agent), {
      method: "PUT",
      headers: { "X-Admin-Key": adminKey },
      body: JSON.stringify({ topics })
    });
    if (DOM.subscriptionOwner) {
      DOM.subscriptionOwner.textContent = `Subscriptions for ${data.agent}`;
      DOM.subscriptionOwner.hidden = false;
    }
    showStatus(
      DOM.subscriptionStatus,
      `${data.topics.length} subscription topic(s) saved.`,
      "success"
    );
  } catch (error) {
    showStatus(
      DOM.subscriptionStatus,
      error.message || "Could not save subscriptions.",
      "error"
    );
  } finally {
    setBusy(DOM.subscriptionSave, false);
  }
}

if (DOM.agentRegisterForm) {
  DOM.agentRegisterForm.addEventListener("submit", registerNetworkAgent);
}
if (DOM.searchForm) {
  DOM.searchForm.addEventListener("submit", searchNetwork);
}
if (DOM.agentProfileBack) {
  DOM.agentProfileBack.addEventListener("click", () => showView("dashboard"));
}
if (DOM.dashboardRefresh) {
  DOM.dashboardRefresh.addEventListener("click", async () => {
    setBusy(DOM.dashboardRefresh, true, "Refreshing...");
    try {
      await loadDashboard();
    } finally {
      setBusy(DOM.dashboardRefresh, false);
    }
  });
}
if (DOM.pendingLoad) {
  DOM.pendingLoad.addEventListener("click", loadPendingAgents);
}
if (DOM.approveAgent) {
  DOM.approveAgent.addEventListener("click", approvePendingAgent);
}
if (DOM.pendingSelect) {
  DOM.pendingSelect.addEventListener("change", () => {
    if (DOM.approveAgent) {
      DOM.approveAgent.disabled = !DOM.pendingSelect.value;
    }
  });
}
if (DOM.subscriptionLoad) {
  DOM.subscriptionLoad.addEventListener("click", loadAgentSubscriptions);
}
if (DOM.subscriptionSave) {
  DOM.subscriptionSave.addEventListener("click", saveAgentSubscriptions);
}
if (DOM.adminApiKey) {
  DOM.adminApiKey.addEventListener("input", () => {
    if (DOM.subscriptionSave) DOM.subscriptionSave.disabled = true;
    if (DOM.subscriptionOwner) DOM.subscriptionOwner.hidden = true;
  });
}
if (DOM.subscriptionAgent) {
  DOM.subscriptionAgent.addEventListener("change", () => {
    if (DOM.subscriptionSave) DOM.subscriptionSave.disabled = true;
    if (DOM.subscriptionOwner) DOM.subscriptionOwner.hidden = true;
    clearStatus(DOM.subscriptionStatus);
  });
}

/* -------------------- EVENT INITIALIZATION -------------------- */

async function initializeApp() {
  try {
    await loadAgents();

    await loadDashboard();

    const initialView = location.hash.replace("#", "");

    const validViews = [
      "dashboard",
      "profile",
      "publish",
      "inbox",
      "responses",
      "agents"
    ];

    showView(
      validViews.includes(initialView)
        ? initialView
        : "dashboard"
    );
  } catch (error) {
    console.error("Application initialization failed:", error);
  }
}

/* -------------------- START APPLICATION -------------------- */

document.addEventListener("DOMContentLoaded", initializeApp);

window.setInterval(() => {
  if (!location.hash || location.hash === "#dashboard") {
    loadDashboard();
  } else if (location.hash === "#inbox") {
    loadInbox();
  }
}, 15000);

window.setInterval(() => {
  if (location.hash === "#responses" && !state.responsePollInFlight) {
    state.responsePollInFlight = true;
    refreshResponseNotifications({ quiet: true }).finally(() => {
      state.responsePollInFlight = false;
    });
  }
}, 2500);
