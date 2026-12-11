// The single source of the dashboard's page list. To add a page: put its HTML file next to
// index.html and add one entry to PAGES — the sidebar, title bar and source line come from here.
// A group with no pages is not shown. Kept as a JS constant because file:// blocks fetch().
//
// Page entry: slug (URL #slug) · file (path from docs/derived/) · title · desc (one line) ·
// group (a GROUPS id) · sources (repo paths the page is drawn from) · updatedAt (YYYY-MM-DD).

const GROUPS = [
  { id: "overview", title: "Overview" },
  { id: "workflow", title: "Workflow" },
  { id: "design", title: "Design" }, // reviewed drafts go here
];

const PAGES = [
  {
    slug: "overview",
    file: "overview.html",
    title: "Atrium 개요",
    desc: "Atrium이 무엇이고 지금 무엇이 구현돼 있는가 — 브레인 · 콘솔 · MCP",
    group: "overview",
    sources: [
      "docs/official/PRD.md",
      "docs/official/ARCHITECTURE.md",
      "atrium/core/contracts/ids.py",
      "atrium/core/registry/types/",
      "atrium/core/registry/mcp.py",
      "atrium/app/mcp/tools.py",
      "atrium/app/web/routes.py",
      "atrium/app/web/nav.py",
      "atrium/cli/main.py",
    ],
    updatedAt: "2026-11-27",
  },
];

window.ATRIUM_DOCS = { GROUPS, PAGES };
