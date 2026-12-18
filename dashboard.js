const STATUS = {
  "Matched":                        {cls:"st-Matched",   label:"Matched"},
  "Mismatched":                     {cls:"st-Mismatched",label:"One field differs"},
  "Multiple Mismatches":            {cls:"st-Multiple",  label:"Several fields differ"},
  "Missing in Purchase Register":   {cls:"st-MissingPR", label:"Not in your books"},
  "Missing in GSTR-2B":             {cls:"st-Missing2B", label:"Not in GSTR-2B"},
  "Duplicate in Purchase Register": {cls:"st-Duplicate", label:"Booked twice"},
};
const COLORS = {matched:"#2E7D5B", ink:"#1C2A44", amber:"#C08A1E", red:"#B23A3A"};
const inr = v => v == null || isNaN(v) ? "" : "₹" + Number(v).toLocaleString("en-IN",{minimumFractionDigits:2, maximumFractionDigits:2});
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
let ROWS = [], FILTER = "all";

fetch(`/api/runs/${UPLOAD_ID}/results`).then(r => r.json()).then(({summary, rows}) => {
  ROWS = rows.map((r, i) => ({...r, _i:i}));
  lead(summary); strip(); legendAndFilters(summary); table(); charts(summary);
});

function lead(s){
  document.getElementById("lead-matched").textContent = s.matched;
  document.getElementById("lead-total").textContent = s.total_2b;
  if (s.itc_at_risk > 0)
    document.getElementById("lead-risk").textContent = `About ${inr(s.itc_at_risk)} of input tax credit needs attention.`;
}
function strip(){
  const el = document.getElementById("strip"), n = ROWS.length;
  // scale cells so 50 or 5,000 records both fit in a few rows
  const [w, h, g] = n <= 120 ? [18, 34, 2] : n <= 600 ? [8, 26, 1] : n <= 2000 ? [4, 22, 1] : [3, 18, 0];
  el.style.setProperty("--cell", w + "px"); el.style.setProperty("--cell-h", h + "px"); el.style.setProperty("--gap", g + "px");
  el.innerHTML = ROWS.map(r => `<button class="${STATUS[r.status].cls}" data-i="${r._i}"
     title="${esc(r.invoice_2b || r.invoice_pr)}: ${esc(STATUS[r.status].label)}"
     aria-label="${esc(r.invoice_2b || r.invoice_pr)}, ${esc(STATUS[r.status].label)}"></button>`).join("");
  el.onclick = e => { if (e.target.dataset.i) detail(ROWS[e.target.dataset.i]); };
}
function legendAndFilters(s){
  const c = s.status_counts;
  document.getElementById("legend").innerHTML = Object.entries(STATUS).filter(([k]) => c[k])
    .map(([k,v]) => `<span><i class="${v.cls}"></i>${v.label} <span class="mono">${c[k]}</span></span>`).join("");
  const f = document.getElementById("filters");
  const issues = s.total_rows - (c["Matched"] || 0);
  const opts = [["issues", `Needs attention (${issues})`], ["all", `All (${s.total_rows})`],
    ...Object.entries(STATUS).filter(([k]) => c[k] && k !== "Matched").map(([k,v]) => [k, `${v.label} (${c[k]})`]),
    ["Matched", `Matched (${c["Matched"] || 0})`]];
  FILTER = "issues";
  f.innerHTML = opts.map(([k,l]) => `<button role="tab" data-k="${esc(k)}" aria-selected="${k===FILTER}">${l}</button>`).join("");
  f.onclick = e => { const k = e.target.dataset.k; if (!k) return; FILTER = k;
    f.querySelectorAll("button").forEach(b => b.setAttribute("aria-selected", b.dataset.k === k)); table(); };
  document.getElementById("search").oninput = table;
}
function table(){
  const q = document.getElementById("search").value.trim().toLowerCase();
  const rows = ROWS.filter(r => (FILTER === "all" || (FILTER === "issues" ? r.status !== "Matched" : r.status === FILTER))
    && (!q || [r.invoice_2b, r.invoice_pr, r.gstin_2b, r.gstin_pr, r.vendor_2b, r.vendor_pr].join(" ").toLowerCase().includes(q)));
  const both = (a, b, mono) => a === b || !b ? `<span class="${mono}">${esc(a || b)}</span>`
    : !a ? `<span class="${mono}">${esc(b)}</span>`
    : `<span class="${mono}">${esc(a)}</span><br><span class="${mono} diff">${esc(b)}</span>`;
  document.querySelector("#results tbody").innerHTML = rows.map(r => `
    <tr class="clickable" data-i="${r._i}">
      <td><span class="pill"><i class="${STATUS[r.status].cls}"></i>${STATUS[r.status].label}</span>
          ${r.status !== "Matched" ? `<span class="why">${esc((r.mismatch_fields||[]).join(", "))}</span>` : ""}</td>
      <td>${both(r.invoice_2b, r.invoice_pr, "mono")}</td>
      <td>${esc(r.vendor_2b || r.vendor_pr)}</td>
      <td>${both(r.gstin_2b, r.gstin_pr, "mono")}</td>
      <td>${both(r.date_2b, r.date_pr, "mono")}</td>
      <td class="num">${inr(r.gst_2b)}</td>
      <td class="num ${r.gst_diff && Math.abs(r.gst_diff) > 1 ? "diff" : ""}">${inr(r.gst_pr)}</td>
    </tr>`).join("") || `<tr><td colspan="7" class="muted">No records match this filter.</td></tr>`;
  document.querySelector("#results tbody").onclick = e => { const tr = e.target.closest("tr[data-i]"); if (tr) detail(ROWS[tr.dataset.i]); };
}
function detail(r){
  const f = r.mismatch_fields || [];
  const line = (lab, a, b, key) => `<tr class="${f.includes(key) ? "bad" : ""}"><th>${lab}</th><td>${esc(a)}</td><td>${esc(b)}</td></tr>`;
  document.getElementById("detail-body").innerHTML = `
    <h2><span class="pill"><i class="${STATUS[r.status].cls}"></i>${esc(r.invoice_2b || r.invoice_pr)}</span></h2>
    <p class="muted mb-1">${esc(r.vendor_2b || r.vendor_pr)} · ${STATUS[r.status].label}</p>
    <table class="cmp"><thead><tr><th></th><th>GSTR-2B</th><th>Your books</th></tr></thead><tbody>
      ${line("GSTIN", r.gstin_2b, r.gstin_pr, "GSTIN")}
      ${line("Invoice no", r.invoice_2b, r.invoice_pr, "Invoice Number")}
      ${line("Date", r.date_2b, r.date_pr, "Invoice Date")}
      ${line("GST", inr(r.gst_2b), inr(r.gst_pr), "GST Amount")}
      ${line("Vendor", r.vendor_2b, r.vendor_pr, "Vendor Name")}
    </tbody></table>
    <p>${esc(r.reason)}</p>
    <button class="btn btn-sm btn-ink mb-2" id="askwhy">Ask the assistant what to do</button>`;
  const d = document.getElementById("detail"); d.showModal();
  document.getElementById("askwhy").onclick = () => { d.close(); ask(`Explain invoice ${r.invoice_2b || r.invoice_pr} and what I should do`); };
}
function charts(s){
  Chart.defaults.font.family = '"IBM Plex Sans", sans-serif'; Chart.defaults.color = "#4A5A75";
  const fm = Object.entries(s.field_mismatch_counts).sort((a, b) => b[1] - a[1]);
  new Chart(document.getElementById("fieldChart"), {type:"bar",
    data:{labels: fm.map(x => x[0]), datasets:[{data: fm.map(x => x[1]), backgroundColor: COLORS.amber}]},
    options:{indexAxis:"y", plugins:{legend:{display:false}}, scales:{x:{ticks:{precision:0}, grid:{color:"#EDF1F6"}}, y:{grid:{display:false}}}}});
  const vi = Object.entries(s.vendors_with_issues).sort((a, b) => b[1] - a[1]).slice(0, 8);
  new Chart(document.getElementById("vendorChart"), {type:"bar",
    data:{labels: vi.map(x => x[0]), datasets:[{data: vi.map(x => x[1]), backgroundColor: COLORS.ink}]},
    options:{indexAxis:"y", plugins:{legend:{display:false}}, scales:{x:{ticks:{precision:0}, grid:{color:"#EDF1F6"}}, y:{grid:{display:false}}}}});
}

