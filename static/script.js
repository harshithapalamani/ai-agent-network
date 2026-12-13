
"use strict";

/* ============================================================
   ASAMA.AI — FRONTEND CONTROLLER
   Vanilla JavaScript | Flask API | No frameworks
   ============================================================ */

const API = {
  agents: "/api/agents",
  dashboard: "/api/dashboard",
  announcements: "/api/announcements",
  inbox: (agent) => `/api/inbox/${encodeURIComponent(agent)}`,
  generateReply: "/api/generate-reply",
  replies: "/api/replies",
  conversations: (company) =>
    `/api/conversations/${encodeURIComponent(company)}`
};

/* -------------------- DOM HELPERS -------------------- */

const $ = (id) => document.getElementById(id);

const DOM = {
  // Navigation
  navItems: document.querySelectorAll("[data-view]"),
  views: document.querySelectorAll(".view"),

  // Dashboard
  totalAgents: $("totalAgents"),
  totalAnnouncements: $("totalAnnouncements"),
  totalReplies: $("totalReplies"),
  totalNotifications: $("totalNotifications"),
  dashboardAgents: $("dashboardAgents"),
  recentActivity: $("recentActivity"),

  // Publish
  publisher: $("publisher"),
  announcementText: $("announcementText"),
  publishButton: $("publishButton"),
  publishStatus: $("publishStatus"),

  // Inbox
  inboxAgent: $("inboxAgent"),
  inboxList: $("inboxList"),
  inboxRefresh: $("inboxRefresh"),

  // Responses
  responseAgent: $("responseAgent"),
  responseNotifications: $("responseNotifications"),
  loadNotification: $("loadNotification"),
  notificationDetails: $("notificationDetails"),
  generateReply: $("generateReply"),
  proposedReply: $("proposedReply"),
  replyText: $("replyText"),
  approveReply: $("approveReply"),
  responseStatus: $("responseStatus"),

  // Discussion thread
  threadCompany: $("threadCompany"),
  threadRefresh: $("threadRefresh"),
  discussionThread: $("discussionThread")
};

/* -------------------- APPLICATION STATE -------------------- */

const state = {
  agents: [],
  dashboard: null,
  inbox: [],
  responseInbox: [],
  selectedNotification: null,
  generatedReply: "",
  loaded: false,
  dashboardLoading: false,
  inboxLoading: false,
  publishing: false,
  generating: false,
  approving: false
};

/* -------------------- API HELPERS -------------------- */

async function apiRequest(url, options = {}) {
  const config = {
    method: options.method || "GET",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {})
    },
    ...options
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

