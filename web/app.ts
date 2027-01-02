// Everything that comes from the API may quote a hostile pull request:
// it reaches the page only through textContent.

interface Summary {
  id: string;
  pr_url: string;
  status: string;
  verdict: string | null;
  created_at: string;
}

interface Run extends Summary {
  ruleset: string;
  base_sha: string | null;
  head_sha: string | null;
  finished_at: string | null;
  error: string | null;
  files: { path: string; change: string; old_path: string | null }[];
  skipped_rules: string[];
}

interface Violation {
  rule_id: string;
  file: string;
  line: number;
  reason: string;
  evidence: string;
}

const byId = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const login = byId<HTMLFormElement>("login");
const tokenInput = byId<HTMLInputElement>("token");
const nav = byId("nav");
const message = byId("message");
const view = byId("view");

function el(tag: string, ...children: (Node | string)[]): HTMLElement {
  const node = document.createElement(tag);
  for (const child of children) {
    // append() turns a string into a text node, never into markup.
    node.append(child);
  }
  return node;
}

function link(href: string, text: string): HTMLElement {
  const a = el("a", text);
  a.setAttribute("href", href);
  return a;
}

function table(headers: string[], rows: (Node | string)[][]): HTMLElement {
  return el(
    "table",
    el("tr", ...headers.map((h) => el("th", h))),
    ...rows.map((row) => el("tr", ...row.map((cell) => el("td", cell)))),
  );
}

function verdict(value: string | null): HTMLElement {
  const span = el("span", value ?? "-");
  if (value) span.className = value;
  return span;
}

class Unauthorized extends Error {}

async function api<T>(path: string, body?: object): Promise<T> {
  const headers: Record<string, string> = {
    Authorization: `Bearer ${sessionStorage.getItem("token")}`,
  };
  if (body) headers["Content-Type"] = "application/json";
  const response = await fetch(`/api/v1${path}`, {
    method: body ? "POST" : "GET",
    headers,
    body: body && JSON.stringify(body),
  });
  if (response.status === 401) throw new Unauthorized("Invalid token");
  const data = await response.json();
  if (!response.ok) throw new Error(data.error.message);
  return data as T;
}

async function runList(): Promise<Node[]> {
  const { runs } = await api<{ runs: Summary[] }>("/runs");
  if (!runs.length) return [el("p", "No runs yet.")];
  return [
    el("h2", "Latest runs"),
    table(
      ["Pull request", "Status", "Verdict", "Created (UTC)"],
      runs.map((run) => [
        link(`#${run.id}`, run.pr_url),
        run.status,
        verdict(run.verdict),
        run.created_at,
      ]),
    ),
  ];
}

async function runDetail(id: string): Promise<Node[]> {
  const [run, { violations }] = await Promise.all([
    api<Run>(`/runs/${id}`),
    api<{ violations: Violation[] }>(`/runs/${id}/violations`),
  ]);

  const rerun = el("button", "Re-run") as HTMLButtonElement;
  rerun.onclick = async () => {
    rerun.disabled = true;
    try {
      const created = await api<{ id: string }>("/runs", {
        pr_url: run.pr_url,
        ruleset: run.ruleset,
      });
      location.hash = created.id;
    } catch (error) {
      rerun.disabled = false;
      fail(error);
    }
  };

  const nodes: Node[] = [
    el("h2", run.pr_url),
    table(
      ["Field", "Value"],
      [
        ["Status", run.status],
        ["Verdict", verdict(run.verdict)],
        ["Created (UTC)", run.created_at],
        ["Finished (UTC)", run.finished_at ?? "-"],
        ["Base", run.base_sha ?? "-"],
        ["Head", run.head_sha ?? "-"],
        ["Ruleset", run.ruleset],
        ["Skipped rules", run.skipped_rules.join(", ") || "-"],
        ["Error", run.error ?? "-"],
      ],
    ),
    el("p", rerun),
    el("h2", "Violations"),
  ];
  if (violations.length) {
    nodes.push(
      table(
        ["Rule", "File", "Line", "Reason", "Evidence"],
        violations.map((v) => [
          v.rule_id,
          v.file,
          v.line ? String(v.line) : "-",
          v.reason,
          el("pre", v.evidence),
        ]),
      ),
    );
  } else {
    // An empty list on a run that was not audited is not a pass.
    nodes.push(el("p", run.status === "done" ? "None." : "Not audited."));
  }
  nodes.push(el("h2", "Changed files"));
  nodes.push(
    run.files.length
      ? table(
          ["Change", "File", "Old path"],
          run.files.map((f) => [f.change, f.path, f.old_path ?? "-"]),
        )
      : el("p", "None."),
  );
  if (run.status === "queued" || run.status === "running") {
    timer = setTimeout(show, 3000);
  }
  return nodes;
}

let timer: number | undefined;
let latest = 0;

function fail(error: unknown): void {
  if (error instanceof Unauthorized) {
    sessionStorage.removeItem("token");
    login.hidden = false;
    nav.hidden = true;
    view.replaceChildren();
  }
  message.textContent = error instanceof Error ? error.message : "Request failed";
}

async function show(): Promise<void> {
  clearTimeout(timer);
  const request = ++latest;
  const loggedIn = sessionStorage.getItem("token") !== null;
  login.hidden = loggedIn;
  nav.hidden = !loggedIn;
  if (!loggedIn) {
    view.replaceChildren();
    return;
  }
  const id = location.hash.slice(1);
  try {
    const nodes = await (/^[0-9a-f]{32}$/.test(id) ? runDetail(id) : runList());
    // A slower, older request must not overwrite a newer screen.
    if (request !== latest) return;
    message.textContent = "";
    view.replaceChildren(...nodes);
  } catch (error) {
    if (request === latest) fail(error);
  }
}

login.onsubmit = (event) => {
  event.preventDefault();
  sessionStorage.setItem("token", tokenInput.value.trim());
  tokenInput.value = "";
  message.textContent = "";
  show();
};

byId("logout").onclick = () => {
  sessionStorage.removeItem("token");
  message.textContent = "";
  show();
};

window.onhashchange = () => show();
show();
