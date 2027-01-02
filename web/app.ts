// Everything that comes from the API may quote a hostile pull request:
// it reaches the page only through textContent.

interface Summary {
  id: string;
  pr_url: string;
  status: string;
  result: string | null;
  created_at: string;
}

interface Run extends Summary {
  ruleset: string;
  base_sha: string | null;
  head_sha: string | null;
  finished_at: string | null;
  error: string | null;
  files: ChangedFile[];
  skipped_rules: string[];
  steps: Step[];
  model: string | null;
  prompt_version: string | null;
  cost_usd: number;
}

interface ChangedFile {
  path: string;
  change: string;
  old_path: string | null;
  id: string | null;
}

interface Step {
  name: string;
  ms: number;
  outcome?: string;
  rules?: Record<string, string>;
}

interface Violation {
  rule_id: string;
  file: string;
  line: number;
  reason: string;
  evidence: string;
  side: string;
  severity: number;
}

interface FileView extends ChangedFile {
  run_id: string;
  diff: {
    rows: [string, number | null, number | null, string][];
    truncated: boolean;
    note: string;
  };
  rules: { id: string; description: string; outcome: string; examined: string[] }[];
  findings: Violation[];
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

function resultBadge(value: string | null): HTMLElement {
  const span = el("span", value ?? "-");
  if (value) span.className = value;
  return span;
}

class Unauthorized extends Error {}

async function api<T>(path: string, body?: object): Promise<T> {
  const headers: Record<string, string> = {
    Authorization: `Bearer ${localStorage.getItem("token")}`,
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
      ["Pull request", "Status", "Result", "Created (UTC)"],
      runs.map((run) => [
        link(`/#${run.id}`, run.pr_url),
        run.status,
        resultBadge(run.result),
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
        ["Result", resultBadge(run.result)],
        ["Model", run.model ?? "-"],
        ["Prompt version", run.prompt_version ?? "-"],
        ["Model cost (USD)", run.cost_usd.toFixed(4)],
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
        ["Rule", "Severity", "File", "Line", "Reason", "Evidence"],
        violations.map((v) => [
          v.rule_id,
          v.severity.toFixed(1),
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
          run.files.map((f) => [
            f.change,
            f.id ? link(fileUrl(f.path, f.id), f.path) : f.path,
            f.old_path ?? "-",
          ]),
        )
      : el("p", "None."),
  );
  if (run.files.some((f) => !f.id)) {
    nodes.push(el("p", "The content of these files was not kept: this run is older than the file view."));
  }
  nodes.push(el("h2", "Validation flow"), flow(run));
  if (run.status === "queued" || run.status === "running") {
    timer = setTimeout(show, 3000);
  }
  return nodes;
}

// The name in the address is only for reading; the id finds the file.
function fileUrl(path: string, id: string): string {
  let name = path.replaceAll("/", "~").replace(/[^A-Za-z0-9._~-]/g, "_");
  if (/^(\.{1,2}|api|health|panel|webhooks)$/.test(name)) name += "_";
  return `/${name}/${id}`;
}

function outcome(value: string): HTMLElement {
  const span = el("span", value.replaceAll("_", " "));
  span.className = value;
  return span;
}

function flow(run: Run): HTMLElement {
  if (!run.steps.length) return el("p", "Not recorded for this run.");
  return table(
    ["#", "Step", "Outcome", "Duration"],
    run.steps.map((step, index) => [
      String(index + 1),
      step.name,
      step.rules
        ? el(
            "div",
            ...Object.entries(step.rules).map(([rule, result]) =>
              el("div", `${rule}: `, outcome(result)),
            ),
          )
        : (step.outcome ?? "-"),
      `${step.ms} ms`,
    ]),
  );
}

function finding(v: Violation): string {
  return `${v.rule_id} (severity ${v.severity.toFixed(1)}, ${v.reason.replaceAll("_", " ")}): ${v.evidence}`;
}

function diffTable(file: FileView): HTMLElement {
  const body = el("table");
  body.className = "diff";
  for (const [kind, before, after, text] of file.diff.rows) {
    const marks = file.findings.filter(
      (v) => v.line && v.line === (v.side === "old" ? before : after),
    );
    const cells = [
      el("td", before === null ? "" : String(before)),
      el("td", after === null ? "" : String(after)),
      el("td", kind === "@" ? "..." : `${kind} ${text}`),
    ];
    cells[0].className = cells[1].className = "number";
    const row = el("tr", ...cells);
    if (marks.length) row.className = "marked";
    else if (kind === "+") row.className = "add";
    else if (kind === "-") row.className = "del";
    body.append(row);
    for (const v of marks) {
      const cell = el("td", finding(v)) as HTMLTableCellElement;
      cell.colSpan = 3;
      const note = el("tr", cell);
      note.className = "finding";
      body.append(note);
    }
  }
  return body;
}

async function fileDetail(id: string): Promise<Node[]> {
  const file = await api<FileView>(`/files/${id}`);
  document.title = `${file.path} - FangerGate`;
  const nodes: Node[] = [
    el("p", link(`/#${file.run_id}`, "Back to the run")),
    el("h2", file.path),
    el("p", file.old_path ? `${file.change}, was ${file.old_path}` : file.change),
    el("h2", "Rules"),
    table(
      ["Rule", "Outcome", "What it examined"],
      file.rules.map((rule) => [
        el("div", rule.id, el("div", el("small", rule.description))),
        outcome(rule.outcome),
        rule.examined.length
          ? el("ul", ...rule.examined.map((text) => el("li", text)))
          : "-",
      ]),
    ),
  ];
  const unplaced = file.findings.filter((v) => !v.line);
  if (unplaced.length) {
    nodes.push(el("h2", "Findings about the whole file"));
    nodes.push(el("ul", ...unplaced.map((v) => el("li", finding(v)))));
  }
  nodes.push(el("h2", "Code"));
  if (file.diff.note) nodes.push(el("p", file.diff.note));
  if (file.diff.truncated) {
    nodes.push(el("p", "Truncated: not everything is shown."));
  }
  if (file.diff.rows.length) {
    nodes.push(el("p", "Columns: old line, new line, code."), diffTable(file));
  }
  return nodes;
}

let timer: number | undefined;
let latest = 0;

function fail(error: unknown): void {
  if (error instanceof Unauthorized) {
    localStorage.removeItem("token");
    login.hidden = false;
    nav.hidden = true;
    view.replaceChildren();
  }
  message.textContent = error instanceof Error ? error.message : "Request failed";
}

async function show(): Promise<void> {
  clearTimeout(timer);
  const request = ++latest;
  const loggedIn = localStorage.getItem("token") !== null;
  login.hidden = loggedIn;
  nav.hidden = !loggedIn;
  if (!loggedIn) {
    view.replaceChildren();
    return;
  }
  const id = location.hash.slice(1);
  const file = location.pathname.match(/^\/[^/]+\/([0-9a-f-]{36})$/);
  try {
    const nodes = await (file
      ? fileDetail(file[1])
      : /^[0-9a-f]{32}$/.test(id)
        ? runDetail(id)
        : runList());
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
  localStorage.setItem("token", tokenInput.value.trim());
  tokenInput.value = "";
  message.textContent = "";
  show();
};

byId("logout").onclick = () => {
  localStorage.removeItem("token");
  message.textContent = "";
  show();
};

window.onhashchange = () => show();
show();
