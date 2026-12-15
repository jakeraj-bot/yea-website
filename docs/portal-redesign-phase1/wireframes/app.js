/* Synthetic wireframe controls. Not used by the live portal. */
(function () {
  const NAV = {
    a: [
      { id: "home", label: "Home", color: "blue", items: [
        { id: "dashboard", label: "Dashboard", perm: "dashboard" }
      ]},
      { id: "aihome", label: "My AI Assistant", color: "pink", items: [
        { id: "aipersonal", label: "Private assistant", perm: "aiJakera" }
      ]},
      { id: "tasks", label: "Tasks", color: "yellow", items: [
        { id: "mytasks", label: "My tasks", perm: "tasks" },
        { id: "staffoverview", label: "Staff tasks", perm: "tasksManage" },
        { id: "taskcreate", label: "Create & assign", perm: "tasksAssign" },
        { id: "tasktemplate", label: "Recurring templates", perm: "tasksManage" },
        { id: "auditrouting", label: "Audit routing", perm: "tasksManage" },
        { id: "taskoverdue", label: "Overdue & escalation", perm: "tasksManage" },
        { id: "stafftask", label: "Task detail", perm: "tasks" },
        { id: "tasks", label: "Task Center", perm: "tasksManage" },
        { id: "taskdetail", label: "Approval request", perm: "tasksManage" },
        { id: "correction", label: "Audit correction", perm: "tasksManage" },
        { id: "catchup", label: "Catch-up", perm: "billingPreview" }
      ]},
      { id: "members", label: "Members", color: "teal", items: [
        { id: "families", label: "Families", perm: "families" },
        { id: "applications", label: "Applications", perm: "applications" }
      ]},
      { id: "ops", label: "Operations", color: "orange", items: [
        { id: "ops", label: "Today", perm: "ops" },
        { id: "ops", label: "Attendance", perm: "ops" },
        { id: "ops", label: "Incidents", perm: "ops" }
      ]},
      { id: "finances", label: "Finances", color: "green", items: [
        { id: "billing", label: "Member billing", perm: "billingView" },
        { id: "recon", label: "Attendance reconciliation", perm: "billingView" },
        { id: "chargeform", label: "Manual charge + scholarship", perm: "billingSensitive" },
        { id: "preview", label: "Recurring preview", perm: "billingPreview" },
        { id: "fourcs", label: "4Cs", perm: "fourcs" },
        { id: "schedule", label: "Schedule audit", perm: "scheduleAudit" },
        { id: "auditdash", label: "Comprehensive audit", perm: "scheduleAudit" }
      ]},
      { id: "programs", label: "Programs", color: "purple", items: [
        { id: "programs", label: "Programs & calendar", perm: "programs" }
      ]},
      { id: "comms", label: "Communications", color: "indigo", items: [
        { id: "comms", label: "Inbox & email", perm: "comms" }
      ]},
      { id: "reports", label: "Reports", color: "slate", items: [
        { id: "reports", label: "Reports & prints", perm: "reports" }
      ]},
      { id: "settings", label: "Settings", color: "brown", items: [
        { id: "settings", label: "Sites & configuration", perm: "settings" },
        { id: "accounts", label: "Staff & permissions", perm: "accounts" },
        { id: "mfa", label: "MFA & devices", perm: "settings" }
      ]}
    ],
    b: [
      { id: "dash", label: "Dashboard", color: "blue", items: [
        { id: "dashboard", label: "Home", perm: "dashboard" }
      ]},
      { id: "tasks", label: "Tasks", color: "yellow", items: [
        { id: "mytasks", label: "My tasks", perm: "tasks" },
        { id: "staffoverview", label: "Staff tasks", perm: "tasksManage" },
        { id: "tasks", label: "Task Center", perm: "tasks" },
        { id: "ai", label: "AI submissions", perm: "ai" }
      ]},
      { id: "enroll", label: "Enrollment", color: "teal", items: [
        { id: "families", label: "Families", perm: "families" },
        { id: "applications", label: "Applications", perm: "applications" }
      ]},
      { id: "daily", label: "Daily Operations", color: "orange", items: [
        { id: "ops", label: "Today / attendance", perm: "ops" }
      ]},
      { id: "finance", label: "Finance", color: "green", items: [
        { id: "billing", label: "Member billing", perm: "billingView" },
        { id: "recon", label: "Attendance reconciliation", perm: "billingView" },
        { id: "chargeform", label: "Manual charge + scholarship", perm: "billingSensitive" },
        { id: "preview", label: "Recurring preview", perm: "billingPreview" },
        { id: "fourcs", label: "4Cs", perm: "fourcs" },
        { id: "schedule", label: "Schedule audit", perm: "scheduleAudit" },
        { id: "auditdash", label: "Comprehensive audit", perm: "scheduleAudit" }
      ]},
      { id: "edu", label: "Education", color: "purple", items: [
        { id: "programs", label: "Programs", perm: "programs" }
      ]},
      { id: "comms", label: "Communications", color: "indigo", items: [
        { id: "comms", label: "Messages", perm: "comms" }
      ]},
      { id: "admin", label: "Administration", color: "brown", items: [
        { id: "reports", label: "Reports", perm: "reports" },
        { id: "settings", label: "Settings", perm: "settings" },
        { id: "accounts", label: "Staff & permissions", perm: "accounts" }
      ]}
    ],
    c: [
      { id: "home", label: "Home", color: "blue", items: [
        { id: "dashboard", label: "Dashboard", perm: "dashboard" }
      ]},
      { id: "today", label: "Today", color: "orange", items: [
        { id: "ops", label: "Attendance & check-in", perm: "ops" }
      ]},
      { id: "families", label: "Families", color: "teal", items: [
        { id: "families", label: "Family records", perm: "families" },
        { id: "applications", label: "Applications", perm: "applications" }
      ]},
      { id: "activities", label: "Activities", color: "purple", items: [
        { id: "programs", label: "Calendar & groups", perm: "programs" }
      ]},
      { id: "billing", label: "Billing", color: "green", items: [
        { id: "billing", label: "Member billing", perm: "billingView" },
        { id: "recon", label: "Attendance reconciliation", perm: "billingView" },
        { id: "chargeform", label: "Manual charge + scholarship", perm: "billingSensitive" },
        { id: "preview", label: "Recurring preview", perm: "billingPreview" },
        { id: "fourcs", label: "4Cs", perm: "fourcs" },
        { id: "schedule", label: "Schedule audit", perm: "scheduleAudit" },
        { id: "auditdash", label: "Comprehensive audit", perm: "scheduleAudit" }
      ]},
      { id: "messages", label: "Messages", color: "indigo", items: [
        { id: "comms", label: "Inbox", perm: "comms" }
      ]},
      { id: "resources", label: "Resources", color: "slate", items: [
        { id: "reports", label: "Reports", perm: "reports" }
      ]},
      { id: "tasks", label: "Tasks", color: "yellow", items: [
        { id: "mytasks", label: "My tasks", perm: "tasks" }
      ]},
      { id: "manage", label: "Manage", color: "brown", items: [
        { id: "settings", label: "Settings", perm: "settings" },
        { id: "accounts", label: "Staff & permissions", perm: "accounts" },
        { id: "ai", label: "AI assistant", perm: "ai" }
      ]}
    ]
  };

  const ALL_PERMS = [
    "dashboard", "tasks", "tasksAssign", "tasksManage", "ai", "aiJakera", "families", "applications", "ops", "billingView",
    "billingPay", "billingPreview", "billingSensitive", "fourcs", "scheduleAudit",
    "programs", "comms", "reports", "settings", "accounts"
  ];

  const ROLES = {
    super: {
      label: "Super Administrator",
      name: "Jakera",
      initials: "JK",
      sites: "All sites",
      perms: ALL_PERMS
    },
    pd: {
      label: "Program Director",
      name: "A. Patel",
      initials: "AP",
      sites: "All sites (view)",
      perms: ["dashboard", "tasks", "tasksAssign", "tasksManage", "families", "applications", "ops", "billingView", "fourcs", "programs", "comms", "reports"]
    },
    ud: {
      label: "Unit Director",
      name: "M. Chen",
      initials: "MC",
      sites: "School 18",
      perms: ["dashboard", "tasks", "tasksAssign", "tasksManage", "families", "applications", "ops", "billingView", "billingPay", "programs", "comms", "reports"]
    },
    fd: {
      label: "Front Desk",
      name: "L. Brooks",
      initials: "LB",
      sites: "School 18",
      perms: ["dashboard", "tasks", "families", "applications", "ops", "comms"]
    },
    yc: {
      label: "Youth Counselor",
      name: "J. Alvarez",
      initials: "JA",
      sites: "School 18",
      perms: ["dashboard", "tasks", "ops", "programs"]
    },
    bill: {
      label: "Limited billing",
      name: "R. Nguyen",
      initials: "RN",
      sites: "School 18 · School 26",
      perms: ["dashboard", "tasks", "families", "billingView", "billingPay"]
    },
    ai: {
      label: "AI Administrative Assistant",
      name: "YEA AI",
      initials: "AI",
      sites: "Assigned read-only",
      perms: ["dashboard", "tasks", "ai", "families", "billingView", "reports"]
    }
  };

  const SCREENS = [
    ["dashboard", "Dashboard (role-specific)"],
    ["staffoverview", "Administrator staff task overview"],
    ["mytasks", "Employee My Tasks"],
    ["taskcreate", "Create and assign task"],
    ["tasktemplate", "Recurring task templates"],
    ["auditrouting", "Audit task routing"],
    ["stafftask", "Staff task detail"],
    ["taskthread", "Task conversation"],
    ["tasksubmit", "Staff completion submission"],
    ["taskreview", "Administrator completion review"],
    ["taskoverdue", "Overdue and escalation"],
    ["tasks", "Task Center (mixed inbox)"],
    ["taskdetail", "Approval request detail"],
    ["correction", "System correction proposal"],
    ["catchup", "Chronological catch-up"],
    ["recon", "Attendance-to-billing reconciliation"],
    ["auditdash", "Comprehensive audit dashboard"],
    ["auditfinding", "Audit finding resolution"],
    ["chargeform", "Manual charge with scholarship"],
    ["aipersonal", "Private AI Administrative Assistant"],
    ["mfa", "MFA and trusted devices"],
    ["approvalsconfig", "Approval permission config"],
    ["ops", "Operations / Today"],
    ["families", "Families"],
    ["family", "Family workspace"],
    ["billing", "Member billing"],
    ["preview", "Recurring preview"],
    ["fourcs", "4Cs"],
    ["schedule", "Schedule audit"],
    ["programs", "Programs"],
    ["comms", "Communications"],
    ["reports", "Reports"],
    ["settings", "Settings"],
    ["accounts", "Account create / edit"],
    ["templates", "Role templates"],
    ["permflags", "Individual permissions"],
    ["sites", "School-site assignment"],
    ["permpreview", "Effective permission preview"],
    ["ai", "AI assistant"],
    ["parent", "Parent Portal dashboard"]
  ];

  const state = {
    nav: "a",
    role: "super",
    theme: "t1",
    screen: "dashboard",
    size: "desktop",
    collapsed: false,
    mode: "staff"
  };

  function hasPerm(perm) {
    const list = ROLES[state.role].perms;
    return list.includes(perm);
  }

  function renderNav() {
    const root = document.getElementById("bubble-nav");
    if (!root) return;
    const cats = NAV[state.nav];
    root.innerHTML = "";
    cats.forEach((cat) => {
      const items = cat.items.filter((it) => hasPerm(it.perm));
      if (!items.length) return;
      const wrap = document.createElement("div");
      wrap.className = "nav-cat";
      const open = items.some((it) => it.id === state.screen) || cat.id === "home" || cat.id === "dash";
      if (open) wrap.classList.add("is-open");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "bubble c-" + cat.color + (open ? " is-open" : "");
      btn.innerHTML = '<span class="dot"></span><span>' + cat.label + "</span>";
      btn.addEventListener("click", () => {
        wrap.classList.toggle("is-open");
        btn.classList.toggle("is-open", wrap.classList.contains("is-open"));
      });
      const subs = document.createElement("div");
      subs.className = "sub-links";
      items.forEach((it) => {
        const a = document.createElement("a");
        a.href = "#" + it.id;
        a.className = "sub-link" + (it.id === state.screen ? " is-active" : "");
        a.style.setProperty("--bubble", getComputedStyle(btn).getPropertyValue("--bubble"));
        a.textContent = it.label;
        a.dataset.screen = it.id;
        a.addEventListener("click", (e) => {
          e.preventDefault();
          setState({ screen: it.id, mode: "staff" });
        });
        subs.appendChild(a);
      });
      wrap.appendChild(btn);
      wrap.appendChild(subs);
      root.appendChild(wrap);
    });
  }

  function showScreen(id) {
    document.querySelectorAll(".screen").forEach((el) => {
      el.classList.toggle("is-visible", el.id === "screen-" + id);
    });
    const select = document.getElementById("screen-select");
    if (select) select.value = id;
  }

  function applyChrome() {
    document.body.dataset.role = state.role;
    document.body.dataset.theme = state.theme;
    document.body.dataset.nav = state.nav;
    document.body.dataset.navState = state.collapsed ? "collapsed" : "expanded";
    const hint = document.querySelector(".nav-hint");
    if (hint) {
      const letter = state.nav.toUpperCase();
      hint.textContent = "Colorful bubbles · Option " + letter + (state.nav === "a" ? " recommended" : "");
    }
    document.body.dataset.mode = state.mode;
    const vp = document.getElementById("viewport");
    if (vp) vp.dataset.size = state.size;
    const role = ROLES[state.role];
    const badge = document.getElementById("role-badge");
    const name = document.getElementById("user-name");
    const avatar = document.getElementById("user-avatar");
    const sites = document.getElementById("site-select");
    if (state.mode === "parent") {
      if (badge) badge.textContent = "Parent · Rivera";
      if (name) name.textContent = "Maya Rivera";
      if (avatar) avatar.textContent = "MR";
    } else {
      if (badge) badge.textContent = role.label;
      if (name) name.textContent = role.name;
      if (avatar) avatar.textContent = role.initials;
    }
    if (sites) {
      if (state.role === "super") {
        sites.innerHTML = "<option>All sites</option><option selected>School 18</option><option>School 26</option><option>Dale Ave</option>";
      } else if (state.role === "pd") {
        sites.innerHTML = "<option>All sites (view)</option><option selected>School 18</option><option>School 26</option><option>Dale Ave</option>";
      } else if (state.role === "bill") {
        sites.innerHTML = "<option selected>School 18</option><option>School 26</option>";
      } else {
        sites.innerHTML = "<option selected>School 18</option>";
      }
    }
    document.querySelectorAll("[data-ctl]").forEach((el) => {
      const key = el.dataset.ctl;
      const val = el.dataset.val;
      el.classList.toggle("is-on", String(state[key]) === val);
    });
    const note = document.getElementById("scope-note");
    if (note) {
      note.textContent = state.role === "super"
        ? "Organization-wide default · site selector available"
        : "School-site scoped · " + role.sites;
    }
  }

  function setState(patch) {
    Object.assign(state, patch);
    if (state.screen === "parent") state.mode = "parent";
    else if (patch.mode == null && state.screen !== "parent") state.mode = "staff";
    applyChrome();
    renderNav();
    showScreen(state.screen);
    history.replaceState(null, "", "#" + state.screen);
  }

  function parseQuery() {
    const q = new URLSearchParams(location.search);
    const hash = (location.hash || "#dashboard").slice(1);
    if (q.get("nav")) state.nav = q.get("nav");
    if (q.get("role")) state.role = q.get("role");
    if (q.get("theme")) state.theme = q.get("theme");
    if (q.get("size")) state.size = q.get("size");
    if (q.get("collapsed") === "1") state.collapsed = true;
    if (q.get("mode")) state.mode = q.get("mode");
    if (q.get("screen")) state.screen = q.get("screen");
    else if (SCREENS.some((s) => s[0] === hash)) state.screen = hash;
    if (state.screen === "parent") state.mode = "parent";
    if (q.get("embed") === "1") {
      document.body.classList.add("embed");
      const bar = document.querySelector(".review-bar");
      if (bar) bar.style.display = "none";
      const stage = document.querySelector(".stage");
      if (stage) stage.style.padding = "0";
    }
  }

  function bind() {
    const select = document.getElementById("screen-select");
    if (select) {
      SCREENS.forEach(([id, label]) => {
        const opt = document.createElement("option");
        opt.value = id;
        opt.textContent = label;
        select.appendChild(opt);
      });
      select.addEventListener("change", () => setState({ screen: select.value }));
    }
    document.querySelectorAll("[data-ctl]").forEach((el) => {
      el.addEventListener("click", () => {
        const key = el.dataset.ctl;
        let val = el.dataset.val;
        if (key === "collapsed") val = val === "1";
        setState({ [key]: val });
      });
    });
    const menu = document.getElementById("menu-btn");
    if (menu) menu.addEventListener("click", () => document.getElementById("app").classList.toggle("nav-open"));
    document.querySelectorAll("[data-ftab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-ftab]").forEach((b) => b.classList.toggle("is-active", b === btn));
      });
    });
  }

  window.WF = {
    set: setState,
    get: () => Object.assign({}, state),
    roles: ROLES,
    screens: SCREENS
  };

  parseQuery();
  bind();
  setState({});
})();
