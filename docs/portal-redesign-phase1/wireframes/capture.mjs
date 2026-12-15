/**
 * Capture synthetic wireframe PNGs into docs/portal-redesign-phase1/screenshots/.
 * Run from this folder: node capture.mjs
 * Uses system Google Chrome. Does not touch live portal data.
 */
import { createRequire } from "node:module";
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(process.env.PLAYWRIGHT_REQUIRE || "/tmp/wf-capture/package.json");
const { chromium } = require("playwright-core");

const DIR = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(DIR, "../screenshots");
const DOCS = path.resolve(DIR, "..");
const PORT = Number(process.env.WF_PORT || 8766);

function mime(file) {
  if (file.endsWith(".css")) return "text/css";
  if (file.endsWith(".js")) return "text/javascript";
  if (file.endsWith(".png")) return "image/png";
  if (file.endsWith(".ttf")) return "font/ttf";
  return "text/html";
}

const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://127.0.0.1");
  let file = decodeURIComponent(url.pathname).replace(/^\/+/, "") || "index.html";
  const full = file.startsWith("screenshots/")
    ? path.resolve(DOCS, file)
    : path.resolve(DIR, file);
  const allowed = full.startsWith(DIR) || full.startsWith(OUT);
  if (!allowed) {
    res.writeHead(403);
    res.end();
    return;
  }
  fs.readFile(full, (err, data) => {
    if (err) {
      res.writeHead(404);
      res.end("not found");
      return;
    }
    res.writeHead(200, { "Content-Type": mime(full) });
    res.end(data);
  });
});

function ensure(dir) {
  fs.mkdirSync(dir, { recursive: true });
}

async function shot(page, file, selector = "#viewport") {
  ensure(path.dirname(file));
  const el = await page.locator(selector);
  await el.screenshot({ path: file });
  console.log("wrote", path.relative(OUT, file));
}

async function configure(page, opts) {
  await page.evaluate((o) => {
    window.WF.set(o);
    const bar = document.querySelector(".review-bar");
    if (bar) bar.style.display = "none";
  }, opts);
  await page.waitForTimeout(80);
}