/* ---------- chat ---------- */
const log = document.getElementById("chatlog");
function md(t){  // minimal, safe markdown: bold, italics, bullet lists, line breaks
  let h = esc(t).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\*(.+?)\*/g, "<em>$1</em>");
  h = h.replace(/(^|\n)- (.+)/g, "$1<li>$2</li>").replace(/(<li>.*<\/li>)(?!\n?<li>)/gs, "<ul>$1</ul>");
  return h.replace(/\n/g, "<br>").replace(/<\/li><br>/g, "</li>");
}
function push(cls, html){ const d = document.createElement("div"); d.className = `msg ${cls}`; d.innerHTML = html; log.appendChild(d); log.scrollTop = log.scrollHeight; return d; }
async function ask(q){
  push("user", esc(q));
  const wait = push("bot", "<span class='muted'>Checking the results…</span>");
  try {
    const r = await fetch(`/api/runs/${UPLOAD_ID}/chat`, {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({question:q})});
    const j = await r.json();
    wait.innerHTML = md(j.answer || j.error) + (j.mode === "offline" ? `<span class="mode">${j.warning ? esc(j.warning) : "Answered offline (no LLM key configured)."}</span>` : "");
  } catch { wait.textContent = "Couldn't reach the server. Check that ReconX is running and try again."; }
  log.scrollTop = log.scrollHeight;
}
document.getElementById("chatform").onsubmit = e => { e.preventDefault(); const i = document.getElementById("q"); if (i.value.trim()) { ask(i.value.trim()); i.value = ""; } };
document.getElementById("suggest").onclick = e => { if (e.target.tagName === "BUTTON") ask(e.target.textContent); };
