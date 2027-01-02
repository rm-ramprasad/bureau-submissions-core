// Customers pages (owner 2026-12-03): the customer tables, read-only. customers.html searches the sanctions;
// customer.html shows one in tabs that follow the input workbook's sheets (owner 2026-12-06: the layout comes from
// the API, canonical/types/<type>/customer_page.yaml), lists as tables, plus its change history.
const KIND_LABELS = { INDIVIDUAL: "Person (consumer)", ENTITY: "Business (commercial)" };
const ENTITY_LABELS = { dm_sanction: "Sanction", dm_sanction_account: "Loan account", dm_sanction_holder: "Holders",
                        dm_sanction_identifier: "IDs", dm_sanction_phone: "Phones", dm_sanction_email: "Emails",
                        dm_sanction_address: "Addresses", dm_sanction_guarantor: "Guarantors",
                        dm_sanction_relationship: "Related parties", dm_sanction_security: "Security",
                        dm_sanction_cheque: "Dishonoured cheques", dm_sanction_nesl_security: "NeSL securities" };
const BOOKKEEPING = new Set(["is_active", "first_load_id", "last_load_id", "updated_at", "account_id", "seq",
                             "holder_seq", "party_kind", "load_id", "sanction_id", "sanction_ref_key"]);
const HOLDER_LISTS = new Set(["identifiers", "phones", "emails", "addresses"]);
const blank = (v) => v === null || v === undefined || v === "";
const norm = (v) => (blank(v) || (typeof v === "string" && !v.trim()) ? null : v);
const clone = (x) => JSON.parse(JSON.stringify(x));
// Indian grouping (10,00,000) and words (Ten Lakh), as the sanction documents write amounts
const indian = (n) => n.toLocaleString("en-IN", { maximumFractionDigits: 2 });
const ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
              "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"];
const TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"];
const twoDigits = (n) => (n < 20 ? ONES[n] : `${TENS[Math.floor(n / 10)]} ${ONES[n % 10]}`.trim());
const rupeeWords = (amount) => {
  let n = Math.floor(Math.abs(amount));
  if (n === 0) return "Zero";
  const parts = [];
  for (const [size, name] of [[10000000, "Crore"], [100000, "Lakh"], [1000, "Thousand"], [100, "Hundred"]]) {
    const q = Math.floor(n / size);
    if (q) { parts.push(`${q >= 100 ? rupeeWords(q) : twoDigits(q)} ${name}`); n %= size; }
  }
  if (n) parts.push(twoDigits(n));
  return parts.join(" ");
};

// The filled fields of a row, as [label, value] pairs (empty fields are left out).
const facts = (row) => Object.entries(row || {})
  .filter(([k, v]) => !BOOKKEEPING.has(k) && v !== null && v !== "" && k !== "sanction_reference_number")
  .map(([k, v]) => [F.title(k), typeof v === "boolean" ? (v ? "Yes" : "No") : String(v)]);