async function main() {
  await new Promise((resolve) => server.listen(PORT, resolve));
  const browser = await chromium.launch({
    executablePath: process.env.CHROME || "/usr/bin/google-chrome",
    args: ["--headless=new", "--no-sandbox"]
  });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
  await page.goto(`http://127.0.0.1:${PORT}/index.html`, { waitUntil: "networkidle" });

  const roles = ["super", "pd", "ud", "fd", "yc", "bill", "ai"];
  for (const role of roles) {
    await configure(page, { role, nav: "a", theme: "t1", screen: "dashboard", size: "desktop", collapsed: false, mode: "staff" });
    await shot(page, path.join(OUT, "roles", `dash-${role}-desktop.png`));
  }

  for (const nav of ["a", "b", "c"]) {
    await configure(page, { role: "super", nav, theme: "t1", screen: "dashboard", size: "desktop", collapsed: false });
    await shot(page, path.join(OUT, "nav", `option-${nav}-expanded-desktop.png`));
  }
  await configure(page, { role: "super", nav: "a", collapsed: true, screen: "dashboard", size: "desktop" });
  await shot(page, path.join(OUT, "nav", "option-a-collapsed-desktop.png"));

  for (const role of ["fd", "yc", "bill", "ai"]) {
    await configure(page, { role, nav: "a", collapsed: false, screen: "dashboard", size: "desktop" });
    await shot(page, path.join(OUT, "nav", `option-a-${role}.png`));
  }

  const permScreens = [
    ["accounts", "account-create.png"],
    ["templates", "role-templates.png"],
    ["permflags", "individual-permissions.png"],
    ["sites", "site-assignment.png"],
    ["permpreview", "effective-preview.png"]
  ];
  for (const [screen, name] of permScreens) {
    await configure(page, { role: "super", nav: "a", collapsed: false, screen, size: "desktop", theme: "t1" });
    await shot(page, path.join(OUT, "permissions", name));
  }

  const taskShots = [
    ["super", "tasks", "desktop", "task-center-super-desktop.png"],
    ["super", "tasks", "phone", "task-center-super-phone.png"],
    ["bill", "tasks", "desktop", "task-center-employee-desktop.png"],
    ["fd", "tasks", "desktop", "task-center-frontdesk-desktop.png"],
    ["ai", "tasks", "desktop", "task-center-ai-desktop.png"],
    ["super", "taskdetail", "desktop", "approval-request-desktop.png"],
    ["super", "taskdetail", "phone", "approval-request-phone.png"],
    ["super", "correction", "desktop", "audit-correction-desktop.png"],
    ["super", "catchup", "desktop", "catchup-selective-desktop.png"],
    ["super", "approvalsconfig", "desktop", "approval-config-desktop.png"],
    ["super", "staffoverview", "desktop", "staff-overview-desktop.png"],
    ["super", "staffoverview", "phone", "staff-overview-phone.png"],
    ["yc", "mytasks", "desktop", "my-tasks-desktop.png"],
    ["yc", "mytasks", "phone", "my-tasks-phone.png"],
    ["super", "taskcreate", "desktop", "task-create-desktop.png"],
    ["super", "taskcreate", "phone", "task-create-phone.png"],
    ["super", "tasktemplate", "desktop", "task-template-desktop.png"],
    ["super", "tasktemplate", "phone", "task-template-phone.png"],
    ["super", "auditrouting", "desktop", "audit-routing-desktop.png"],
    ["super", "auditrouting", "phone", "audit-routing-phone.png"],
    ["yc", "stafftask", "desktop", "staff-task-detail-desktop.png"],
    ["yc", "stafftask", "phone", "staff-task-detail-phone.png"],
    ["yc", "taskthread", "desktop", "task-conversation-desktop.png"],
    ["yc", "taskthread", "phone", "task-conversation-phone.png"],
    ["yc", "tasksubmit", "desktop", "task-submit-desktop.png"],
    ["yc", "tasksubmit", "phone", "task-submit-phone.png"],
    ["super", "taskreview", "desktop", "task-review-desktop.png"],
    ["super", "taskreview", "phone", "task-review-phone.png"],
    ["super", "taskoverdue", "desktop", "task-overdue-desktop.png"],
    ["super", "taskoverdue", "phone", "task-overdue-phone.png"],
    ["super", "recon", "desktop", "attendance-recon-desktop.png"],
    ["super", "recon", "phone", "attendance-recon-phone.png"],
    ["super", "auditdash", "desktop", "audit-dashboard-desktop.png"],
    ["super", "auditdash", "phone", "audit-dashboard-phone.png"],
    ["super", "auditfinding", "desktop", "audit-finding-desktop.png"],
    ["super", "auditfinding", "phone", "audit-finding-phone.png"],
    ["super", "chargeform", "desktop", "charge-scholarship-desktop.png"],
    ["super", "chargeform", "phone", "charge-scholarship-phone.png"],
    ["super", "aipersonal", "desktop", "ai-assistant-desktop.png"],
    ["super", "aipersonal", "phone", "ai-assistant-phone.png"],
    ["yc", "dashboard", "desktop", "ai-assistant-hidden-yc.png"],
    ["super", "mfa", "desktop", "mfa-enrollment-desktop.png"],
    ["super", "mfa", "phone", "mfa-enrollment-phone.png"]
  ];
  for (const [role, screen, size, name] of taskShots) {
    await configure(page, { role, nav: "a", theme: "t1", screen, size, collapsed: false, mode: "staff" });
    await shot(page, path.join(OUT, "tasks", name));
  }

  await configure(page, { role: "super", screen: "family", size: "desktop", theme: "t1" });
  await shot(page, path.join(OUT, "roles", "family-workspace-desktop.png"));
  await configure(page, { role: "super", screen: "schedule", size: "desktop" });
  await shot(page, path.join(OUT, "billing", "schedule-audit-desktop.png"));
  await configure(page, { role: "super", screen: "schedule", size: "tablet" });
  await shot(page, path.join(OUT, "billing", "schedule-audit-tablet.png"));

  if (process.env.SKIP_THEMES === "1") {
    await browser.close();
    server.close();
    return;
  }

  const themeScreens = ["dashboard", "parent", "family", "billing"];
  const sizes = ["desktop", "tablet", "phone"];
  for (const theme of ["t1", "t2", "t3", "t4", "t5"]) {
    for (const screen of themeScreens) {
      for (const size of sizes) {
        const mode = screen === "parent" ? "parent" : "staff";
        await configure(page, {
          role: "super",
          nav: "a",
          theme,
          screen,
          size,
          collapsed: false,
          mode
        });
        await shot(page, path.join(OUT, "themes", theme, `${screen}-${size}.png`));
      }
    }
  }

  for (const size of sizes) {
    await configure(page, { role: "super", screen: "parent", mode: "parent", theme: "t1", size });
    await shot(page, path.join(OUT, "parent", `dashboard-${size}.png`));
  }

  await page.goto(`http://127.0.0.1:${PORT}/boards.html`, { waitUntil: "networkidle" });
  await page.setViewportSize({ width: 1800, height: 2400 });
  await page.waitForTimeout(400);
  for (const [id, name] of [
    ["board-dash", "board-internal-dashboard.png"],
    ["board-parent", "board-parent-dashboard.png"],
    ["board-family", "board-family-workspace.png"],
    ["board-billing", "board-member-billing.png"]
  ]) {
    await page.locator("#" + id).screenshot({ path: path.join(OUT, "boards", name) });
    console.log("wrote boards/" + name);
  }

  await browser.close();
  server.close();
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