function postJSON(url, body) {
  return apiRequest(url, {
    method: "POST",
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

function formatTime(value) {
  if (!value) return "--";

  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return String(value);
  }

  return date.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });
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

function normalizeInboxItem(item) {
  return {
    ...item,
    publisher:
      item.publisher ||
      item.company ||
      item.source ||
      "Unknown company",

    announcement: getAnnouncementText(item),

    relationship:
      item.relationship ||
      item.type ||
      "business opportunity",

    reason: item.reason || item.explanation || "",

    evidence_quote:
      item.evidence_quote ||
      item.evidence ||
      "",

    time: item.time || item.created_at || ""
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

  if (viewName === "dashboard") {
    loadDashboard();
  }

  if (viewName === "inbox") {
    loadInbox();
  }

  if (viewName === "responses") {
    refreshResponseNotifications();
  }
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
    DOM.threadCompany
  ].filter(Boolean);

  selects.forEach((select) => {
    const previousValue = select.value;

    select.innerHTML = "";

    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Select an agent";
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

    state.agents = Array.isArray(data)
      ? data
      : data.agents || data.data || [];

    populateAgentSelects();
    renderDashboardAgents();

    return state.agents;
  } catch (error) {
    console.error("Could not load agents:", error);
    state.agents = [];

    const selects = [
      DOM.publisher,
      DOM.inboxAgent,
      DOM.responseAgent,
      DOM.threadCompany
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

  if (DOM.totalAgents) {
    DOM.totalAgents.textContent = stats.agents;
  }

  if (DOM.totalAnnouncements) {
    DOM.totalAnnouncements.textContent = stats.announcements;
  }

  if (DOM.totalReplies) {
    DOM.totalReplies.textContent = stats.replies;
  }

  if (DOM.totalNotifications) {
    DOM.totalNotifications.textContent = stats.notifications;
  }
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
      const industry = agent.industry || "Business agent";
      const active = agent.active !== false;

      return `
        <div class="agent-card">
          <div class="agent-card-header">
            <strong>${escapeHTML(name)}</strong>
            <span class="agent-status ${active ? "online" : "offline"}">
              ${active ? "Active" : "Inactive"}
            </span>
          </div>
          <p>${escapeHTML(industry)}</p>
        </div>
      `;
    })
    .join("");
}

function renderRecentActivity(items) {
  if (!DOM.recentActivity) return;

  if (!Array.isArray(items) || !items.length) {
    DOM.recentActivity.innerHTML =
      '<p class="empty-state">No announcements have been published yet.</p>';
    return;
  }

  DOM.recentActivity.innerHTML = items
    .map((item) => {
      const publisher =
        item.publisher || item.company || "Unknown company";

      const announcement = getAnnouncementText(item);

      const recipients = getRecipients(item);

      const time = formatTime(item.time || item.created_at);

      return `
        <article class="activity-item">
          <div class="activity-header">
            <strong>${escapeHTML(publisher)}</strong>
            <span>${escapeHTML(time)}</span>
          </div>

          <p>${escapeHTML(announcement)}</p>

          <small>
            ${recipients.length} relevant agent(s)
          </small>
        </article>
      `;
    })
    .join("");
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

/* -------------------- PUBLISH ANNOUNCEMENT -------------------- */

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

    const recipients = getRecipients(result);

    showStatus(
      DOM.publishStatus,
      `Announcement published successfully! ${
        recipients.length
      } relevant agent(s) notified.`,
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

if (DOM.publishButton) {
  DOM.publishButton.addEventListener("click", publishAnnouncement);
}

/* -------------------- INBOX -------------------- */

function renderInbox(items) {
  if (!DOM.inboxList) return;

  if (!items.length) {
    DOM.inboxList.innerHTML = `
      <div class="empty-state">
        <h3>No notifications</h3>
        <p>This agent has no relevant announcements right now.</p>
      </div>
    `;
    return;
  }

  DOM.inboxList.innerHTML = items
    .map((rawItem, index) => {
      const item = normalizeInboxItem(rawItem);

      return `
        <article class="notification-card">
          <div class="notification-header">
            <div>
              <span class="notification-label">NEW OPPORTUNITY</span>
              <h3>${escapeHTML(item.publisher)}</h3>
            </div>

            <span class="notification-time">
              ${escapeHTML(formatTime(item.time))}
            </span>
          </div>

          <p class="notification-announcement">
            ${escapeHTML(item.announcement)}
          </p>

          <div class="notification-analysis">
            <div>
              <strong>Relationship</strong>
              <span>${escapeHTML(item.relationship)}</span>
            </div>

            <div>
              <strong>Why it matters</strong>
              <span>${escapeHTML(item.reason || "Relevant business opportunity.")}</span>
            </div>

            ${
              item.evidence_quote
                ? `
                  <div>
                    <strong>Evidence</strong>
                    <span>"${escapeHTML(item.evidence_quote)}"</span>
                  </div>
                `
                : ""
            }
          </div>

          <button
            type="button"
            class="primary-button notification-reply-button"
            data-inbox-index="${index}"
          >
            Respond to announcement
          </button>
        </article>
      `;
    })
    .join("");

  DOM.inboxList
    .querySelectorAll("[data-inbox-index]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        const index = Number(button.dataset.inboxIndex);
        const item = state.inbox[index];

        if (!item) return;

        openNotificationForResponse(item);
      });
    });
}

async function loadInbox() {
  if (state.inboxLoading) return;

  const agent = DOM.inboxAgent?.value;

  if (!agent) {
    if (DOM.inboxList) {
      DOM.inboxList.innerHTML =
        '<p class="empty-state">Select an agent to view its inbox.</p>';
    }
    return;
  }

  state.inboxLoading = true;

  setBusy(DOM.inboxRefresh, true, "Refreshing...");

  try {
    const data = await apiRequest(API.inbox(agent));

    const items = Array.isArray(data)
      ? data
      : data.inbox || data.notifications || data.items || [];

    state.inbox = items.map(normalizeInboxItem);

    renderInbox(state.inbox);
  } catch (error) {
    console.error("Inbox loading failed:", error);

    if (DOM.inboxList) {
      DOM.inboxList.innerHTML = `
        <p class="error-message">
          Could not load inbox: ${escapeHTML(error.message)}
        </p>
      `;
    }
  } finally {
    state.inboxLoading = false;
    setBusy(DOM.inboxRefresh, false);
  }
}

if (DOM.inboxRefresh) {
  DOM.inboxRefresh.addEventListener("click", loadInbox);
}

if (DOM.inboxAgent) {
  DOM.inboxAgent.addEventListener("change", loadInbox);
}

/* -------------------- RESPONSE NOTIFICATIONS -------------------- */

async function refreshResponseNotifications() {
  const agent = DOM.responseAgent?.value;

  if (!agent) {
    if (DOM.responseNotifications) {
      DOM.responseNotifications.innerHTML =
        '<p class="empty-state">Select an agent to see notifications.</p>';
    }
    return;
  }

  try {
    const data = await apiRequest(API.inbox(agent));

    const items = Array.isArray(data)
      ? data
      : data.inbox || data.notifications || data.items || [];

    state.responseInbox = items.map(normalizeInboxItem);

    renderResponseNotifications();
  } catch (error) {
    console.error("Response notifications failed:", error);

    if (DOM.responseNotifications) {
      DOM.responseNotifications.innerHTML = `
        <p class="error-message">
          Could not load notifications: ${escapeHTML(error.message)}
        </p>
      `;
    }
  }
}

function renderResponseNotifications() {
  if (!DOM.responseNotifications) return;

  if (!state.responseInbox.length) {
    DOM.responseNotifications.innerHTML = `
      <p class="empty-state">
        No notifications available for this agent.
      </p>
    `;
    return;
  }

  DOM.responseNotifications.innerHTML = state.responseInbox
    .map((item, index) => {
      return `
        <button
          type="button"
          class="response-notification"
          data-response-index="${index}"
        >
          <span>
            <strong>${escapeHTML(item.publisher)}</strong>
            <small>${escapeHTML(item.announcement)}</small>
          </span>

          <span class="notification-time">
            ${escapeHTML(formatTime(item.time))}
          </span>
        </button>
      `;
    })
    .join("");

  DOM.responseNotifications
    .querySelectorAll("[data-response-index]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        const index = Number(button.dataset.responseIndex);
        const item = state.responseInbox[index];

        if (item) selectNotification(item);
      });
    });
}