document.addEventListener("alpine:init", () => {
  Alpine.data("customersPage", () => ({
    data: null,
    q: F.param("q") || "",
    kind: F.param("kind") || "",
    busy: false,
    kinds: [{ value: "", label: "All" }, { value: "INDIVIDUAL", label: "Consumer" }, { value: "ENTITY", label: "Commercial" }],

    fixes: [],  // open "Ask Credit to fix" requests (#253), for everyone who may see sanctions

    init() {
      this.search(Number(F.param("page")) || 1);
      Api.get("/fix-requests", { tenant_id: this.$store.app.tenant || "" }).then((r) => { this.fixes = r.requests; })
        .catch(() => {});
    },
    kindLabel: (k) => KIND_LABELS[k] || k,
    pages() { return this.data ? Math.max(1, Math.ceil(this.data.total / this.data.page_size)) : 1; },
    heading() {
      if (!this.data) return "Customer records";
      return `${F.num(this.data.total)} customer record${this.data.total === 1 ? "" : "s"}${this.data.q ? " found" : ""}`;
    },

    async search(page) {
      this.busy = true;
      try {
        this.data = await Api.get("/customers", { tenant_id: this.$store.app.tenant || "", q: this.q.trim(),
                                                 kind: this.kind, page });
        history.replaceState(null, "", F.url("customers.html", { q: this.q.trim(), kind: this.kind,
                                                                 page: page > 1 ? page : "" }));
      } catch (e) { App.error(e); } finally { this.busy = false; }
    },
  }));

  Alpine.data("customerPage", () => ({
    d: null,
    hist: null,
    tab: 0,
    docs: null,  // LOS documents tab
    subs: null,  // Submission entries tab (#253)
    fixes: [],  // Ask Credit to fix (#253): this sanction's requests
    askOpen: false,
    fixField: "",
    fixNote: "",
    fixBusy: false,
    docTemplate: "",
    docGuarantor: "",
    docBusy: false,
    facts,

    los: null,        // LOS (L1-4): may this sanction be changed, by whom, which fields (null = module off)
    editing: false,
    draft: null,      // the maker's edits: { sanction: {...}, lists: { name: [rows] } }
    sending: false,
    issues: null,     // L2-3: the upload's checks on the draft ({issues, errors, warnings}); null = not run yet
    issuesFor: "",    // the draft they were run on: a warning-only result lets the same draft be sent

    creating: !!F.param("new"),   // L2-2: a new sanction (customer.html?new=1)

    async init() {
      // owner 2026-12-26 (form 4/4): the draft is kept in this browser as the maker types; leaving with unsent
      // changes asks first
      this.$watch("draft", () => this.saveDraft());
      window.addEventListener("beforeunload", (e) => {
        if (this.editing && !this.sending && this.changedCount()) { e.preventDefault(); e.returnValue = ""; }
      });
      if (this.creating) return this.initNew();
      try {
        this.d = await Api.get(`/customers/${F.param("id")}`, { tenant_id: this.$store.app.tenant || "" });
      } catch (e) { App.error(e); }
      await Promise.all([this.loadLos(), this.loadFixes()]);
    },
    // a blank sanction with the commercial tabs, straight into the form
    async initNew() {
      try {
        const form = await Api.get("/los/new-sanction");
        this.los = form;
        this.d = { sanction: { party_kind: "ENTITY", sanction_reference_number: "" }, holders: [], holder_lists: {},
                   lists: {}, accounts: [], uploads: {}, submission_type: form.submission_type, layout: form.layout,
                   codes: form.codes };
        if (form.editable) this.startEdit();  // offers a kept draft
      } catch (e) { App.error(e); }
    },
    async loadLos() {
      try { this.los = await Api.get(`/los/sanctions/${F.param("id")}/edit`); } catch { this.los = null; }
    },

    // ---------------------------------------------------------------- LOS change form (credit makers)
    canPropose() { return !!this.los?.editable && this.los.roles.includes("CREDIT_MAKER"); },
    isEditable(name) { return !!this.los?.fields.sanction.includes(name); },
    fullList(name) {
      if (name === "holders") return this.d.holders;
      if (HOLDER_LISTS.has(name)) return this.d.holder_lists[name] || [];
      return this.d.lists[name] || [];
    },
    startEdit() {
      const lists = {};
      for (const t of this.tabs()) for (const tb of t.tables) if (!tb.readonly) lists[tb.list] = clone(this.fullList(tb.list));
      this.draft = { sanction: clone(this.d.sanction), lists };
      this.editing = true;
      this.offerDraft();
    },
    stopEdit(sent = false) {
      if (!sent && this.changedCount() && !confirm("Discard your changes? The draft kept in this browser is deleted too.")) return;
      this.clearDraft();
      if (this.creating) { location.href = "customers.html"; return; }
      this.editing = false; this.draft = null; this.issues = null;
    },
    // ------------------------------------------------ draft kept in this browser (owner 2026-12-26, form 4/4)
    draftSavedAt: "",
    draftKey() {
      const who = `${this.$store.app.tenant || ""}`;
      return this.creating ? `los-draft:${who}:new` : `los-draft:${who}:${F.param("id")}`;
    },
    saveDraft() {
      clearTimeout(this._draftTimer);
      this._draftTimer = setTimeout(() => {
        if (!this.editing || !this.draft || this._offering) return;
        if (!this.changedCount()) { localStorage.removeItem(this.draftKey()); this.draftSavedAt = ""; return; }
        const at = new Date();
        try {
          localStorage.setItem(this.draftKey(), JSON.stringify({ at: at.toISOString(), row_version: this.los?.row_version ?? null,
                                                                 copied_from: this.copiedFrom, draft: this.draft }));
          this.draftSavedAt = at.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
        } catch { this.draftSavedAt = ""; }  // storage full or off: the form still works
      }, 800);
    },
    clearDraft() { try { localStorage.removeItem(this.draftKey()); } catch { /* nothing kept */ } this.draftSavedAt = ""; },
    offerDraft() {
      let saved = null;
      try { saved = JSON.parse(localStorage.getItem(this.draftKey()) || "null"); } catch { saved = null; }
      if (!saved?.draft) return;
      const when = new Date(saved.at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
      const moved = !this.creating && saved.row_version !== null && saved.row_version !== this.los?.row_version;
      const ask = `A draft from ${when} is kept in this browser.` + (moved ? " The sanction has been changed since then: "
        + "check every value before sending." : "") + "\n\nRestore it? (Cancel deletes the draft.)";
      this._offering = true;
      if (confirm(ask)) {
        this.draft = saved.draft;
        this.copiedFrom = saved.copied_from || null;
        App.flash("Draft restored.");
      } else this.clearDraft();
      this._offering = false;
    },
    // ------------------------------------------------ copy from an existing sanction (owner 2026-12-26)
    copyOpen: false, copyQ: "", copyHits: [], copiedFrom: null,
    async copySearch() {
      try {
        const out = await Api.get("/customers", { tenant_id: this.$store.app.tenant || "", q: this.copyQ.trim(), kind: "ENTITY" });
        this.copyHits = out.customers;
      } catch (e) { App.error(e); }
    },
    async copyFrom(hit) {
      if (this.changedCount() && !confirm("Replace what you have entered with a copy of this sanction?")) return;
      let src;
      try { src = await Api.get(`/customers/${hit.sanction_id}`, { tenant_id: this.$store.app.tenant || "" }); }
      catch (e) { App.error(e); return; }
      const ref = this.draft.sanction.sanction_reference_number || "";
      const sanction = { party_kind: "ENTITY", sanction_reference_number: ref };
      for (const k of this.los.fields.sanction) if (k in src.sanction && k !== "sanction_reference_number") sanction[k] = src.sanction[k];
      const lists = {};
      for (const t of this.tabs()) for (const tb of t.tables) {
        if (tb.readonly) continue;
        const allowed = this.los.fields.lists[this.los.fields.list_names[tb.list]] || [];
        const rows = tb.list === "holders" ? src.holders : HOLDER_LISTS.has(tb.list) ? src.holder_lists[tb.list] : src.lists[tb.list];
        lists[tb.list] = (rows || []).map((r) => Object.fromEntries(allowed.filter((k) => k in r).map((k) => [k, r[k]])));
      }
      this.draft = { sanction, lists };
      this.copiedFrom = hit.sanction_reference_number;
      this.copyOpen = false; this.issues = null; this.issuesFor = "";
      App.flash(`Copied from ${hit.sanction_reference_number}. Change what differs; the new sanction is not linked to it.`);
      this.recheck();
    },
    editRows(tb) {
      const rows = this.draft.lists[tb.list] || [];
      return HOLDER_LISTS.has(tb.list) ? rows.filter((r) => r.holder_seq === 0) : rows;
    },
    addRow(tb) {
      const rows = this.draft.lists[tb.list];
      const seq = Math.max(0, ...rows.map((r) => (HOLDER_LISTS.has(tb.list) && r.holder_seq !== 0 ? 0 : r.seq || 0))) + 1;
      rows.push(HOLDER_LISTS.has(tb.list) ? { holder_seq: 0, seq } : tb.list === "securities" ? { seq, currency: "INR" } : { seq });
      return rows[rows.length - 1];
    },
    // owner 2026-12-25 (#238): one Security list; a NeSL_Security row of an earlier upload is copied into it
    copyNesl(old, target) {
      const rows = this.draft.lists.securities;
      const row = target === "new" ? this.addRow({ list: "securities" }) : rows.find((r) => String(r.seq) === String(target));
      if (!row) return;
      const nesl = { security_type_text: old.security_type, charge_created_date: old.charge_created_date,
                     charge_type: old.charge_type, asset_type: old.asset_type, asset_id: old.asset_id,
                     description: old.description, roc_charge_id: old.roc_charge_id, cersai_id: old.cersai_id,
                     remarks: old.remarks, location: old.location };
      for (const [k, v] of Object.entries(nesl)) if (!blank(v)) row[k] = v;
      for (const k of ["security_value", "valuation_date"]) if (blank(row[k]) && !blank(old[k])) row[k] = old[k];
      App.flash(target === "new" ? "Added as a new security row: pick its classification and type." :
                `Copied into security row ${target}.`, "ok");
    },
    removeRow(tb, row) {
      const rows = this.draft.lists[tb.list];
      rows.splice(rows.indexOf(row), 1);
    },
    options(f, current) {
      const known = Object.entries(this.d.codes?.[f.code_list] || {});
      if (!blank(current) && !known.some(([k]) => k === String(current))) known.push([String(current), String(current)]);
      return known;
    },
    // only what the maker changed: borrower fields one by one, a list as a whole
    changes() {
      const out = { sanction: {}, lists: {} };
      for (const name of this.los.fields.sanction) {
        const was = norm(this.d.sanction[name]), now = norm(this.draft.sanction[name]);
        if (String(was ?? "") !== String(now ?? "")) out.sanction[name] = now;
      }
      for (const [name, rows] of Object.entries(this.draft.lists)) {
        const table = this.los.fields.list_names[name];
        const allowed = this.los.fields.lists[table];
        if (!allowed) continue;
        const pick = (r) => Object.fromEntries(allowed.map((k) => [k, norm(r[k] ?? null)]));
        const now = rows.map(pick), was = this.fullList(name).map(pick);
        if (JSON.stringify(now) !== JSON.stringify(was)) out.lists[table] = now;
      }
      return out;
    },
    changedCount() {
      if (!this.draft) return 0;
      const c = this.changes();
      return Object.keys(c.sanction).length + Object.keys(c.lists).length;
    },
    // owner 2026-12-26 (form 3/4): fields in groups, wide lists as cards, required progress in the top bar
    fieldGroups(t) {
      const by = Object.fromEntries(t.fields.map((f) => [f.name, f]));
      if (!t.groups?.length) return [{ title: "", fields: t.fields }];
      const used = new Set(t.groups.flatMap((g) => g.names));
      const out = t.groups.map((g) => ({ title: g.title, fields: g.names.map((n) => by[n]).filter(Boolean) }));
      const rest = t.fields.filter((f) => !used.has(f.name));
      return rest.length ? [...out, { title: "Other", fields: rest }] : out;
    },
    columnGroups(tb) {
      const by = Object.fromEntries(tb.columns.map((c) => [c.name, c]));
      if (!tb.groups?.length) return [{ title: "", columns: tb.columns }];
      const used = new Set(tb.groups.flatMap((g) => g.names));
      const out = tb.groups.map((g) => ({ title: g.title, columns: g.names.map((n) => by[n]).filter(Boolean) }));
      const rest = tb.columns.filter((c) => !used.has(c.name));
      return rest.length ? [...out, { title: "Other", columns: rest }] : out;
    },
    aprOf(r) { return (this.los?.apr || []).find((a) => String(a.seq) === String(r.seq)) || null; },  // LOS: calculated APR
    cardRows(tb) { return this.editing && !tb.readonly ? this.editRows(tb) : this.rowsOf(tb); },
    cardNoun(tb) { return { securities: "a security", guarantors: "a guarantor", relationships: "a related party", terms: "terms" }[tb.list] || "a row"; },
    cardTitle(tb, r) {
      const first = tb.summary?.[0], c = tb.columns.find((x) => x.name === first);
      return (c && this.show(c, r[first])) || "New";
    },
    cardSummary(tb, r) {
      return (tb.summary || []).slice(1).map((n) => this.show(tb.columns.find((c) => c.name === n) || {}, r[n]))
        .filter(Boolean).join(" · ");
    },
    cardIssues(tb, row) {
      return (this.issues?.issues || []).filter((x) => x.severity === "ERROR" && x.list === tb.list && x.row === row)
        .reduce((sum, x) => sum + Math.max(1, x.columns.length), 0);
    },
    openCards: {},
    isOpen(tb, n) {
      const key = `${tb.list}-${n}`;
      if (key in this.openCards) return this.openCards[key];
      return !this.editing ? this.rowsOf(tb).length <= 2 : true;  // a long list reads collapsed
    },
    toggleCard(tb, n) { this.openCards = { ...this.openCards, [`${tb.list}-${n}`]: !this.isOpen(tb, n) }; },
    openCard(tb, n) { this.openCards = { ...this.openCards, [`${tb.list}-${n}`]: true }; },
    requiredPairs() {
      if (!this.draft || !this.los?.required) return [];
      const out = [];
      for (const [list, names] of Object.entries(this.los.required)) {
        if (list === "sanction") { for (const n of names) out.push(this.draft.sanction[n]); continue; }
        const rows = this.draft.lists[list];
        if (!rows) continue;
        const own = HOLDER_LISTS.has(list) ? rows.filter((r) => r.holder_seq === 0) : rows;
        for (const r of own) for (const n of names) out.push(r[n]);
      }
      return out;
    },
    requiredTotal() { return this.requiredPairs().length; },
    requiredFilled() { return this.requiredPairs().filter((v) => !blank(norm(v))).length; },
    // owner 2026-12-26 (form 2/4): required marks, each problem under its field, a count on each tab
    isRequired(list, name) { return !!this.los?.required?.[list]?.includes(name); },
    fieldIssue(list, name, row) {
      const i = (this.issues?.issues || []).find((x) => x.list === list && x.columns.includes(name)
        && (row === null ? x.row === null || x.row === undefined : x.row === row));
      if (!i) return "";
      return i.code === "LOS.SECURITY_INCOMPLETE" ? "Required" : i.message.replace(/^[^:]*:\s*/, "");
    },
    fieldSeverity(list, name, row) {
      const i = (this.issues?.issues || []).find((x) => x.list === list && x.columns.includes(name)
        && (row === null ? x.row === null || x.row === undefined : x.row === row));
      return i ? i.severity : "";
    },
    tabIssues(t) {
      const fields = new Set(t.fields.map((f) => f.name)), lists = new Set(t.tables.map((tb) => tb.list));
      return (this.issues?.issues || []).filter((x) => x.severity === "ERROR" && (lists.has(x.list)
        || (x.list === "sanction" && x.columns.some((c) => fields.has(c))))).length;
    },
    checkBody() {
      if (this.creating) return { kind: "NEW", sanction_id: null, changes: this.changes(),
                                  sanction_reference_number: (this.draft.sanction.sanction_reference_number || "").trim() };
      return { kind: "CHANGE", sanction_id: Number(F.param("id")), changes: this.changes() };
    },
    // checks again as the maker leaves a field (quietly: the marks and counts update)
    recheck() {
      clearTimeout(this._recheck);
      this._recheck = setTimeout(async () => {
        if (!this.editing || this.sending) return;
        const body = this.checkBody(), key = JSON.stringify(body);
        if (key === this.issuesFor) return;
        try { this.issues = await Api.post("/los/check", body); this.issuesFor = key; } catch { /* shown on Send */ }
      }, 500);
    },
    // L2-3: run the upload's checks first. Errors stop sending; warnings are shown, and a second click sends.
    async checked(body) {
      const key = JSON.stringify(body);
      if (this.issues && this.issuesFor === key && !this.issues.errors) return true;
      this.sending = true;
      try {
        this.issues = await Api.post("/los/check", body);
        this.issuesFor = key;
      } catch (e) { App.error(e); return false; } finally { this.sending = false; }
      if (this.issues.errors) { App.flash(`${this.issues.errors} problem(s) to fix before sending: see the list above the tabs.`, "error"); return false; }
      if (this.issues.warnings) { App.flash(`${this.issues.warnings} warning(s): see the list. Click Send for approval again to send anyway.`, "warn"); return false; }
      return true;
    },
    async propose(kind) {
      const body = { sanction_id: Number(F.param("id")), kind };
      if (kind === "CHANGE") body.changes = this.changes();
      if (kind === "NEW") {
        Object.assign(body, { sanction_id: null, changes: this.changes(),
                              sanction_reference_number: (this.draft.sanction.sanction_reference_number || "").trim() });
      }
      if (kind !== "CANCEL" && !(await this.checked(body))) return;
      if (kind === "CANCEL" && !confirm("Send a cancellation of this sanction for approval? Once approved, it is no longer reported.")) return;
      this.sending = true;
      try {
        const out = await Api.post("/los/changes", body);
        App.flash(out.message);
        this.clearDraft();
        if (kind === "NEW") { this.editing = false; location.href = `approvals.html?view=mine&id=${out.change_request_id}`; return; }
        this.stopEdit(true);
        await this.loadLos();
      } catch (e) { App.error(e); } finally { this.sending = false; }
    },
    // owner 2026-12-26: Documents is a tab of the layout (panel: documents), with its fields and the documents
    docTabIndex() { return this.tabs().findIndex((t) => t.panel === "documents"); },
    isDocumentsTab() { return typeof this.tab === "number" && this.tabs()[this.tab]?.panel === "documents"; },
    openTab(i) {
      if (this.tabs()[i]?.panel === "documents" && !this.creating && this.los) { this.showDocuments(); return; }
      this.tab = i;
    },
    amountHint(v) {
      const n = Number(String(v ?? "").replace(/,/g, ""));
      if (blank(v) || !Number.isFinite(n)) return "";
      return `₹ ${indian(n)} · ${rupeeWords(n)}`;
    },
    boxSize(f, fallback) { return f.length ? Math.max(6, Math.min(f.length, fallback === 14 ? 24 : 48)) : fallback; },
    async showDocuments() {
      this.tab = this.docTabIndex();
      try { this.docs = await Api.get(`/los/sanctions/${F.param("id")}/documents`); } catch (e) { App.error(e); }
    },
    docPerGuarantor() {
      return !!this.docs?.templates.find((t) => String(t.template_id) === String(this.docTemplate))?.per_guarantor;
    },
    async makeDocument() {
      this.docBusy = true;
      try {
        const out = await Api.post(`/los/sanctions/${F.param("id")}/documents`,
                                   { template_id: this.docTemplate, guarantor_number: this.docPerGuarantor() ? this.docGuarantor : null });
        App.flash(out.message);
        await this.showDocuments();
        const made = this.docs?.documents.find((d) => d.document_id === out.document_id);
        if (made) await this.downloadDocument(made);
      } catch (e) { App.error(e); } finally { this.docBusy = false; }
    },
    async makeAll() {
      this.docBusy = true;
      try {
        const out = await Api.post(`/los/sanctions/${F.param("id")}/documents/all`, {});
        App.flash(out.message);
        await this.showDocuments();
        if (out.document_ids.length) {
          await Api.download(`/los/sanctions/${F.param("id")}/documents/zip`, { ids: out.document_ids.join(",") },
                             out.zip_name);
        }
      } catch (e) { App.error(e); } finally { this.docBusy = false; }
    },
    async downloadDocument(d) {
      try { await Api.download(`/los/documents/${d.document_id}/file`); } catch (e) { App.error(e); }
    },
    openFixes() { return this.fixes.filter((f) => f.state === "OPEN"); },
    async loadFixes() {
      try {
        this.fixes = (await Api.get(`/customers/${F.param("id")}/fix-requests`, { tenant_id: this.$store.app.tenant || "" })).requests;
      } catch { this.fixes = []; }
    },
    async askCredit() {
      this.fixBusy = true;
      try {
        const out = await Api.post(`/customers/${F.param("id")}/fix-requests`,
                                   { tenant_id: this.$store.app.tenant || "", note: this.fixNote, field: this.fixField });
        App.flash(out.message);
        Object.assign(this, { askOpen: false, fixNote: "", fixField: "" });
        await this.loadFixes();
      } catch (e) { App.error(e); } finally { this.fixBusy = false; }
    },
    async closeFix(f) {
      const note = prompt("Why is it closed? (kept in the audit trail)");
      if (!note) return;
      this.fixBusy = true;
      try {
        App.flash((await Api.post(`/fix-requests/${f.fix_request_id}/close`, { tenant_id: this.$store.app.tenant || "", note })).message);
        await this.loadFixes();
      } catch (e) { App.error(e); } finally { this.fixBusy = false; }
    },
    async showSubmissions() {  // #253: Submissions only (the server refuses others)
      this.tab = "submissions";
      if (this.subs) return;
      try {
        this.subs = await Api.get(`/customers/${F.param("id")}/submissions`, { tenant_id: this.$store.app.tenant || "" });
      } catch (e) { App.error(e); }
    },
    async showHistory() {
      this.tab = "history";
      if (this.hist) return;
      try {
        this.hist = await Api.get(`/customers/${F.param("id")}/history`, { tenant_id: this.$store.app.tenant || "" });
      } catch (e) { App.error(e); }
    },

    // the type's tabs; a type without a layout gets one tab with every stored field and list
    tabs() {
      if (!this.d) return [];
      if (this.d.layout) return this.d.layout.tabs;
      const cols = (rows) => [...new Set(rows.flatMap(Object.keys))].filter((k) => !BOOKKEEPING.has(k))
        .map((k) => ({ name: k, label: F.title(k), values: {} }));
      const lists = [...Object.entries(this.d.holder_lists), ...Object.entries(this.d.lists)];
      return [{ title: "Record", sheet: "", fields: [],
                tables: lists.map(([name, rows]) => ({ list: name, title: F.title(name), columns: cols(rows) })) }];
    },
    rowsOf(tb) {
      if (tb.list === "holders") return this.d.holders;
      if (HOLDER_LISTS.has(tb.list)) return (this.d.holder_lists[tb.list] || []).filter((r) => r.holder_seq === 0);
      return this.d.lists[tb.list] || [];
    },
    // wide tables (guarantors, related parties) drop columns no row fills
    columnsOf(tb) {
      const rows = this.rowsOf(tb);
      return tb.columns.filter((c) => !rows.length || rows.some((r) => !blank(r[c.name])));
    },
    isEmpty(t) {
      return t.fields.every((f) => blank(this.d.sanction[f.name])) && t.tables.every((tb) => !this.rowsOf(tb).length)
        && !(t === this.tabs()[0] && this.others().length);
    },
    // a stored value as the workbook shows it: a type code as its column header, a code as "Label (code)"
    show(field, v) {
      if (blank(v)) return "";
      if (typeof v === "boolean") return v ? "Yes" : "No";
      if (field.kind === "date") return F.d(String(v).slice(0, 10));
      if (field.kind === "amount" && Number.isFinite(Number(v))) return indian(Number(v));
      const s = String(v);
      if (field.values?.[s]) return field.values[s];
      if (field.code_list) return this.d.codes?.[field.code_list]?.[s] || s;
      return s;
    },
    // filled borrower fields no tab shows, so nothing saved is hidden
    others() {
      if (!this.d?.layout) return facts(this.d?.sanction);
      const shown = new Set(this.d.layout.tabs.flatMap((t) => t.fields.map((f) => f.name)));
      return Object.entries(this.d.sanction)
        .filter(([k, v]) => !shown.has(k) && !BOOKKEEPING.has(k) && !blank(v))
        .map(([k, v]) => [F.title(k), String(v)]);
    },
    kindLabel: (k) => KIND_LABELS[k] || k,
    entityLabel: (e) => ENTITY_LABELS[e] || e,
    upload(id, uploads) {
      const u = (uploads || this.d?.uploads || {})[String(id)];
      return u ? `${u.file_name} (upload ${id}, ${F.dt(u.loaded_at)})` : `upload ${id} (no longer listed)`;
    },
    // a replaced list is logged as one change, rows "a | b | c" joined by "; ": one row per line
    value(change, side) {
      const v = change[side];
      if (v === null || v === undefined) return "—";
      if (change.field !== "*list*") return v;
      if (v === "") return "(none)";
      return v.split("; ").map((row) => row.split(" | ").filter((x) => x.trim() !== "").join(" · ")).join("\n");
    },
    // an approved LOS change: who made it and who approved it
    madeBy(id) {
      const r = this.hist?.requests?.[String(id)];
      return r ? `made by ${r.maker} on ${F.dt(r.made_at)}, approved by ${r.checker} on ${F.dt(r.checked_at)}` : "";
    },
        fieldLabel(change) { return change.field === "*list*" ? "whole list replaced" : F.title(change.field); },
  }));
});