function openNotificationForResponse(item) {
  showView("responses");

  if (DOM.responseAgent) {
    DOM.responseAgent.value =
      DOM.inboxAgent?.value || DOM.responseAgent.value;
  }

  refreshResponseNotifications().then(() => {
    selectNotification(item);
  });
}

function selectNotification(item) {
  state.selectedNotification = normalizeInboxItem(item);
  state.generatedReply = "";
  state.loaded = true;

  if (DOM.notificationDetails) {
    DOM.notificationDetails.innerHTML = `
      <div class="selected-notification">
        <span class="notification-label">SELECTED ANNOUNCEMENT</span>

        <h3>${escapeHTML(item.publisher)}</h3>

        <p>${escapeHTML(item.announcement)}</p>

        <div class="notification-analysis">
          <div>
            <strong>Relationship</strong>
            <span>${escapeHTML(item.relationship)}</span>
          </div>

          <div>
            <strong>Reason</strong>
            <span>${escapeHTML(item.reason)}</span>
          </div>
        </div>
      </div>
    `;
  }

  if (DOM.proposedReply) {
    DOM.proposedReply.hidden = false;
  }

  if (DOM.replyText) {
    DOM.replyText.value = "";
  }

  if (DOM.approveReply) {
    DOM.approveReply.disabled = true;
  }

  if (DOM.generateReply) {
    DOM.generateReply.disabled = false;
  }

  if (DOM.threadCompany) {
    DOM.threadCompany.value = item.publisher;
  }

  clearStatus(DOM.responseStatus);

  if (DOM.discussionThread) {
    DOM.discussionThread.innerHTML =
      '<p class="empty-state">Load the discussion thread to see replies.</p>';
  }
}

/* -------------------- GENERATE AI REPLY -------------------- */

async function generateAgentReply() {
  if (state.generating) return;

  const agent = DOM.responseAgent?.value;
  const selected = state.selectedNotification;

  clearStatus(DOM.responseStatus);

  if (!agent) {
    showStatus(DOM.responseStatus, "Please select a receiving agent.", "error");
    return;
  }

  if (!selected) {
    showStatus(
      DOM.responseStatus,
      "Please load an announcement first.",
      "error"
    );
    return;
  }

  state.generating = true;

  setBusy(DOM.generateReply, true, "Generating AI reply...");

  try {
    const data = await postJSON(API.generateReply, {
      agent_name: agent,
      agent,
      announcement: selected.announcement,
      publisher: selected.publisher
    });

    const reply =
      data.reply ||
      data.response ||
      data.generated_reply ||
      "";

    if (!reply || reply === "NO_RESPONSE") {
      throw new Error(
        "The AI agent decided not to respond to this announcement."
      );
    }

    state.generatedReply = reply;

    if (DOM.replyText) {
      DOM.replyText.value = reply;
    }

    if (DOM.proposedReply) {
      DOM.proposedReply.hidden = false;
    }

    if (DOM.approveReply) {
      DOM.approveReply.disabled = false;
    }

    showStatus(
      DOM.responseStatus,
      "AI response generated. Review it before publishing.",
      "success"
    );
  } catch (error) {
    console.error("Reply generation failed:", error);

    showStatus(
      DOM.responseStatus,
      error.message || "Could not generate a reply.",
      "error"
    );
  } finally {
    state.generating = false;
    setBusy(DOM.generateReply, false);
  }
}

if (DOM.generateReply) {
  DOM.generateReply.addEventListener("click", generateAgentReply);
}

/* -------------------- APPROVE AND PUBLISH REPLY -------------------- */

async function approveAndPublishReply() {
  if (state.approving) return;

  const agent = DOM.responseAgent?.value;
  const selected = state.selectedNotification;
  const reply = DOM.replyText?.value.trim();

  clearStatus(DOM.responseStatus);

  if (!agent || !selected) {
    showStatus(
      DOM.responseStatus,
      "Select an agent and load an announcement first.",
      "error"
    );
    return;
  }

  if (!reply) {
    showStatus(
      DOM.responseStatus,
      "Generate or enter a reply before publishing.",
      "error"
    );
    return;
  }

  state.approving = true;

  setBusy(DOM.approveReply, true, "Publishing reply...");

  try {
    await postJSON(API.replies, {
      agent_name: agent,
      agent,
      publisher: selected.publisher,
      announcement: selected.announcement,
      reply,
      response: reply
    });

    state.generatedReply = reply;

    showStatus(
      DOM.responseStatus,
      "Reply published successfully!",
      "success"
    );

    await loadThread();

    await loadDashboard();
  } catch (error) {
    console.error("Reply publishing failed:", error);

    showStatus(
      DOM.responseStatus,
      error.message || "Could not publish reply.",
      "error"
    );
  } finally {
    state.approving = false;
    setBusy(DOM.approveReply, false);
  }
}

if (DOM.approveReply) {
  DOM.approveReply.addEventListener("click", approveAndPublishReply);
}

/* -------------------- DISCUSSION THREAD -------------------- */

function renderThread(items) {
  if (!DOM.discussionThread) return;

  if (!items.length) {
    DOM.discussionThread.innerHTML = `
      <p class="empty-state">
        No discussion activity found for this announcement.
      </p>
    `;
    return;
  }

  DOM.discussionThread.innerHTML = items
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

      return `
        <article class="thread-item ${isAnnouncement ? "announcement" : "reply"}">
          <div class="thread-item-header">
            <strong>${escapeHTML(company)}</strong>

            <span class="thread-type">
              ${isAnnouncement ? "ANNOUNCEMENT" : "REPLY"}
            </span>

            <time>${escapeHTML(formatTime(item.time || item.created_at))}</time>
          </div>

          <p>${escapeHTML(message)}</p>
        </article>
      `;
    })
    .join("");
}

async function loadThread() {
  const company = DOM.threadCompany?.value;

  if (!company) {
    if (DOM.discussionThread) {
      DOM.discussionThread.innerHTML =
        '<p class="empty-state">Select a company to view its discussion.</p>';
    }
    return;
  }

  setBusy(DOM.threadRefresh, true, "Loading thread...");

  try {
    const data = await apiRequest(API.conversations(company));

    const items = Array.isArray(data)
      ? data
      : data.conversations || data.thread || data.items || [];

    const selectedAnnouncement =
      state.selectedNotification?.announcement;

    const filtered = selectedAnnouncement
      ? items.filter((item) => {
          const announcement =
            item.announcement ||
            item.post ||
            item.original_announcement ||
            "";

          return announcement === selectedAnnouncement;
        })
      : items;

    renderThread(filtered);
  } catch (error) {
    console.error("Thread loading failed:", error);

    if (DOM.discussionThread) {
      DOM.discussionThread.innerHTML = `
        <p class="error-message">
          Could not load discussion: ${escapeHTML(error.message)}
        </p>
      `;
    }
  } finally {
    setBusy(DOM.threadRefresh, false);
  }
}

if (DOM.threadRefresh) {
  DOM.threadRefresh.addEventListener("click", loadThread);
}

if (DOM.threadCompany) {
  DOM.threadCompany.addEventListener("change", loadThread);
}

/* -------------------- EVENT INITIALIZATION -------------------- */

async function initializeApp() {
  try {
    await loadAgents();

    await loadDashboard();

    const initialView = location.hash.replace("#", "");

    const validViews = [
      "dashboard",
      "publish",
      "inbox",
      "responses"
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
